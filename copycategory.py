"""
Copy channel permission overwrites from a source role inside one category
to a target role inside another category. Channels are paired by name.

Usage: !copycategory — opens a panel (source role + category, target role + category, Execute).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

import discord
from discord.ext import commands


def _deny_embed() -> discord.Embed:
    return discord.Embed(
        title="𝘕𝘰𝘵 𝘺𝘰𝘶𝘳 𝘱𝘢𝘯𝘦𝘭",
        description="Only the member who ran this command can use these controls.",
        color=0xED4245,
    )


def _overwrite_for_role(
    channel: discord.abc.GuildChannel, role_id: int
) -> Optional[discord.PermissionOverwrite]:
    for target, ow in channel.overwrites.items():
        if getattr(target, "id", None) == role_id:
            return ow
    return None


def _member_ok_for_roles(member: discord.Member, *roles: discord.Role) -> bool:
    if member.guild.owner_id == member.id:
        return True
    if not member.guild_permissions.manage_channels:
        return False
    return all(member.top_role > r for r in roles)


def _bot_ok_for_roles(me: discord.Member, *roles: discord.Role) -> bool:
    return all(me.top_role > r for r in roles)


class CopyCategoryView(discord.ui.View):
    """Pick source role+category and target role+category, then Execute."""

    def __init__(self, author_id: int) -> None:
        super().__init__(timeout=3600)
        self.author_id = author_id
        self.source_role_id: Optional[int] = None
        self.source_category_id: Optional[int] = None
        self.target_role_id: Optional[int] = None
        self.target_category_id: Optional[int] = None

        self.add_item(_SourceRoleSelect(self))
        self.add_item(_SourceCategorySelect(self))
        self.add_item(_TargetRoleSelect(self))
        self.add_item(_TargetCategorySelect(self))
        self.add_item(_ExecuteButton(self))

    def _ready(self) -> bool:
        return (
            self.source_role_id is not None
            and self.source_category_id is not None
            and self.target_role_id is not None
            and self.target_category_id is not None
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            if interaction.response.is_done():
                await interaction.followup.send(embed=_deny_embed(), ephemeral=True)
            else:
                await interaction.response.send_message(embed=_deny_embed(), ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        for c in self.children:
            c.disabled = True  # type: ignore[union-attr]
        if self.message:
            try:
                await self.message.edit(view=self)
            except (discord.HTTPException, discord.Forbidden, discord.NotFound):
                pass

    def _build_embed(self, guild: discord.Guild) -> discord.Embed:
        def _role_line(rid: Optional[int]) -> str:
            if rid is None:
                return "_Not set_"
            r = guild.get_role(rid)
            return r.mention if r else f"_Unknown role_ (`{rid}`)"

        def _cat_line(cid: Optional[int]) -> str:
            if cid is None:
                return "_Not set_"
            ch = guild.get_channel(cid)
            if isinstance(ch, discord.CategoryChannel):
                return f"**{ch.name}** (`{cid}`)"
            return f"_Unknown category_ (`{cid}`)"

        emb = discord.Embed(
            title="𝘊𝘰𝘱𝘺 𝘤𝘢𝘵𝘦𝘨𝘰𝘳𝘺 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯𝘴",
            description=(
                "Reads **explicit** channel permission overwrites for the **source role** on each "
                "channel under **source category** (and on that category itself), then applies the "
                "same allow/deny pairs to the **target role** on the matching channel under **target "
                "category** (matched by **channel name**).\n\n"
                "Channels only in the target category are left unchanged. Fill all four picks, then "
                "tap **Execute**."
            ),
            color=0x5865F2,
        )
        emb.add_field(name="1 — Source (template)", value=_role_line(self.source_role_id), inline=False)
        emb.add_field(name="1 — Source category", value=_cat_line(self.source_category_id), inline=False)
        emb.add_field(name="2 — Target role", value=_role_line(self.target_role_id), inline=False)
        emb.add_field(name="2 — Target category", value=_cat_line(self.target_category_id), inline=False)
        if self._ready():
            emb.set_footer(text="Execute is enabled.")
        else:
            emb.set_footer(text="Set all four values to enable Execute.")
        return emb

    def _sync_execute(self) -> None:
        for child in self.children:
            if isinstance(child, _ExecuteButton):
                child.disabled = not self._ready()
                break

    async def refresh(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        self._sync_execute()
        await interaction.response.edit_message(embed=self._build_embed(interaction.guild), view=self)


class _SourceRoleSelect(discord.ui.RoleSelect):
    def __init__(self, panel: CopyCategoryView) -> None:
        super().__init__(
            placeholder="1 • Source role (permissions to copy from)…",
            min_values=1,
            max_values=1,
            row=0,
        )
        self._panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        self._panel.source_role_id = self.values[0].id
        await self._panel.refresh(interaction)


class _SourceCategorySelect(discord.ui.ChannelSelect):
    def __init__(self, panel: CopyCategoryView) -> None:
        super().__init__(
            channel_types=[discord.ChannelType.category],
            placeholder="1 • Source category…",
            min_values=1,
            max_values=1,
            row=1,
        )
        self._panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        self._panel.source_category_id = self.values[0].id
        await self._panel.refresh(interaction)


class _TargetRoleSelect(discord.ui.RoleSelect):
    def __init__(self, panel: CopyCategoryView) -> None:
        super().__init__(
            placeholder="2 • Target role (receive copied overwrites)…",
            min_values=1,
            max_values=1,
            row=2,
        )
        self._panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        self._panel.target_role_id = self.values[0].id
        await self._panel.refresh(interaction)


class _TargetCategorySelect(discord.ui.ChannelSelect):
    def __init__(self, panel: CopyCategoryView) -> None:
        super().__init__(
            channel_types=[discord.ChannelType.category],
            placeholder="2 • Target category…",
            min_values=1,
            max_values=1,
            row=3,
        )
        self._panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        self._panel.target_category_id = self.values[0].id
        await self._panel.refresh(interaction)


class _ExecuteButton(discord.ui.Button):
    def __init__(self, panel: CopyCategoryView) -> None:
        super().__init__(
            label="Execute",
            style=discord.ButtonStyle.success,
            row=4,
            disabled=True,
        )
        self._panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            return
        if not self._panel._ready():
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="𝘐𝘯𝘤𝘰𝘮𝘱𝘭𝘦𝘵𝘦",
                    description="Choose all four values first.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        me = guild.me
        if me is None:
            return

        src_cat = guild.get_channel(self._panel.source_category_id)  # type: ignore[arg-type]
        tgt_cat = guild.get_channel(self._panel.target_category_id)  # type: ignore[arg-type]
        r1 = guild.get_role(self._panel.source_role_id)  # type: ignore[arg-type]
        r2 = guild.get_role(self._panel.target_role_id)  # type: ignore[arg-type]

        if not isinstance(src_cat, discord.CategoryChannel) or not isinstance(tgt_cat, discord.CategoryChannel):
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="𝘊𝘢𝘵𝘦𝘨𝘰𝘳𝘺",
                    description="Could not resolve one or both categories.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return
        if r1 is None or r2 is None:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="𝘙𝘰𝘭𝘦",
                    description="Could not resolve one or both roles.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        if r1.is_default() or r2.is_default():
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="𝘕𝘰𝘵 𝘢𝘭𝘭𝘰𝘸𝘦𝘥",
                    description="**@everyone** cannot be used as a copy source or target.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        if not _member_ok_for_roles(interaction.user, r1, r2):
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯𝘴",
                    description="You need **Manage Channels** and your highest role must be **above** both chosen roles.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        if not me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="𝘉𝘰𝘵 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯𝘴",
                    description="I need **Manage Channels** on this server.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        if not _bot_ok_for_roles(me, r1, r2):
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="𝘉𝘰𝘵 𝘩𝘪𝘦𝘳𝘢𝘳𝘤𝘩𝘺",
                    description="My highest role must be **above** both chosen roles so Discord allows overwrite edits.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        tgt_by_name: dict[str, discord.abc.GuildChannel] = {}
        for ch in tgt_cat.channels:
            if ch.name not in tgt_by_name:
                tgt_by_name[ch.name] = ch

        applied: list[str] = []
        skipped_no_src_ow: list[str] = []
        skipped_no_match: list[str] = []
        errors: list[str] = []

        async def _apply_pair(
            src_ch: discord.abc.GuildChannel, tgt_ch: discord.abc.GuildChannel, label: str
        ) -> None:
            ow = _overwrite_for_role(src_ch, r1.id)
            if ow is None:
                skipped_no_src_ow.append(label)
                return
            try:
                await tgt_ch.set_permissions(
                    r2,
                    overwrite=ow,
                    reason=f"copycategory: mirror {r1.name!r} → {r2.name!r} ({interaction.user})",
                )
                applied.append(label)
            except discord.HTTPException as e:
                errors.append(f"{label}: `{e}`")

        await _apply_pair(src_cat, tgt_cat, f"category **{src_cat.name}**")

        for src_ch in sorted(src_cat.channels, key=lambda c: c.position):
            tgt_ch = tgt_by_name.get(src_ch.name)
            if tgt_ch is None:
                skipped_no_match.append(src_ch.name)
                continue
            await _apply_pair(src_ch, tgt_ch, f"#{src_ch.name}")

        summary_lines = [
            f"**Applied** on **{len(applied)}** place(s).",
            f"**Skipped** (no overwrite for source role on source): **{len(skipped_no_src_ow)}**.",
            f"**No name match** in target category: **{len(skipped_no_match)}**.",
        ]
        if errors:
            summary_lines.append(f"**Errors**: **{len(errors)}**.")

        emb = discord.Embed(
            title="𝘊𝘰𝘱𝘺 𝘤𝘢𝘵𝘦𝘨𝘰𝘳𝘺 — 𝘥𝘰𝘯𝘦",
            description="\n".join(summary_lines),
            color=0x57F287 if not errors else 0xFEE75C,
        )

        def _chunk(title: str, names: Sequence[str]) -> None:
            if not names:
                return
            body = ", ".join(names[:40])
            if len(names) > 40:
                body += f" … (+{len(names) - 40} more)"
            if len(body) > 1024:
                body = body[:1020] + "…"
            emb.add_field(name=title, value=body, inline=False)

        _chunk("Applied", applied)
        _chunk("Skipped (no source overwrite)", skipped_no_src_ow)
        _chunk("Unmatched channel names", skipped_no_match)
        _chunk("Errors", errors)

        for c in self._panel.children:
            c.disabled = True  # type: ignore[union-attr]
        try:
            if interaction.message:
                done = discord.Embed(
                    title="𝘊𝘰𝘱𝘺 𝘤𝘢𝘵𝘦𝘨𝘰𝘳𝘺",
                    description="Finished. See the ephemeral summary below.",
                    color=0x57F287,
                )
                await interaction.message.edit(embed=done, view=self._panel)
        except (discord.HTTPException, discord.Forbidden, discord.NotFound):
            pass

        await interaction.followup.send(embed=emb, ephemeral=True)


class CopyCategoryCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="copycategory")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True, send_messages=True, embed_links=True)
    async def copycategory_cmd(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        view = CopyCategoryView(ctx.author.id)
        embed = view._build_embed(ctx.guild)
        view._sync_execute()
        msg = await ctx.send(embed=embed, view=view)
        view.message = msg


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CopyCategoryCog(bot))
