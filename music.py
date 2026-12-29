"""Discord side of the bot: commands, buttons and messages."""

import asyncio
import logging
import math
from functools import partial
from itertools import islice

import discord
import yt_dlp
from discord import app_commands
from discord.ext import commands

import youtube
from player import Player, Track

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


class Music(commands.Cog):
    """Music commands and buttons."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.players: dict[int, Player] = {}
        # Latest "now playing" message, the only one that keeps the buttons.
        self.control_messages: dict[int, discord.Message] = {}

    @app_commands.command(name="join", description="Entra na sua chamada de voz")
    @app_commands.guild_only()
    async def join(self, interaction: discord.Interaction) -> None:
        channel = await self._get_user_channel(interaction)
        if channel is None:
            return

        # Connecting can take longer than the 3 seconds Discord waits for a reply.
        await interaction.response.defer()
        async with self._get_player(interaction.guild).lock:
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
        self._get_player(interaction.guild).reset()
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
        if not urls or not all(youtube.is_youtube_url(url) for url in urls):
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
                result = await asyncio.to_thread(youtube.extract, url)
            except yt_dlp.utils.DownloadError:
                log.exception("Could not read %s", url)
                failed += 1
                continue
            if "entries" in result:  # A playlist.
                # Private and removed videos come without a title or with a placeholder.
                available = [
                    Track(entry["url"], entry["title"], interaction.channel)
                    for entry in result["entries"]
                    if entry.get("title") and entry["title"] not in youtube.UNAVAILABLE_TITLES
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
        player = self._get_player(guild)
        async with player.lock:
            if guild.voice_client is None:
                await channel.connect(self_deaf=True)
            player.queue.extend(tracks)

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
        await player.play_next()

    @app_commands.command(name="queue", description="Mostra a música atual e as próximas")
    @app_commands.rename(page="página")
    @app_commands.describe(page="Página da fila")
    @app_commands.guild_only()
    async def show_queue(
        self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1
    ) -> None:
        await interaction.response.send_message(
            self._build_queue_text(interaction.guild, page),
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

        player = self._get_player(interaction.guild)
        if position > len(player.queue):
            await interaction.response.send_message(
                f"Não há música na posição {position}.", ephemeral=True
            )
            return

        # Waiting for the lock can take longer than Discord waits for a reply.
        await interaction.response.defer()
        track = await player.skip_to(position)
        if track is None:
            await interaction.followup.send("A fila mudou. Confira o /queue.")
            return
        await interaction.followup.send(
            f"Pulando para: **{track.display_title}**",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await player.play_next()

    @app_commands.command(name="history", description="Mostra as músicas já tocadas")
    @app_commands.rename(page="página")
    @app_commands.describe(page="Página do histórico")
    @app_commands.guild_only()
    async def show_history(
        self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1
    ) -> None:
        await interaction.response.send_message(
            self._build_history_text(interaction.guild, page),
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

        self._get_player(interaction.guild).queue.clear()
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

        player = self._get_player(interaction.guild)
        if position > len(player.queue):
            await interaction.response.send_message(
                f"Não há música na posição {position}.", ephemeral=True
            )
            return

        track = player.remove(position)
        await interaction.response.send_message(
            f"Removida da fila: **{track.display_title}**",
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
            self._get_player(member.guild).reset()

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
                self._build_history_text(guild),
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
                suppress_embeds=True,
            )
            return
        if action == "queue":
            # Only whoever clicked sees it, so the chat is not flooded.
            await interaction.response.send_message(
                self._build_queue_text(guild),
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
        player = self._get_player(guild)
        if action == "previous":
            if await player.rewind(1) is None:
                await interaction.followup.send(
                    "Não há música anterior.", ephemeral=True
                )
            return

        if action == "clear":
            player.queue.clear()
            await interaction.followup.send("Fila limpa.")
            return

        if action == "skip":
            await player.skip()
        elif action == "shuffle":
            shuffled = await player.shuffle()
            await interaction.followup.send(
                "Fila embaralhada." if shuffled else "A fila está vazia.",
                ephemeral=True,
            )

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
        track = await self._get_player(interaction.guild).rewind(position)
        if track is None:
            await interaction.followup.send(f"Não há música na posição {position}.")
            return
        await interaction.followup.send(
            f"Voltando para: **{track.display_title}**",
            allowed_mentions=discord.AllowedMentions.none(),
        )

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

    def _build_queue_text(self, guild: discord.Guild, page: int = 1) -> str:
        player = self._get_player(guild)
        current, queue = player.current, player.queue
        if not current and not queue:
            return "A fila está vazia."

        lines = []
        if current:
            lines.append(f"Tocando agora: **{current.display_title}**")
        if queue:
            page_count = math.ceil(len(queue) / QUEUE_PAGE_SIZE)
            page = min(page, page_count)
            start = (page - 1) * QUEUE_PAGE_SIZE
            tracks = islice(queue, start, start + QUEUE_PAGE_SIZE)
            lines.append(f"Próximas ({len(queue)}), página {page} de {page_count}:")
            lines += [
                f"`{position}.` {track.display_title}"
                for position, track in enumerate(tracks, start + 1)
            ]
        else:
            lines.append("Não há próximas músicas.")
        return "\n".join(lines)

    def _build_history_text(self, guild: discord.Guild, page: int = 1) -> str:
        history = self._get_player(guild).history
        if not history:
            return "O histórico está vazio."

        page_count = math.ceil(len(history) / QUEUE_PAGE_SIZE)
        page = min(page, page_count)
        start = (page - 1) * QUEUE_PAGE_SIZE
        tracks = islice(reversed(history), start, start + QUEUE_PAGE_SIZE)
        lines = [f"Já tocadas ({len(history)}), página {page} de {page_count}:"]
        lines += [
            f"`{position}.` {track.display_title}"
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

    def _get_player(self, guild: discord.Guild) -> Player:
        if guild.id not in self.players:
            self.players[guild.id] = Player(guild, self.bot.loop, self._send_controls)
        return self.players[guild.id]
