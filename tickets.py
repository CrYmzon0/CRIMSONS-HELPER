"""
Guild tickets: !ticket admin panel, public select menu, private ticket channels.
Persists to tickets_config.json in the main directory.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, Final, Optional

import discord
from discord.ext import commands

LOG = logging.getLogger(__name__)

CONFIG_PATH: Final[Path] = Path(__file__).resolve().parent / "tickets_config.json"

TICKET_KINDS: Final[tuple[str, ...]] = ("support", "partnership", "giveaway")
TICKET_LABELS: Final[dict[str, str]] = {
    "support": "Support",
    "partnership": "Partnership",
    "giveaway": "Giveaway claim",
}
TICKET_BLURBS: Final[dict[str, str]] = {
    "support": "Help with the server, bugs, or general questions",
    "partnership": "Sponsorships, collabs, and partnership ideas",
    "giveaway": "Confirm a prize or finish giveaway verification",
}
TICKET_SELECT_DESC: Final[dict[str, str]] = {
    "support": "Help & troubleshooting",
    "partnership": "Collabs and partnership requests",
    "giveaway": "Prize claims and proof of a win",
}

COLOR_PANEL: Final[int] = 0x3DDC84
COLOR_ADMIN: Final[int] = 0x2FA866

DEFAULT_GUILD: dict[str, Any] = {
    "post_channel_id": None,
    "panel_message_id": None,
    "options": [],
    # Roles that may run ticket commands (e.g. !ticket close) inside opened ticket channels.
    "ticket_command_role_ids": [],
}

ALLOWED_TOP_KEYS = frozenset(DEFAULT_GUILD.keys())

# Channel topic prefix: [ticket:OPENER_USER_ID:kind] — used to detect tickets and who opened them.
_TOPIC_RE = re.compile(r"^\[ticket:(\d+):([a-z]+)\]\s*", re.IGNORECASE)


def _load_all() -> dict[str, Any]:
    if not CONFIG_PATH.is_file():
        return {}
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        LOG.exception("Could not read %s", CONFIG_PATH)
        return {}


def _save_all(data: dict[str, Any]) -> None:
    tmp = CONFIG_PATH.with_suffix(".tmp.json")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    tmp.replace(CONFIG_PATH)


def merged_guild(guild_id: int) -> dict[str, Any]:
    raw = _load_all().get(str(guild_id), {})
    if not isinstance(raw, dict):
        raw = {}
    out = {**DEFAULT_GUILD, **raw}
    opts = out.get("options")
    if not isinstance(opts, list):
        opts = []
    clean: list[dict[str, Any]] = []
    seen: set[str] = set()
    for o in reversed(opts):
        if not isinstance(o, dict):
            continue
        kind = str(o.get("kind", "")).lower()
        if kind not in TICKET_KINDS:
            continue
        cat = o.get("category_id")
        try:
            category_id = int(cat)
        except (TypeError, ValueError):
            continue
        sr = o.get("staff_role_ids")
        if not isinstance(sr, list):
            sr = []
        role_ids = [int(x) for x in sr if str(x).isdigit()]
        if kind in seen:
            continue
        seen.add(kind)
        clean.append({"kind": kind, "staff_role_ids": role_ids, "category_id": category_id})
    clean.reverse()
    out["options"] = clean
    tcr = out.get("ticket_command_role_ids")
    if not isinstance(tcr, list):
        tcr = []
    out["ticket_command_role_ids"] = [int(x) for x in tcr if str(x).isdigit()]
    return out


def save_guild(guild_id: int, **updates: Any) -> dict[str, Any]:
    all_data = _load_all()
    key = str(guild_id)
    cur = merged_guild(guild_id)
    for k, v in updates.items():
        if k in ALLOWED_TOP_KEYS:
            cur[k] = v
    all_data[key] = cur
    _save_all(all_data)
    return cur


def _e(title: str, description: str | None = None, *, color: int = 0x5865F2) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=color)


def deny_embed() -> discord.Embed:
    return _e(
        "𝘈𝘤𝘤𝘦𝘴𝘴 𝘥𝘦𝘯𝘪𝘦𝘥",
        "Only the member who ran `!ticket` can use this setup panel.",
        color=0xED4245,
    )


def _slug_channel_segment(raw: str, max_len: int) -> str:
    """Lowercase Discord-safe channel name segment (letters, digits, hyphens)."""
    s = (raw or "user").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-") or "user"
    return s[:max_len]


def parse_ticket_topic(topic: Optional[str]) -> tuple[Optional[int], Optional[str]]:
    if not topic:
        return None, None
    m = _TOPIC_RE.match(topic.strip())
    if not m:
        return None, None
    try:
        uid = int(m.group(1))
    except ValueError:
        return None, None
    kind = str(m.group(2)).lower()
    if kind not in TICKET_KINDS:
        return uid, None
    return uid, kind


def can_use_ticket_channel_commands(member: discord.Member, cfg: dict[str, Any], opener_id: int) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    if member.id == opener_id:
        return True
    ids = {int(x) for x in (cfg.get("ticket_command_role_ids") or []) if str(x).isdigit()}
    if not ids:
        return False
    return any(r.id in ids for r in member.roles)


def _options_by_kind(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for o in cfg.get("options", []):
        if isinstance(o, dict) and o.get("kind") in TICKET_KINDS:
            out[str(o["kind"])] = o
    return out


def public_ticket_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    by_kind = _options_by_kind(cfg)
    lines: list[str] = [
        "Need something from the team? Open a **private ticket** only you and staff can see.",
        "",
    ]
    for kind in TICKET_KINDS:
        if kind not in by_kind:
            continue
        label = TICKET_LABELS[kind]
        blurb = TICKET_BLURBS[kind]
        lines.append(f"↳ **{label}** — {blurb}")
    if len(lines) == 2:
        lines.append("_No ticket routes are available yet._")
    lines.append("")
    lines.append("Use the menu below and pick the option that fits best.")
    emb = _e("Tickets", "\n".join(lines), color=COLOR_PANEL)
    if guild.icon:
        emb.set_thumbnail(url=guild.icon.url)
    return emb


def _admin_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    pc = cfg.get("post_channel_id")
    post = f"<#{pc}>" if pc else "_Not set_"
    mid = cfg.get("panel_message_id")
    panel = f"Message `#{mid}`" if mid else "_Not posted yet_"
    by_kind = _options_by_kind(cfg)
    routes: list[str] = []
    for kind in TICKET_KINDS:
        if kind not in by_kind:
            routes.append(f"• **{TICKET_LABELS[kind]}:** not configured")
            continue
        o = by_kind[kind]
        cat = guild.get_channel(int(o["category_id"]))
        cat_s = cat.mention if isinstance(cat, discord.CategoryChannel) else f"`{o['category_id']}`"
        rids = o.get("staff_role_ids") or []
        if isinstance(rids, list) and rids:
            bits = []
            for rid in rids[:12]:
                r = guild.get_role(int(rid))
                bits.append(r.mention if r else f"`{rid}`")
            roles_s = " ".join(bits)
            if len(rids) > 12:
                roles_s += f" _+{len(rids) - 12}_"
        else:
            roles_s = "_None (only the opener is pinged)_"
        routes.append(f"• **{TICKET_LABELS[kind]}:** category {cat_s} — staff pings: {roles_s}")
    cmd_ids = cfg.get("ticket_command_role_ids") or []
    if isinstance(cmd_ids, list) and cmd_ids:
        cmd_bits = []
        for rid in cmd_ids[:12]:
            r = guild.get_role(int(rid))
            cmd_bits.append(r.mention if r else f"`{rid}`")
        cmd_line = " ".join(cmd_bits) if cmd_bits else "_None_"
        if len(cmd_ids) > 12:
            cmd_line += f" _+{len(cmd_ids) - 12}_"
    else:
        cmd_line = "_None — only **Manage Server** and the ticket opener can use `!ticket close`._"
    body = (
        f"**Panel channel:** {post}\n**Last panel message:** {panel}\n"
        f"**Ticket command roles:** {cmd_line}\n\n"
        + "\n".join(routes)
        + "\n\n**Set panel channel** — where the public menu is posted.\n"
        "**Reset all** — clears saved settings and removes the old panel message if possible.\n"
        "**Post / update panel** — sends or refreshes the green public embed.\n"
        "**Add ticket type** — pick Support, Partnership, or Giveaway claim, then staff roles and a category.\n"
        "**Ticket command roles** — who may use `!ticket close` inside ticket channels (besides opener and Manage Server)."
    )
    return _e("Ticket setup", body, color=COLOR_ADMIN)


class _AuthorView(discord.ui.View):
    def __init__(self, author_id: int, *, timeout: float = 3600) -> None:
        super().__init__(timeout=timeout)
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(embed=deny_embed(), ephemeral=True)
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


class EphemeralPanelChannelView(_AuthorView):
    """Single-use: pick text/news channel for the ticket panel."""

    def __init__(self, guild_id: int, author_id: int) -> None:
        super().__init__(author_id, timeout=300)
        self.guild_id = guild_id
        sel = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            placeholder="Channel for the ticket panel…",
            row=0,
        )
        sel.callback = self._on_channel  # type: ignore[method-assign]
        self.add_item(sel)

    async def _on_channel(self, interaction: discord.Interaction) -> None:
        sel = self.children[0]
        if not isinstance(sel, discord.ui.ChannelSelect):
            return
        ch = sel.values[0]
        save_guild(self.guild_id, post_channel_id=ch.id)
        for c in self.children:
            c.disabled = True  # type: ignore[union-attr]
        await interaction.response.edit_message(
            embed=_e("𝘚𝘢𝘷𝘦𝘥", f"Panel channel set to {ch.mention}.", color=0x57F287),
            view=self,
        )


class EphemeralTicketCommandRolesView(_AuthorView):
    """Pick roles that may use `!ticket close` inside ticket channels."""

    def __init__(self, guild_id: int, author_id: int) -> None:
        super().__init__(author_id, timeout=300)
        self.guild_id = guild_id
        rs = discord.ui.RoleSelect(
            placeholder="Roles — !ticket close in tickets…",
            min_values=0,
            max_values=25,
            row=0,
        )
        rs.callback = self._on_roles  # type: ignore[method-assign]
        self.add_item(rs)

    async def _on_roles(self, interaction: discord.Interaction) -> None:
        sel = self.children[0]
        if not isinstance(sel, discord.ui.RoleSelect):
            return
        ids = [r.id for r in sel.values]
        save_guild(self.guild_id, ticket_command_role_ids=ids)
        for c in self.children:
            c.disabled = True  # type: ignore[union-attr]
        if not ids:
            desc = "Cleared. Only **Manage Server** and the **ticket opener** can use `!ticket close` until you add roles again."
        else:
            desc = " ".join(r.mention for r in sel.values) + "\n\nThese roles may use **`!ticket close`** inside ticket channels (in addition to the opener and **Manage Server**)."
        await interaction.response.edit_message(embed=_e("𝘚𝘢𝘷𝘦𝘥", desc, color=0x57F287), view=self)


def build_ticket_panel_view(cog: TicketsCog, guild_id: int, cfg: dict[str, Any]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    by_kind = _options_by_kind(cfg)
    options: list[discord.SelectOption] = []
    for kind in TICKET_KINDS:
        if kind not in by_kind:
            continue
        options.append(
            discord.SelectOption(
                label=TICKET_LABELS[kind],
                value=kind,
                description=TICKET_SELECT_DESC[kind][:100],
            )
        )
    if not options:
        return view

    sel = discord.ui.Select(
        custom_id=f"ticketsel:{guild_id}",
        placeholder="Choose what you need…",
        min_values=1,
        max_values=1,
        options=options,
    )

    async def _cb(inter: discord.Interaction) -> None:
        vals = (inter.data or {}).get("values") or []
        if not vals:
            return
        await cog.handle_ticket_select(inter, guild_id, str(vals[0]))

    sel.callback = _cb  # type: ignore[method-assign]
    view.add_item(sel)
    return view


class TicketsMainView(_AuthorView):
    def __init__(self, cog: TicketsCog, guild_id: int, author_id: int) -> None:
        super().__init__(author_id)
        self.cog = cog
        self.guild_id = guild_id

    @discord.ui.button(label="Set panel channel", style=discord.ButtonStyle.primary, row=0)
    async def btn_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        v = EphemeralPanelChannelView(self.guild_id, self.author_id)
        await interaction.response.send_message(
            embed=_e("Panel channel", "Pick a channel for the **public ticket menu**.", color=COLOR_ADMIN),
            view=v,
            ephemeral=True,
        )

    @discord.ui.button(label="Reset all", style=discord.ButtonStyle.danger, row=0)
    async def btn_reset(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)
        detail = await self.cog.reset_ticket_settings(interaction.guild)
        cfg = merged_guild(self.guild_id)
        try:
            await interaction.message.edit(  # type: ignore[union-attr]
                embed=_admin_embed(interaction.guild, cfg),
                view=TicketsMainView(self.cog, self.guild_id, self.author_id),
            )
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Could not refresh ticket panel after reset: %s", e)
        await interaction.followup.send(embed=_e("𝘙𝘦𝘴𝘦𝘵", detail, color=0x57F287), ephemeral=True)

    @discord.ui.button(label="Post / update panel", style=discord.ButtonStyle.success, row=0)
    async def btn_send(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)
        err = await self.cog.publish_ticket_panel(interaction.guild)
        if err:
            await interaction.followup.send(embed=_e("𝘗𝘢𝘯𝘦𝘭", err, color=0xED4245), ephemeral=True)
        else:
            cfg = merged_guild(self.guild_id)
            try:
                await interaction.message.edit(  # type: ignore[union-attr]
                    embed=_admin_embed(interaction.guild, cfg),
                    view=TicketsMainView(self.cog, self.guild_id, self.author_id),
                )
            except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
                LOG.warning("Could not refresh ticket admin panel: %s", e)
            await interaction.followup.send(
                embed=_e("𝘗𝘢𝘯𝘦𝘭", "The public ticket menu was posted or updated.", color=0x57F287),
                ephemeral=True,
            )

    @discord.ui.button(label="Add ticket type", style=discord.ButtonStyle.primary, row=0)
    async def btn_add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = TicketKindPickView(self.cog, self.guild_id, self.author_id)
        await interaction.response.edit_message(embed=_ticket_kind_pick_embed(), view=view)

    @discord.ui.button(label="Ticket command roles", style=discord.ButtonStyle.secondary, row=0)
    async def btn_ticket_cmd_roles(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        v = EphemeralTicketCommandRolesView(self.guild_id, self.author_id)
        await interaction.response.send_message(
            embed=_e(
                "Ticket command roles",
                "Choose roles that may run **`!ticket close`** inside opened ticket channels.\n"
                "The **ticket opener** and anyone with **Manage Server** can always close.",
                color=COLOR_ADMIN,
            ),
            view=v,
            ephemeral=True,
        )


def _ticket_kind_pick_embed() -> discord.Embed:
    lines = "\n".join(
        f"↳ **{TICKET_LABELS[k]}** — {TICKET_BLURBS[k]}"
        for k in TICKET_KINDS
    )
    return _e(
        "Add a ticket route",
        f"Pick a type below. You will set **staff roles to ping** and the **category** for new channels.\n\n{lines}",
        color=COLOR_ADMIN,
    )


class TicketKindPickView(_AuthorView):
    def __init__(self, cog: TicketsCog, guild_id: int, author_id: int) -> None:
        super().__init__(author_id)
        self.cog = cog
        self.guild_id = guild_id
        sel = discord.ui.Select(
            placeholder="Ticket type…",
            row=0,
            options=[
                discord.SelectOption(
                    label=TICKET_LABELS["support"],
                    value="support",
                    description=TICKET_SELECT_DESC["support"][:100],
                ),
                discord.SelectOption(
                    label=TICKET_LABELS["partnership"],
                    value="partnership",
                    description=TICKET_SELECT_DESC["partnership"][:100],
                ),
                discord.SelectOption(
                    label=TICKET_LABELS["giveaway"],
                    value="giveaway",
                    description=TICKET_SELECT_DESC["giveaway"][:100],
                ),
            ],
        )
        sel.callback = self._on_pick  # type: ignore[method-assign]
        self.add_item(sel)

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        vals = (interaction.data or {}).get("values") or []
        if not vals:
            await interaction.response.send_message(
                embed=_e("𝘗𝘪𝘤𝘬 𝘢 𝘵𝘺𝘱𝘦", "Choose a ticket type from the menu.", color=0xF0B232),
                ephemeral=True,
            )
            return
        kind = str(vals[0])
        cfg = merged_guild(self.guild_id)
        existing = _options_by_kind(cfg).get(kind, {})
        role_ids = list(existing.get("staff_role_ids") or [])
        cat_id = existing.get("category_id")
        view = TicketRouteEditorView(
            self.cog,
            self.guild_id,
            self.author_id,
            kind,
            [int(x) for x in role_ids if str(x).isdigit()],
            int(cat_id) if cat_id is not None and str(cat_id).isdigit() else None,
        )
        await interaction.response.edit_message(embed=view.build_embed(interaction.guild), view=view)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=1)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        cfg = merged_guild(self.guild_id)
        await interaction.response.edit_message(
            embed=_admin_embed(interaction.guild, cfg),
            view=TicketsMainView(self.cog, self.guild_id, self.author_id),
        )


class TicketRouteEditorView(_AuthorView):
    def __init__(
        self,
        cog: TicketsCog,
        guild_id: int,
        author_id: int,
        kind: str,
        staff_role_ids: list[int],
        category_id: Optional[int],
    ) -> None:
        super().__init__(author_id)
        self.cog = cog
        self.guild_id = guild_id
        self.kind = kind
        self.staff_role_ids = list(staff_role_ids)
        self.category_id = category_id

        rs = discord.ui.RoleSelect(
            placeholder="Staff roles to ping (optional)…",
            min_values=0,
            max_values=25,
            row=0,
        )
        rs.callback = self._on_roles  # type: ignore[method-assign]
        self.role_select = rs
        self.add_item(rs)

        cs = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.category],
            min_values=1,
            max_values=1,
            placeholder="Category for new ticket channels…",
            row=1,
        )
        cs.callback = self._on_category  # type: ignore[method-assign]
        self.cat_select = cs
        self.add_item(cs)

    def build_embed(self, guild: discord.Guild) -> discord.Embed:
        title = TICKET_LABELS.get(self.kind, self.kind.title())
        if self.category_id:
            c = guild.get_channel(self.category_id)
            cat_line = c.mention if isinstance(c, discord.CategoryChannel) else f"`{self.category_id}`"
        else:
            cat_line = "_Not set_"
        if self.staff_role_ids:
            bits = []
            for rid in self.staff_role_ids[:15]:
                r = guild.get_role(rid)
                bits.append(r.mention if r else f"`{rid}`")
            roles_line = " ".join(bits)
            if len(self.staff_role_ids) > 15:
                roles_line += f" _+{len(self.staff_role_ids) - 15}_"
        else:
            roles_line = "_None — only the member who opens the ticket is pinged._"
        return _e(
            f"Route — {title}",
            f"**Category:** {cat_line}\n**Staff roles:** {roles_line}\n\n"
            "Pick roles and a category with the menus, then press **Save route**.",
            color=COLOR_ADMIN,
        )

    async def _on_roles(self, interaction: discord.Interaction) -> None:
        self.staff_role_ids = [r.id for r in self.role_select.values]
        assert interaction.guild is not None
        await interaction.response.edit_message(embed=self.build_embed(interaction.guild), view=self)

    async def _on_category(self, interaction: discord.Interaction) -> None:
        ch = self.cat_select.values[0]
        self.category_id = ch.id
        assert interaction.guild is not None
        await interaction.response.edit_message(embed=self.build_embed(interaction.guild), view=self)

    @discord.ui.button(label="Save route", style=discord.ButtonStyle.success, row=2)
    async def save_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        if self.category_id is None:
            await interaction.response.send_message(
                embed=_e("𝘊𝘢𝘵𝘦𝘨𝘰𝘳𝘺", "Choose a **category** for new ticket channels.", color=0xED4245),
                ephemeral=True,
            )
            return
        cat = interaction.guild.get_channel(self.category_id)
        if not isinstance(cat, discord.CategoryChannel):
            await interaction.response.send_message(
                embed=_e("𝘊𝘢𝘵𝘦𝘨𝘰𝘳𝘺", "That category is missing or invalid.", color=0xED4245),
                ephemeral=True,
            )
            return
        cfg = merged_guild(self.guild_id)
        opts = [o for o in cfg.get("options", []) if isinstance(o, dict) and o.get("kind") != self.kind]
        opts.append(
            {
                "kind": self.kind,
                "staff_role_ids": list(self.staff_role_ids),
                "category_id": self.category_id,
            }
        )
        save_guild(self.guild_id, options=opts)
        cfg2 = merged_guild(self.guild_id)
        await interaction.response.edit_message(
            embed=_admin_embed(interaction.guild, cfg2),
            view=TicketsMainView(self.cog, self.guild_id, self.author_id),
        )

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=2)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        cfg = merged_guild(self.guild_id)
        await interaction.response.edit_message(
            embed=_admin_embed(interaction.guild, cfg),
            view=TicketsMainView(self.cog, self.guild_id, self.author_id),
        )


class TicketsCog(commands.Cog):
    """Configurable ticket panel and ticket channels."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._open_lock = asyncio.Lock()

    async def cog_load(self) -> None:
        if self.bot.is_ready():
            await self._register_persistent_views()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        await self._register_persistent_views()

    async def _register_persistent_views(self) -> None:
        for gid_str in _load_all().keys():
            try:
                gid = int(gid_str)
            except ValueError:
                continue
            await self._register_panel_guild(gid)

    async def _register_panel_guild(self, guild_id: int) -> None:
        """Re-bind the public ticket panel select to this bot process (survives restarts)."""
        cfg = merged_guild(guild_id)
        mid = cfg.get("panel_message_id")
        if not mid:
            return
        pc = cfg.get("post_channel_id")
        if not pc:
            return
        ch = self.bot.get_channel(int(pc))
        if not isinstance(ch, discord.TextChannel):
            return
        view = build_ticket_panel_view(self, guild_id, cfg)
        if len(view.children) == 0:
            return
        try:
            await ch.fetch_message(int(mid))
        except discord.NotFound:
            LOG.warning("Ticket panel message %s missing (guild %s); skip add_view", mid, guild_id)
            return
        except (discord.Forbidden, discord.HTTPException) as e:
            LOG.debug("Ticket panel fetch guild %s: %s — still registering view", guild_id, e)
        try:
            self.bot.add_view(view, message_id=int(mid))
        except Exception:
            LOG.exception("add_view ticket panel failed guild %s message %s", guild_id, mid)

    @commands.Cog.listener()
    async def on_guild_available(self, guild: discord.Guild) -> None:
        await self._register_panel_guild(guild.id)

    async def reset_ticket_settings(self, guild: discord.Guild) -> str:
        cfg = merged_guild(guild.id)
        mid = cfg.get("panel_message_id")
        pc = cfg.get("post_channel_id")
        deleted = False
        if mid and pc:
            ch = guild.get_channel(int(pc))
            if isinstance(ch, discord.TextChannel):
                try:
                    old = await ch.fetch_message(int(mid))
                    await old.delete()
                    deleted = True
                except discord.NotFound:
                    pass
                except (discord.Forbidden, discord.HTTPException):
                    LOG.warning("Could not delete old ticket panel message %s", mid)
        save_guild(
            guild.id,
            post_channel_id=None,
            panel_message_id=None,
            options=[],
            ticket_command_role_ids=[],
        )
        parts = [
            "Cleared **panel channel**, **panel message**, **ticket command roles**, and all **ticket routes**.",
        ]
        if deleted:
            parts.append("Removed the previous **ticket panel** message.")
        return " ".join(parts)

    async def publish_ticket_panel(self, guild: discord.Guild) -> Optional[str]:
        cfg = merged_guild(guild.id)
        post_id = cfg.get("post_channel_id")
        if not post_id:
            return "Set the **panel channel** first (use the button on this setup message)."
        if not _options_by_kind(cfg):
            return "Add at least one **ticket type** with a category before posting the panel."
        channel = guild.get_channel(int(post_id))
        if not isinstance(channel, discord.TextChannel):
            return "Panel channel is missing or not a text channel."
        me = guild.me
        if not me:
            return "Bot not ready."
        perms = channel.permissions_for(me)
        if not (perms.send_messages and perms.embed_links):
            return "I need **Send Messages** and **Embed Links** in the panel channel."

        embed = public_ticket_embed(guild, cfg)
        view = build_ticket_panel_view(self, guild.id, cfg)
        if len(view.children) == 0:
            return "No ticket routes to show on the panel."

        old_id = cfg.get("panel_message_id")
        if old_id:
            try:
                old = await channel.fetch_message(int(old_id))
                await old.edit(embed=embed, view=view)
                self.bot.add_view(view, message_id=int(old_id))
                return None
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        try:
            msg = await channel.send(embed=embed, view=view)
        except discord.HTTPException as e:
            return f"Could not send panel: `{e}`"
        save_guild(guild.id, panel_message_id=msg.id)
        self.bot.add_view(view, message_id=msg.id)
        return None

    async def handle_ticket_select(
        self, interaction: discord.Interaction, guild_id: int, kind: str
    ) -> None:
        if interaction.guild is None or interaction.guild.id != guild_id:
            await interaction.response.send_message(
                embed=_e("𝘌𝘳𝘳𝘰𝘳", "This menu is not valid here.", color=0xED4245),
                ephemeral=True,
            )
            return
        member = interaction.user
        if not isinstance(member, discord.Member):
            return
        cfg = merged_guild(guild_id)
        by_kind = _options_by_kind(cfg)
        opt = by_kind.get(kind)
        if not opt:
            await interaction.response.send_message(
                embed=_e("𝘜𝘯𝘢𝘷𝘢𝘪𝘭𝘢𝘣𝘭𝘦", "That ticket type is no longer offered. Ask staff to refresh the panel.", color=0xED4245),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        category = guild.get_channel(int(opt["category_id"]))
        if not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send(
                embed=_e(
                    "𝘚𝘦𝘵𝘶𝘱",
                    "Staff need to fix the **category** for this ticket type in `!ticket` setup.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return
        me = guild.me
        if not me or not me.guild_permissions.manage_channels:
            await interaction.followup.send(
                embed=_e(
                    "𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯𝘴",
                    "I need **Manage Channels** to open tickets. A server admin can grant that to the bot.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        display = str(member.display_name or member.name)
        user_slug = _slug_channel_segment(display, 72)
        type_slug = _slug_channel_segment(TICKET_LABELS.get(kind, kind), 24)
        base_name = f"{user_slug}-{type_slug}"
        if len(base_name) > 100:
            base_name = base_name[:100].rstrip("-")
        name = base_name
        n = 1
        while discord.utils.get(category.text_channels, name=name):
            n += 1
            suffix = f"-{n}"
            trim = 100 - len(suffix)
            name = (base_name[:trim].rstrip("-") + suffix)[:100]
            if n > 50:
                await interaction.followup.send(
                    embed=_e(
                        "𝘓𝘪𝘮𝘪𝘵",
                        "Too many channels with this name pattern. Ask staff to tidy the category.",
                        color=0xED4245,
                    ),
                    ephemeral=True,
                )
                return

        overwrites: dict[Any, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            me: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_messages=True,
                manage_channels=True,
            ),
        }
        for rid in opt.get("staff_role_ids") or []:
            role = guild.get_role(int(rid))
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                    embed_links=True,
                )

        topic_body = f"{TICKET_LABELS.get(kind, kind)} · {member}"
        topic = f"[ticket:{member.id}:{kind}] {topic_body}"[:1024]

        async with self._open_lock:
            try:
                ticket_ch = await guild.create_text_channel(
                    name=name,
                    category=category,
                    overwrites=overwrites,
                    topic=topic[:1024],
                    reason=f"Ticket opened by {member} ({kind})",
                )
            except discord.Forbidden:
                await interaction.followup.send(
                    embed=_e(
                        "𝘍𝘰𝘳𝘣𝘪𝘥𝘥𝘦𝘯",
                        "I could not create a channel (missing permission or role hierarchy).",
                        color=0xED4245,
                    ),
                    ephemeral=True,
                )
                return
            except discord.HTTPException as e:
                await interaction.followup.send(
                    embed=_e("𝘌𝘳𝘳𝘰𝘳", f"Could not create ticket channel: `{e}`", color=0xED4245),
                    ephemeral=True,
                )
                return

        staff_ids = [int(x) for x in (opt.get("staff_role_ids") or []) if str(x).isdigit()]
        mentions: list[str] = [member.mention]
        for rid in staff_ids:
            r = guild.get_role(rid)
            if r:
                mentions.append(r.mention)
        content = " ".join(mentions)

        label = TICKET_LABELS.get(kind, kind.title())
        welcome = _e(
            label,
            f"{member.mention}, thanks for reaching out.\n\n"
            "Describe what you need in a few messages and staff will jump in as soon as they can.\n"
            "When you are done, you or staff can run **`!ticket close`** in this channel.",
            color=COLOR_PANEL,
        )

        try:
            await ticket_ch.send(
                content=content,
                embed=welcome,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=True),
            )
        except discord.HTTPException:
            LOG.exception("Failed to send welcome in ticket %s", ticket_ch.id)

        await interaction.followup.send(
            embed=_e(
                "𝘛𝘪𝘤𝘬𝘦𝘵 𝘰𝘱𝘦𝘯",
                f"Your channel is ready: {ticket_ch.mention}",
                color=0x57F287,
            ),
            ephemeral=True,
        )

    async def _lock_and_delete_ticket_channel(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        opener_id: int,
        kind: Optional[str],
    ) -> None:
        """Strip send perms from opener, route staff, and ticket-command roles; then delete."""
        cfg = merged_guild(guild.id)
        opt = _options_by_kind(cfg).get(kind) if kind else None
        opener = guild.get_member(opener_id)
        targets: list[discord.Member | discord.Role] = []
        if opener:
            targets.append(opener)
        if opt:
            for rid in opt.get("staff_role_ids") or []:
                r = guild.get_role(int(rid))
                if r:
                    targets.append(r)
        for rid in cfg.get("ticket_command_role_ids") or []:
            r = guild.get_role(int(rid))
            if r:
                targets.append(r)
        seen: set[int] = set()
        for t in targets:
            tid = t.id
            if tid in seen:
                continue
            seen.add(tid)
            try:
                await channel.set_permissions(t, send_messages=False)
            except (discord.Forbidden, discord.HTTPException):
                pass

        try:
            await channel.send(
                embed=_e(
                    "𝘛𝘪𝘤𝘬𝘦𝘵 𝘤𝘭𝘰𝘴𝘪𝘯𝘨",
                    "This channel is **locked**. It will be **deleted in a few seconds**.",
                    color=0xED4245,
                )
            )
        except (discord.Forbidden, discord.HTTPException):
            pass
        await asyncio.sleep(7)
        try:
            await channel.delete(reason="Ticket closed via !ticket close")
        except (discord.Forbidden, discord.HTTPException) as e:
            LOG.warning("Could not delete ticket channel %s: %s", channel.id, e)

    @commands.group(name="ticket", invoke_without_command=True)
    @commands.guild_only()
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def ticket(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        if not ctx.author.guild_permissions.manage_guild:
            await ctx.send(
                embed=_e(
                    "𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "You need **Manage Server** to open the ticket setup panel.",
                    color=0xED4245,
                )
            )
            return
        cfg = merged_guild(ctx.guild.id)
        emb = _admin_embed(ctx.guild, cfg)
        view = TicketsMainView(self, ctx.guild.id, ctx.author.id)
        await ctx.send(embed=emb, view=view)

    @ticket.command(name="close")
    @commands.guild_only()
    @commands.bot_has_permissions(
        manage_channels=True,
        send_messages=True,
        embed_links=True,
    )
    async def ticket_close(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        if not isinstance(ctx.channel, discord.TextChannel):
            await ctx.send(
                embed=_e("𝘛𝘪𝘤𝘬𝘦𝘵", "Use **`!ticket close`** inside a ticket text channel.", color=0xED4245)
            )
            return
        spawners_cog = ctx.bot.get_cog("SpawnersCog")
        if spawners_cog is not None:
            if await spawners_cog.try_close_spawner_ticket(ctx):  # type: ignore[attr-defined]
                return
        digging_cog = ctx.bot.get_cog("DiggingServiceCog")
        if digging_cog is not None:
            if await digging_cog.try_close_digging_ticket(ctx):  # type: ignore[attr-defined]
                return
        building_cog = ctx.bot.get_cog("BuildingServiceCog")
        if building_cog is not None:
            if await building_cog.try_close_building_ticket(ctx):  # type: ignore[attr-defined]
                return
        opener_id, kind = parse_ticket_topic(ctx.channel.topic or "")
        if opener_id is None:
            await ctx.send(
                embed=_e(
                    "𝘕𝘰𝘵 𝘢 𝘵𝘪𝘤𝘬𝘦𝘵",
                    "This channel is not a bot ticket (or it was created before ticket markers).",
                    color=0xED4245,
                )
            )
            return
        cfg = merged_guild(ctx.guild.id)
        if not isinstance(ctx.author, discord.Member):
            return
        if not can_use_ticket_channel_commands(ctx.author, cfg, opener_id):
            await ctx.send(
                embed=_e(
                    "𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "You cannot close this ticket. Only the **opener**, **Manage Server**, or configured **ticket command roles** can.",
                    color=0xED4245,
                )
            )
            return
        me = ctx.guild.me
        if not me or not me.guild_permissions.manage_channels:
            await ctx.send(
                embed=_e(
                    "𝘉𝘰𝘵 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "I need **Manage Channels** (and access to this channel) to close tickets.",
                    color=0xED4245,
                )
            )
            return
        await self._lock_and_delete_ticket_channel(ctx.guild, ctx.channel, opener_id, kind)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TicketsCog(bot))
