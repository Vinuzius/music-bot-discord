"""Behavior tests: they drive the bot through commands and buttons.

Discord, YouTube and FFmpeg are simulated, so no token or network is needed.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import yt_dlp

import bot
import music
import player
import youtube


class FakeSource:
    def __init__(self, name):
        self.name = name
        self.packets = [b"audio"]

    def read(self):
        return self.packets.pop() if self.packets else b""

    def cleanup(self):
        pass


class FakeVoiceClient:
    def __init__(self, loop, guild, channel):
        self.loop, self.guild, self.channel = loop, guild, channel
        self.played = []
        self.after = None
        self.paused = False

    def is_connected(self):
        return self.guild.voice_client is self

    def is_playing(self):
        return self.after is not None and not self.paused

    def is_paused(self):
        return self.paused

    def play(self, source, after):
        self.played.append(source.name)
        self.after = after

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def stop(self):
        after, self.after, self.paused = self.after, None, False
        if after:
            # discord.py calls "after" from another thread.
            self.loop.run_in_executor(None, after, None)

    async def disconnect(self):
        self.guild.voice_client = None
        self.stop()


class MusicTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        client = MagicMock()
        client.loop = asyncio.get_running_loop()
        self.cog = music.Music(client)
        self.extracted = []
        self.text_channel = AsyncMock()
        self.guild = MagicMock(id=1, voice_client=None)
        self.room = MagicMock()
        self.room.name = "room"

        async def connect(**kwargs):
            self.guild.voice_client = FakeVoiceClient(client.loop, self.guild, self.room)

        self.room.connect = connect

        for target, name, fake in (
            (youtube, "extract", self.fake_extract),
            (youtube, "open_stream", self.fake_open_stream),
            (discord, "FFmpegOpusAudio", lambda stream, **kwargs: FakeSource(stream.name)),
        ):
            patcher = patch.object(target, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    # Fakes: a video is identified by the last part of its link.

    def fake_extract(self, url):
        self.extracted.append(url)
        name = url.split("=")[-1].split("/")[-1]
        if name == "missing":
            raise yt_dlp.utils.DownloadError("unavailable")
        if "playlist" in url:
            titles = ["a", "[Private video]", "b", None, "c", "d", "e"]
            return {
                "entries": [
                    {"url": f"https://youtu.be/{title}", "title": title}
                    for title in titles
                ]
            }
        return {"id": name, "title": name, "acodec": "opus"}

    def fake_open_stream(self, info):
        if info["id"] == "broken":
            raise RuntimeError("download failed")
        process = MagicMock()
        process.stdout.name = info["id"]
        return process

    # Helpers

    def interaction(self, channel=None):
        interaction = AsyncMock()
        interaction.guild = self.guild
        interaction.guild_id = self.guild.id
        interaction.channel = self.text_channel
        interaction.user.voice.channel = channel or self.room
        return interaction

    async def settle(self):
        await asyncio.sleep(0.1)

    async def command(self, name, *args, channel=None):
        interaction = self.interaction(channel)
        command = getattr(self.cog, name)
        await command.callback(self.cog, interaction, *args)
        await self.settle()
        return self.reply(interaction)

    async def button(self, action, channel=None):
        interaction = self.interaction(channel)
        await self.cog._on_button(interaction, action=action)
        await self.settle()
        return self.reply(interaction)

    def reply(self, interaction):
        for mock in (interaction.followup.send, interaction.response.send_message):
            if mock.await_args:
                return mock.await_args.args[0]
        return None

    async def play_playlist(self):
        return await self.command("play", "https://www.youtube.com/playlist?list=x")

    @property
    def played(self):
        return self.guild.voice_client.played

    async def queued(self):
        text = await self.command("show_queue")
        return [line.split(" ", 1)[1] for line in text.splitlines() if line.startswith("`")]

    # Tests

    async def test_only_youtube_links_are_accepted(self):
        for link in (
            "file:///etc/passwd",
            "https://example.com/watch?v=a",
            "https://youtube.com/playlist",
            "text",
        ):
            self.assertIn("Envie apenas", await self.command("play", link))
        self.assertEqual(self.extracted, [])

    async def test_videos_are_queued_and_played_in_order(self):
        reply = await self.command("play", "https://youtu.be/a")
        self.assertIn("Adicionado à fila: **a**", reply)
        await self.command(
            "play", "https://www.youtube.com/watch?v=b https://youtube.com/shorts/c"
        )
        self.assertEqual(self.played, ["a"])
        self.assertEqual(await self.queued(), ["b", "c"])
        await self.button("skip")
        self.assertEqual(self.played, ["a", "b"])

    async def test_playlist_ignores_unavailable_videos_and_bad_links(self):
        reply = await self.command(
            "play", "https://youtube.com/playlist?list=x https://youtu.be/missing"
        )
        self.assertIn("5 músicas adicionadas", reply)
        self.assertIn("indisponíveis ignorados: 2", reply)
        self.assertIn("não consegui carregar: 1", reply)
        self.assertEqual(await self.queued(), ["b", "c", "d", "e"])

    async def test_broken_song_is_skipped(self):
        await self.command("play", "https://youtu.be/broken https://youtu.be/b")
        self.assertEqual(self.played, ["b"])
        first_message = self.text_channel.send.await_args_list[0].args[0]
        self.assertIn("Não consegui tocar **broken**", first_message)

    async def test_pause_and_resume(self):
        await self.play_playlist()
        await self.button("pause")
        self.assertTrue(self.guild.voice_client.is_paused())
        await self.button("play")
        self.assertTrue(self.guild.voice_client.is_playing())

    async def test_previous(self):
        await self.play_playlist()
        self.assertEqual(await self.button("previous"), "Não há música anterior.")
        await self.button("skip")
        await self.button("previous")
        self.assertEqual(self.played, ["a", "b", "a"])
        self.assertEqual(await self.queued(), ["b", "c", "d", "e"])

    async def test_goto(self):
        await self.play_playlist()
        self.assertIn("Não há música", await self.command("go_to", 9))
        self.assertIn("Pulando para: **d**", await self.command("go_to", 3))
        self.assertEqual(self.played, ["a", "d"])
        self.assertEqual(await self.queued(), ["e"])

    async def test_history_and_replay(self):
        await self.play_playlist()
        self.assertIn("vazio", await self.command("show_history"))
        await self.command("go_to", 3)
        history = await self.command("show_history")
        self.assertIn("`1.` c\n`2.` b\n`3.` a", history)
        self.assertIn("Voltando para: **b**", await self.command("replay", 2))
        self.assertEqual(self.played[-1], "b")
        self.assertEqual(await self.queued(), ["c", "d", "e"])
        self.assertIn("Não há música", await self.command("replay", 9))

    async def test_replay_button_asks_for_the_number(self):
        await self.play_playlist()
        await self.button("skip")
        interaction = self.interaction()
        await self.cog._on_button(interaction, action="replay")
        modal = interaction.response.send_modal.await_args.args[0]
        for typed, expected in (("x", "Digite"), ("1", "Voltando para: **a**")):
            modal.children[0]._value = typed
            answer = self.interaction()
            await modal.on_submit(answer)
            await self.settle()
            self.assertIn(expected, self.reply(answer))
        self.assertEqual(self.played[-1], "a")

    async def test_old_video_data_is_read_again(self):
        await self.command("play", "https://youtu.be/a https://youtu.be/b")
        self.extracted.clear()
        with patch.object(player, "INFO_MAX_AGE_SECONDS", -1):
            await self.button("skip")
        self.assertEqual(self.extracted, ["https://youtu.be/b"])

    async def test_queue_pages(self):
        links = " ".join(f"https://youtu.be/{n}" for n in range(26))
        await self.command("play", links)
        self.assertIn("página 1 de 3", await self.command("show_queue"))
        self.assertIn("`25.` 25", await self.command("show_queue", 99))
        self.assertIn("`10.` 10", await self.button("queue"))

    async def test_remove_clear_and_shuffle(self):
        await self.play_playlist()
        self.assertIn("**c**", await self.command("remove", 2))
        self.assertEqual(await self.queued(), ["b", "d", "e"])
        await self.button("shuffle")
        self.assertEqual(sorted(await self.queued()), ["b", "d", "e"])
        self.assertEqual(await self.command("clear"), "Fila limpa.")
        self.assertEqual(await self.queued(), [])
        self.assertEqual(await self.button("shuffle"), "A fila está vazia.")
        await self.command("play", "https://youtu.be/z")
        self.assertEqual(await self.button("clear"), "Fila limpa.")
        self.assertEqual(await self.queued(), [])

    async def test_outsiders_cannot_control_the_music(self):
        await self.play_playlist()
        other = MagicMock()
        for action in ("pause", "skip", "clear", "replay"):
            self.assertIn("mesma chamada", await self.button(action, channel=other))
        for name, args in (("clear", ()), ("remove", (1,)), ("go_to", (2,))):
            self.assertIn("mesma chamada", await self.command(name, *args, channel=other))
        self.assertEqual(self.played, ["a"])
        self.assertEqual(await self.queued(), ["b", "c", "d", "e"])
        self.assertIn("Próximas", await self.button("queue", channel=other))

    async def test_join_and_leave(self):
        self.assertIn("Entrei em **room**", await self.command("join"))
        await self.play_playlist()
        await self.button("skip")
        self.assertEqual(await self.command("leave"), "Saí da chamada.")
        self.assertIsNone(self.guild.voice_client)
        self.assertEqual(await self.command("show_queue"), "A fila está vazia.")
        self.assertIn("vazio", await self.command("show_history"))

    async def test_only_the_latest_message_keeps_the_buttons(self):
        first, second = AsyncMock(), AsyncMock()
        self.text_channel.send.side_effect = [first, second]
        await self.play_playlist()
        view = self.text_channel.send.await_args.kwargs["view"]
        self.assertEqual(len(view.children), 10)
        await self.button("skip")
        first.edit.assert_awaited_once_with(view=None)

    async def test_help_lists_every_command(self):
        client = bot.MusicBot(None)
        await client.add_cog(music.Music(client))
        text = await self.command("show_help")
        for command in client.tree.get_commands():
            self.assertIn(f"/{command.name}", text)
        self.assertEqual(await self.button("help"), text)
        await client.close()


if __name__ == "__main__":
    unittest.main()
