"""Queue, history and playback of one server."""

import asyncio
import logging
import random
import subprocess
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import discord

import youtube

# Gives up on a song whose audio does not arrive, so the queue does not get stuck.
LOAD_TIMEOUT_SECONDS = 30
HISTORY_LIMIT = 1000
# The audio addresses inside the video data expire after a few hours.
INFO_MAX_AGE_SECONDS = 3600

log = logging.getLogger(__name__)


@dataclass
class Track:
    url: str
    title: str
    text_channel: discord.abc.Messageable
    info: dict | None = None  # Video data; read before playing if missing.
    loaded_at: float = field(default_factory=time.time)

    @property
    def display_title(self) -> str:
        """Title shortened and escaped to be shown in a message."""
        title = self.title if len(self.title) <= 80 else self.title[:79] + "…"
        return discord.utils.escape_markdown(title)


class Player:
    def __init__(
        self,
        guild: discord.Guild,
        loop: asyncio.AbstractEventLoop,
        on_start: Callable[[int, Track], Awaitable[None]],
    ) -> None:
        self.guild = guild
        self.loop = loop
        self.on_start = on_start  # Called when a song starts playing.
        self.queue: deque[Track] = deque()
        self.history: deque[Track] = deque(maxlen=HISTORY_LIMIT)
        self.current: Track | None = None
        # One lock per server, so two commands never connect or start playing at once.
        self.lock = asyncio.Lock()

    def reset(self) -> None:
        self.queue.clear()
        self.history.clear()
        self.current = None

    def remove(self, position: int) -> Track:
        track = self.queue[position - 1]
        del self.queue[position - 1]
        return track

    async def skip(self) -> None:
        async with self.lock:
            voice_client = self.guild.voice_client
            if voice_client.is_playing() or voice_client.is_paused():
                voice_client.stop()  # The "after" callback starts the next one.

    async def shuffle(self) -> bool:
        """Returns False when there was nothing to shuffle."""
        async with self.lock:
            random.shuffle(self.queue)
            return bool(self.queue)

    async def skip_to(self, position: int) -> Track | None:
        """Moves to this queue position. The caller must then call play_next."""
        async with self.lock:
            voice_client = self.guild.voice_client
            if voice_client is None or position > len(self.queue):
                return None
            # The current and the skipped songs go to the history, for "previous".
            current, self.current = self.current, None
            if current:
                self._add_to_history(current)
            for _ in range(position - 1):
                self._add_to_history(self.queue.popleft())
            track = self.queue[0]
            if voice_client.is_playing() or voice_client.is_paused():
                voice_client.stop()
        return track

    async def rewind(self, position: int) -> Track | None:
        """Plays the song at this history position; the ones after it follow again."""
        async with self.lock:
            voice_client = self.guild.voice_client
            if voice_client is None or position > len(self.history):
                return None
            current, self.current = self.current, None
            if current:
                self.queue.appendleft(current)
            for _ in range(position):
                self.queue.appendleft(self.history.pop())
            track = self.queue[0]
            if voice_client.is_playing() or voice_client.is_paused():
                voice_client.stop()
        await self.play_next()
        return track

    async def play_next(self) -> None:
        async with self.lock:
            voice_client = self.guild.voice_client
            if voice_client is None or not voice_client.is_connected():
                return
            if voice_client.is_playing() or voice_client.is_paused():
                return
            # Whatever was current has ended, so it goes to the history.
            finished, self.current = self.current, None
            if finished:
                self._add_to_history(finished)
            while self.queue:
                track = self.queue.popleft()
                downloader = source = None
                try:
                    log.info("Loading %s", track.url)
                    expired = time.time() - track.loaded_at > INFO_MAX_AGE_SECONDS
                    if track.info is None or expired:
                        track.info = await asyncio.to_thread(youtube.extract, track.url)
                        track.title = track.info.get("title") or track.title
                        track.loaded_at = time.time()
                    downloader = await asyncio.to_thread(youtube.open_stream, track.info)
                    if not voice_client.is_connected():
                        downloader.kill()  # /leave was used in the meantime.
                        downloader.wait()
                        return
                    source = discord.FFmpegOpusAudio(
                        downloader.stdout,
                        pipe=True,
                        # "copy" keeps the original audio; None converts other formats.
                        codec="copy" if track.info.get("acodec") == "opus" else None,
                        options="-vn",
                    )
                    loading = asyncio.to_thread(youtube.prebuffer, source)
                    if not await asyncio.wait_for(loading, LOAD_TIMEOUT_SECONDS):
                        raise RuntimeError("No audio received")
                    if not voice_client.is_connected():
                        youtube.close_stream(downloader, source)  # /leave was used.
                        return
                    voice_client.play(source, after=self._after_track(downloader))
                except Exception:
                    youtube.close_stream(downloader, source)
                    log.exception("Could not play %s", track.title)
                    await track.text_channel.send(
                        f"Não consegui tocar **{track.display_title}**."
                    )
                    continue
                log.info("Playing %s", track.title)
                self.current = track
                await self.on_start(self.guild.id, track)
                return

    def _add_to_history(self, track: Track) -> None:
        track.info = None
        self.history.append(track)

    @staticmethod
    def _log_failure(future) -> None:
        if not future.cancelled() and future.exception():
            log.error("Could not start the next song", exc_info=future.exception())

    def _after_track(self, downloader: subprocess.Popen):
        def callback(error: Exception | None) -> None:
            downloader.kill()  # Still running if playback was stopped early.
            downloader.wait()
            if error:
                log.error("Playback error: %s", error)
            # discord.py calls this from another thread.
            future = asyncio.run_coroutine_threadsafe(
                self.play_next(), self.loop
            )
            # Without this, errors from the next song would never reach the log.
            future.add_done_callback(self._log_failure)

        return callback
