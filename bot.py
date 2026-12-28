import logging
import os

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv


class Music(commands.Cog):
    """All music commands and playback logic."""

    @app_commands.command(name="join", description="Entra na sua chamada de voz")
    @app_commands.guild_only()
    async def join(self, interaction: discord.Interaction) -> None:
        voice_state = interaction.user.voice
        if voice_state is None or voice_state.channel is None:
            await interaction.response.send_message(
                "Entre em uma chamada de voz primeiro.", ephemeral=True
            )
            return

        # Connecting can take longer than the 3 seconds Discord waits for a reply.
        await interaction.response.defer()
        channel = voice_state.channel
        voice_client = interaction.guild.voice_client
        if voice_client is None:
            await channel.connect(self_deaf=True)
        else:
            await voice_client.move_to(channel)
        await interaction.followup.send(f"Entrei em **{channel.name}**.")

    @app_commands.command(name="leave", description="Sai da chamada de voz")
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction) -> None:
        voice_client = interaction.guild.voice_client
        if voice_client is None:
            await interaction.response.send_message(
                "Não estou em nenhuma chamada.", ephemeral=True
            )
            return

        await interaction.response.defer()
        await voice_client.disconnect()
        await interaction.followup.send("Saí da chamada.")


class MusicBot(commands.Bot):
    def __init__(self, guild_id: str | None) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),
        )
        self.guild_id = guild_id

    async def setup_hook(self) -> None:
        await self.add_cog(Music())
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
