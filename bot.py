"""
Discord bot entrypoint. Register every cog extension in EXTENSIONS below.
Prefix commands use "!". All user-facing replies use embeds (English).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Final

import discord
from discord.ext import commands
from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent
load_dotenv(_ROOT / ".env")

LOG: Final = logging.getLogger("crimsons_helper")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

# One entry per cog file in this same directory (no subfolders), e.g. "example_cog" for example_cog.py.
EXTENSIONS: list[str] = [
    "welcome",
    "applications",
    "tickets",
    "spawners",
    "diggingservice",
    "buildingservice",
    "copyrole",
    "copycategory",
]

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
COMMAND_PREFIX: Final[str] = "!"


def make_embed(
    *,
    title: str,
    description: str | None = None,
    color: int = 0x5865F2,
) -> discord.Embed:
    """Small, readable embed for routine replies."""
    embed = discord.Embed(title=title, description=description, color=color)
    return embed


# Prefix commands need MESSAGE CONTENT INTENT; welcome joins need SERVER MEMBERS INTENT (Developer Portal -> Bot).
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.dm_messages = True

bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents, help_command=None)


@bot.event
async def on_ready() -> None:
    user = bot.user
    LOG.info("Logged in as %s (%s)", user, user.id if user else "?")


async def load_extensions() -> None:
    for ext in EXTENSIONS:
        try:
            await bot.load_extension(ext)
            LOG.info("Loaded extension: %s", ext)
        except Exception:
            LOG.exception("Failed to load extension: %s", ext)


@bot.event
async def setup_hook() -> None:
    await load_extensions()


@bot.command(name="ping")
@commands.bot_has_permissions(send_messages=True, embed_links=True)
async def ping(ctx: commands.Context) -> None:
    """Latency check (defined in bot.py; other commands live in extension modules listed in EXTENSIONS)."""
    ms = round(bot.latency * 1000)
    embed = make_embed(
        title="𝙋𝙤𝙣𝙜",
        description=f"Latency: **{ms}** ms",
    )
    await ctx.send(embed=embed)


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingRequiredArgument):
        embed = make_embed(
            title="𝘔𝘪𝘴𝘴𝘪𝘯𝘨 𝘢𝘳𝘨𝘶𝘮𝘦𝘯𝘵",
            description=f"Usage: `{ctx.prefix}{ctx.command} {ctx.command.signature}`",
            color=0xED4245,
        )
        await ctx.send(embed=embed)
        return
    if isinstance(error, commands.RoleNotFound):
        embed = make_embed(
            title="𝘙𝘰𝘭𝘦 𝘯𝘰𝘵 𝘧𝘰𝘶𝘯𝘥",
            description="Use a **role mention** (`@Role`) or a **numeric role ID** from this server.",
            color=0xED4245,
        )
        await ctx.send(embed=embed)
        return
    if isinstance(error, commands.NoPrivateMessage):
        embed = make_embed(
            title="𝘚𝘦𝘳𝘷𝘦𝘳 𝘰𝘯𝘭𝘺",
            description="This command can only be used in a server.",
            color=0xED4245,
        )
        await ctx.send(embed=embed)
        return
    if isinstance(error, commands.MissingPermissions):
        missing = ", ".join(str(p).replace("_", " ") for p in error.missing_permissions)
        embed = make_embed(
            title="𝘔𝘪𝘴𝘴𝘪𝘯𝘨 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯𝘴",
            description=f"You need: **{missing}**.",
            color=0xED4245,
        )
        await ctx.send(embed=embed)
        return
    if isinstance(error, commands.BotMissingPermissions):
        missing = ", ".join(str(p).replace("_", " ") for p in error.missing_permissions)
        embed = make_embed(
            title="𝘉𝘰𝘵 𝘮𝘪𝘴𝘴𝘪𝘯𝘨 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯𝘴",
            description=f"I need: **{missing}** in this channel.",
            color=0xED4245,
        )
        await ctx.send(embed=embed)
        return
    if isinstance(error, commands.CheckFailure):
        embed = make_embed(
            title="𝘊𝘰𝘮𝘮𝘢𝘯𝘥 𝘶𝘯𝘢𝘷𝘢𝘪𝘭𝘢𝘣𝘭𝘦",
            description="You cannot run this command right now.",
            color=0xED4245,
        )
        await ctx.send(embed=embed)
        return
    LOG.exception("Command error in %s: %s", ctx.command, error)
    embed = make_embed(
        title="𝘊𝘰𝘮𝘮𝘢𝘯𝘥 𝘦𝘳𝘳𝘰𝘳",
        description="Something went wrong while running that command.",
        color=0xED4245,
    )
    await ctx.send(embed=embed)


async def _run_bot() -> None:
    try:
        await bot.start(DISCORD_TOKEN)
    finally:
        await bot.close()


def main() -> None:
    if not DISCORD_TOKEN or DISCORD_TOKEN == "your_token_here":
        LOG.error("Set DISCORD_TOKEN in .env to your bot token (file: %s)", _ROOT / ".env")
        sys.exit(1)
    try:
        asyncio.run(_run_bot())
    except discord.PrivilegedIntentsRequired:
        LOG.error(
            "PrivilegedIntentsRequired: open https://discord.com/developers/applications/ "
            "-> your app -> Bot -> Privileged Gateway Intents -> enable "
            "MESSAGE CONTENT INTENT and SERVER MEMBERS INTENT (for welcome joins), then run bot.py again."
        )
        sys.exit(1)
    except discord.LoginFailure:
        LOG.error("Login failed: invalid or revoked DISCORD_TOKEN in .env.")
        sys.exit(1)


if __name__ == "__main__":
    main()
