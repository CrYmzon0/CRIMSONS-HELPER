"""
Duplicate a server role with the same settings and permissions.
Usage: !copyrole <@role | role id> — new name is <base> Nr2, Nr3, ...
"""

from __future__ import annotations

import logging
import re
from typing import Any, Final

import discord
from discord.ext import commands

LOG = logging.getLogger(__name__)

# Match trailing " Nr123" (any case "nr") on the source name to find the logical base.
_TRAILING_NR_RE: Final[re.Pattern[str]] = re.compile(r"\s+nr\d+$", re.IGNORECASE)


def _role_base_name(role: discord.Role) -> str:
    s = role.name.strip()
    base = _TRAILING_NR_RE.sub("", s).strip()
    return base or s


def _next_copy_role_name(guild: discord.Guild, base: str) -> str:
    """Next unused name: '<base> Nr2' if only base exists, else max existing Nr + 1."""
    max_n = 1
    suffix_re = re.compile(rf"^{re.escape(base)}\s+nr(?P<n>\d+)$", re.IGNORECASE)
    for r in guild.roles:
        name = r.name.strip()
        if name == base:
            max_n = max(max_n, 1)
        m = suffix_re.match(name)
        if m:
            max_n = max(max_n, int(m.group("n")))
    return f"{base} Nr{max_n + 1}"


def _member_can_manage_target(member: discord.Member, role: discord.Role) -> bool:
    if member.guild.owner_id == member.id:
        return True
    if not member.guild_permissions.manage_roles:
        return False
    return member.top_role > role


def _bot_can_manage_target(me: discord.Member, role: discord.Role) -> bool:
    return me.top_role > role


class CopyRoleCog(commands.Cog):
    """Guild role duplication."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="copyrole")
    @commands.guild_only()
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True, send_messages=True, embed_links=True)
    async def copyrole_cmd(self, ctx: commands.Context, role: discord.Role) -> None:
        assert ctx.guild is not None
        guild = ctx.guild
        me = guild.me
        if me is None:
            return
        author = ctx.author
        if not isinstance(author, discord.Member):
            return

        if role.guild.id != guild.id:
            await ctx.send(
                embed=discord.Embed(
                    title="𝘙𝘰𝘭𝘦",
                    description="That role is not from this server.",
                    color=0xED4245,
                )
            )
            return

        if role.is_default():
            await ctx.send(
                embed=discord.Embed(
                    title="𝘕𝘰𝘵 𝘢𝘭𝘭𝘰𝘸𝘦𝘥",
                    description="You cannot copy **@everyone**.",
                    color=0xED4245,
                )
            )
            return

        if role.managed:
            await ctx.send(
                embed=discord.Embed(
                    title="𝘕𝘰𝘵 𝘢𝘭𝘭𝘰𝘸𝘦𝘥",
                    description="**Managed** roles (bot, integration, booster, etc.) cannot be duplicated.",
                    color=0xED4245,
                )
            )
            return

        if not _member_can_manage_target(author, role):
            await ctx.send(
                embed=discord.Embed(
                    title="𝘏𝘪𝘦𝘳𝘢𝘳𝘤𝘩𝘺",
                    description="You can only copy roles **below** your highest role (or you need **Manage Roles** as owner).",
                    color=0xED4245,
                )
            )
            return

        if not _bot_can_manage_target(me, role):
            await ctx.send(
                embed=discord.Embed(
                    title="𝘉𝘰𝘵 𝘩𝘪𝘦𝘳𝘢𝘳𝘤𝘩𝘺",
                    description="My highest role must be **above** the role you are copying so I can create the copy.",
                    color=0xED4245,
                )
            )
            return

        base = _role_base_name(role)
        new_name = _next_copy_role_name(guild, base)

        create_kwargs: dict[str, Any] = {
            "name": new_name,
            "permissions": role.permissions,
            "colour": role.colour,
            "hoist": role.hoist,
            "mentionable": role.mentionable,
            "reason": f"copyrole: cloned from {role.id} ({role.name}) by {author} ({author.id})",
        }

        if role.icon is not None:
            try:
                create_kwargs["display_icon"] = await role.icon.read()
            except discord.HTTPException:
                LOG.warning("Could not read role icon for copyrole %s", role.id)
        elif role.unicode_emoji:
            create_kwargs["display_icon"] = role.unicode_emoji

        skipped_icon = False
        try:
            new_role = await guild.create_role(**create_kwargs)
        except discord.HTTPException as e:
            if "display_icon" in create_kwargs:
                create_kwargs.pop("display_icon", None)
                skipped_icon = True
                try:
                    new_role = await guild.create_role(**create_kwargs)
                except discord.HTTPException as e2:
                    await ctx.send(
                        embed=discord.Embed(
                            title="𝘊𝘰𝘶𝘭𝘥 𝘯𝘰𝘵 𝘤𝘳𝘦𝘢𝘵𝘦",
                            description=f"Discord rejected the new role: `{e2}`",
                            color=0xED4245,
                        )
                    )
                    return
            else:
                await ctx.send(
                    embed=discord.Embed(
                        title="𝘊𝘰𝘶𝘭𝘥 𝘯𝘰𝘵 𝘤𝘳𝘦𝘢𝘵𝘦",
                        description=f"Discord rejected the new role: `{e}`",
                        color=0xED4245,
                    )
                )
                return

        true_perms = [name.replace("_", " ").title() for name, on in new_role.permissions if on]
        perm_body = ", ".join(true_perms) if true_perms else "*(none)*"
        if len(perm_body) > 1000:
            perm_body = perm_body[:990] + "…"

        emb = discord.Embed(
            title="𝘙𝘰𝘭𝘦 𝘤𝘰𝘱𝘪𝘦𝘥",
            description=f"Created {new_role.mention} from {role.mention}.",
            color=0x57F287,
        )
        emb.add_field(
            name=f"Permissions on ({len(true_perms)})",
            value=perm_body,
            inline=False,
        )
        emb.add_field(name="Hoist", value="Yes" if new_role.hoist else "No", inline=True)
        emb.add_field(name="Mentionable", value="Yes" if new_role.mentionable else "No", inline=True)
        emb.add_field(name="Colour", value=str(new_role.colour), inline=True)
        if skipped_icon:
            emb.set_footer(text="Role icon / emoji was skipped (server tier or API). Permissions and colour were copied.")
        await ctx.send(embed=emb)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CopyRoleCog(bot))
