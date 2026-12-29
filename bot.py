"""Entry point of the music bot."""

import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from music import Music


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
