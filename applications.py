"""
Staff applications: !applications admin panel, public apply buttons, DM Q&A, answers channel.
Persists to applications_config.json in the main directory.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Optional

import discord
from discord.ext import commands

LOG = logging.getLogger(__name__)

CONFIG_PATH: Final[Path] = Path(__file__).resolve().parent / "applications_config.json"

JOB_KINDS: Final[tuple[str, ...]] = ("helper", "builder")
JOB_LABELS: Final[dict[str, str]] = {
    "helper": "Helper application",
    "builder": "Builder application",
}
# Short names for sentences that already include the word "application".
JOB_DM_NAME: Final[dict[str, str]] = {
    "helper": "Helper",
    "builder": "Builder",
}
JOB_BLURBS: Final[dict[str, str]] = {
    "helper": "help players get unstuck and answer questions",
    "builder": "shape and maintain builds and spaces for the community",
}

COLOR_PUBLIC_APPS: Final[int] = 0x4CAF86
COLOR_ANSWER_EMBED: Final[int] = 0x52C788

DEFAULT_GUILD: dict[str, Any] = {
    "post_channel_id": None,
    "answers_channel_id": None,
    "public_message_id": None,
    "staff_review_role_ids": [],  # roles allowed to Accept / Reject (empty = Manage Server)
    "pending_reviews": [],  # {"message_id", "applicant_id", "job_kind"} for persistent buttons
    "jobs": [],  # list of {"kind": "helper"|"builder", "role_id": int|null, "questions": [str,...]}
}

ALLOWED_TOP_KEYS = frozenset(DEFAULT_GUILD.keys())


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
    jobs = out.get("jobs")
    if not isinstance(jobs, list):
        jobs = []
    out["jobs"] = [j for j in jobs if isinstance(j, dict) and j.get("kind") in JOB_KINDS]
    sr = out.get("staff_review_role_ids")
    if not isinstance(sr, list):
        sr = []
    out["staff_review_role_ids"] = [int(x) for x in sr if str(x).isdigit()]
    pr = out.get("pending_reviews")
    if not isinstance(pr, list):
        pr = []
    clean_pr: list[dict[str, Any]] = []
    for p in pr:
        if not isinstance(p, dict):
            continue
        try:
            mid = int(p["message_id"])
            aid = int(p["applicant_id"])
            jk = str(p["job_kind"])
        except (KeyError, TypeError, ValueError):
            continue
        if jk not in JOB_KINDS:
            continue
        clean_pr.append({"message_id": mid, "applicant_id": aid, "job_kind": jk})
    out["pending_reviews"] = clean_pr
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


def _jobs_by_kind(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for j in cfg.get("jobs", []):
        if isinstance(j, dict) and j.get("kind") in JOB_KINDS:
            out[str(j["kind"])] = j
    return out


def _job_ready(job: Optional[dict[str, Any]]) -> bool:
    if not job:
        return False
    rid = job.get("role_id")
    qs = job.get("questions")
    if rid is None:
        return False
    if not isinstance(qs, list) or len(qs) == 0:
        return False
    return all(isinstance(q, str) and q.strip() for q in qs)


def _e(title: str, description: str | None = None, *, color: int = 0x5865F2) -> discord.Embed:
    return discord.Embed(title=title, description=description, color=color)


def staff_public_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    jobs = _jobs_by_kind(cfg)
    lines: list[str] = [
        "**Want to help run things?** Pick a route below. You will finish everything in **DMs** with this bot.",
        "",
    ]
    for kind in JOB_KINDS:
        if _job_ready(jobs.get(kind)):
            label = JOB_LABELS[kind]
            blurb = JOB_BLURBS[kind]
            lines.append(f"↳ **{label}** — {blurb}")
    if len(lines) == 2:
        lines.append("_No application types are open yet._")
    lines.extend(
        [
            "",
            "Please allow **Direct Messages** from people in this server so the bot can reach you (Privacy & Safety → DMs).",
        ]
    )
    emb = _e("Staff applications", "\n".join(lines), color=COLOR_PUBLIC_APPS)
    if guild.icon:
        emb.set_thumbnail(url=guild.icon.url)
    return emb


def _answers_embed(guild: discord.Guild, applicant: discord.Member, job_kind: str, qa: list[tuple[str, str]]) -> discord.Embed:
    route = JOB_DM_NAME.get(job_kind, job_kind.title())
    desc_parts = [
        f"**Applicant:** {applicant.mention} (`{applicant.id}`)",
        f"**Route:** {route}",
        "",
        "_Use **Accept** or **Reject** below when you have reviewed this submission._",
        "",
    ]
    for i, (q, a) in enumerate(qa, start=1):
        desc_parts.append(f"**Q{i}:** {q}")
        desc_parts.append(f"**A{i}:** {a}")
        desc_parts.append("")
    body = "\n".join(desc_parts).strip()
    if len(body) > 4000:
        body = body[:3997] + "..."
    emb = _e("Application received", body, color=COLOR_ANSWER_EMBED)
    if guild.icon:
        emb.set_footer(text=guild.name, icon_url=guild.icon.url)
    return emb


def deny_embed() -> discord.Embed:
    return _e("𝘈𝘤𝘤𝘦𝘴𝘴 𝘥𝘦𝘯𝘪𝘦𝘥", "Only the member who ran `!applications` can use this panel.", color=0xED4245)


def can_review_staff(member: discord.Member, cfg: dict[str, Any]) -> bool:
    """Manage Server always works; otherwise need a configured reviewer role."""
    if member.guild_permissions.manage_guild:
        return True
    ids = {int(x) for x in (cfg.get("staff_review_role_ids") or []) if str(x).isdigit()}
    if not ids:
        return False
    return any(r.id in ids for r in member.roles)


class ApplicationDecisionView(discord.ui.View):
    """Accept / Reject on an application message in the answers channel (persistent)."""

    def __init__(
        self,
        cog: ApplicationsCog,
        guild_id: int,
        message_id: int,
        applicant_id: int,
        job_kind: str,
    ) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        self.message_id = message_id
        self.applicant_id = applicant_id
        self.job_kind = job_kind

        acc = discord.ui.Button(
            label="Accept",
            style=discord.ButtonStyle.success,
            custom_id=f"apps_dec_a:{message_id}",
            row=0,
        )
        acc.callback = self._accept  # type: ignore[method-assign]
        self.add_item(acc)
        rej = discord.ui.Button(
            label="Reject",
            style=discord.ButtonStyle.danger,
            custom_id=f"apps_dec_r:{message_id}",
            row=0,
        )
        rej.callback = self._reject  # type: ignore[method-assign]
        self.add_item(rej)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or interaction.guild.id != self.guild_id:
            return False
        if not isinstance(interaction.user, discord.Member):
            return False
        cfg = merged_guild(interaction.guild.id)
        if not can_review_staff(interaction.user, cfg):
            await interaction.response.send_message(
                embed=_e(
                    "𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯",
                    "You are not allowed to Accept or Reject applications here.",
                    color=0xED4245,
                ),
                ephemeral=True,
            )
            return False
        return True

    async def _accept(self, interaction: discord.Interaction) -> None:
        await self.cog.finalize_application_decision(interaction, accepted=True)

    async def _reject(self, interaction: discord.Interaction) -> None:
        await self.cog.finalize_application_decision(interaction, accepted=False)


@dataclass
class AppSession:
    guild_id: int
    job_kind: str
    questions: list[str]
    answers: list[str] = field(default_factory=list)
    step: int = 0
    last_touch: float = field(default_factory=time.monotonic)


class _AuthorView(discord.ui.View):
    def __init__(self, author_id: int, *, timeout: float = 1800) -> None:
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


class PostChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, guild_id: int) -> None:
        self.guild_id = guild_id
        super().__init__(
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            placeholder="Channel for the public applications embed…",
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        ch = self.values[0]
        save_guild(self.guild_id, post_channel_id=ch.id)
        await interaction.response.send_message(
            embed=_e("𝘚𝘢𝘷𝘦𝘥", f"Applications embed channel set to {ch.mention}.", color=0x57F287),
            ephemeral=True,
        )


class AnswersChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, guild_id: int) -> None:
        self.guild_id = guild_id
        super().__init__(
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            placeholder="Channel for submitted answers…",
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        ch = self.values[0]
        save_guild(self.guild_id, answers_channel_id=ch.id)
        await interaction.response.send_message(
            embed=_e("𝘚𝘢𝘷𝘦𝘥", f"Answers channel set to {ch.mention}.", color=0x57F287),
            ephemeral=True,
        )


class StaffRolesSelect(discord.ui.RoleSelect):
    """Roles that may use Accept / Reject on application posts (multi-select)."""

    def __init__(self, guild_id: int) -> None:
        self.guild_id = guild_id
        super().__init__(
            placeholder="Staff roles — can Accept / Reject applications…",
            min_values=0,
            max_values=25,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        ids = [r.id for r in self.values]
        save_guild(self.guild_id, staff_review_role_ids=ids)
        if not ids:
            desc = "Cleared. Only members with **Manage Server** can review until you pick roles again."
        else:
            mentions = " ".join(r.mention for r in self.values)
            desc = f"Reviewers set to: {mentions}\n\n(Manage Server can still review.)"
        await interaction.response.send_message(embed=_e("𝘚𝘢𝘷𝘦𝘥", desc, color=0x57F287), ephemeral=True)


class ApplicationsMainView(_AuthorView):
    def __init__(self, cog: ApplicationsCog, guild_id: int, author_id: int) -> None:
        super().__init__(author_id)
        self.cog = cog
        self.guild_id = guild_id
        self.add_item(PostChannelSelect(guild_id))
        self.add_item(AnswersChannelSelect(guild_id))
        self.add_item(StaffRolesSelect(guild_id))

    @discord.ui.button(label="Job add / edit", style=discord.ButtonStyle.primary, row=3)
    async def job_add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        view = JobKindPickView(self.cog, self.guild_id, self.author_id)
        await interaction.response.edit_message(embed=_job_pick_embed(), view=view)

    @discord.ui.button(label="Publish embed", style=discord.ButtonStyle.success, row=3)
    async def publish(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)
        err = await self.cog.publish_public_embed(interaction.guild)
        if err:
            await interaction.followup.send(embed=_e("𝘗𝘶𝘣𝘭𝘪𝘴𝘩", err, color=0xED4245), ephemeral=True)
        else:
            await interaction.followup.send(
                embed=_e("𝘗𝘶𝘣𝘭𝘪𝘴𝘩", "Public applications embed updated in the chosen channel.", color=0x57F287),
                ephemeral=True,
            )

    @discord.ui.button(label="Reset all", style=discord.ButtonStyle.danger, row=3)
    async def reset_all(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)
        detail = await self.cog.reset_applications_settings(interaction.guild)
        cfg = merged_guild(self.guild_id)
        try:
            await interaction.message.edit(  # type: ignore[union-attr]
                embed=_admin_main_embed(interaction.guild, cfg),
                view=ApplicationsMainView(self.cog, self.guild_id, self.author_id),
            )
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Could not refresh applications panel after reset: %s", e)
        await interaction.followup.send(
            embed=_e("𝘙𝘦𝘴𝘦𝘵", detail, color=0x57F287),
            ephemeral=True,
        )


def _job_pick_embed() -> discord.Embed:
    return _e(
        "𝘑𝘰𝘣 𝘴𝘦𝘵𝘶𝘱",
        "Choose **Helper** or **Builder** to set **role** and **questions**.",
        color=0x5865F2,
    )


class JobKindPickView(_AuthorView):
    def __init__(self, cog: ApplicationsCog, guild_id: int, author_id: int) -> None:
        super().__init__(author_id)
        self.cog = cog
        self.guild_id = guild_id
        sel = discord.ui.Select(
            placeholder="Pick job type…",
            row=0,
            options=[
                discord.SelectOption(label="Helper", value="helper", description="Configure Helper applications."),
                discord.SelectOption(label="Builder", value="builder", description="Configure Builder applications."),
            ],
        )
        sel.callback = self._on_pick  # type: ignore[method-assign]
        self.add_item(sel)

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        vals = (interaction.data or {}).get("values") or []  # type: ignore[union-attr]
        if not vals:
            await interaction.response.send_message(
                embed=_e("𝘗𝘪𝘤𝘬 𝘢 𝘫𝘰𝘣", "Choose **Helper** or **Builder** from the menu.", color=0xF0B232),
                ephemeral=True,
            )
            return
        kind = str(vals[0])
        cfg = merged_guild(self.guild_id)
        existing = _jobs_by_kind(cfg).get(kind, {"kind": kind, "role_id": None, "questions": []})
        role_id = existing.get("role_id")
        questions = list(existing.get("questions") or [])
        if not isinstance(questions, list):
            questions = []
        questions = [str(q) for q in questions if str(q).strip()]
        view = JobEditorView(self.cog, self.guild_id, self.author_id, kind, role_id, questions)
        await interaction.response.edit_message(embed=view.build_embed(interaction.guild), view=view)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.danger, row=1)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        cfg = merged_guild(self.guild_id)
        await interaction.response.edit_message(
            embed=_admin_main_embed(interaction.guild, cfg),
            view=ApplicationsMainView(self.cog, self.guild_id, self.author_id),
        )


class JobEditorView(_AuthorView):
    def __init__(
        self,
        cog: ApplicationsCog,
        guild_id: int,
        author_id: int,
        kind: str,
        role_id: Any,
        questions: list[str],
    ) -> None:
        super().__init__(author_id)
        self.cog = cog
        self.guild_id = guild_id
        self.kind = kind
        self.role_id: Optional[int] = int(role_id) if role_id is not None else None
        self.questions = list(questions)

        self.role_select = discord.ui.RoleSelect(
            placeholder="Role for this application…",
            min_values=1,
            max_values=1,
            row=0,
        )
        self.role_select.callback = self._on_role  # type: ignore[method-assign]
        self.add_item(self.role_select)

    def build_embed(self, guild: discord.Guild) -> discord.Embed:
        title = JOB_LABELS.get(self.kind, self.kind.title())
        role_line = "_Not set_"
        if self.role_id:
            r = guild.get_role(self.role_id)
            role_line = r.mention if r else f"`role_id={self.role_id}`"
        qs = "\n".join(f"{i+1}. {q}" for i, q in enumerate(self.questions)) or "_No questions yet._"
        return _e(
            f"𝘌𝘥𝘪𝘵 — {title}",
            f"**Role:** {role_line}\n\n**Questions:**\n{qs}\n\nUse **Add question**, then **Done** to save and return.",
            color=0x5865F2,
        )

    async def _on_role(self, interaction: discord.Interaction) -> None:
        role = self.role_select.values[0]
        self.role_id = role.id
        assert interaction.guild is not None
        await interaction.response.edit_message(embed=self.build_embed(interaction.guild), view=self)

    @discord.ui.button(label="Add question", style=discord.ButtonStyle.primary, row=1)
    async def add_q(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if len(self.questions) >= 15:
            await interaction.response.send_message(
                embed=_e("𝘓𝘪𝘮𝘪𝘵", "Maximum **15** questions.", color=0xED4245),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(QuestionModal(self))

    @discord.ui.button(label="Done", style=discord.ButtonStyle.success, row=1)
    async def done_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        if self.role_id is None:
            await interaction.response.send_message(
                embed=_e("𝘙𝘰𝘭𝘦", "Select a **role** first.", color=0xED4245),
                ephemeral=True,
            )
            return
        if not self.questions:
            await interaction.response.send_message(
                embed=_e("𝘘𝘶𝘦𝘴𝘵𝘪𝘰𝘯𝘴", "Add at least **one** question.", color=0xED4245),
                ephemeral=True,
            )
            return
        cfg = merged_guild(self.guild_id)
        jobs = [j for j in cfg.get("jobs", []) if isinstance(j, dict) and j.get("kind") != self.kind]
        jobs.append(
            {
                "kind": self.kind,
                "role_id": self.role_id,
                "questions": list(self.questions),
            }
        )
        save_guild(self.guild_id, jobs=jobs)
        cfg2 = merged_guild(self.guild_id)
        await interaction.response.edit_message(
            embed=_admin_main_embed(interaction.guild, cfg2),
            view=ApplicationsMainView(self.cog, self.guild_id, self.author_id),
        )
        if cfg2.get("post_channel_id") and _any_job_ready(cfg2):
            err = await self.cog.publish_public_embed(interaction.guild)
            if err:
                await interaction.followup.send(embed=_e("𝘗𝘶𝘣𝘭𝘪𝘴𝘩", err, color=0xF0B232), ephemeral=True)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=1)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        assert interaction.guild is not None
        cfg = merged_guild(self.guild_id)
        await interaction.response.edit_message(
            embed=_admin_main_embed(interaction.guild, cfg),
            view=ApplicationsMainView(self.cog, self.guild_id, self.author_id),
        )


class QuestionModal(discord.ui.Modal, title="Add question"):
    def __init__(self, editor: JobEditorView) -> None:
        super().__init__()
        self.editor = editor
        self.q_input = discord.ui.TextInput(
            label="Question",
            style=discord.TextStyle.paragraph,
            max_length=500,
            required=True,
        )
        self.add_item(self.q_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        text = str(self.q_input.value).strip()
        if text:
            self.editor.questions.append(text)
        await interaction.response.edit_message(
            embed=self.editor.build_embed(interaction.guild),
            view=self.editor,
        )


def _any_job_ready(cfg: dict[str, Any]) -> bool:
    jobs = _jobs_by_kind(cfg)
    return any(_job_ready(jobs.get(k)) for k in JOB_KINDS)


def _admin_main_embed(guild: discord.Guild, cfg: dict[str, Any]) -> discord.Embed:
    pc = cfg.get("post_channel_id")
    ac = cfg.get("answers_channel_id")
    post = f"<#{pc}>" if pc else "_Not set_"
    ans = f"<#{ac}>" if ac else "_Not set_"
    sr_ids = cfg.get("staff_review_role_ids") or []
    if isinstance(sr_ids, list) and sr_ids:
        staff_bits = []
        for rid in sr_ids[:15]:
            r = guild.get_role(int(rid))
            staff_bits.append(r.mention if r else f"`{rid}`")
        staff_line = " ".join(staff_bits) if staff_bits else "_None_"
        if len(sr_ids) > 15:
            staff_line += f" _+{len(sr_ids) - 15} more_"
    else:
        staff_line = "_None (only **Manage Server** can Accept / Reject)_"
    jobs = _jobs_by_kind(cfg)
    status = []
    for k in JOB_KINDS:
        st = "ready" if _job_ready(jobs.get(k)) else "incomplete"
        status.append(f"• **{JOB_LABELS[k]}:** {st}")
    return _e(
        "𝘈𝘱𝘱𝘭𝘪𝘤𝘢𝘵𝘪𝘰𝘯𝘴 𝘴𝘦𝘵𝘶𝘱",
        f"**Public embed channel:** {post}\n**Answers channel:** {ans}\n**Review roles:** {staff_line}\n\n"
        + "\n".join(status)
        + "\n\nUse the selectors (including **staff roles**), **Job add / edit**, then **Publish embed**.",
        color=0x5865F2,
    )


def build_public_apply_view(cog: ApplicationsCog, guild_id: int, cfg: dict[str, Any]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    jobs = _jobs_by_kind(cfg)
    row = 0
    for kind in JOB_KINDS:
        if not _job_ready(jobs.get(kind)):
            continue
        label = "Apply — Helper" if kind == "helper" else "Apply — Builder"
        btn = discord.ui.Button(
            label=label,
            style=discord.ButtonStyle.primary,
            custom_id=f"appsapply:{guild_id}:{kind}",
            row=min(row, 4),
        )

        async def _cb(inter: discord.Interaction, k: str = kind, gid: int = guild_id) -> None:
            await cog.handle_apply_click(inter, gid, k)

        btn.callback = _cb  # type: ignore[method-assign]
        view.add_item(btn)
        row += 1
    return view


class ApplicationsCog(commands.Cog):
    """Staff applications system."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._sessions: dict[int, AppSession] = {}
        self._session_lock = asyncio.Lock()
        self._decision_lock = asyncio.Lock()

    async def cog_load(self) -> None:
        # If the cog is (re)loaded while the bot is already connected, register immediately.
        if self.bot.is_ready():
            await self._register_persistent_views()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        # Re-register on every ready (including reconnect) so old embed buttons keep working.
        await self._register_persistent_views()

    def _build_decision_view(
        self, guild_id: int, message_id: int, applicant_id: int, job_kind: str
    ) -> ApplicationDecisionView:
        return ApplicationDecisionView(self, guild_id, message_id, applicant_id, job_kind)

    async def finalize_application_decision(
        self, interaction: discord.Interaction, *, accepted: bool
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        msg = interaction.message
        if guild is None or msg is None or not isinstance(interaction.user, discord.Member):
            await interaction.followup.send(
                embed=_e("𝘌𝘳𝘳𝘰𝘳", "Invalid interaction.", color=0xED4245), ephemeral=True
            )
            return

        mid = msg.id
        applicant_id: int | None = None
        job_kind: str | None = None

        async with self._decision_lock:
            cfg = merged_guild(guild.id)
            if not can_review_staff(interaction.user, cfg):
                await interaction.followup.send(
                    embed=_e("𝘗𝘦𝘳𝘮𝘪𝘴𝘴𝘪𝘰𝘯", "You cannot review this application.", color=0xED4245),
                    ephemeral=True,
                )
                return
            pr = list(cfg.get("pending_reviews", []))
            entry = next((p for p in pr if int(p.get("message_id", 0)) == mid), None)
            if entry is None:
                await interaction.followup.send(
                    embed=_e("𝘈𝘭𝘳𝘦𝘢𝘥𝘺 𝘥𝘰𝘯𝘦", "This application was already resolved.", color=0xF0B232),
                    ephemeral=True,
                )
                return
            applicant_id = int(entry["applicant_id"])
            job_kind = str(entry["job_kind"])
            new_pr = [p for p in pr if int(p.get("message_id", 0)) != mid]
            save_guild(guild.id, pending_reviews=new_pr)

        assert applicant_id is not None and job_kind is not None
        job_dm = JOB_DM_NAME.get(job_kind, job_kind.title())

        role_line_staff = ""
        applicant_member = guild.get_member(applicant_id)

        if accepted and applicant_member is not None:
            cfg_jobs = merged_guild(guild.id)
            job = _jobs_by_kind(cfg_jobs).get(job_kind)
            raw_rid = job.get("role_id") if job else None
            try:
                rid = int(raw_rid) if raw_rid is not None else None
            except (TypeError, ValueError):
                rid = None
            if rid is not None:
                role = guild.get_role(rid)
                me = guild.me
                if role is None:
                    role_line_staff = "The job role no longer exists on this server."
                elif me is None:
                    role_line_staff = "Bot member not available."
                elif not me.guild_permissions.manage_roles:
                    role_line_staff = "Bot needs **Manage Roles** to assign the job role."
                elif role.managed or role.is_bot_managed():
                    role_line_staff = "That role is **managed**; the bot cannot assign it."
                elif role >= me.top_role:
                    role_line_staff = "Move the bot's highest role **above** the job role in **Server settings → Roles**."
                elif role in applicant_member.roles:
                    role_line_staff = f"Applicant already has {role.mention}."
                else:
                    try:
                        await applicant_member.add_roles(role, reason="Staff application accepted")
                        role_line_staff = f"Assigned {role.mention} to the applicant."
                    except discord.Forbidden:
                        role_line_staff = "Could not assign the role (missing permission or hierarchy)."
                    except discord.HTTPException as e:
                        role_line_staff = f"Role assign failed: `{e}`"
        elif accepted and applicant_member is None:
            role_line_staff = "Applicant is not in the server; role was not assigned."

        try:
            member = guild.get_member(applicant_id)
            if member is not None:
                dm_ch = await member.create_dm()
            else:
                user = await self.bot.fetch_user(applicant_id)
                dm_ch = await user.create_dm()
            if accepted:
                dm_emb = _e(
                    "Application update",
                    f"**Good news** — your **{job_dm}** application was **accepted**.\n\nThank you for applying!",
                    color=COLOR_ANSWER_EMBED,
                )
            else:
                dm_emb = _e(
                    "Application update",
                    f"Thanks for your time. Your **{job_dm}** application was **not accepted** this round.",
                    color=0xED4245,
                )
            await dm_ch.send(embed=dm_emb)
        except discord.Forbidden:
            LOG.warning("Could not DM applicant %s for decision", applicant_id)
        except discord.HTTPException:
            LOG.exception("DM failed for applicant %s", applicant_id)

        try:
            if msg.embeds:
                new_emb = discord.Embed.from_dict(msg.embeds[0].to_dict())
            else:
                new_emb = _e("Application", "_Original embed missing._", color=COLOR_ANSWER_EMBED)
            new_emb.add_field(
                name="Staff decision",
                value=f"**{'Accepted' if accepted else 'Rejected'}** by {interaction.user.mention}",
                inline=False,
            )
            await msg.edit(embed=new_emb, view=None)
        except (discord.HTTPException, discord.Forbidden, discord.NotFound) as e:
            LOG.warning("Could not edit application message %s: %s", mid, e)

        staff_lines = ["Decision saved. The applicant was DM’d when their DMs allow it."]
        if accepted and role_line_staff:
            staff_lines.append(role_line_staff)
        await interaction.followup.send(
            embed=_e("𝘙𝘦𝘤𝘰𝘳𝘥𝘦𝘥", "\n".join(staff_lines), color=0x57F287),
            ephemeral=True,
        )

    async def reset_applications_settings(self, guild: discord.Guild) -> str:
        """Clear all stored application settings for this guild; try to remove the old public message."""
        cfg = merged_guild(guild.id)
        mid = cfg.get("public_message_id")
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
                    LOG.warning("Could not delete old applications message %s", mid)

        save_guild(
            guild.id,
            post_channel_id=None,
            answers_channel_id=None,
            public_message_id=None,
            staff_review_role_ids=[],
            pending_reviews=[],
            jobs=[],
        )
        parts = [
            "Cleared **public channel**, **answers channel**, **staff review roles**, **jobs**, and **pending decisions**.",
        ]
        if deleted:
            parts.append("Removed the previous **public applications** message.")
        return " ".join(parts)

    async def _register_persistent_views(self) -> None:
        # Public "Apply" embed: only needs message_id + matching custom_ids. Do not require guild
        # cache here — cog_load often runs before guilds are available, which used to skip
        # registration entirely.
        for gid_str, raw in _load_all().items():
            try:
                gid = int(gid_str)
            except ValueError:
                continue
            cfg = merged_guild(gid)
            mid = cfg.get("public_message_id")
            if not mid:
                continue
            view = build_public_apply_view(self, gid, cfg)
            if len(view.children) == 0:
                continue
            try:
                self.bot.add_view(view, message_id=int(mid))
            except Exception:
                LOG.exception("add_view failed for guild %s message %s", gid, mid)

        for gid_str, raw in _load_all().items():
            try:
                gid = int(gid_str)
            except ValueError:
                continue
            cfg = merged_guild(gid)
            ans_id = cfg.get("answers_channel_id")
            if not ans_id:
                continue
            ans_ch = self.bot.get_channel(int(ans_id))
            if not isinstance(ans_ch, discord.TextChannel):
                continue
            pr_in = list(cfg.get("pending_reviews", []))
            pr_kept: list[dict[str, Any]] = []
            for p in pr_in:
                try:
                    mid = int(p["message_id"])
                    aid = int(p["applicant_id"])
                    jk = str(p["job_kind"])
                except (KeyError, TypeError, ValueError):
                    continue
                try:
                    await ans_ch.fetch_message(mid)
                except discord.NotFound:
                    continue
                except (discord.Forbidden, discord.HTTPException):
                    pr_kept.append({"message_id": mid, "applicant_id": aid, "job_kind": jk})
                    continue
                pr_kept.append({"message_id": mid, "applicant_id": aid, "job_kind": jk})
                dv = self._build_decision_view(gid, mid, aid, jk)
                try:
                    self.bot.add_view(dv, message_id=mid)
                except Exception:
                    LOG.exception("add_view decision failed guild %s msg %s", gid, mid)
            if len(pr_kept) != len(pr_in):
                save_guild(gid, pending_reviews=pr_kept)

    async def publish_public_embed(self, guild: discord.Guild) -> Optional[str]:
        """Returns error string or None on success."""
        cfg = merged_guild(guild.id)
        post_id = cfg.get("post_channel_id")
        if not post_id:
            return "Set the **public applications** channel first (dropdown above)."
        if not _any_job_ready(cfg):
            return "Configure at least one **job** (role + questions) before publishing."
        channel = guild.get_channel(int(post_id))
        if not isinstance(channel, discord.TextChannel):
            return "Public applications channel is invalid or missing."
        me = guild.me
        if not me:
            return "Bot not ready."
        perms = channel.permissions_for(me)
        if not (perms.send_messages and perms.embed_links):
            return "I need **Send Messages** and **Embed Links** in the applications channel."

        embed = staff_public_embed(guild, cfg)
        view = build_public_apply_view(self, guild.id, cfg)
        old_id = cfg.get("public_message_id")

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
            return f"Could not send: `{e}`"

        save_guild(guild.id, public_message_id=msg.id)
        self.bot.add_view(view, message_id=msg.id)
        return None

    @commands.command(name="applications")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def applications_cmd(self, ctx: commands.Context) -> None:
        assert ctx.guild is not None
        cfg = merged_guild(ctx.guild.id)
        emb = _admin_main_embed(ctx.guild, cfg)
        view = ApplicationsMainView(self, ctx.guild.id, ctx.author.id)
        await ctx.send(embed=emb, view=view)

    async def handle_apply_click(self, interaction: discord.Interaction, guild_id: int, kind: str) -> None:
        if interaction.guild is None or interaction.guild.id != guild_id:
            await interaction.response.send_message(
                embed=_e("𝘌𝘳𝘳𝘰𝘳", "This button is not valid here.", color=0xED4245),
                ephemeral=True,
            )
            return
        guild = interaction.guild
        member = interaction.user
        if not isinstance(member, discord.Member):
            return
        cfg = merged_guild(guild_id)
        jobs = _jobs_by_kind(cfg)
        job = jobs.get(kind)
        if not _job_ready(job):
            await interaction.response.send_message(
                embed=_e("𝘜𝘯𝘢𝘷𝘢𝘪𝘭𝘢𝘣𝘭𝘦", "This application type is not open.", color=0xED4245),
                ephemeral=True,
            )
            return
        questions = list(job.get("questions") or [])
        if interaction.user.id in self._sessions:
            await interaction.response.send_message(
                embed=_e("𝘈𝘭𝘳𝘦𝘢𝘥𝘺 𝘪𝘯 𝘱𝘳𝘰𝘨𝘳𝘦𝘴𝘴", "You already have an application in progress. Finish it in DMs or wait.", color=0xED4245),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            embed=_e(
                "𝘋𝘔𝘴",
                "Check your **DMs** from this bot. If nothing arrives, enable **Allow DMs** from server members in Privacy & Safety.",
                color=0x57F287,
            ),
            ephemeral=True,
        )

        try:
            dm = await member.create_dm()
        except discord.HTTPException:
            return

        async with self._session_lock:
            if member.id in self._sessions:
                return
            self._sessions[member.id] = AppSession(
                guild_id=guild_id,
                job_kind=kind,
                questions=[str(q) for q in questions],
            )

        first = questions[0]
        try:
            await dm.send(
                embed=_e(
                    f"Application — {JOB_LABELS.get(kind, kind)}",
                    f"**Question 1 of {len(questions)}**\n\n{first}\n\nReply with your answer. Type `cancel` to abort.",
                    color=0x5865F2,
                )
            )
        except discord.Forbidden:
            async with self._session_lock:
                self._sessions.pop(member.id, None)
            try:
                await interaction.followup.send(
                    embed=_e(
                        "𝘋𝘔𝘴 𝘣𝘭𝘰𝘤𝘬𝘦𝘥",
                        "I could not DM you. Enable messages from server members for this server.",
                        color=0xED4245,
                    ),
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is not None:
            return
        session = self._sessions.get(message.author.id)
        if session is None:
            return
        if not message.content or not message.content.strip():
            return
        text = message.content.strip()
        if text.lower() == "cancel":
            async with self._session_lock:
                self._sessions.pop(message.author.id, None)
            await message.channel.send(
                embed=_e("𝘊𝘢𝘯𝘤𝘦𝘭𝘭𝘦𝘥", "Application cancelled.", color=0xED4245)
            )
            return

        guild = self.bot.get_guild(session.guild_id)
        if guild is None:
            async with self._session_lock:
                self._sessions.pop(message.author.id, None)
            await message.channel.send(
                embed=_e("𝘌𝘳𝘳𝘰𝘳", "Server no longer available. Session closed.", color=0xED4245)
            )
            return

        member = guild.get_member(message.author.id)
        if member is None:
            async with self._session_lock:
                self._sessions.pop(message.author.id, None)
            await message.channel.send(
                embed=_e("𝘌𝘳𝘳𝘰𝘳", "You must stay in the server to continue.", color=0xED4245)
            )
            return

        session.answers.append(text[:2000])
        session.step += 1
        session.last_touch = time.monotonic()

        if session.step >= len(session.questions):
            qa = list(zip(session.questions, session.answers))
            async with self._session_lock:
                self._sessions.pop(message.author.id, None)

            cfg = merged_guild(guild.id)
            ans_ch_id = cfg.get("answers_channel_id")
            ans_ch = guild.get_channel(int(ans_ch_id)) if ans_ch_id else None
            emb_done = _e(
                "𝘛𝘩𝘢𝘯𝘬 𝘺𝘰𝘶",
                "Your answers were submitted. Staff will review your application.",
                color=0x57F287,
            )
            await message.channel.send(embed=emb_done)

            if isinstance(ans_ch, discord.TextChannel) and guild.me:
                perms = ans_ch.permissions_for(guild.me)
                if perms.send_messages and perms.embed_links:
                    out = _answers_embed(guild, member, session.job_kind, qa)
                    try:
                        msg = await ans_ch.send(embed=out)
                        view = self._build_decision_view(guild.id, msg.id, member.id, session.job_kind)
                        await msg.edit(embed=out, view=view)
                        pr = list(merged_guild(guild.id).get("pending_reviews", []))
                        pr.append(
                            {
                                "message_id": msg.id,
                                "applicant_id": member.id,
                                "job_kind": session.job_kind,
                            }
                        )
                        save_guild(guild.id, pending_reviews=pr)
                        self.bot.add_view(view, message_id=msg.id)
                    except discord.HTTPException:
                        LOG.exception("Failed to post application answers")
                else:
                    LOG.warning("Missing perms to post answers in channel %s", ans_ch_id)
            return

        nxt = session.questions[session.step]
        idx = session.step + 1
        tot = len(session.questions)
        await message.channel.send(
            embed=_e(
                f"Application — {JOB_LABELS.get(session.job_kind, session.job_kind)}",
                f"**Question {idx} of {tot}**\n\n{nxt}\n\nReply with your answer. Type `cancel` to abort.",
                color=0x5865F2,
            )
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ApplicationsCog(bot))
