import asyncio
import json
import logging
import math
import random
import os
import subprocess
import sys
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from functools import partial
from itertools import islice
from urllib.parse import parse_qs, urlparse

import discord
import yt_dlp
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
YTDL_OPTIONS = {
    "format": "bestaudio[acodec=opus]/bestaudio/best",
    # A watch link that also names a playlist loads only the video.
    "noplaylist": True,
    # Lists the videos of a playlist without opening each one.
    "extract_flat": "in_playlist",
    "quiet": True,
}
UNAVAILABLE_TITLES = {"[Private video]", "[Deleted video]"}
# Audio loaded before playback starts: 3 seconds in packets of 20 ms.
PREBUFFER_PACKETS = 150
# Gives up on a song whose audio does not arrive, so the queue does not get stuck.
LOAD_TIMEOUT_SECONDS = 30
HISTORY_LIMIT = 1000
# The audio addresses inside the video data expire after a few hours.
INFO_MAX_AGE_SECONDS = 3600
# Songs per /queue page, few enough to fit in one Discord message.
QUEUE_PAGE_SIZE = 10
HELP_TEXT = """**Comandos**
`/play links` — toca vídeos e playlists do YouTube. `links`: um ou mais, separados por espaço
`/join` — entra na sua chamada
`/leave` — sai da chamada e limpa a fila
`/queue [página]` — mostra a música atual e as próximas, 10 por página
`/goto posição` — pula direto para a música desse número no `/queue`
`/remove posição` — tira da fila a música desse número no `/queue`
`/clear` — limpa as próximas músicas
`/history [página]` — mostra o que já tocou, da mais recente para a mais antiga
`/replay posição` — volta para a música desse número no `/history`
`/help` — mostra esta ajuda

**Botões** (na mensagem "Tocando agora")
⏮️ Voltar · ▶️ Tocar · ⏸️ Pausar · ⏭️ Avançar
🔀 Embaralhar as próximas · 📜 Ver a fila · 🗑️ Limpar a fila · ❓ Ajuda
🕘 Ver o histórico · 🔁 Replay (pede o número do histórico)

Para controlar a música, entre na mesma chamada que o bot."""

log = logging.getLogger(__name__)


@dataclass
class Track:
    url: str
    title: str
    text_channel: discord.abc.Messageable
    info: dict | None = None  # Video data; read before playing if missing.
    loaded_at: float = field(default_factory=time.time)


