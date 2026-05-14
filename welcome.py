"""
Welcome message configuration: !welcome <channel> and !welcome test.
Join role: !joinrole, !joinrole <role> (repeat same role to clear). Persists to welcome_config.json.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Final, Optional

import discord
from discord.ext import commands

LOG = logging.getLogger(__name__)

CONFIG_PATH: Final[Path] = Path(__file__).resolve().parent / "welcome_config.json"

DEFAULTS: dict[str, Any] = {
    "channel_id": None,
    "join_role_id": None,
}

ALLOWED_CFG_KEYS: Final[frozenset[str]] = frozenset(DEFAULTS)

RULES_CHANNEL_ID: Final[int] = 1503093364352880820
ROLES_CHANNEL_ID: Final[int] = 1503093875567362048
MARKET_CHANNEL_ID: Final[int] = 1503099260349055126


def _load_all() -> dict[str, Any]:
    if not CONFIG_PATH.is_file():
        return {}
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        LOG.exception("Could not read %s; using empty config.", CONFIG_PATH)
        return {}


def _save_all(data: dict[str, Any]) -> None:
    tmp = CONFIG_PATH.with_suffix(".tmp.json")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    tmp.replace(CONFIG_PATH)


def merged_guild_cfg(guild_id: int) -> dict[str, Any]:
    raw = _load_all().get(str(guild_id), {})
    if not isinstance(raw, dict):
        raw = {}
    return {**DEFAULTS, **raw}


def update_guild_cfg(guild_id: int, **kwargs: Any) -> dict[str, Any]:
    all_data = _load_all()
    key = str(guild_id)
    current = {**DEFAULTS, **all_data.get(key, {})}
    for k, v in kwargs.items():
        if k in ALLOWED_CFG_KEYS:
            current[k] = v
    all_data[key] = current
    _save_all(all_data)
    return current


def _welcome_embed_for(member: discord.Member) -> discord.Embed:
    # Matches the layout from the screenshot: title, compact bullet list, footer, thumbnail.
    embed = discord.Embed(
        title="Welcome to Crimson's Corner",
        color=0x2B2D31,
        description=(
            f"• Read the <#{RULES_CHANNEL_ID}>\n"
            f"• Get your <#{ROLES_CHANNEL_ID}>\n"
            f"• Sell your stuff at the <#{MARKET_CHANNEL_ID}>"
        ),
    )
    if member.guild.icon:
        embed.set_thumbnail(url=member.guild.icon.url)
    embed.set_footer(
        text=f"{member.guild.name} we are now {member.guild.member_count} members",
        icon_url=(member.guild.icon.url if member.guild.icon else discord.utils.MISSING),
    )
    return embed


def _get_join_role(guild: discord.Guild, cfg: dict[str, Any]) -> Optional[discord.Role]:
    rid = cfg.get("join_role_id")
    if not rid:
        return None
    r = guild.get_role(int(rid))
    return r


def _get_welcome_channel(guild: discord.Guild, cfg: dict[str, Any]) -> Optional[discord.TextChannel]:
    cid = cfg.get("channel_id")
    if not cid:
        return None
    channel = guild.get_channel(int(cid))
    if channel is None or not isinstance(channel, discord.TextChannel):
        return None
    return channel


class WelcomeCog(commands.Cog):
    """Welcome messages with persisted settings."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="welcome")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def welcome_cmd(self, ctx: commands.Context, arg: str) -> None:
        assert ctx.guild is not None
        if arg.lower() == "test":
            await self._welcome_test(ctx)
            return

        # Accept raw channel ID (digits) or a channel mention (<#id>).
        cid = "".join(ch for ch in arg if ch.isdigit())
        channel: Optional[discord.TextChannel] = None
        if cid:
            ch = ctx.guild.get_channel(int(cid))
            if isinstance(ch, discord.TextChannel):
                channel = ch

        if channel is None:
            embed = discord.Embed(
                title="𝘜𝘴𝘢𝘨𝘦",
                description=f"Use: `{ctx.prefix}welcome <channel.id>` or `{ctx.prefix}welcome #channel` or `{ctx.prefix}welcome test`.",
                color=0xED4245,
            )
            await ctx.send(embed=embed)
            return

        update_guild_cfg(ctx.guild.id, channel_id=channel.id)
        embed = discord.Embed(
            title="𝘚𝘢𝘷𝘦𝘥",
            description=f"Welcome channel set to {channel.mention}.",
            color=0x57F287,
        )
        await ctx.send(embed=embed)

    async def _welcome_test(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        member = ctx.author
        if not isinstance(member, discord.Member):
            return

        cfg = merged_guild_cfg(ctx.guild.id)
        channel = _get_welcome_channel(ctx.guild, cfg)
        if channel is None:
            embed = discord.Embed(
                title="𝘕𝘰 𝘤𝘩𝘢𝘯𝘯𝘦𝘭 𝘴𝘦𝘵",
                description=f"Set one first: `{ctx.prefix}welcome <channel.id>`.",
                color=0xED4245,
            )
            await ctx.send(embed=embed)
            return

        me = ctx.guild.me
        if me is None:
            return
        perms = channel.permissions_for(me)
        if not (perms.send_messages and perms.embed_links):
            embed = discord.Embed(
                title="𝘉𝘰𝘵 𝘮𝘪𝘴𝘴𝘪𝘯𝘨 𝘱𝘦𝘳𝘮𝘴",
                description=f"I need **Send Messages** and **Embed Links** in {channel.mention}.",
                color=0xED4245,
            )
            await ctx.send(embed=embed)
            return

        await channel.send(content=member.mention, embed=_welcome_embed_for(member))
        embed = discord.Embed(
            title="𝘛𝘦𝘴𝘵 𝘴𝘦𝘯𝘵",
            description=f"Sent a test welcome message in {channel.mention}.",
            color=0x57F287,
        )
        await ctx.send(embed=embed)

    @commands.command(name="joinrole")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def joinrole_cmd(self, ctx: commands.Context, role: Optional[discord.Role] = None) -> None:
        assert ctx.guild is not None
        cfg = merged_guild_cfg(ctx.guild.id)
        cur_id = cfg.get("join_role_id")

        if role is None:
            if not cur_id:
                embed = discord.Embed(
                    title="𝘑𝘰𝘪𝘯 𝘳𝘰𝘭𝘦",
                    description=(
                        f"No join role is set. Use `{ctx.prefix}joinrole @Role` or a role ID "
                        f"to assign that role automatically when someone joins."
                    ),
                    color=0x5865F2,
                )
                await ctx.send(embed=embed)
                return
            existing = ctx.guild.get_role(int(cur_id))
            if existing is not None:
                embed = discord.Embed(
                    title="𝘑𝘰𝘪𝘯 𝘳𝘰𝘭𝘦",
                    description=f"Current join role: {existing.mention} (`{existing.id}`).",
                    color=0x5865F2,
                )
            else:
                embed = discord.Embed(
                    title="𝘑𝘰𝘪𝘯 𝘳𝘰𝘭𝘦",
                    description=(
                        f"A join role is stored (`{cur_id}`) but that role no longer exists. "
                        f"Set a new one with `{ctx.prefix}joinrole @Role`."
                    ),
                    color=0xED4245,
                )
            await ctx.send(embed=embed)
            return

        if cur_id is not None and int(cur_id) == role.id:
            update_guild_cfg(ctx.guild.id, join_role_id=None)
            embed = discord.Embed(
                title="𝘙𝘦𝘮𝘰𝘷𝘦𝘥",
                description=f"Join role cleared (was **{role.name}**).",
                color=0x57F287,
            )
            await ctx.send(embed=embed)
            return

        me = ctx.guild.me
        if me is None:
            return
        if not me.guild_permissions.manage_roles:
            embed = discord.Embed(
                title="𝘉𝘰𝘵 𝘮𝘪𝘴𝘴𝘪𝘯𝘨 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯𝘴",
                description="I need **Manage Roles** so I can assign the join role when members join.",
                color=0xED4245,
            )
            await ctx.send(embed=embed)
            return
        if me.top_role <= role:
            embed = discord.Embed(
                title="𝘙𝘰𝘭𝘦 𝘩𝘪𝘦𝘳𝘢𝘳𝘤𝘩𝘺",
                description=(
                    f"I cannot assign {role.mention}: my highest role must be **above** that role "
                    f"in Server Settings → Roles."
                ),
                color=0xED4245,
            )
            await ctx.send(embed=embed)
            return

        update_guild_cfg(ctx.guild.id, join_role_id=role.id)
        embed = discord.Embed(
            title="𝘚𝘢𝘷𝘦𝘥",
            description=(
                f"Join role set to {role.mention}. "
                f"Run `{ctx.prefix}joinrole` with the **same** role again to remove it."
            ),
            color=0x57F287,
        )
        await ctx.send(embed=embed)

    async def _apply_join_role(self, member: discord.Member, cfg: dict[str, Any]) -> None:
        role = _get_join_role(member.guild, cfg)
        if role is None:
            return
        if member.bot:
            return
        if role in member.roles:
            return
        me = member.guild.me
        if me is None or not me.guild_permissions.manage_roles:
            LOG.warning("Cannot apply join role: bot missing Manage Roles in guild %s", member.guild.id)
            return
        if me.top_role <= role:
            LOG.warning("Join role %s is above bot role in guild %s", role.id, member.guild.id)
            return
        try:
            await member.add_roles(role, reason="Join role (automatic)")
        except discord.HTTPException:
            LOG.exception("Failed to add join role %s to member %s", role.id, member.id)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = merged_guild_cfg(member.guild.id)
        await self._apply_join_role(member, cfg)
        channel = _get_welcome_channel(member.guild, cfg)
        if channel is None:
            return
        me = member.guild.me
        if me is None:
            return
        perms = channel.permissions_for(me)
        if not (perms.send_messages and perms.embed_links):
            LOG.warning("Bot cannot send welcome embed in channel %s", channel.id)
            return
        embed = _welcome_embed_for(member)
        try:
            await channel.send(content=member.mention, embed=embed)
        except discord.HTTPException:
            LOG.exception("Failed to send welcome in %s", channel.id)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(WelcomeCog(bot))
