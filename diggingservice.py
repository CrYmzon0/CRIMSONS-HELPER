"""
Digging service panel: !diggingservice admin setup, public embed, digging ticket button.
Persists to diggingservice_config.json in the main directory.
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

import tickets as tickets_mod

LOG = logging.getLogger(__name__)

CONFIG_PATH: Final[Path] = Path(__file__).resolve().parent / "diggingservice_config.json"

COLOR_PUBLIC: Final[int] = 0x22C55E
COLOR_ADMIN: Final[int] = 0x15803D

DEFAULT_GUILD: dict[str, Any] = {
    "post_channel_id": None,
    "panel_message_id": None,
    "price_per_block": 800,
    "category_id": None,
    "staff_ping_role_ids": [],
    "service_disabled": False,
}

ALLOWED_TOP_KEYS = frozenset(DEFAULT_GUILD.keys())

DIGGING_TOPIC_RE = re.compile(r"^\[digging:(\d+)\]\s*", re.IGNORECASE)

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
    ppb = out.get("price_per_block")
    try:
        out["price_per_block"] = max(1, min(1_000_000, int(ppb)))
    except (TypeError, ValueError):
        out["price_per_block"] = DEFAULT_GUILD["price_per_block"]
    lst = out.get("staff_ping_role_ids")
    if not isinstance(lst, list):
        lst = []
    out["staff_ping_role_ids"] = [int(x) for x in lst if str(x).isdigit()]
    out["service_disabled"] = bool(out.get("service_disabled"))
    cat = out.get("category_id")
    try:
        out["category_id"] = int(cat) if cat is not None and str(cat).isdigit() else None
    except (TypeError, ValueError):
        out["category_id"] = None
    return {k: out[k] for k in DEFAULT_GUILD}


def save_guild(guild_id: int, **updates: Any) -> dict[str, Any]:
    all_data = _load_all()
    key = str(guild_id)
    cur = merged_guild(guild_id)
    for k, v in updates.items():
        if k in ALLOWED_TOP_KEYS:
            cur[k] = v
    all_data[key] = {k: cur[k] for k in DEFAULT_GUILD}
    _save_all(all_data)
    return cur


def _e(title: str, description: str | None = None, *, color: int = 0x5865F2) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=color)


def deny_embed() -> discord.Embed:
    return _e(
        "𝘈𝘤𝘤𝘦𝘴𝘴 𝘥𝘦𝘯𝘪𝘦𝘥",
        "Only the member who ran `!diggingservice` can use this setup panel.",
        color=0xED4245,
    )


def _slug_channel_segment(raw: str, max_len: int) -> str:
    s = (raw or "user").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-") or "user"
    return s[:max_len]


def parse_digging_ticket_topic(topic: Optional[str]) -> Optional[int]:
    if not topic:
        return None
    m = DIGGING_TOPIC_RE.match(topic.strip())
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _ticket_json_staff_role_ids(guild_id: int) -> list[int]:
    """Staff role IDs from tickets_config.json — every configured !ticket route, order preserved, de-duplicated."""
    tcfg = tickets_mod.merged_guild(guild_id)
    by = tickets_mod._options_by_kind(tcfg)
    seen: set[int] = set()
    out: list[int] = []
    for kind in tickets_mod.TICKET_KINDS:
        opt = by.get(kind)
        if not opt:
            continue
        for rid in opt.get("staff_role_ids") or []:
            if not str(rid).isdigit():
                continue
            i = int(rid)
            if i not in seen:
                seen.add(i)
                out.append(i)
    return out


def effective_staff_ping_role_ids(guild_id: int, digging_cfg: dict[str, Any]) -> list[int]:
    raw = [int(x) for x in (digging_cfg.get("staff_ping_role_ids") or []) if str(x).isdigit()]
    if raw:
        return raw
    return _ticket_json_staff_role_ids(guild_id)


def can_close_digging_ticket(member: discord.Member, digging_cfg: dict[str, Any], opener_id: int) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    if member.id == opener_id:
        return True
    g = member.guild
    raw = set(effective_staff_ping_role_ids(member.guild.id, digging_cfg))
    ping_ids = {rid for rid in raw if rid != g.default_role.id and g.get_role(rid) is not None}
    if ping_ids and any(member.get_role(rid) is not None for rid in ping_ids):
        return True
    tcfg = tickets_mod.merged_guild(member.guild.id)
    return tickets_mod.can_use_ticket_channel_commands(member, tcfg, opener_id)


def _fmt_compact_money(n: int) -> str:
    if n >= 1_000_000:
        v = n / 1_000_000
        s = f"{v:.2f}".rstrip("0").rstrip(".")
        return f"{s}M"
    if n >= 1000:
        v = n / 1000
        s = f"{v:.2f}".rstrip("0").rstrip(".")
        return f"{s}K"
    return f"{n:,}"


def public_digging_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    if cfg.get("service_disabled"):
        body = (
            "🌱 **We’re taking a short break from digging requests.**\n\n"
            "The **⛏ Digging** button is turned off for now — nothing is wrong on your side. "
            "Check back soon, or ask staff when bookings reopen."
        )
        emb = _e("⛏️ Digging service — paused", body, color=COLOR_PUBLIC)
        if guild.icon:
            emb.set_thumbnail(url=guild.icon.url)
        return emb

    price = int(cfg.get("price_per_block") or 800)
    ex_l, ex_w, ex_h = 10, 20, 10
    blocks = ex_l * ex_w * ex_h
    example_total = blocks * price
    ex_money = _fmt_compact_money(example_total)

    body = (
        "🧱 **Hand-dug areas** for bases, grinders, farms — whatever you’re building, we’ll carve it out block by block.\n\n"
        f"💰 **How pricing works:** **length × width × height** (in blocks) × **{price:,}$** per block\n"
        f"📐 **Quick example:** `{ex_l} × {ex_w} × {ex_h}` → **{blocks:,}** blocks → about **{ex_money}**\n"
        "↳ Any **L × W × H** you need — we only count **total blocks**, not the shape.\n\n"
        "⏱️ **Typical turnaround:** **3–5 hours** for most jobs.\n"
        "↳ Bigger digs or tricky terrain can run longer — staff will confirm once they see your request.\n\n"
        "✅ **Ready?** Tap **⛏ Digging** below — we’ll open a **private channel** just for you and the team."
    )
    emb = _e("⛏️ Digging service", body, color=COLOR_PUBLIC)
    if guild.icon:
        emb.set_thumbnail(url=guild.icon.url)
    return emb


def _fmt_roles(guild: discord.Guild, ids: list[Any], *, empty: str) -> str:
    if not ids:
        return empty
    bits = []
    for rid in ids[:12]:
        r = guild.get_role(int(rid))
        bits.append(r.mention if r else f"`{rid}`")
    s = " ".join(bits) if bits else "_None_"
    if len(ids) > 12:
        s += f" _+{len(ids) - 12}_"
    return s


def _admin_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    pc = cfg.get("post_channel_id")
    post = f"<#{pc}>" if pc else "_Not set_"
    mid = cfg.get("panel_message_id")
    panel = f"Message `#{mid}`" if mid else "_Not posted yet_"
    cat_id = cfg.get("category_id")
    cat = guild.get_channel(int(cat_id)) if cat_id else None
    cat_s = cat.mention if isinstance(cat, discord.CategoryChannel) else ("_Not set_" if not cat_id else f"`{cat_id}`")
    price = int(cfg.get("price_per_block") or 800)
    disabled = bool(cfg.get("service_disabled"))
    state = "**DISABLED** — public panel shows a closed message and has no button." if disabled else "**Enabled** — public panel shows pricing and the digging button."
    ping_saved = [int(x) for x in (cfg.get("staff_ping_role_ids") or []) if str(x).isdigit()]
    ticket_fb = _ticket_json_staff_role_ids(guild.id)
    if ping_saved:
        ping_line = "**Digging-only (saved):** " + _fmt_roles(guild, ping_saved, empty="_None_")
    elif ticket_fb:
        ping_line = "**Fallback (`tickets_config.json`):** " + _fmt_roles(
            guild, ticket_fb, empty="_No roles on ticket routes._"
        )
    else:
        ping_line = (
            "**Staff pings:** _None saved and no staff on **`!ticket`** routes — use **Staff ping roles** "
            "or configure ticket routes in **`!ticket`**._"
        )
    body = (
        f"**Send channel:** {post}\n**Last panel message:** {panel}\n"
        f"**Digging category:** {cat_s}\n**Price per block:** `{price:,}` $\n"
        f"**Service:** {state}\n"
        f"{ping_line}\n\n"
        "**Set send channel** — where the public digging embed is posted.\n"
        "**Price per block** — used in the **Dimensions × price** line on the public embed.\n"
        "**Digging category** — new ticket channels are created here.\n"
        "**Staff ping roles** — who gets **@mentioned** and channel access for digging tickets (optional).\n"
        "**Reset** — clears digging settings and removes the old public message if possible.\n"
        "**Send** — posts or updates the public embed.\n"
        "**DISABLE / ENABLE** — toggles whether tickets can be opened from the public panel.\n\n"
        "_If **Staff ping roles** is empty, the bot uses **all staff roles** saved on your **`!ticket`** types "
        "in **`tickets_config.json`** (Support, Partnership, Giveaway), combined without duplicates._"
    )
    return _e("Digging service setup", body, color=COLOR_ADMIN)


class _AuthorView(discord.ui.View):
    def __init__(self, author_id: int, *, timeout: float | None = 3600) -> None:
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


class EphemeralSendChannelView(_AuthorView):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "DiggingServiceCog",
        *,
        admin_channel_id: int,
        admin_message_id: int,
    ) -> None:
        super().__init__(author_id, timeout=300)
        self.guild_id = guild_id
        self.cog = cog
        self.admin_channel_id = admin_channel_id
        self.admin_message_id = admin_message_id
        sel = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            placeholder="Channel for the public digging embed…",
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
            embed=_e("𝘚𝘢𝘷𝘦𝘥", f"Send channel set to {ch.mention}.", color=0x57F287),
            view=self,
        )
        assert interaction.guild is not None
        await self.cog.refresh_admin_panel(
            interaction.guild,
            self.admin_channel_id,
            self.admin_message_id,
            self.author_id,
            sync_public=False,
        )


class EphemeralDiggingCategoryView(_AuthorView):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "DiggingServiceCog",
        *,
        admin_channel_id: int,
        admin_message_id: int,
    ) -> None:
        super().__init__(author_id, timeout=300)
        self.guild_id = guild_id
        self.cog = cog
        self.admin_channel_id = admin_channel_id
        self.admin_message_id = admin_message_id
        sel = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.category],
            min_values=1,
            max_values=1,
            placeholder="Category for digging ticket channels…",
            row=0,
        )
        sel.callback = self._on_category  # type: ignore[method-assign]
        self.add_item(sel)

    async def _on_category(self, interaction: discord.Interaction) -> None:
        sel = self.children[0]
        if not isinstance(sel, discord.ui.ChannelSelect):
            return
        cat = sel.values[0]
        save_guild(self.guild_id, category_id=cat.id)
        for c in self.children:
            c.disabled = True  # type: ignore[union-attr]
        await interaction.response.edit_message(
            embed=_e("𝘚𝘢𝘷𝘦𝘥", f"Digging category set to {cat.mention}.", color=0x57F287),
            view=self,
        )
        assert interaction.guild is not None
        await self.cog.refresh_admin_panel(
            interaction.guild,
            self.admin_channel_id,
            self.admin_message_id,
            self.author_id,
            sync_public=False,
        )
        await self.cog._sync_public_if_configured(interaction.guild)


class EphemeralStaffPingRolesView(_AuthorView):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "DiggingServiceCog",
        *,
        admin_channel_id: int,
        admin_message_id: int,
    ) -> None:
        super().__init__(author_id, timeout=300)
        self.guild_id = guild_id
        self.cog = cog
        self.admin_channel_id = admin_channel_id
        self.admin_message_id = admin_message_id
        rs = discord.ui.RoleSelect(
            placeholder="Roles pinged in new digging tickets (optional)…",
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
        save_guild(self.guild_id, staff_ping_role_ids=ids)
        for c in self.children:
            c.disabled = True  # type: ignore[union-attr]
        if not ids:
            desc = (
                "Cleared **digging-only** pings. The bot will use staff roles from **`tickets_config.json`** "
                "(all **`!ticket`** routes) until you pick roles again."
            )
        else:
            desc = (
                " ".join(r.mention for r in sel.values)
                + "\n\nThese roles are **@mentioned** and get channel access when someone opens a digging ticket."
            )
        await interaction.response.edit_message(embed=_e("𝘚𝘢𝘷𝘦𝘥", desc, color=0x57F287), view=self)
        assert interaction.guild is not None
        await self.cog.refresh_admin_panel(
            interaction.guild,
            self.admin_channel_id,
            self.admin_message_id,
            self.author_id,
            sync_public=False,
        )


class DiggingPriceModal(discord.ui.Modal, title="Price per block"):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "DiggingServiceCog",
        *,
        admin_channel_id: int,
        admin_message_id: int,
        current_price: int,
    ) -> None:
        super().__init__()
        self.guild_id = guild_id
        self.author_id = author_id
        self.cog = cog
        self.admin_channel_id = admin_channel_id
        self.admin_message_id = admin_message_id
        self.price_in = discord.ui.TextInput(
            label="Price ($ per block)",
            style=discord.TextStyle.short,
            max_length=8,
            required=True,
            default=str(current_price),
            placeholder="e.g. 800",
        )
        self.add_item(self.price_in)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = str(self.price_in.value).strip().replace(",", "")
        try:
            n = int(raw)
        except ValueError:
            await interaction.response.send_message(
                embed=_e("𝘐𝘯𝘷𝘢𝘭𝘪𝘥", "Enter a whole number (e.g. **800**).", color=0xED4245),
                ephemeral=True,
            )
            return
        if n < 1 or n > 1_000_000:
            await interaction.response.send_message(
                embed=_e("𝘙𝘢𝘯𝘨𝘦", "Price must be between **1** and **1,000,000**.", color=0xED4245),
                ephemeral=True,
            )
            return
        save_guild(self.guild_id, price_per_block=n)
        assert interaction.guild is not None
        await self.cog.respond_modal_or_refresh_setup(
            interaction,
            guild_id=self.guild_id,
            author_id=self.author_id,
            admin_channel_id=self.admin_channel_id,
            admin_message_id=self.admin_message_id,
            ok_title="𝘗𝘳𝘪𝘤𝘦 𝘴𝘢𝘷𝘦𝘥",
            ok_body="The setup embed was updated. Use **Send** to refresh the public panel.",
        )


def _setup_message_ids(interaction: discord.Interaction) -> Optional[tuple[int, int]]:
    if interaction.message is None or interaction.channel_id is None:
        return None
    return interaction.channel_id, interaction.message.id


def build_digging_public_view(cog: "DiggingServiceCog", guild_id: int, cfg: dict[str, Any]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    if cfg.get("service_disabled"):
        return view
    gid = guild_id
    btn = discord.ui.Button(
        label="⛏ Digging",
        style=discord.ButtonStyle.success,
        custom_id=f"digging_cta:{gid}",
        row=0,
    )

    async def _cb(inter: discord.Interaction) -> None:
        await cog.handle_digging_public_click(inter, gid)

    btn.callback = _cb  # type: ignore[method-assign]
    view.add_item(btn)
    return view


class DiggingServiceMainView(_AuthorView):
    def __init__(self, cog: DiggingServiceCog, guild_id: int, author_id: int) -> None:
        super().__init__(author_id, timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        cid = f"digging_ad:{guild_id}:"
        specs: list[tuple[str, discord.ButtonStyle, int, str, Any]] = [
            ("Set send channel", discord.ButtonStyle.primary, 0, "send", self._open_send_channel),
            ("Price per block", discord.ButtonStyle.primary, 0, "price", self._open_price),
            ("Digging category", discord.ButtonStyle.primary, 0, "dcat", self._open_dig_cat),
            ("Staff ping roles", discord.ButtonStyle.secondary, 0, "ping", self._open_ping_roles),
            ("Reset", discord.ButtonStyle.danger, 1, "reset", self._do_reset),
            ("Send", discord.ButtonStyle.success, 1, "post", self._do_send),
            ("DISABLE", discord.ButtonStyle.danger, 1, "dis", self._toggle_disable),
        ]
        cfg = merged_guild(guild_id)
        if cfg.get("service_disabled"):
            for i, spec in enumerate(specs):
                if spec[3] == "dis":
                    specs[i] = ("ENABLE", discord.ButtonStyle.success, 1, "dis", self._toggle_disable)
                    break
        for label, style, row, suffix, handler in specs:
            btn = discord.ui.Button(
                label=label,
                style=style,
                row=row,
                custom_id=cid + suffix,
            )
            btn.callback = handler  # type: ignore[method-assign]
            self.add_item(btn)

    async def _defer_ephemeral(self, interaction: discord.Interaction) -> bool:
        if interaction.response.is_done():
            return False
        try:
            await interaction.response.defer(ephemeral=True)
            return True
        except discord.HTTPException as e:
            LOG.warning("Digging service defer failed: %s", e)
            return False

    async def _open_send_channel(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!diggingservice`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        v = EphemeralSendChannelView(
            self.guild_id, self.author_id, self.cog, admin_channel_id=ach, admin_message_id=amid
        )
        emb = _e("Send channel", "Pick the channel for the **public digging** embed.", color=COLOR_ADMIN)
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Digging followup (send channel): %s", e)

    async def _open_price(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!diggingservice`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        cfg = merged_guild(self.guild_id)
        try:
            await interaction.response.send_modal(
                DiggingPriceModal(
                    self.guild_id,
                    self.author_id,
                    self.cog,
                    admin_channel_id=ach,
                    admin_message_id=amid,
                    current_price=int(cfg.get("price_per_block") or 800),
                )
            )
        except discord.HTTPException as e:
            LOG.warning("Digging price modal: %s", e)

    async def _open_dig_cat(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!diggingservice`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        v = EphemeralDiggingCategoryView(
            self.guild_id, self.author_id, self.cog, admin_channel_id=ach, admin_message_id=amid
        )
        emb = _e("Digging category", "Pick the **category** for new digging ticket channels.", color=COLOR_ADMIN)
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Digging followup (category): %s", e)

    async def _open_ping_roles(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!diggingservice`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        v = EphemeralStaffPingRolesView(
            self.guild_id, self.author_id, self.cog, admin_channel_id=ach, admin_message_id=amid
        )
        emb = _e(
            "Staff ping roles",
            "Pick roles **only for digging tickets**. Leave empty to use staff roles from your **`!ticket`** "
            "setup (**`tickets_config.json`** — all ticket types combined).\n\n"
            "Only you see this menu.",
            color=COLOR_ADMIN,
        )
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Digging followup (ping roles): %s", e)

    async def _do_reset(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
        except discord.HTTPException:
            return
        detail = await self.cog.reset_all(interaction.guild)
        cfg = merged_guild(self.guild_id)
        try:
            if interaction.message:
                await interaction.message.edit(
                    embed=_admin_embed(interaction.guild, cfg),
                    view=DiggingServiceMainView(self.cog, self.guild_id, self.author_id),
                )
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Digging admin refresh after reset: %s", e)
        try:
            await interaction.followup.send(embed=_e("𝘙𝘦𝘴𝘦𝘵", detail, color=0x57F287), ephemeral=True)
        except discord.HTTPException:
            pass

    async def _do_send(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        try:
            if not interaction.response.is_done():
                await interaction.response.defer(ephemeral=True)
        except discord.HTTPException:
            return
        err = await self.cog.publish_public_panel(interaction.guild)
        if err:
            try:
                await interaction.followup.send(embed=_e("𝘗𝘢𝘯𝘦𝘭", err, color=0xED4245), ephemeral=True)
            except discord.HTTPException:
                pass
            return
        cfg = merged_guild(self.guild_id)
        try:
            if interaction.message:
                await interaction.message.edit(
                    embed=_admin_embed(interaction.guild, cfg),
                    view=DiggingServiceMainView(self.cog, self.guild_id, self.author_id),
                )
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Digging admin refresh after send: %s", e)
        try:
            await interaction.followup.send(
                embed=_e("𝘗𝘢𝘯𝘦𝘭", "The public digging embed was posted or updated.", color=0x57F287),
                ephemeral=True,
            )
        except discord.HTTPException:
            pass

    async def _toggle_disable(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        cfg = merged_guild(self.guild_id)
        new_val = not bool(cfg.get("service_disabled"))
        save_guild(self.guild_id, service_disabled=new_val)
        cfg2 = merged_guild(self.guild_id)
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.HTTPException:
            return
        try:
            if interaction.message:
                await interaction.message.edit(
                    embed=_admin_embed(interaction.guild, cfg2),
                    view=DiggingServiceMainView(self.cog, self.guild_id, self.author_id),
                )
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Digging admin refresh after disable toggle: %s", e)
        await self.cog._sync_public_if_configured(interaction.guild)
        try:
            msg = "The digging service is **disabled** on the public panel (no ticket button)." if new_val else "The digging service is **enabled** again on the public panel."
            await interaction.followup.send(embed=_e("𝘚𝘦𝘳𝘷𝘪𝘤𝘦", msg, color=0x57F287), ephemeral=True)
        except discord.HTTPException:
            pass


class DiggingServiceCog(commands.Cog):
    """Public digging service panel and digging tickets."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._open_lock = asyncio.Lock()

    async def _sync_public_if_configured(self, guild: discord.Guild) -> None:
        cfg = merged_guild(guild.id)
        if not cfg.get("panel_message_id") or not cfg.get("post_channel_id"):
            return
        err = await self.publish_public_panel(guild)
        if err:
            LOG.debug("Digging public auto-sync: %s", err)

    async def refresh_admin_panel(
        self,
        guild: discord.Guild,
        channel_id: int,
        message_id: int,
        author_id: int,
        *,
        sync_public: bool = True,
    ) -> bool:
        ch = guild.get_channel(channel_id)
        if not isinstance(ch, discord.TextChannel):
            return False
        try:
            msg = await ch.fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as e:
            LOG.warning("Digging refresh_admin_panel fetch: %s", e)
            return False
        cfg = merged_guild(guild.id)
        try:
            await msg.edit(embed=_admin_embed(guild, cfg), view=DiggingServiceMainView(self, guild.id, author_id))
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Digging refresh_admin_panel edit: %s", e)
            return False
        if sync_public:
            await self._sync_public_if_configured(guild)
        return True

    async def respond_modal_or_refresh_setup(
        self,
        interaction: discord.Interaction,
        *,
        guild_id: int,
        author_id: int,
        admin_channel_id: int,
        admin_message_id: int,
        ok_title: str,
        ok_body: str,
    ) -> None:
        guild = interaction.guild
        assert guild is not None
        cfg = merged_guild(guild_id)
        emb = _admin_embed(guild, cfg)
        view = DiggingServiceMainView(self, guild_id, author_id)
        msg = interaction.message
        use_direct = msg is not None and msg.channel.id == admin_channel_id and msg.id == admin_message_id
        if use_direct:
            try:
                await interaction.response.edit_message(embed=emb, view=view)
                await self._sync_public_if_configured(guild)
                return
            except (discord.HTTPException, discord.Forbidden) as e:
                LOG.warning("Digging modal edit setup failed: %s", e)
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.HTTPException:
            return
        ok = await self.refresh_admin_panel(
            guild, admin_channel_id, admin_message_id, author_id, sync_public=False
        )
        await self._sync_public_if_configured(guild)
        if ok:
            await interaction.followup.send(embed=_e(ok_title, ok_body, color=0x57F287), ephemeral=True)
        else:
            await interaction.followup.send(
                embed=_e("𝘚𝘦𝘵𝘶𝘱", "Could not refresh the setup embed. Run **`!diggingservice`** again.", color=0xED4245),
                ephemeral=True,
            )

    async def cog_load(self) -> None:
        if self.bot.is_ready():
            await self._register_persistent_views()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        await self._register_persistent_views()

    @commands.Cog.listener()
    async def on_guild_available(self, guild: discord.Guild) -> None:
        await self._register_panel_guild(guild.id)

    async def _register_persistent_views(self) -> None:
        for gid_str in _load_all().keys():
            try:
                gid = int(gid_str)
            except ValueError:
                continue
            await self._register_panel_guild(gid)

    async def _register_panel_guild(self, guild_id: int) -> None:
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
        view = build_digging_public_view(self, guild_id, cfg)
        try:
            await ch.fetch_message(int(mid))
        except discord.NotFound:
            LOG.warning("Digging panel message %s missing (guild %s)", mid, guild_id)
            return
        except (discord.Forbidden, discord.HTTPException) as e:
            LOG.debug("Digging panel fetch guild %s: %s", guild_id, e)
        try:
            self.bot.add_view(view, message_id=int(mid))
        except Exception:
            LOG.exception("add_view digging panel failed guild %s msg %s", guild_id, mid)

    async def reset_all(self, guild: discord.Guild) -> str:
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
                    LOG.warning("Could not delete old digging panel %s", mid)
        save_guild(
            guild.id,
            post_channel_id=None,
            panel_message_id=None,
            price_per_block=DEFAULT_GUILD["price_per_block"],
            category_id=None,
            staff_ping_role_ids=[],
            service_disabled=False,
        )
        parts = [
            "Cleared **send channel**, **panel**, **price**, **category**, **optional staff pings**, and **disabled** state.",
        ]
        if deleted:
            parts.append("Removed the previous **public** message.")
        return " ".join(parts)

    async def publish_public_panel(self, guild: discord.Guild) -> Optional[str]:
        cfg = merged_guild(guild.id)
        post_id = cfg.get("post_channel_id")
        if not post_id:
            return "Set the **send channel** first."
        channel = guild.get_channel(int(post_id))
        if not isinstance(channel, discord.TextChannel):
            return "Send channel is missing or not a text channel."
        me = guild.me
        if not me:
            return "Bot not ready."
        perms = channel.permissions_for(me)
        if not (perms.send_messages and perms.embed_links):
            return "I need **Send Messages** and **Embed Links** in the send channel."
        if not cfg.get("service_disabled"):
            if not cfg.get("category_id"):
                return "Set a **digging category** before posting while the service is enabled."

        embed = public_digging_embed(guild, cfg)
        view = build_digging_public_view(self, guild.id, cfg)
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

    async def try_close_digging_ticket(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            return False
        if not isinstance(ctx.channel, discord.TextChannel):
            return False
        opener_id = parse_digging_ticket_topic(ctx.channel.topic or "")
        if opener_id is None:
            return False
        if not isinstance(ctx.author, discord.Member):
            return True
        dcfg = merged_guild(ctx.guild.id)
        if not can_close_digging_ticket(ctx.author, dcfg, opener_id):
            await ctx.send(
                embed=_e(
                    "𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "You cannot close this channel. Only the **opener**, **Manage Server**, **digging staff ping roles** "
                    "(or staff from **`tickets_config.json`** ticket routes), or **ticket command roles** can.",
                    color=0xED4245,
                )
            )
            return True
        me = ctx.guild.me
        if not me or not me.guild_permissions.manage_channels:
            await ctx.send(
                embed=_e(
                    "𝘉𝘰𝘵 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "I need **Manage Channels** to close this channel.",
                    color=0xED4245,
                )
            )
            return True
        await self._lock_and_delete_digging_channel(ctx.guild, ctx.channel, opener_id, dcfg)
        return True

    async def _lock_and_delete_digging_channel(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        opener_id: int,
        cfg: dict[str, Any],
    ) -> None:
        opener = guild.get_member(opener_id)
        targets: list[discord.Member | discord.Role] = []
        seen: set[int] = set()
        if opener:
            targets.append(opener)
            seen.add(opener.id)
        for rid in effective_staff_ping_role_ids(guild.id, cfg):
            r = guild.get_role(int(rid))
            if r and r.id not in seen:
                seen.add(r.id)
                targets.append(r)
        tcfg = tickets_mod.merged_guild(guild.id)
        for rid in tcfg.get("ticket_command_role_ids") or []:
            r = guild.get_role(int(rid))
            if r and r.id not in seen:
                seen.add(r.id)
                targets.append(r)
        for t in targets:
            try:
                await channel.set_permissions(t, send_messages=False)
            except (discord.Forbidden, discord.HTTPException):
                pass
        try:
            await channel.send(
                embed=_e(
                    "🔒 Closing this channel",
                    "Sending is **locked** here. This channel will **disappear in a few seconds**.",
                    color=COLOR_ADMIN,
                )
            )
        except (discord.Forbidden, discord.HTTPException):
            pass
        await asyncio.sleep(7)
        try:
            await channel.delete(reason="Digging ticket closed via !ticket close")
        except (discord.Forbidden, discord.HTTPException) as e:
            LOG.warning("Could not delete digging ticket channel %s: %s", channel.id, e)

    async def handle_digging_public_click(self, interaction: discord.Interaction, guild_id: int) -> None:
        if interaction.guild is None or interaction.guild.id != guild_id:
            await interaction.response.send_message(
                embed=_e("𝘌𝘳𝘳𝘰𝘳", "This button is not valid here.", color=0xED4245),
                ephemeral=True,
            )
            return
        member = interaction.user
        if not isinstance(member, discord.Member):
            return
        cfg = merged_guild(guild_id)
        if cfg.get("service_disabled"):
            await interaction.response.send_message(
                embed=_e(
                    "𝘜𝘯𝘢𝘷𝘢𝘪𝘭𝘢𝘣𝘭𝘦",
                    "The digging service is **currently disabled**.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return
        cat_id = cfg.get("category_id")
        if not cat_id:
            await interaction.response.send_message(
                embed=_e("𝘕𝘰𝘵 𝘳𝘦𝘢𝘥𝘺", "Staff have not set a **digging category** yet.", color=0xED4245),
                ephemeral=True,
            )
            return
        guild = interaction.guild
        category = guild.get_channel(int(cat_id))
        if not isinstance(category, discord.CategoryChannel):
            await interaction.response.send_message(
                embed=_e("𝘚𝘦𝘵𝘶𝘱", "That category is missing or invalid. Ask staff to fix **`!diggingservice`** settings.", color=0xED4245),
                ephemeral=True,
            )
            return
        me = guild.me
        if not me or not me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                embed=_e("𝘉𝘰𝘵 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯", "I need **Manage Channels** to open digging tickets.", color=0xED4245),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        display = str(member.display_name or member.name)
        user_slug = _slug_channel_segment(display, 72)
        base_name = f"{user_slug}-digging"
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
                    embed=_e("𝘓𝘪𝘮𝘪𝘵", "Too many open tickets with this name. Ask staff to clear old channels.", color=0xED4245),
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
        eff_ping = effective_staff_ping_role_ids(guild_id, cfg)
        for rid in eff_ping:
            role = guild.get_role(int(rid))
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                    embed_links=True,
                )

        topic_body = f"Digging · {member}"
        topic = f"[digging:{member.id}] {topic_body}"[:1024]

        async with self._open_lock:
            try:
                ticket_ch = await guild.create_text_channel(
                    name=name,
                    category=category,
                    overwrites=overwrites,
                    topic=topic,
                    reason=f"Digging ticket by {member}",
                )
            except discord.Forbidden:
                await interaction.followup.send(
                    embed=_e("𝘍𝘰𝘳𝘣𝘪𝘥𝘥𝘦𝘯", "I could not create that channel (permissions or role order).", color=0xED4245),
                    ephemeral=True,
                )
                return
            except discord.HTTPException as e:
                await interaction.followup.send(
                    embed=_e("𝘌𝘳𝘳𝘰𝘳", f"Could not create channel: `{e}`", color=0xED4245),
                    ephemeral=True,
                )
                return

        staff_ids = effective_staff_ping_role_ids(guild_id, cfg)
        mentions: list[str] = [member.mention]
        for rid in staff_ids:
            r = guild.get_role(rid)
            if r:
                mentions.append(r.mention)
        content = " ".join(mentions)
        welcome = _e(
            "⛏️ Your digging request",
            f"{member.mention} **— you’re in.**\n\n"
            "📝 Describe the **size** of the dig (e.g. **L×W×H** or rough volume / area). "
            "If it matters to you, mention a **biome** or environment — you don’t need exact coordinates.\n"
            "💬 Staff will jump in as soon as they can.\n\n"
            "🔒 When everything’s sorted, anyone with permission can run **`!ticket close`** here.",
            color=COLOR_PUBLIC,
        )
        try:
            await ticket_ch.send(
                content=content,
                embed=welcome,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=True),
            )
        except discord.HTTPException:
            LOG.exception("Failed to send welcome in digging ticket %s", ticket_ch.id)

        await interaction.followup.send(
            embed=_e("𝘊𝘩𝘢𝘯𝘯𝘦𝘭 𝘳𝘦𝘢𝘥𝘺", f"Your ticket: {ticket_ch.mention}", color=0x57F287),
            ephemeral=True,
        )

    @commands.command(name="diggingservice")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def diggingservice_cmd(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        cfg = merged_guild(ctx.guild.id)
        emb = _admin_embed(ctx.guild, cfg)
        view = DiggingServiceMainView(self, ctx.guild.id, ctx.author.id)
        await ctx.send(embed=emb, view=view)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DiggingServiceCog(bot))