class Music(commands.Cog):
    """All music commands and playback logic."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.queues: defaultdict[int, deque[Track]] = defaultdict(deque)
        self.history: defaultdict[int, deque[Track]] = defaultdict(
            lambda: deque(maxlen=HISTORY_LIMIT)
        )
        self.current: dict[int, Track] = {}
        # Latest "now playing" message, the only one that keeps the buttons.
        self.control_messages: dict[int, discord.Message] = {}
        # One lock per server, so two commands never connect or start playing at once.
        self.locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    @app_commands.command(name="join", description="Entra na sua chamada de voz")
    @app_commands.guild_only()
    async def join(self, interaction: discord.Interaction) -> None:
        channel = await self._get_user_channel(interaction)
        if channel is None:
            return

        # Connecting can take longer than the 3 seconds Discord waits for a reply.
        await interaction.response.defer()
        async with self.locks[interaction.guild_id]:
            voice_client = interaction.guild.voice_client
            if voice_client is None:
                await channel.connect(self_deaf=True)
            else:
                await voice_client.move_to(channel)
        await interaction.followup.send(f"Entrei em **{channel.name}**.")

    @app_commands.command(name="leave", description="Sai da chamada e limpa a fila")
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction) -> None:
        voice_client = interaction.guild.voice_client
        if voice_client is None:
            await interaction.response.send_message(
                "Não estou em nenhuma chamada.", ephemeral=True
            )
            return

        await interaction.response.defer()
        self._reset(interaction.guild_id)
        await voice_client.disconnect()
        await interaction.followup.send("Saí da chamada.")

    @app_commands.command(name="play", description="Toca vídeos e playlists do YouTube")
    @app_commands.describe(links="Links de vídeos ou playlists, separados por espaço")
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, links: str) -> None:
        channel = await self._get_user_channel(interaction)
        if channel is None:
            return

        urls = links.split()
        if not urls or not all(self._is_youtube_url(url) for url in urls):
            await interaction.response.send_message(
                "Envie apenas links de vídeos ou playlists do YouTube.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        tracks = []
        failed = 0
        unavailable = 0
        for url in urls:
            try:
                result = await asyncio.to_thread(self._extract, url)
            except yt_dlp.utils.DownloadError:
                log.exception("Could not read %s", url)
                failed += 1
                continue
            if "entries" in result:  # A playlist.
                # Private and removed videos come without a title or with a placeholder.
                available = [
                    Track(entry["url"], entry["title"], interaction.channel)
                    for entry in result["entries"]
                    if entry.get("title") and entry["title"] not in UNAVAILABLE_TITLES
                ]
                unavailable += len(result["entries"]) - len(available)
                tracks.extend(available)
            else:
                title = result.get("title") or url
                tracks.append(Track(url, title, interaction.channel, result))

        if not tracks:
            await interaction.followup.send("Não encontrei vídeos disponíveis.")
            return

        guild = interaction.guild
        async with self.locks[guild.id]:
            if guild.voice_client is None:
                await channel.connect(self_deaf=True)
            self.queues[guild.id].extend(tracks)

        if len(tracks) == 1:
            message = f"Adicionado à fila: **{discord.utils.escape_markdown(tracks[0].title)}**"
        else:
            message = f"{len(tracks)} músicas adicionadas à fila."
        if unavailable:
            message += f" Vídeos indisponíveis ignorados: {unavailable}."
        if failed:
            message += f" Links que não consegui carregar: {failed}."
        await interaction.followup.send(
            message, allowed_mentions=discord.AllowedMentions.none()
        )
        await self._play_next(guild)

    @app_commands.command(name="queue", description="Mostra a música atual e as próximas")
    @app_commands.rename(page="página")
    @app_commands.describe(page="Página da fila")
    @app_commands.guild_only()
    async def show_queue(
        self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1
    ) -> None:
        await interaction.response.send_message(
            self._build_queue_text(interaction.guild_id, page),
            allowed_mentions=discord.AllowedMentions.none(),
            suppress_embeds=True,
        )

    @app_commands.command(name="goto", description="Pula direto para uma música da fila")
    @app_commands.rename(position="posição")
    @app_commands.describe(position="Número da música mostrado em /queue")
    @app_commands.guild_only()
    async def go_to(
        self, interaction: discord.Interaction, position: app_commands.Range[int, 1]
    ) -> None:
        if not await self._check_same_channel(interaction):
            return

        guild = interaction.guild
        queue = self.queues[guild.id]
        if position > len(queue):
            await interaction.response.send_message(
                f"Não há música na posição {position}.", ephemeral=True
            )
            return

        # Waiting for the lock can take longer than Discord waits for a reply.
        await interaction.response.defer()
        async with self.locks[guild.id]:
            voice_client = guild.voice_client
            if voice_client is None or position > len(queue):
                await interaction.followup.send("A fila mudou. Confira o /queue.")
                return
            # The current and the skipped songs go to the history, for "previous".
            history = self.history[guild.id]
            current = self.current.pop(guild.id, None)
            if current:
                self._add_to_history(guild.id, current)
            for _ in range(position - 1):
                self._add_to_history(guild.id, queue.popleft())
            track = queue[0]
            if voice_client.is_playing() or voice_client.is_paused():
                voice_client.stop()
        await interaction.followup.send(
            f"Pulando para: **{self._format_title(track)}**",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await self._play_next(guild)

    @app_commands.command(name="history", description="Mostra as músicas já tocadas")
    @app_commands.rename(page="página")
    @app_commands.describe(page="Página do histórico")
    @app_commands.guild_only()
    async def show_history(
        self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1
    ) -> None:
        await interaction.response.send_message(
            self._build_history_text(interaction.guild_id, page),
            allowed_mentions=discord.AllowedMentions.none(),
            suppress_embeds=True,
        )

    @app_commands.command(name="replay", description="Volta para uma música do histórico")
    @app_commands.rename(position="posição")
    @app_commands.describe(position="Número da música mostrado em /history")
    @app_commands.guild_only()
    async def replay(
        self, interaction: discord.Interaction, position: app_commands.Range[int, 1]
    ) -> None:
        await self._replay(interaction, position)

    @app_commands.command(name="help", description="Explica os comandos e botões")
    async def show_help(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(HELP_TEXT, ephemeral=True)

    @app_commands.command(name="clear", description="Limpa as próximas músicas da fila")
    @app_commands.guild_only()
    async def clear(self, interaction: discord.Interaction) -> None:
        if not await self._check_same_channel(interaction):
            return

        self.queues[interaction.guild_id].clear()
        await interaction.response.send_message("Fila limpa.")

    @app_commands.command(name="remove", description="Remove uma música da fila")
    @app_commands.rename(position="posição")
    @app_commands.describe(position="Número da música mostrado em /queue")
    @app_commands.guild_only()
    async def remove(
        self, interaction: discord.Interaction, position: app_commands.Range[int, 1]
    ) -> None:
        if not await self._check_same_channel(interaction):
            return

        queue = self.queues[interaction.guild_id]
        if position > len(queue):
            await interaction.response.send_message(
                f"Não há música na posição {position}.", ephemeral=True
            )
            return

        track = queue[position - 1]
        del queue[position - 1]
        await interaction.response.send_message(
            f"Removida da fila: **{self._format_title(track)}**",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        # Also clears the queue when someone disconnects the bot manually.
        if member.id == self.bot.user.id and after.channel is None:
            self._reset(member.guild.id)

    def _reset(self, guild_id: int) -> None:
        self.queues[guild_id].clear()
        self.history[guild_id].clear()
        self.current.pop(guild_id, None)

    def _build_controls(self) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        for action, label, emoji in (
            ("previous", "Voltar", "⏮️"),
            ("play", "Tocar", "▶️"),
            ("pause", "Pausar", "⏸️"),
            ("skip", "Avançar", "⏭️"),
            ("shuffle", "Embaralhar", "🔀"),
            ("queue", "Fila", "📜"),
            ("clear", "Limpar", "🗑️"),
            ("help", "Ajuda", "❓"),
            ("history", "Histórico", "🕘"),
            ("replay", "Replay", "🔁"),
        ):
            button = discord.ui.Button(label=label, emoji=emoji)
            button.callback = partial(self._on_button, action=action)
            view.add_item(button)
        return view

    async def _on_button(self, interaction: discord.Interaction, action: str) -> None:
        guild = interaction.guild
        voice_client = guild.voice_client
        if action == "help":
            await interaction.response.send_message(HELP_TEXT, ephemeral=True)
            return
        if action == "history":
            await interaction.response.send_message(
                self._build_history_text(guild.id),
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
                suppress_embeds=True,
            )
            return
        if action == "queue":
            # Only whoever clicked sees it, so the chat is not flooded.
            await interaction.response.send_message(
                self._build_queue_text(guild.id),
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
                suppress_embeds=True,
            )
            return
        if not await self._check_same_channel(interaction):
            return

        if action == "replay":
            await self._ask_replay_position(interaction)
            return

        # Pause and resume run before answering Discord, so the audio reacts at once.
        if action == "play" and voice_client.is_paused():
            voice_client.resume()
        elif action == "pause" and voice_client.is_playing():
            voice_client.pause()

        await interaction.response.defer()
        if action in ("play", "pause"):
            return
        if action == "previous":
            if await self._rewind(guild, 1) is None:
                await interaction.followup.send(
                    "Não há música anterior.", ephemeral=True
                )
            return

        if action == "clear":
            self.queues[guild.id].clear()
            await interaction.followup.send("Fila limpa.")
            return

        notice = None
        async with self.locks[guild.id]:
            queue = self.queues[guild.id]
            active = voice_client.is_playing() or voice_client.is_paused()
            if action == "skip":
                if active:
                    voice_client.stop()  # The "after" callback starts the next one.
            elif action == "shuffle":
                random.shuffle(queue)
                notice = "Fila embaralhada." if queue else "A fila está vazia."

        if notice:
            await interaction.followup.send(notice, ephemeral=True)

    async def _ask_replay_position(self, interaction: discord.Interaction) -> None:
        number = discord.ui.TextInput(label="Número no histórico", max_length=4)
        modal = discord.ui.Modal(title="Replay", timeout=300)
        modal.add_item(number)

        async def on_submit(submitted: discord.Interaction) -> None:
            text = number.value.strip()
            if not text.isdecimal() or int(text) < 1:
                await submitted.response.send_message(
                    "Digite um número do histórico.", ephemeral=True
                )
                return
            await self._replay(submitted, int(text))

        modal.on_submit = on_submit
        await interaction.response.send_modal(modal)

    async def _replay(self, interaction: discord.Interaction, position: int) -> None:
        if not await self._check_same_channel(interaction):
            return

        await interaction.response.defer()
        track = await self._rewind(interaction.guild, position)
        if track is None:
            await interaction.followup.send(f"Não há música na posição {position}.")
            return
        await interaction.followup.send(
            f"Voltando para: **{self._format_title(track)}**",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _rewind(self, guild: discord.Guild, position: int) -> Track | None:
        """Plays the song at this history position; the ones after it follow again."""
        async with self.locks[guild.id]:
            queue = self.queues[guild.id]
            history = self.history[guild.id]
            voice_client = guild.voice_client
            if voice_client is None or position > len(history):
                return None
            current = self.current.pop(guild.id, None)
            if current:
                queue.appendleft(current)
            for _ in range(position):
                queue.appendleft(history.pop())
            track = queue[0]
            if voice_client.is_playing() or voice_client.is_paused():
                voice_client.stop()
        await self._play_next(guild)
        return track

    def _add_to_history(self, guild_id: int, track: Track) -> None:
        track.info = None
        self.history[guild_id].append(track)

    async def _send_controls(self, guild_id: int, track: Track) -> None:
        old_message = self.control_messages.pop(guild_id, None)
        try:
            if old_message:
                await old_message.edit(view=None)
        except discord.HTTPException:
            log.warning("Could not remove the old buttons", exc_info=True)
        self.control_messages[guild_id] = await track.text_channel.send(
            f"Tocando agora: **{discord.utils.escape_markdown(track.title)}**",
            view=self._build_controls(),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    def _build_queue_text(self, guild_id: int, page: int = 1) -> str:
        current = self.current.get(guild_id)
        queue = self.queues[guild_id]
        if not current and not queue:
            return "A fila está vazia."

        lines = []
        if current:
            lines.append(f"Tocando agora: **{self._format_title(current)}**")
        if queue:
            page_count = math.ceil(len(queue) / QUEUE_PAGE_SIZE)
            page = min(page, page_count)
            start = (page - 1) * QUEUE_PAGE_SIZE
            tracks = islice(queue, start, start + QUEUE_PAGE_SIZE)
            lines.append(f"Próximas ({len(queue)}), página {page} de {page_count}:")
            lines += [
                f"`{position}.` {self._format_title(track)}"
                for position, track in enumerate(tracks, start + 1)
            ]
        else:
            lines.append("Não há próximas músicas.")
        return "\n".join(lines)

    def _build_history_text(self, guild_id: int, page: int = 1) -> str:
        history = self.history[guild_id]
        if not history:
            return "O histórico está vazio."

        page_count = math.ceil(len(history) / QUEUE_PAGE_SIZE)
        page = min(page, page_count)
        start = (page - 1) * QUEUE_PAGE_SIZE
        tracks = islice(reversed(history), start, start + QUEUE_PAGE_SIZE)
        lines = [f"Já tocadas ({len(history)}), página {page} de {page_count}:"]
        lines += [
            f"`{position}.` {self._format_title(track)}"
            for position, track in enumerate(tracks, start + 1)
        ]
        return "\n".join(lines)

    async def _check_same_channel(self, interaction: discord.Interaction) -> bool:
        voice_client = interaction.guild.voice_client
        voice_state = interaction.user.voice
        if voice_client is None:
            message = "Não estou em nenhuma chamada."
        elif voice_state is None or voice_state.channel != voice_client.channel:
            message = "Entre na mesma chamada que eu para fazer isso."
        else:
            return True
        await interaction.response.send_message(message, ephemeral=True)
        return False

    @staticmethod
    def _format_title(track: Track) -> str:
        title = track.title if len(track.title) <= 80 else track.title[:79] + "…"
        return discord.utils.escape_markdown(title)

    async def _get_user_channel(
        self, interaction: discord.Interaction
    ) -> discord.VoiceChannel | discord.StageChannel | None:
        voice_state = interaction.user.voice
        if voice_state is None or voice_state.channel is None:
            await interaction.response.send_message(
                "Entre em uma chamada de voz primeiro.", ephemeral=True
            )
            return None
        return voice_state.channel

    @staticmethod
    def _is_youtube_url(url: str) -> bool:
        # Only YouTube is accepted: yt-dlp would otherwise open almost any address.
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        if parsed.hostname == "youtu.be":
            return len(parsed.path) > 1
        if parsed.hostname not in YOUTUBE_HOSTS:
            return False
        if parsed.path == "/watch":
            return "v" in parse_qs(parsed.query)
        if parsed.path == "/playlist":
            return "list" in parse_qs(parsed.query)
        return parsed.path.startswith(("/shorts/", "/live/"))

    @staticmethod
    def _extract(url: str) -> dict:
        with yt_dlp.YoutubeDL(YTDL_OPTIONS) as ytdl:
            return ytdl.sanitize_info(ytdl.extract_info(url, download=False))

    async def _play_next(self, guild: discord.Guild) -> None:
        async with self.locks[guild.id]:
            queue = self.queues[guild.id]
            voice_client = guild.voice_client
            if voice_client is None or not voice_client.is_connected():
                return
            if voice_client.is_playing() or voice_client.is_paused():
                return
            # Whatever was current has ended, so it goes to the history.
            finished = self.current.pop(guild.id, None)
            if finished:
                self._add_to_history(guild.id, finished)
            while queue:
                track = queue.popleft()
                downloader = source = None
                try:
                    log.info("Loading %s", track.url)
                    expired = time.time() - track.loaded_at > INFO_MAX_AGE_SECONDS
                    if track.info is None or expired:
                        track.info = await asyncio.to_thread(self._extract, track.url)
                        track.title = track.info.get("title") or track.title
                        track.loaded_at = time.time()
                    downloader = await asyncio.to_thread(self._open_stream, track.info)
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
                    loading = asyncio.to_thread(self._prebuffer, source)
                    if not await asyncio.wait_for(loading, LOAD_TIMEOUT_SECONDS):
                        raise RuntimeError("No audio received")
                    if not voice_client.is_connected():
                        self._close_stream(downloader, source)  # /leave was used.
                        return
                    voice_client.play(source, after=self._after_track(guild, downloader))
                except Exception:
                    self._close_stream(downloader, source)
                    log.exception("Could not play %s", track.title)
                    await track.text_channel.send(
                        f"Não consegui tocar **{self._format_title(track)}**."
                    )
                    continue
                log.info("Playing %s", track.title)
                self.current[guild.id] = track
                await self._send_controls(guild.id, track)
                return

    @staticmethod
    def _open_stream(info: dict) -> subprocess.Popen:
        # YouTube answers 403 when FFmpeg requests the stream itself,
        # so yt-dlp downloads the audio and pipes it into FFmpeg.
        command = [sys.executable, "-m", "yt_dlp", "--quiet", "--no-playlist"]
        command += ["--format", YTDL_OPTIONS["format"], "--output", "-"]
        # Reusing the video data avoids reading the YouTube page a second time.
        command += ["--load-info-json", "-"]
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        process.stdin.write(json.dumps(info).encode())
        process.stdin.close()
        return process

    @staticmethod
    def _prebuffer(source: discord.AudioSource) -> bool:
        # discord.py starts its clock when play() is called. If the audio is not
        # there yet, it then sends the late packets all at once and sounds too fast.
        buffer = deque()
        while len(buffer) < PREBUFFER_PACKETS and (packet := source.read()):
            buffer.append(packet)
        read_next = source.read
        source.read = lambda: buffer.popleft() if buffer else read_next()
        return bool(buffer)

    @staticmethod
    def _close_stream(
        downloader: subprocess.Popen | None, source: discord.AudioSource | None
    ) -> None:
        if downloader:
            downloader.kill()
            downloader.wait()
        if source:
            source.cleanup()

    @staticmethod
    def _log_failure(future) -> None:
        if not future.cancelled() and future.exception():
            log.error("Could not start the next song", exc_info=future.exception())

    def _after_track(self, guild: discord.Guild, downloader: subprocess.Popen):
        def callback(error: Exception | None) -> None:
            downloader.kill()  # Still running if playback was stopped early.
            downloader.wait()
            if error:
                log.error("Playback error: %s", error)
            # discord.py calls this from another thread.
            future = asyncio.run_coroutine_threadsafe(
                self._play_next(guild), self.bot.loop
            )
            # Without this, errors from the next song would never reach the log.
            future.add_done_callback(self._log_failure)

        return callback


class MusicBot(commands.Bot):
    def __init__(self, guild_id: str | None) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),
        )
        self.guild_id = guild_id

    async def setup_hook(self) -> None:
        await self.add_cog(Music(self))
        if self.guild_id:
            # Commands synced to a single server show up immediately.
            guild = discord.Object(id=int(self.guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()


def main() -> None:
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Defina DISCORD_TOKEN no arquivo .env")

    discord.utils.setup_logging(level=logging.INFO)
    MusicBot(os.getenv("GUILD_ID")).run(token, log_handler=None)


if __name__ == "__main__":
    main()
