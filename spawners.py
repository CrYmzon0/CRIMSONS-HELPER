"""
Spawners shop panel: !spawners admin setup, public price embed, buy/sell ticket buttons.
Persists to spawners_config.json in the main directory.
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

CONFIG_PATH: Final[Path] = Path(__file__).resolve().parent / "spawners_config.json"

COLOR_PUBLIC: Final[int] = 0x22C55E
COLOR_ADMIN: Final[int] = 0xD35400

DEFAULT_GUILD: dict[str, Any] = {
    "post_channel_id": None,
    "panel_message_id": None,
    "buying_text": "",
    "selling_text": "",
    "buying_category_id": None,
    "selling_category_id": None,
    "staff_ping_role_ids": [],
    "staff_command_role_ids": [],
    "panel_image_url": None,
}

ALLOWED_TOP_KEYS = frozenset(DEFAULT_GUILD.keys())

_URL_START = re.compile(r"^https?://", re.IGNORECASE)
# Private spawner ticket channels (same close command as support tickets: !ticket close)
SPAWNER_TICKET_TOPIC_RE = re.compile(r"^\[spawner:(\d+):(buy|sell)\]\s*", re.IGNORECASE)


def _slug_channel_segment(raw: str, max_len: int) -> str:
    s = (raw or "user").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-") or "user"
    return s[:max_len]


def parse_spawner_ticket_topic(topic: Optional[str]) -> tuple[Optional[int], Optional[str]]:
    if not topic:
        return None, None
    m = SPAWNER_TICKET_TOPIC_RE.match(topic.strip())
    if not m:
        return None, None
    try:
        uid = int(m.group(1))
    except ValueError:
        return None, None
    mode = str(m.group(2)).lower()
    if mode not in ("buy", "sell"):
        return uid, None
    return uid, mode


def _spawner_close_staff_role_ids(guild: discord.Guild, cfg: dict[str, Any]) -> set[int]:
    """Role IDs allowed to !ticket close spawner channels (ping + command lists), never @everyone."""
    out: set[int] = set()
    for key in ("staff_ping_role_ids", "staff_command_role_ids"):
        for x in cfg.get(key) or []:
            if not str(x).isdigit():
                continue
            rid = int(x)
            if rid == guild.default_role.id:
                continue
            if guild.get_role(rid) is None:
                continue
            out.add(rid)
    return out


def can_close_spawner_ticket(member: discord.Member, cfg: dict[str, Any], opener_id: int) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    if member.id == opener_id:
        return True
    ids = _spawner_close_staff_role_ids(member.guild, cfg)
    if not ids:
        return False
    return any(member.get_role(rid) is not None for rid in ids)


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
    for key in ("staff_ping_role_ids", "staff_command_role_ids"):
        v = out.get(key)
        if not isinstance(v, list):
            v = []
        out[key] = [int(x) for x in v if str(x).isdigit()]
    bt = out.get("buying_text")
    out["buying_text"] = (str(bt).strip() if bt is not None else "")[:4096]
    st = out.get("selling_text")
    out["selling_text"] = (str(st).strip() if st is not None else "")[:4096]
    for ck in ("buying_category_id", "selling_category_id"):
        cid = out.get(ck)
        try:
            out[ck] = int(cid) if cid is not None else None
        except (TypeError, ValueError):
            out[ck] = None
    img = out.get("panel_image_url")
    if img is not None and (not isinstance(img, str) or not _URL_START.match(img.strip())):
        out["panel_image_url"] = None
    elif isinstance(img, str):
        out["panel_image_url"] = img.strip()[:500] or None
    else:
        out["panel_image_url"] = None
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
        "Only the member who ran `!spawners` can use this setup panel.",
        color=0xED4245,
    )


def public_spawners_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    buy_raw = (cfg.get("buying_text") or "").strip() or "_Not set_"
    sell_raw = (cfg.get("selling_text") or "").strip() or "_Not set_"
    buy = buy_raw[:1800] + ("…" if len(buy_raw) > 1800 else "")
    sell = sell_raw[:1800] + ("…" if len(sell_raw) > 1800 else "")
    lines = [
        f"🛒 **Buy** {buy}",
        f"💵 **Sell** {sell}",
        "",
        "Use the buttons below to create a ticket",
    ]
    emb = _e("Spawners", "\n".join(lines), color=COLOR_PUBLIC)
    url = cfg.get("panel_image_url")
    if isinstance(url, str) and _URL_START.match(url.strip()):
        try:
            emb.set_image(url=url.strip()[:500])
        except Exception:
            pass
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


def _text_input_kwargs(default_raw: str, *, max_len: int) -> dict[str, Any]:
    """Discord rejects some empty defaults; only pass default when non-empty."""
    s = (default_raw or "").strip()[:max_len]
    if s:
        return {"default": s}
    return {}


def _admin_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    pc = cfg.get("post_channel_id")
    post = f"<#{pc}>" if pc else "_Not set_"
    mid = cfg.get("panel_message_id")
    panel = f"Message `#{mid}`" if mid else "_Not posted yet_"
    buy = cfg.get("buying_text") or "_Empty_"
    sell = cfg.get("selling_text") or "_Empty_"
    bc = cfg.get("buying_category_id")
    sc = cfg.get("selling_category_id")
    bcat = guild.get_channel(int(bc)) if bc else None
    scat = guild.get_channel(int(sc)) if sc else None
    bcat_s = bcat.mention if isinstance(bcat, discord.CategoryChannel) else ("_Not set_" if not bc else f"`{bc}`")
    scat_s = scat.mention if isinstance(scat, discord.CategoryChannel) else ("_Not set_" if not sc else f"`{sc}`")
    ping_line = _fmt_roles(
        guild,
        list(cfg.get("staff_ping_role_ids") or []),
        empty="_None — staff will not be pinged in new buy/sell channels until you add roles._",
    )
    cmd_line = _fmt_roles(
        guild,
        list(cfg.get("staff_command_role_ids") or []),
        empty="_None — reserved for future spawner staff commands (same idea as ticket command roles)._",
    )
    img = cfg.get("panel_image_url")
    img_s = f"[link]({img})" if isinstance(img, str) and img.startswith("http") else "_None_"
    body = (
        f"**Send channel:** {post}\n**Last panel message:** {panel}\n\n"
        f"**Buying for:** {buy}\n**Selling for:** {sell}\n\n"
        f"**Buying category:** {bcat_s}\n**Selling category:** {scat_s}\n\n"
        f"**Staff ping roles:** {ping_line}\n**Staff command roles:** {cmd_line}\n\n"
        f"**Panel image:** {img_s}\n\n"
        "**Set send channel** — where the public spawner embed is posted.\n"
        "**Buying category / Selling category** — private menu (like send channel); your **setup message** updates after you pick.\n"
        "**Staff ping roles** — pinged inside **buy/sell** private channels when someone uses the public buttons.\n"
        "**Staff command roles** — who may use future spawner staff commands (configured like tickets).\n"
        "**Edit prices** — set the **Buying for** and **Selling for** lines.\n"
        "**Panel image** — large image on the public embed (HTTPS URL).\n"
        "**Post / update panel** — publish or refresh the public message.\n"
        "**Reset all** — clears settings and removes the old panel if possible."
    )
    return _e("Spawners setup", body, color=COLOR_ADMIN)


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


class EphemeralSendChannelView(_AuthorView):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "SpawnersCog",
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
            placeholder="Channel for the public spawner embed…",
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


class EphemeralSpawnerCategoryView(_AuthorView):
    """Category picker in an ephemeral message (same pattern as send channel — avoids failing in-message selects)."""

    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "SpawnersCog",
        *,
        admin_channel_id: int,
        admin_message_id: int,
        buying: bool,
    ) -> None:
        super().__init__(author_id, timeout=300)
        self.guild_id = guild_id
        self.cog = cog
        self.admin_channel_id = admin_channel_id
        self.admin_message_id = admin_message_id
        self.buying = buying
        sel = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.category],
            min_values=1,
            max_values=1,
            placeholder="Buying spawner tickets go under…" if buying else "Selling spawner tickets go under…",
            row=0,
        )
        sel.callback = self._on_category  # type: ignore[method-assign]
        self.add_item(sel)

    async def _on_category(self, interaction: discord.Interaction) -> None:
        sel = self.children[0]
        if not isinstance(sel, discord.ui.ChannelSelect):
            return
        cat = sel.values[0]
        key = "buying_category_id" if self.buying else "selling_category_id"
        save_guild(self.guild_id, **{key: cat.id})
        for c in self.children:
            c.disabled = True  # type: ignore[union-attr]
        label = "Buying" if self.buying else "Selling"
        await interaction.response.edit_message(
            embed=_e("𝘚𝘢𝘷𝘦𝘥", f"**{label}** category set to {cat.mention}.", color=0x57F287),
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
        cog: "SpawnersCog",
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
            placeholder="Staff roles pinged in buy/sell spawner ticket channels…",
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
            desc = "Cleared. No roles will be pinged in new spawner tickets until you pick roles again."
        else:
            desc = " ".join(r.mention for r in sel.values) + "\n\nThese roles are **@mentioned** when someone opens a **Buy** or **Sell** spawner ticket."
        await interaction.response.edit_message(embed=_e("𝘚𝘢𝘷𝘦𝘥", desc, color=0x57F287), view=self)
        assert interaction.guild is not None
        await self.cog.refresh_admin_panel(
            interaction.guild,
            self.admin_channel_id,
            self.admin_message_id,
            self.author_id,
            sync_public=False,
        )


class EphemeralStaffCommandRolesView(_AuthorView):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "SpawnersCog",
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
            placeholder="Staff command roles (future spawner commands)…",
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
        save_guild(self.guild_id, staff_command_role_ids=ids)
        for c in self.children:
            c.disabled = True  # type: ignore[union-attr]
        if not ids:
            desc = "Cleared. You can add roles again when you introduce staff-only spawner commands."
        else:
            desc = " ".join(r.mention for r in sel.values) + "\n\nStored for **future** spawner staff commands (same pattern as ticket command roles)."
        await interaction.response.edit_message(embed=_e("𝘚𝘢𝘷𝘦𝘥", desc, color=0x57F287), view=self)
        assert interaction.guild is not None
        await self.cog.refresh_admin_panel(
            interaction.guild,
            self.admin_channel_id,
            self.admin_message_id,
            self.author_id,
            sync_public=False,
        )


class SpawnerPricesModal(discord.ui.Modal, title="Spawner prices"):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "SpawnersCog",
        *,
        admin_channel_id: int,
        admin_message_id: int,
    ) -> None:
        super().__init__()
        self.guild_id = guild_id
        self.author_id = author_id
        self.cog = cog
        self.admin_channel_id = admin_channel_id
        self.admin_message_id = admin_message_id
        cfg = merged_guild(guild_id)
        self.buying_in = discord.ui.TextInput(
            label="Buying for",
            style=discord.TextStyle.paragraph,
            max_length=1024,
            required=False,
            placeholder="What you pay / buy spawners for (shown on public embed).",
            **_text_input_kwargs(str(cfg.get("buying_text") or ""), max_len=1024),
        )
        self.selling_in = discord.ui.TextInput(
            label="Selling for",
            style=discord.TextStyle.paragraph,
            max_length=1024,
            required=False,
            placeholder="What you sell for (shown on public embed).",
            **_text_input_kwargs(str(cfg.get("selling_text") or ""), max_len=1024),
        )
        self.add_item(self.buying_in)
        self.add_item(self.selling_in)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        b = str(self.buying_in.value).strip() if self.buying_in.value else ""
        s = str(self.selling_in.value).strip() if self.selling_in.value else ""
        save_guild(self.guild_id, buying_text=b, selling_text=s)
        assert interaction.guild is not None
        await self.cog.respond_modal_or_refresh_setup(
            interaction,
            guild_id=self.guild_id,
            author_id=self.author_id,
            admin_channel_id=self.admin_channel_id,
            admin_message_id=self.admin_message_id,
            ok_title="𝘗𝘳𝘪𝘤𝘦𝘴 𝘴𝘢𝘷𝘦𝘥",
            ok_body="The setup embed was updated. If a public panel is already posted, it was refreshed too.",
        )


class SpawnerImageModal(discord.ui.Modal, title="Panel image (URL)"):
    def __init__(
        self,
        guild_id: int,
        author_id: int,
        cog: "SpawnersCog",
        *,
        admin_channel_id: int,
        admin_message_id: int,
    ) -> None:
        super().__init__()
        self.guild_id = guild_id
        self.author_id = author_id
        self.cog = cog
        self.admin_channel_id = admin_channel_id
        self.admin_message_id = admin_message_id
        cfg = merged_guild(guild_id)
        u = cfg.get("panel_image_url")
        url_default = ""
        if isinstance(u, str) and u.strip():
            url_default = u.strip()[:500]
        self.url_in = discord.ui.TextInput(
            label="Image URL (HTTPS)",
            style=discord.TextStyle.short,
            max_length=500,
            required=False,
            placeholder="https://… (large banner on the public embed)",
            **_text_input_kwargs(url_default, max_len=500),
        )
        self.add_item(self.url_in)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = str(self.url_in.value).strip() if self.url_in.value else ""
        if not raw:
            save_guild(self.guild_id, panel_image_url=None)
        elif _URL_START.match(raw):
            save_guild(self.guild_id, panel_image_url=raw[:500])
        else:
            await interaction.response.send_message(
                embed=_e(
                    "𝘐𝘯𝘷𝘢𝘭𝘪𝘥 𝘜𝘙𝘓",
                    "Use an **https://** (or http://) image link, or leave the field empty and submit to remove the image.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return
        assert interaction.guild is not None
        await self.cog.respond_modal_or_refresh_setup(
            interaction,
            guild_id=self.guild_id,
            author_id=self.author_id,
            admin_channel_id=self.admin_channel_id,
            admin_message_id=self.admin_message_id,
            ok_title="𝘐𝘮𝘢𝘨𝘦 𝘴𝘢𝘷𝘦𝘥",
            ok_body="The setup embed was updated. If a public panel is already posted, it was refreshed too.",
        )


def _setup_message_ids(interaction: discord.Interaction) -> Optional[tuple[int, int]]:
    if interaction.message is None or interaction.channel_id is None:
        return None
    return interaction.channel_id, interaction.message.id


def build_spawner_public_view(cog: SpawnersCog, guild_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    gid = guild_id
    buy_btn = discord.ui.Button(
        label="Buy spawners",
        style=discord.ButtonStyle.success,
        custom_id=f"spawner_cta:{gid}:buy",
        row=0,
    )
    sell_btn = discord.ui.Button(
        label="Sell spawners",
        style=discord.ButtonStyle.primary,
        custom_id=f"spawner_cta:{gid}:sell",
        row=0,
    )

    async def _buy_cb(inter: discord.Interaction) -> None:
        await cog.handle_spawner_public_click(inter, gid, "buy")

    async def _sell_cb(inter: discord.Interaction) -> None:
        await cog.handle_spawner_public_click(inter, gid, "sell")

    buy_btn.callback = _buy_cb  # type: ignore[method-assign]
    sell_btn.callback = _sell_cb  # type: ignore[method-assign]
    view.add_item(buy_btn)
    view.add_item(sell_btn)
    return view


class SpawnersMainView(_AuthorView):
    """Buttons use stable custom_id values so editing this message does not break the next click."""

    def __init__(self, cog: SpawnersCog, guild_id: int, author_id: int) -> None:
        super().__init__(author_id, timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        cid = f"spawner_ad:{guild_id}:"
        specs: list[tuple[str, discord.ButtonStyle, int, str, Any]] = [
            ("Set send channel", discord.ButtonStyle.primary, 0, "send", self._open_send_channel),
            ("Buying category", discord.ButtonStyle.primary, 0, "bcat", self._edit_buy_cat),
            ("Selling category", discord.ButtonStyle.primary, 0, "scat", self._edit_sell_cat),
            ("Staff ping roles", discord.ButtonStyle.secondary, 0, "ping", self._open_ping_roles),
            ("Staff command roles", discord.ButtonStyle.secondary, 0, "cmd", self._open_cmd_roles),
            ("Edit prices", discord.ButtonStyle.success, 1, "price", self._open_prices),
            ("Panel image", discord.ButtonStyle.success, 1, "img", self._open_image),
            ("Post / update panel", discord.ButtonStyle.success, 1, "post", self._do_post),
            ("Reset all", discord.ButtonStyle.danger, 1, "reset", self._do_reset),
        ]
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
            LOG.warning("Spawners interaction defer failed: %s", e)
            return False

    async def _open_send_channel(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!spawners`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        v = EphemeralSendChannelView(
            self.guild_id, self.author_id, self.cog, admin_channel_id=ach, admin_message_id=amid
        )
        emb = _e("Send channel", "Pick the channel for the **public spawner** embed.", color=COLOR_ADMIN)
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Spawners followup (send channel) failed: %s", e)

    async def _edit_buy_cat(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!spawners`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        v = EphemeralSpawnerCategoryView(
            self.guild_id,
            self.author_id,
            self.cog,
            admin_channel_id=ach,
            admin_message_id=amid,
            buying=True,
        )
        emb = _e(
            "Buying category",
            "Choose the **category** where **buy spawner** ticket channels are created (only you see this menu).",
            color=COLOR_ADMIN,
        )
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Spawners followup (buy category) failed: %s", e)

    async def _edit_sell_cat(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!spawners`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        v = EphemeralSpawnerCategoryView(
            self.guild_id,
            self.author_id,
            self.cog,
            admin_channel_id=ach,
            admin_message_id=amid,
            buying=False,
        )
        emb = _e(
            "Selling category",
            "Choose the **category** where **sell spawner** ticket channels are created (only you see this menu).",
            color=COLOR_ADMIN,
        )
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Spawners followup (sell category) failed: %s", e)

    async def _open_ping_roles(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!spawners`** again.", color=0xED4245),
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
            "Staff roles (spawner tickets)",
            "Pick roles to **@ping** when someone opens a **Buy spawners** or **Sell spawners** ticket from the public panel.",
            color=COLOR_ADMIN,
        )
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Spawners followup (ping roles) failed: %s", e)

    async def _open_cmd_roles(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!spawners`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        v = EphemeralStaffCommandRolesView(
            self.guild_id, self.author_id, self.cog, admin_channel_id=ach, admin_message_id=amid
        )
        emb = _e(
            "Staff command roles",
            "Same idea as **ticket command roles**: members with these roles will be allowed to use "
            "**future** spawner staff commands when you add them.",
            color=COLOR_ADMIN,
        )
        if not await self._defer_ephemeral(interaction):
            return
        try:
            await interaction.followup.send(embed=emb, view=v, ephemeral=True)
        except discord.HTTPException as e:
            LOG.warning("Spawners followup (cmd roles) failed: %s", e)

    async def _open_prices(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!spawners`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        try:
            await interaction.response.send_modal(
                SpawnerPricesModal(
                    self.guild_id,
                    self.author_id,
                    self.cog,
                    admin_channel_id=ach,
                    admin_message_id=amid,
                )
            )
        except discord.HTTPException as e:
            LOG.warning("Spawners price modal failed: %s", e)

    async def _open_image(self, interaction: discord.Interaction) -> None:
        ids = _setup_message_ids(interaction)
        if ids is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        embed=_e("𝘌𝘳𝘳𝘰𝘳", "Could not find the setup message. Run **`!spawners`** again.", color=0xED4245),
                        ephemeral=True,
                    )
            except discord.HTTPException:
                pass
            return
        ach, amid = ids
        try:
            await interaction.response.send_modal(
                SpawnerImageModal(
                    self.guild_id,
                    self.author_id,
                    self.cog,
                    admin_channel_id=ach,
                    admin_message_id=amid,
                )
            )
        except discord.HTTPException as e:
            LOG.warning("Spawners image modal failed: %s", e)

    async def _do_post(self, interaction: discord.Interaction) -> None:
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
                    view=SpawnersMainView(self.cog, self.guild_id, self.author_id),
                )
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Could not refresh spawners admin panel: %s", e)
        try:
            await interaction.followup.send(
                embed=_e("𝘗𝘢𝘯𝘦𝘭", "The public spawner embed was posted or updated.", color=0x57F287),
                ephemeral=True,
            )
        except discord.HTTPException:
            pass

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
                    view=SpawnersMainView(self.cog, self.guild_id, self.author_id),
                )
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Could not refresh spawners panel after reset: %s", e)
        try:
            await interaction.followup.send(embed=_e("𝘙𝘦𝘴𝘦𝘵", detail, color=0x57F287), ephemeral=True)
        except discord.HTTPException:
            pass


class SpawnersCog(commands.Cog):
    """Spawner shop / price panel."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._open_lock = asyncio.Lock()

    async def _sync_public_if_configured(self, guild: discord.Guild) -> None:
        cfg = merged_guild(guild.id)
        if not cfg.get("panel_message_id") or not cfg.get("post_channel_id"):
            return
        err = await self.publish_public_panel(guild)
        if err:
            LOG.debug("Spawners public auto-sync: %s", err)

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
            LOG.warning("refresh_admin_panel fetch: %s", e)
            return False
        cfg = merged_guild(guild.id)
        view = SpawnersMainView(self, guild.id, author_id)
        try:
            await msg.edit(embed=_admin_embed(guild, cfg), view=view)
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("refresh_admin_panel edit: %s", e)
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
        view = SpawnersMainView(self, guild_id, author_id)
        msg = interaction.message
        use_direct = msg is not None and msg.channel.id == admin_channel_id and msg.id == admin_message_id
        if use_direct:
            try:
                await interaction.response.edit_message(embed=emb, view=view)
                await self._sync_public_if_configured(guild)
                return
            except (discord.HTTPException, discord.Forbidden) as e:
                LOG.warning("Modal edit setup embed failed: %s", e)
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
                embed=_e("𝘚𝘦𝘵𝘶𝘱", "Could not refresh the setup embed. Run **`!spawners`** again.", color=0xED4245),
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
        view = build_spawner_public_view(self, guild_id)
        try:
            await ch.fetch_message(int(mid))
        except discord.NotFound:
            LOG.warning("Spawners panel message %s missing (guild %s)", mid, guild_id)
            return
        except (discord.Forbidden, discord.HTTPException) as e:
            LOG.debug("Spawners panel fetch guild %s: %s", guild_id, e)
        try:
            self.bot.add_view(view, message_id=int(mid))
        except Exception:
            LOG.exception("add_view spawners panel failed guild %s msg %s", guild_id, mid)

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
                    LOG.warning("Could not delete old spawners panel %s", mid)
        save_guild(
            guild.id,
            post_channel_id=None,
            panel_message_id=None,
            buying_text="",
            selling_text="",
            buying_category_id=None,
            selling_category_id=None,
            staff_ping_role_ids=[],
            staff_command_role_ids=[],
            panel_image_url=None,
        )
        parts = ["Cleared **send channel**, **panel**, **prices**, **categories**, **roles**, and **image**."]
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

        embed = public_spawners_embed(guild, cfg)
        view = build_spawner_public_view(self, guild.id)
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

    async def try_close_spawner_ticket(self, ctx: commands.Context) -> bool:
        """If this channel is a spawner buy/sell ticket, handle !ticket close and return True."""
        if ctx.guild is None:
            return False
        if not isinstance(ctx.channel, discord.TextChannel):
            return False
        opener_id, mode = parse_spawner_ticket_topic(ctx.channel.topic or "")
        if opener_id is None:
            return False
        if not isinstance(ctx.author, discord.Member):
            await ctx.send(
                embed=_e(
                    "𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "Could not verify your member roles in this server. Try **`!ticket close`** again from the server.",
                    color=0xED4245,
                )
            )
            return True
        cfg = merged_guild(ctx.guild.id)
        if not can_close_spawner_ticket(ctx.author, cfg, opener_id):
            await ctx.send(
                embed=_e(
                    "𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "You cannot close this channel. Only the **opener**, **Manage Server**, or roles listed under "
                    "**Staff ping roles** / **Staff command roles** in **`!spawners`** (invalid or @everyone entries are ignored).",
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
        await self._lock_and_delete_spawner_channel(ctx.guild, ctx.channel, opener_id, cfg)
        return True

    async def _lock_and_delete_spawner_channel(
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
        for key in ("staff_ping_role_ids", "staff_command_role_ids"):
            for rid in cfg.get(key) or []:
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
                    "𝘊𝘩𝘢𝘯𝘯𝘦𝘭 𝘤𝘭𝘰𝘴𝘪𝘯𝘨",
                    "This channel is **locked** and will be **deleted in a few seconds**.",
                    color=0xED4245,
                )
            )
        except (discord.Forbidden, discord.HTTPException):
            pass
        await asyncio.sleep(7)
        try:
            await channel.delete(reason="Spawner ticket closed via !ticket close")
        except (discord.Forbidden, discord.HTTPException) as e:
            LOG.warning("Could not delete spawner ticket channel %s: %s", channel.id, e)

    async def handle_spawner_public_click(
        self, interaction: discord.Interaction, guild_id: int, mode: str
    ) -> None:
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
        cat_id = cfg.get("buying_category_id") if mode == "buy" else cfg.get("selling_category_id")
        if not cat_id:
            await interaction.response.send_message(
                embed=_e(
                    "𝘕𝘰𝘵 𝘳𝘦𝘢𝘥𝘺",
                    f"Staff have not set a **{'buying' if mode == 'buy' else 'selling'}** category yet.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return
        guild = interaction.guild
        category = guild.get_channel(int(cat_id))
        if not isinstance(category, discord.CategoryChannel):
            await interaction.response.send_message(
                embed=_e("𝘚𝘦𝘵𝘶𝘱", "That category is missing or invalid. Ask staff to fix **!spawners** settings.", color=0xED4245),
                ephemeral=True,
            )
            return
        me = guild.me
        if not me or not me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                embed=_e(
                    "𝘉𝘰𝘵 𝘱𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "I need **Manage Channels** to open spawner tickets.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        display = str(member.display_name or member.name)
        user_slug = _slug_channel_segment(display, 72)
        type_slug = "buy" if mode == "buy" else "sell"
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
        for rid in cfg.get("staff_ping_role_ids") or []:
            role = guild.get_role(int(rid))
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                    embed_links=True,
                )
        for rid in cfg.get("staff_command_role_ids") or []:
            role = guild.get_role(int(rid))
            if role and role not in overwrites:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                    embed_links=True,
                )

        topic_body = f"{'Buy' if mode == 'buy' else 'Sell'} spawners · {member}"
        topic = f"[spawner:{member.id}:{mode}] {topic_body}"[:1024]

        async with self._open_lock:
            try:
                ticket_ch = await guild.create_text_channel(
                    name=name,
                    category=category,
                    overwrites=overwrites,
                    topic=topic,
                    reason=f"Spawner ticket ({mode}) by {member}",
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

        staff_ids = [int(x) for x in (cfg.get("staff_ping_role_ids") or []) if str(x).isdigit()]
        mentions: list[str] = [member.mention]
        for rid in staff_ids:
            r = guild.get_role(rid)
            if r:
                mentions.append(r.mention)
        content = " ".join(mentions)
        title = "Buy spawners" if mode == "buy" else "Sell spawners"
        welcome = _e(
            title,
            f"{member.mention}, you opened a private **{title.lower()}** channel.\n\n"
            "Explain what you need; staff will reply here.\n"
            "When you are done, you or staff can run **`!ticket close`**.",
            color=COLOR_PUBLIC,
        )
        try:
            await ticket_ch.send(
                content=content,
                embed=welcome,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=True),
            )
        except discord.HTTPException:
            LOG.exception("Failed to send welcome in spawner ticket %s", ticket_ch.id)

        await interaction.followup.send(
            embed=_e("𝘊𝘩𝘢𝘯𝘯𝘦𝘭 𝘳𝘦𝘢𝘥𝘺", f"Your ticket: {ticket_ch.mention}", color=0x57F287),
            ephemeral=True,
        )

    @commands.command(name="spawners")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def spawners_cmd(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        cfg = merged_guild(ctx.guild.id)
        emb = _admin_embed(ctx.guild, cfg)
        view = SpawnersMainView(self, ctx.guild.id, ctx.author.id)
        await ctx.send(embed=emb, view=view)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SpawnersCog(bot))
