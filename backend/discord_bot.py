"""
AI Assignment Maker — Full Interactive Discord Bot.

Connects directly to the AI Assignment Maker LangGraph + Verifier + HEC Export engine.
Features:
  - Auto-creates 5 dedicated channels under "AI Assignment Maker":
      #assignments-drop   : Upload PDF/DOCX/image or paste text -> auto-analyze -> interactive
                            verification buttons/dropdowns/modals -> clean DOCX + PDF output.
      #student-profiles   : Create & manage multiple student profiles + upload university logos.
      #courses-info       : Save courses (Course Code, Subject, Submitted To, Citation Style).
      #bot-settings       : Full app controls (Gemini model, Humanize, Template, Cover/TOC/Pages, Test API).
      #assignment-history : Clean log of all completed exports.
  - Shares SQLite DB (backend/data/app.db) & assets seamlessly with the Web App.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

# Ensure backend/ is importable whether run from repo root or backend/
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(HERE), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
load_dotenv(HERE / ".env")

import discord
from discord import app_commands
from discord.ext import commands

from app import db, export, extract, llm, workflow

db.init()

CATEGORY_NAME = "AI Assignment Maker"
PUBLIC_CATEGORY_NAME = "AI Assignment by Ehtisham"
CH_DROP = "assignments-drop"
CH_PROFILES = "student-profiles"
CH_STUDENT_INFO = "student-info"
CH_UNI_INFO = "university-info"
CH_COURSES = "courses-info"
CH_SETTINGS = "bot-settings"
CH_HISTORY = "assignment-history"

DEV_CREDIT_TEXT = "Developed by Ehtisham Tahir · GitHub: @1ehtishamtahir"
DEV_CREDIT_MD = "Developed by **Ehtisham Tahir** · GitHub: [@1ehtishamtahir](https://github.com/1ehtishamtahir)"


def _is_primary_guild(guild_id: int | None) -> bool:
    return guild_id is None or str(guild_id) == str(db.PRIMARY_GUILD_ID)


def _is_guild_admin(inter: discord.Interaction) -> bool:
    if _is_primary_guild(inter.guild_id):
        return True
    perms = getattr(inter.user, "guild_permissions", None)
    return bool(perms and perms.administrator)

TEMPLATES = [
    ("hec_standard", "HEC Standard"),
    ("clean_academic", "Clean Academic"),
    ("simple_university", "Simple University"),
    ("custom", "Custom Format"),
]
MODES = ["auto", "solve", "rewrite", "improve"]
MODELS = [
    ("gemini-3.8-flash", "Gemini 3.8 Flash (Latest)"),
    ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite (Ultra-Fast)"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite (Fast)"),
    ("gemini-4-neon", "Gemini 4 Neon (Frontier)"),
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen"),
    ("gemini-3.7-flash", "Gemini 3.7 Flash"),
]


def _lms_filename(proj: dict[str, Any], cfg: dict[str, Any], fmt: str) -> str:
    parts = [
        str(cfg.get("course_code") or "").strip(),
        str(cfg.get("title") or proj.get("title") or "assignment").strip(),
        str(cfg.get("student_id") or "").strip(),
    ]
    raw = "_".join(p for p in parts if p)
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in " -_")[:75].strip().replace(" ", "_") or "assignment"
    return f"{safe}.{fmt}"


def _sync_create_and_analyze(
    filename: str | None,
    file_bytes: bytes | None,
    text_prompt: str,
) -> dict[str, Any]:
    """Create project, extract uploaded file (if any), and run Gemini multimodal analysis."""
    settings = db.get_public_settings()
    profile = db.get_default_profile()
    student = {
        **(settings.get("default_student_details") or {}),
        **(
            {
                "institution": profile["institution"],
                "department": profile["department"],
                "student_name": profile["student_name"],
                "student_id": profile["student_id"],
                "section": profile["section"],
                "semester": profile["semester"],
                "logo_filename": profile["logo_filename"],
            }
            if profile
            else {}
        ),
    }
    fmt = settings.get("formatting_preferences") or {}
    doc_settings = {
        **export.DEFAULTS,
        **student,
        **fmt,
        "template": settings.get("default_template") or "hec_standard",
    }

    ts = db.now()
    title = Path(filename).stem.replace("_", " ").strip() if filename else "Untitled assignment"
    pid = db.run(
        "INSERT INTO assignment_projects(title, subject, doc_settings_json, created_at, updated_at) VALUES(?,?,?,?,?)",
        (title, "", json.dumps(doc_settings), ts, ts),
    )

    if filename and file_bytes:
        kind = extract.validate_upload(filename, file_bytes)
        ext = Path(filename).suffix.lower()
        fpath = db.active_uploads_dir() / f"{pid}_{uuid.uuid4().hex}{ext}"
        fpath.write_bytes(file_bytes)
        db.run(
            "INSERT INTO uploaded_files(project_id, original_filename, file_type, file_size, storage_path, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (pid, Path(filename).name, kind, len(file_bytes), str(fpath), ts),
        )
        workflow.run_extract_pipeline(pid)

    if text_prompt.strip():
        cur_p = db.q("SELECT extracted_text FROM assignment_projects WHERE id=?", (pid,), one=True)
        merged = "\n\n".join(x for x in [cur_p["extracted_text"] if cur_p else "", text_prompt.strip()] if x)
        db.run("UPDATE assignment_projects SET extracted_text=?, updated_at=? WHERE id=?", (merged, db.now(), pid))

    workflow.run_analyze_pipeline(pid)

    # Auto-match detected course against saved #courses-info entries!
    brief_row = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    if brief_row:
        fmt_b = db.jload(brief_row["formatting_requirements_json"], {})
        meta = fmt_b.get("metadata") or {}
        matched = db.match_saved_course(meta.get("course_code", ""), brief_row["subject"])
        if matched:
            if not meta.get("course_code") and matched["course_code"]:
                meta["course_code"] = matched["course_code"]
            if not meta.get("instructor") and matched["instructor"]:
                meta["instructor"] = matched["instructor"]
            if not fmt_b.get("citation_style") and matched["citation_style"]:
                fmt_b["citation_style"] = matched["citation_style"]
            fmt_b["metadata"] = meta
            db.run(
                "UPDATE assignment_briefs SET subject=?, formatting_requirements_json=? WHERE project_id=?",
                (brief_row["subject"] or matched["course_name"], json.dumps(fmt_b), pid),
            )
            proj_row = db.q("SELECT doc_settings_json FROM assignment_projects WHERE id=?", (pid,), one=True)
            ds = db.jload(proj_row["doc_settings_json"], {})
            if matched["course_code"]:
                ds["course_code"] = ds.get("course_code") or matched["course_code"]
            if matched["course_name"]:
                ds["course"] = ds.get("course") or matched["course_name"]
            if matched["instructor"]:
                ds["instructor"] = ds.get("instructor") or matched["instructor"]
            if matched["citation_style"]:
                ds["citation_style"] = ds.get("citation_style") or matched["citation_style"]
            db.run("UPDATE assignment_projects SET doc_settings_json=? WHERE id=?", (json.dumps(ds), pid))

    return _load_project_bundle(pid)


def _load_project_bundle(pid: int) -> dict[str, Any]:
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    b = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    fmt = db.jload(b["formatting_requirements_json"], {}) if b else {}
    meta = fmt.get("metadata") or {}
    brief = {
        "title": b["title"] if b else proj["title"],
        "subject": b["subject"] if b else proj["subject"],
        "course_code": meta.get("course_code") or "",
        "section": meta.get("section") or "",
        "semester": meta.get("semester") or "",
        "instructor": meta.get("instructor") or "",
        "institution": meta.get("institution") or "",
        "department": meta.get("department") or "",
        "submission_date": meta.get("submission_date") or "",
        "citation_style": fmt.get("citation_style") or "",
        "word_limit": fmt.get("word_limit"),
        "questions": db.jload(b["questions_json"], []) if b else [],
        "instructions": db.jload(b["instructions_json"], []) if b else [],
        "recommended_mode": b["recommended_mode"] if b else "solve",
        "deliverable_type": meta.get("deliverable_type") or "mixed",
        "humanize": bool(b["humanize"]) if b else False,
        "ai_summary": meta.get("ai_summary") or "",
        "analysis_source": meta.get("analysis_source") or "heuristic",
        "analysis_model": meta.get("analysis_model") or "",
    }
    return {
        "project": proj,
        "brief": brief,
        "doc_settings": db.jload(proj["doc_settings_json"], {}),
        "sections": db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,)),
    }


def _sync_confirm_generate_export(
    pid: int,
    brief_overrides: dict[str, Any],
    profile_id: int | None,
    mode: str,
    humanize: bool,
    template: str,
    force_regenerate: bool = False,
) -> dict[str, Any]:
    """Confirm brief, apply selected student profile & template, run verified LangGraph generation, and export DOCX+PDF."""
    bundle = _load_project_bundle(pid)
    b = {**bundle["brief"], **brief_overrides}
    cfg = {**bundle["doc_settings"], "template": template}

    if template == "hec_standard":
        cfg.update({
            "font": "Times New Roman",
            "font_size": 12,
            "heading_style": "hec",
            "alignment": "justify",
            "text_color": "black",
            "line_spacing": 1.5,
            "margin_cm": 2.54,
            "center_tables": True,
            "center_images": True,
        })

    if profile_id is not None:
        prof = db.get_profile(profile_id)
        if prof:
            default_logo = (db.get_public_settings().get("default_student_details") or {}).get("logo_filename", "")
            cfg.update({
                "student_name": prof["student_name"],
                "student_id": prof["student_id"],
                "institution": prof["institution"] or b.get("institution") or cfg.get("institution", ""),
                "department": prof["department"] or b.get("department") or cfg.get("department", ""),
                "section": b.get("section") or prof["section"] or cfg.get("section", ""),
                "semester": b.get("semester") or prof["semester"] or cfg.get("semester", ""),
                "logo_filename": prof["logo_filename"] or cfg.get("logo_filename") or default_logo,
            })

    for src_k, dst_k in (
        ("course_code", "course_code"),
        ("subject", "course"),
        ("instructor", "instructor"),
        ("submission_date", "date"),
        ("citation_style", "citation_style"),
        ("title", "title"),
    ):
        if b.get(src_k):
            cfg[dst_k] = b[src_k]

    # Persist confirmed brief & create sections
    ts = db.now()
    b_row = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    fmt_req = db.jload(b_row["formatting_requirements_json"], {}) if b_row else {}
    meta = fmt_req.get("metadata") or {}
    for k in ("course_code", "section", "semester", "instructor", "institution", "department", "submission_date"):
        if b.get(k) is not None:
            meta[k] = b[k]
    fmt_req["metadata"] = meta
    if b.get("citation_style"):
        fmt_req["citation_style"] = b["citation_style"]

    db.run(
        "UPDATE assignment_briefs SET title=?, subject=?, formatting_requirements_json=?, humanize=?, confirmed_by_user=1, updated_at=? WHERE project_id=?",
        (b["title"], b["subject"], json.dumps(fmt_req), 1 if humanize else 0, ts, pid),
    )
    db.run(
        "UPDATE assignment_projects SET title=?, subject=?, generation_mode=?, doc_settings_json=?, status='confirmed', job_status='running', updated_at=? WHERE id=?",
        (b["title"], b["subject"], mode, json.dumps(cfg), ts, pid),
    )

    # Create sections if not yet created
    existing_secs = db.q("SELECT * FROM assignment_sections WHERE project_id=?", (pid,))
    if not existing_secs:
        import re
        for idx, q_item in enumerate(b["questions"]):
            qnum = str(q_item.get("number") or idx + 1).strip()
            qtext = str(q_item.get("text") or "").strip()
            first = (qtext.splitlines()[0] if qtext else "").strip()
            tp = re.sub(r"\(\s*\d+(?:\s*\+\s*\d+)?\s*marks?\s*\)", "", first, flags=re.I).strip()
            tp = re.split(r"[.?!]\s+", tp, maxsplit=1)[0].strip(" —–-:")
            heading = (
                f"Question {qnum}: {tp}"
                if 4 <= len(tp) <= 68 and not re.match(r"^(?:explain|compare|describe|discuss|calculate|write|run|find|define)\b", tp, re.I)
                else f"Question {qnum}"
            )
            db.run(
                "INSERT INTO assignment_sections(project_id, ord, question_number, heading, source_text, status, updated_at) "
                "VALUES(?,?,?,?,?,'pending',?)",
                (pid, idx, qnum, heading, qtext, ts),
            )

    # Run verified LangGraph generation (parallel + Python math verifier + QA retry + optional humanize)
    workflow.run_generate_pipeline(pid, force=force_regenerate)

    # Export DOCX + PDF via LangGraph export pipeline
    workflow.run_export_pipeline(pid, ["docx", "pdf"])

    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    exports = db.q("SELECT * FROM document_exports WHERE project_id=? ORDER BY id DESC LIMIT 2", (pid,))
    qa = db.jload(proj["quality_report_json"], {})
    return {
        "project": proj,
        "cfg": cfg,
        "exports": exports,
        "qa": qa,
    }


def _sync_reexport_only(pid: int, cfg_patch: dict[str, Any] | None = None, run_humanize: bool = False) -> dict[str, Any]:
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    cfg = db.jload(proj["doc_settings_json"], {})
    if cfg_patch:
        cfg.update(cfg_patch)
        db.run("UPDATE assignment_projects SET doc_settings_json=?, updated_at=? WHERE id=?", (json.dumps(cfg), db.now(), pid))
    if run_humanize:
        for s in db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,)):
            txt = (s["edited_text"] or s["generated_text"] or "").strip()
            if txt:
                rewritten = workflow.humanize_text(txt)
                db.run("UPDATE assignment_sections SET edited_text=?, status='edited', updated_at=? WHERE id=?", (rewritten, db.now(), s["id"]))
        workflow.run_document_quality_check(pid)
    workflow.run_export_pipeline(pid, ["docx", "pdf"])
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    exports = db.q("SELECT * FROM document_exports WHERE project_id=? ORDER BY id DESC LIMIT 2", (pid,))
    return {"project": proj, "cfg": cfg, "exports": exports, "qa": db.jload(proj["quality_report_json"], {})}


# ---------------------------------------------------------------------------
# Discord Modals
# ---------------------------------------------------------------------------

async def _safe_report_error(interaction: discord.Interaction, label: str, error: Exception) -> None:
    print(f"[Discord Bot] {label}: {error}", file=sys.stderr, flush=True)
    msg = f"{label}: `{error}`"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass


class EditDetailsModal(discord.ui.Modal, title="Verify / Edit Assignment Details"):
    def __init__(self, view: "AssignmentConfirmView"):
        super().__init__()
        self.parent_view = view
        b = view.brief
        self.m_title = discord.ui.TextInput(label="Assignment Title", default=b.get("title", "")[:100], required=True)
        self.m_code = discord.ui.TextInput(label="Course Code (e.g. CSAL3242)", default=b.get("course_code", "")[:40], required=False)
        self.m_subject = discord.ui.TextInput(label="Course / Subject Name", default=b.get("subject", "")[:90], required=False)
        self.m_section = discord.ui.TextInput(label="Section / Class (e.g. ADPCS-3)", default=b.get("section", "")[:50], required=False)
        self.m_instructor = discord.ui.TextInput(label="Submitted To (Instructor)", default=b.get("instructor", "")[:80], required=False)
        for item in (self.m_title, self.m_code, self.m_subject, self.m_section, self.m_instructor):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        self.parent_view.brief["title"] = self.m_title.value.strip()
        self.parent_view.brief["course_code"] = self.m_code.value.strip().upper()
        self.parent_view.brief["subject"] = self.m_subject.value.strip()
        self.parent_view.brief["section"] = self.m_section.value.strip()
        self.parent_view.brief["instructor"] = self.m_instructor.value.strip()
        em = await asyncio.to_thread(self.parent_view.build_embed)
        await interaction.edit_original_response(embed=em, view=self.parent_view)


class AddProfileModal(discord.ui.Modal, title="Create Student Profile"):
    def __init__(self, refresh_callback=None, guild_id: int | None = None, defaults: dict[str, Any] | None = None):
        super().__init__()
        self.refresh_callback = refresh_callback
        self.guild_id = guild_id
        # Zero blocking DB I/O before send_modal so Discord's strict 3s timeout is never breached!
        defaults = defaults or {}
        self.p_name = discord.ui.TextInput(
            label="Submitted By (Student Full Name)",
            placeholder="e.g. Muhammad Ehtisham Tahir",
            required=True,
            max_length=100,
        )
        self.p_roll = discord.ui.TextInput(
            label="Roll No. / Registration No.",
            placeholder="e.g. S3F25UASCS006",
            required=True,
            max_length=60,
        )
        self.p_section = discord.ui.TextInput(
            label="Section | Semester (use | to separate)",
            placeholder="e.g. ADPCS-3 | Fall 2025",
            default=(
                f"{defaults.get('section', '')} | {defaults.get('semester', '')}".strip(" |")
                if (defaults.get("section") or defaults.get("semester"))
                else ""
            )[:80],
            required=False,
            max_length=80,
        )
        self.p_uni = discord.ui.TextInput(
            label="University / Institution Name",
            placeholder="e.g. University of Central Punjab",
            default=str(defaults.get("institution") or "")[:100],
            required=False,
            max_length=100,
        )
        self.p_dept = discord.ui.TextInput(
            label="Department / Faculty",
            placeholder="e.g. Computer Science",
            default=str(defaults.get("department") or "")[:100],
            required=False,
            max_length=100,
        )
        for item in (self.p_name, self.p_roll, self.p_section, self.p_uni, self.p_dept):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=(self.refresh_callback is None))
        gid = interaction.guild_id or self.guild_id

        def _create():
            with db.guild_context(gid):
                sec_raw = self.p_section.value.strip()
                section, semester = (sec_raw.split("|", 1) + [""])[:2] if "|" in sec_raw else (sec_raw, "")
                label = f"{self.p_name.value.strip()} ({self.p_roll.value.strip()})"
                default_logo = (db.get_public_settings().get("default_student_details") or {}).get("logo_filename", "")
                return db.create_profile(
                    label=label,
                    student_name=self.p_name.value.strip(),
                    student_id=self.p_roll.value.strip(),
                    section=section.strip(),
                    semester=semester.strip(),
                    institution=self.p_uni.value.strip(),
                    department=self.p_dept.value.strip(),
                    logo_filename=default_logo,
                )

        prof = await asyncio.to_thread(_create)
        if self.refresh_callback:
            await self.refresh_callback(interaction, prof["id"])
        else:
            await interaction.followup.send(
                f"Saved student profile **{prof['label']}** (`#{prof['id']}`). Use `/logo` or drop a logo in `#{CH_PROFILES}` to customize its logo.",
                ephemeral=True,
            )


class EditProfileModal(discord.ui.Modal, title="Edit Student Profile"):
    def __init__(self, prof: dict[str, Any], refresh_callback=None, guild_id: int | None = None):
        super().__init__()
        self.prof_id = int(prof["id"])
        self.refresh_callback = refresh_callback
        self.guild_id = guild_id
        sec_sem = f"{prof.get('section', '')} | {prof.get('semester', '')}".strip(" |")
        self.p_name = discord.ui.TextInput(
            label="Submitted By (Student Full Name)",
            default=str(prof.get("student_name") or "")[:100],
            required=True,
            max_length=100,
        )
        self.p_roll = discord.ui.TextInput(
            label="Roll No. / Registration No.",
            default=str(prof.get("student_id") or "")[:60],
            required=True,
            max_length=60,
        )
        self.p_section = discord.ui.TextInput(
            label="Section | Semester (use | to separate)",
            default=sec_sem[:80],
            required=False,
            max_length=80,
        )
        self.p_uni = discord.ui.TextInput(
            label="University / Institution Name",
            default=str(prof.get("institution") or "")[:100],
            required=False,
            max_length=100,
        )
        self.p_dept = discord.ui.TextInput(
            label="Department / Faculty",
            default=str(prof.get("department") or "")[:100],
            required=False,
            max_length=100,
        )
        for item in (self.p_name, self.p_roll, self.p_section, self.p_uni, self.p_dept):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=(self.refresh_callback is None))
        gid = interaction.guild_id or self.guild_id
        label = f"{self.p_name.value.strip()} ({self.p_roll.value.strip()})"

        def _update():
            with db.guild_context(gid):
                sec_raw = self.p_section.value.strip()
                section, semester = (sec_raw.split("|", 1) + [""])[:2] if "|" in sec_raw else (sec_raw, "")
                return db.update_profile(
                    self.prof_id,
                    {
                        "label": label,
                        "student_name": self.p_name.value.strip(),
                        "student_id": self.p_roll.value.strip(),
                        "section": section.strip(),
                        "semester": semester.strip(),
                        "institution": self.p_uni.value.strip(),
                        "department": self.p_dept.value.strip(),
                    },
                )

        prof = await asyncio.to_thread(_update)
        if self.refresh_callback:
            await self.refresh_callback(interaction, self.prof_id)
        else:
            await interaction.followup.send(
                f"Updated student profile **{prof['label'] if prof else label}**.",
                ephemeral=True,
            )


class AddCourseModal(discord.ui.Modal, title="Add Saved Course"):
    c_code = discord.ui.TextInput(label="Course Code", placeholder="e.g. CSAL3242", required=True)
    c_name = discord.ui.TextInput(label="Course / Subject Name", placeholder="e.g. Artificial Intelligence", required=True)
    c_inst = discord.ui.TextInput(label="Submitted To (Instructor)", placeholder="e.g. Sir Tanveer Ahmed", required=False)
    c_cite = discord.ui.TextInput(label="Default Citation Style", default="APA", required=False)

    def __init__(self, refresh_callback=None, guild_id: int | None = None):
        super().__init__()
        self.refresh_callback = refresh_callback
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=(self.refresh_callback is None))
        gid = interaction.guild_id or self.guild_id

        def _create_c():
            with db.guild_context(gid):
                return db.create_course(
                    self.c_code.value.strip(),
                    self.c_name.value.strip(),
                    self.c_inst.value.strip(),
                    self.c_cite.value.strip() or "APA",
                )

        c = await asyncio.to_thread(_create_c)
        if self.refresh_callback:
            await self.refresh_callback(interaction)
        else:
            await interaction.followup.send(
                f"Saved course **{c['course_code']} — {c['course_name']}** (Instructor: {c['instructor'] or '—'}).",
                ephemeral=True,
            )


class EditUniversityModal(discord.ui.Modal, title="Set University Info"):
    def __init__(self, refresh_callback=None, guild_id: int | None = None, defaults: dict[str, Any] | None = None):
        super().__init__()
        self.refresh_callback = refresh_callback
        self.guild_id = guild_id
        defaults = defaults or {}
        self.u_name = discord.ui.TextInput(
            label="University / Institution Name",
            placeholder="e.g. University of Central Punjab",
            default=str(defaults.get("institution") or "")[:100],
            required=True,
            max_length=100,
        )
        self.u_dept = discord.ui.TextInput(
            label="Department / Faculty",
            placeholder="e.g. Faculty of Information Technology & CS",
            default=str(defaults.get("department") or "")[:100],
            required=False,
            max_length=100,
        )
        self.u_sec = discord.ui.TextInput(
            label="Default Section / Class (optional)",
            placeholder="e.g. BSCS-5A or ADPCS-3",
            default=str(defaults.get("section") or "")[:50],
            required=False,
            max_length=50,
        )
        self.u_sem = discord.ui.TextInput(
            label="Default Semester (optional)",
            placeholder="e.g. Fall 2026",
            default=str(defaults.get("semester") or "")[:50],
            required=False,
            max_length=50,
        )
        self.u_sync = discord.ui.TextInput(
            label="Apply to all student profiles? (yes/no)",
            default="yes",
            required=False,
            max_length=10,
        )
        for item in (self.u_name, self.u_dept, self.u_sec, self.u_sem, self.u_sync):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=(self.refresh_callback is None))
        gid = interaction.guild_id or self.guild_id
        inst = self.u_name.value.strip()
        dept = self.u_dept.value.strip()
        sec = self.u_sec.value.strip()
        sem = self.u_sem.value.strip()
        apply_all = (self.u_sync.value or "yes").strip().lower() not in ("no", "n", "false", "0")

        def _save():
            with db.guild_context(gid):
                patch_details: dict[str, Any] = {"institution": inst, "department": dept}
                if sec:
                    patch_details["section"] = sec
                if sem:
                    patch_details["semester"] = sem
                db.update_settings({"default_student_details": patch_details})
                synced = 0
                if apply_all:
                    for p in db.list_profiles():
                        p_patch: dict[str, Any] = {"institution": inst}
                        if dept:
                            p_patch["department"] = dept
                        if sec and not p.get("section"):
                            p_patch["section"] = sec
                        if sem and not p.get("semester"):
                            p_patch["semester"] = sem
                        db.update_profile(p["id"], p_patch)
                        synced += 1
                return synced

        synced_count = await asyncio.to_thread(_save)
        note = f"Saved University Info: **{inst}**" + (f" ({dept})" if dept else "")
        if synced_count:
            note += f" · synced to {synced_count} student profile(s)."
        if self.refresh_callback:
            await self.refresh_callback(interaction, note)
        else:
            await interaction.followup.send(note, ephemeral=True)


# ---------------------------------------------------------------------------
# Assignment Interactive Verification & Output Views
# ---------------------------------------------------------------------------

class AssignmentConfirmView(discord.ui.View):
    def __init__(self, pid: int, bundle: dict[str, Any], guild_id: int | None = None):
        super().__init__(timeout=None)
        self.pid = pid
        self.guild_id = guild_id
        self.brief = dict(bundle["brief"])
        self.doc_settings = dict(bundle["doc_settings"])
        with db.guild_context(guild_id):
            settings = db.get_public_settings()
            self.mode = "auto"
            self.humanize = bool(self.brief.get("humanize") or settings.get("default_humanize"))
            self.template = self.doc_settings.get("template") or settings.get("default_template") or "hec_standard"

            default_prof = db.get_default_profile()
            profiles = db.list_profiles()
            self.profile_id: int | None = (
                default_prof["id"] if default_prof else (profiles[0]["id"] if profiles else None)
            )
            self._build_items()

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: Any) -> None:
        await _safe_report_error(interaction, "Assignment action error", error)

    def _missing_fields(self) -> list[str]:
        miss = []
        if not self.brief.get("course_code"):
            miss.append("Course Code")
        if not self.brief.get("subject"):
            miss.append("Course Name")
        if not self.brief.get("instructor"):
            miss.append("Submitted To")
        if not self.profile_id:
            miss.append("Student Profile")
        return miss

    def build_embed(self) -> discord.Embed:
        with db.guild_context(self.guild_id):
            miss = self._missing_fields()
            prof = db.get_profile(self.profile_id) if self.profile_id else None
            default_logo = (db.get_public_settings().get("default_student_details") or {}).get("logo_filename", "")
        color = discord.Color.orange() if miss else discord.Color.from_rgb(37, 78, 219)
        em = discord.Embed(
            title=f"Verify Assignment Details — {self.brief.get('title') or 'Untitled'}",
            description=(
                f"**Missing / Please Verify:** {', '.join(miss)}\nUse the dropdowns or **Edit Details** below, then click **Confirm & Generate**."
                if miss
                else "All details detected automatically. Confirm student profile & options, then click **Confirm & Generate**."
            ),
            color=color,
        )
        em.add_field(name="Course Code", value=self.brief.get("course_code") or "Not detected", inline=True)
        em.add_field(name="Course / Subject", value=self.brief.get("subject") or "Not detected", inline=True)
        em.add_field(name="Section", value=self.brief.get("section") or (prof["section"] if prof else "") or "Not detected", inline=True)
        em.add_field(name="Submitted To", value=self.brief.get("instructor") or "Not detected", inline=True)
        has_logo = bool((prof and prof.get("logo_filename")) or self.doc_settings.get("logo_filename") or default_logo)
        em.add_field(
            name="Submitted By (Profile)",
            value=f"{prof['student_name']} ({prof['student_id']})" if prof else "No profile — click + New Profile",
            inline=True,
        )
        em.add_field(
            name="Questions / Logo",
            value=f"{len(self.brief.get('questions') or [])} Q(s) · Logo: **{'Set' if has_logo else 'Not set (/logo)'}**",
            inline=True,
        )

        tpl_label = dict(TEMPLATES).get(self.template, self.template)
        deliv_label = (self.brief.get("deliverable_type") or "mixed").replace("_", " ").title()
        em.add_field(
            name="Generation Options",
            value=(
                f"Output: **{deliv_label}** · Mode: **{self.mode.upper()}** (AI rec: `{self.brief.get('recommended_mode','solve')}`) · "
                f"Template: **{tpl_label}** · Humanize: **{'ON' if self.humanize else 'OFF'}**"
            ),
            inline=False,
        )
        footer_parts = [DEV_CREDIT_TEXT]
        if self.brief.get("ai_summary"):
            footer_parts.insert(0, f"{self.brief.get('analysis_model') or 'AI'} · {self.brief['ai_summary'][:100]}")
        em.set_footer(text=" | ".join(footer_parts))
        return em

    def _build_items(self) -> None:
        self.clear_items()
        with db.guild_context(self.guild_id):
            profiles = db.list_profiles()
            courses = db.list_courses()

        # Row 0: Student Profile Selector
        if profiles:
            opts = [
                discord.SelectOption(
                    label=p["label"][:95],
                    value=str(p["id"]),
                    description=f"{p['institution'] or 'University'} · {p['section'] or 'No section'}"[:95],
                    default=(p["id"] == self.profile_id),
                )
                for p in profiles[:24]
            ]
            opts.append(discord.SelectOption(label="+ Create New Student Profile…", value="new"))
            sel = discord.ui.Select(placeholder="Select Student Profile (Submitted By)…", options=opts, row=0)

            async def _on_profile(inter: discord.Interaction):
                val = sel.values[0]
                if val == "new":
                    async def _after_new(m_inter: discord.Interaction, new_id: int):
                        self.profile_id = new_id
                        await asyncio.to_thread(self._build_items)
                        em = await asyncio.to_thread(self.build_embed)
                        await m_inter.edit_original_response(embed=em, view=self)
                    await inter.response.send_modal(AddProfileModal(refresh_callback=_after_new, guild_id=inter.guild_id or self.guild_id))
                    return
                await inter.response.defer()
                self.profile_id = int(val)
                await asyncio.to_thread(self._build_items)
                em = await asyncio.to_thread(self.build_embed)
                await inter.edit_original_response(embed=em, view=self)

            sel.callback = _on_profile
            self.add_item(sel)

        # Row 1: Saved Course Selector (if courses exist)
        if courses:
            c_opts = [
                discord.SelectOption(
                    label=f"{c['course_code']} — {c['course_name']}"[:95],
                    value=str(c["id"]),
                    description=f"Instructor: {c['instructor'] or '—'} · {c['citation_style']}"[:95],
                )
                for c in courses[:25]
            ]
            csel = discord.ui.Select(placeholder="Apply Saved Course (auto-fills code, name & instructor)…", options=c_opts, row=1)

            async def _on_course(inter: discord.Interaction):
                await inter.response.defer()
                cid = int(csel.values[0])

                def _apply_course():
                    with db.guild_context(inter.guild_id or self.guild_id):
                        match = next((x for x in db.list_courses() if x["id"] == cid), None)
                    if match:
                        self.brief["course_code"] = match["course_code"]
                        self.brief["subject"] = match["course_name"]
                        if match["instructor"]:
                            self.brief["instructor"] = match["instructor"]
                        if match["citation_style"]:
                            self.brief["citation_style"] = match["citation_style"]
                    self._build_items()
                    return self.build_embed()

                em = await asyncio.to_thread(_apply_course)
                await inter.edit_original_response(embed=em, view=self)

            csel.callback = _on_course
            self.add_item(csel)

        # Row 2: Action & Option Buttons
        miss = self._missing_fields()
        btn_edit = discord.ui.Button(
            label="Verify / Edit Details",
            style=discord.ButtonStyle.primary if miss else discord.ButtonStyle.secondary,
            row=2,
        )

        async def _edit(inter: discord.Interaction):
            await inter.response.send_modal(EditDetailsModal(self))

        btn_edit.callback = _edit
        self.add_item(btn_edit)

        if not profiles:
            btn_prof = discord.ui.Button(label="+ New Student Profile", style=discord.ButtonStyle.primary, row=2)

            async def _new_prof(inter: discord.Interaction):
                async def _after_new(m_inter: discord.Interaction, new_id: int):
                    self.profile_id = new_id
                    await asyncio.to_thread(self._build_items)
                    em = await asyncio.to_thread(self.build_embed)
                    await m_inter.edit_original_response(embed=em, view=self)
                await inter.response.send_modal(AddProfileModal(refresh_callback=_after_new, guild_id=inter.guild_id or self.guild_id))

            btn_prof.callback = _new_prof
            self.add_item(btn_prof)

        btn_mode = discord.ui.Button(label=f"Mode: {self.mode.capitalize()}", style=discord.ButtonStyle.secondary, row=2)

        async def _cycle_mode(inter: discord.Interaction):
            await inter.response.defer()
            self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)]
            await asyncio.to_thread(self._build_items)
            em = await asyncio.to_thread(self.build_embed)
            await inter.edit_original_response(embed=em, view=self)

        btn_mode.callback = _cycle_mode
        self.add_item(btn_mode)

        btn_hum = discord.ui.Button(
            label=f"Humanize: {'ON' if self.humanize else 'OFF'}",
            style=discord.ButtonStyle.success if self.humanize else discord.ButtonStyle.secondary,
            row=2,
        )

        async def _toggle_hum(inter: discord.Interaction):
            await inter.response.defer()
            self.humanize = not self.humanize
            await asyncio.to_thread(self._build_items)
            em = await asyncio.to_thread(self.build_embed)
            await inter.edit_original_response(embed=em, view=self)

        btn_hum.callback = _toggle_hum
        self.add_item(btn_hum)

        tpl_name = dict(TEMPLATES).get(self.template, "HEC Standard")
        btn_tpl = discord.ui.Button(label=f"Format: {tpl_name}", style=discord.ButtonStyle.secondary, row=3)

        async def _cycle_tpl(inter: discord.Interaction):
            await inter.response.defer()
            ids = [t[0] for t in TEMPLATES]
            self.template = ids[(ids.index(self.template) + 1) % len(ids)]
            await asyncio.to_thread(self._build_items)
            em = await asyncio.to_thread(self.build_embed)
            await inter.edit_original_response(embed=em, view=self)

        btn_tpl.callback = _cycle_tpl
        self.add_item(btn_tpl)

        btn_go = discord.ui.Button(label="Confirm & Generate (DOCX + PDF)", style=discord.ButtonStyle.success, row=3)

        async def _confirm_generate(inter: discord.Interaction):
            gid = inter.guild_id or self.guild_id
            for child in self.children:
                child.disabled = True  # type: ignore
            # Acknowledge immediately (<50ms) before any DB or LLM work!
            await inter.response.edit_message(
                content="Generating verified assignment (Schema/Math verification + AI Professor Critic loop + HEC DOCX/PDF export)…",
                view=self,
            )
            try:
                def _run_gen():
                    with db.guild_context(gid):
                        return _sync_confirm_generate_export(
                            self.pid,
                            self.brief,
                            self.profile_id,
                            self.mode,
                            self.humanize,
                            self.template,
                            False,
                        )
                res = await asyncio.to_thread(_run_gen)
                await _deliver_exports(inter.channel, inter.guild, res)
            except Exception as e:
                print(f"[Discord Bot] Generation failed for project #{self.pid}: {e}", file=sys.stderr, flush=True)
                try:
                    await inter.followup.send(f"Generation failed: `{e}`")
                except Exception:
                    if inter.channel:
                        await inter.channel.send(f"Generation failed: `{e}`")

        btn_go.callback = _confirm_generate
        self.add_item(btn_go)


def _sync_critic_improve_all(pid: int) -> dict[str, Any]:
    """Run AI Critic Rate & Improve loop on all sections below 9.0/10 and re-export DOCX + PDF."""
    for s in db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,)):
        if s.get("ai_score") is None or float(s["ai_score"]) < 9.0:
            workflow.improve_section_with_critic(pid, s["id"])
    return _sync_reexport_only(pid, None, False)


class PostExportButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"aam_post:(?P<action>critic|humanize|regen):(?P<pid>\d+)",
):
    """Persistent post-export action button that keeps working even after bot restarts."""

    _SPECS = {
        "critic": ("AI Rate & Improve Loop", discord.ButtonStyle.success),
        "humanize": ("Humanize & Re-Export", discord.ButtonStyle.primary),
        "regen": ("Regenerate All", discord.ButtonStyle.secondary),
    }

    def __init__(self, action: str, pid: int):
        label, style = self._SPECS[action]
        super().__init__(
            discord.ui.Button(
                label=label,
                style=style,
                custom_id=f"aam_post:{action}:{pid}",
            )
        )
        self.action = action
        self.pid = pid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match.group("action"), int(match.group("pid")))

    async def callback(self, inter: discord.Interaction):
        gid = inter.guild_id
        await inter.response.defer(thinking=True, ephemeral=True)
        try:
            if self.action == "critic":
                def _run():
                    with db.guild_context(gid):
                        return _sync_critic_improve_all(self.pid)
                note = "AI Critic graded & improved sections in loop:"
                done_msg = "Improved DOCX + PDF posted below."
            elif self.action == "humanize":
                def _run():
                    with db.guild_context(gid):
                        return _sync_reexport_only(self.pid, None, True)
                note = "Humanized (blader/humanizer) & re-exported:"
                done_msg = "Humanized DOCX + PDF posted below."
            else:
                def _run():
                    with db.guild_context(gid):
                        bundle = _load_project_bundle(self.pid)
                        return _sync_confirm_generate_export(
                            self.pid,
                            bundle["brief"],
                            None,
                            bundle["project"]["generation_mode"],
                            bundle["brief"]["humanize"],
                            bundle["doc_settings"].get("template") or "hec_standard",
                            True,
                        )
                note = "Regenerated & re-exported:"
                done_msg = "Regenerated DOCX + PDF posted below."

            res = await asyncio.to_thread(_run)
            await _deliver_exports(inter.channel, inter.guild, res, note=note)
            try:
                await inter.followup.send(done_msg, ephemeral=True)
            except Exception:
                pass
        except Exception as e:
            await _safe_report_error(inter, f"Post-export '{self.action}' failed", e)


class PostExportView(discord.ui.View):
    def __init__(self, pid: int, guild_id: int | None = None):
        super().__init__(timeout=None)
        self.pid = pid
        self.guild_id = guild_id
        self.add_item(PostExportButton("critic", pid))
        self.add_item(PostExportButton("humanize", pid))
        self.add_item(PostExportButton("regen", pid))

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: Any) -> None:
        await _safe_report_error(interaction, "Post-export action error", error)


async def _deliver_exports(channel: Any, guild: discord.Guild | None, res: dict[str, Any], note: str = "") -> None:
    proj = res["project"]
    cfg = res["cfg"]
    qa = res.get("qa") or {}
    files: list[discord.File] = []
    for exp in res["exports"]:
        p = Path(exp["storage_path"])
        if p.exists():
            files.append(discord.File(str(p), filename=_lms_filename(proj, cfg, exp["format"])))

    qa_status = "PASSED" if qa.get("ready_for_export") else "Check QA warnings"
    avg_score = qa.get("average_ai_score")
    score_txt = f"{avg_score:.1f}/10" if isinstance(avg_score, (int, float)) else "Graded"
    deliv_txt = (qa.get("deliverable_type") or "mixed").replace("_", " ").title()
    em = discord.Embed(
        title=proj["title"],
        description=note or f"Assignment drafted ({deliv_txt}), AI-critic verified, and formatted to HEC academic standards.",
        color=discord.Color.green(),
    )
    em.add_field(name="Student", value=f"{cfg.get('student_name') or '—'} ({cfg.get('student_id') or '—'})", inline=True)
    em.add_field(name="Course", value=f"{cfg.get('course_code') or ''} {cfg.get('course') or '—'}".strip(), inline=True)
    em.add_field(name="AI Score / QA", value=f"{score_txt} · {qa.get('total_words', 0)} words · QA: {qa_status}", inline=True)
    em.set_footer(text=DEV_CREDIT_TEXT)

    await channel.send(embed=em, files=files, view=PostExportView(proj["id"], guild_id=guild.id if guild else None))

    # Also log cleanly into #assignment-history if present
    if guild:
        hist = discord.utils.get(guild.text_channels, name=CH_HISTORY)
        if hist and hist.id != getattr(channel, "id", None):
            hist_files = [
                discord.File(str(Path(exp["storage_path"])), filename=_lms_filename(proj, cfg, exp["format"]))
                for exp in res["exports"]
                if Path(exp["storage_path"]).exists()
            ]
            await hist.send(embed=em, files=hist_files)


# ---------------------------------------------------------------------------
# Control Panels for #student-profiles, #courses-info, #bot-settings
# ---------------------------------------------------------------------------

def _db_badge_text(guild_id: int | None) -> str:
    if _is_primary_guild(guild_id):
        return f"Primary Server DB · {DEV_CREDIT_TEXT}"
    return f"Isolated Server DB · {DEV_CREDIT_TEXT}"


class ProfilesPanelView(discord.ui.View):
    def __init__(self, guild_id: int | None = None):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self._rebuild()

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: Any) -> None:
        msg = f"Profile action error: `{error}`"
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    def build_embed(self) -> discord.Embed:
        with db.guild_context(self.guild_id):
            profs = db.list_profiles()
        em = discord.Embed(
            title="Student Info & Profiles Manager",
            description=(
                "Create, edit, switch default, or delete student profiles (Submitted By, Roll No, Section, Semester, University, Department).\n"
                "To attach a **University Logo**, run **`/logo`** or drop any PNG/JPG image directly into this channel!\n"
                f"{DEV_CREDIT_MD}"
            ),
            color=discord.Color.from_rgb(37, 78, 219),
        )
        if not profs:
            em.add_field(name="No Profiles Yet", value="Click **+ Add Student Profile** below to create your first profile.", inline=False)
        else:
            for p in profs[:10]:
                tag = " ★ Default" if p["is_default"] else ""
                logo_txt = "Logo set ✓" if p["logo_filename"] else "No logo"
                sec_sem = " · ".join(x for x in (p.get("section"), p.get("semester")) if x) or "—"
                em.add_field(
                    name=f"#{p['id']} {p['student_name']} ({p['student_id']}){tag}",
                    value=(
                        f"University: **{p['institution'] or '—'}** · Dept: {p['department'] or '—'}\n"
                        f"Section / Semester: {sec_sem} · {logo_txt}"
                    ),
                    inline=False,
                )
        em.set_footer(text=_db_badge_text(self.guild_id))
        return em

    async def _safe_refresh(self, inter: discord.Interaction, confirm_note: str = "") -> None:
        gid = inter.guild_id or self.guild_id
        if not inter.response.is_done():
            await inter.response.defer()

        def _build():
            fresh_v = ProfilesPanelView(guild_id=gid)
            return fresh_v, fresh_v.build_embed()

        fresh, em = await asyncio.to_thread(_build)
        try:
            await inter.edit_original_response(embed=em, view=fresh)
            if confirm_note:
                await inter.followup.send(confirm_note, ephemeral=True)
        except Exception:
            await inter.followup.send(
                confirm_note or "Updated student profiles.",
                embed=em,
                view=fresh,
                ephemeral=True,
            )

    def _rebuild(self):
        self.clear_items()
        with db.guild_context(self.guild_id):
            profs = db.list_profiles()
            self._default_student_details = dict(
                (db.get_public_settings().get("default_student_details") or {})
            )
        self._profiles_by_id = {int(p["id"]): dict(p) for p in profs}

        btn_add = discord.ui.Button(
            label="+ Add Student Profile",
            style=discord.ButtonStyle.success,
            custom_id="aam_prof_add",
            row=0,
        )

        async def _add(inter: discord.Interaction):
            gid = inter.guild_id or self.guild_id
            async def _done(m_inter: discord.Interaction, new_id: int):
                def _get():
                    with db.guild_context(gid):
                        return db.get_profile(new_id)
                p = await asyncio.to_thread(_get)
                await self._safe_refresh(m_inter, f"Created student profile **{p['label'] if p else new_id}**.")
            # Instant <1ms modal open using cached defaults (zero blocking DB calls before send_modal!)
            await inter.response.send_modal(
                AddProfileModal(refresh_callback=_done, guild_id=gid, defaults=self._default_student_details)
            )

        btn_add.callback = _add
        self.add_item(btn_add)

        btn_logo = discord.ui.Button(
            label="Upload University Logo",
            style=discord.ButtonStyle.primary,
            custom_id="aam_prof_logo",
            row=0,
        )

        async def _logo_hint(inter: discord.Interaction):
            ch_label = CH_PROFILES if _is_primary_guild(inter.guild_id or self.guild_id) else CH_STUDENT_INFO
            await inter.response.send_message(
                "**Two easy ways to upload your University Logo:**\n"
                "1. Run **`/logo`** anywhere and attach your PNG/JPG logo directly.\n"
                f"2. Or simply **drag & drop** your PNG/JPG university logo image right here in `#{ch_label}`!\n"
                "It will automatically appear centered below your university name on every title page.",
                ephemeral=True,
            )

        btn_logo.callback = _logo_hint
        self.add_item(btn_logo)

        btn_refresh = discord.ui.Button(
            label="Refresh List",
            style=discord.ButtonStyle.secondary,
            custom_id="aam_prof_refresh",
            row=0,
        )

        async def _ref(inter: discord.Interaction):
            await self._safe_refresh(inter)

        btn_refresh.callback = _ref
        self.add_item(btn_refresh)

        if profs:
            # Row 1: Edit any profile
            esel = discord.ui.Select(
                placeholder="Edit a Student Profile (Name, Roll No, Section, Uni)…",
                custom_id="aam_prof_edit_sel",
                options=[
                    discord.SelectOption(
                        label=f"Edit #{p['id']} {p['student_name']} ({p['student_id']})"[:95],
                        value=str(p["id"]),
                        description=f"{p['institution'] or 'University'} · {p['section'] or 'No section'}"[:95],
                    )
                    for p in profs[:25]
                ],
                row=1,
            )

            async def _edit_prof(inter: discord.Interaction):
                gid = inter.guild_id or self.guild_id
                pid = int(esel.values[0])
                # Use cached profile so send_modal fires in <1ms with zero blocking DB call!
                prof = self._profiles_by_id.get(pid)
                if not prof:
                    with db.guild_context(gid):
                        prof = db.get_profile(pid)
                if not prof:
                    await self._safe_refresh(inter, "Profile no longer exists.")
                    return

                async def _done_edit(m_inter: discord.Interaction, updated_pid: int):
                    def _get():
                        with db.guild_context(gid):
                            return db.get_profile(updated_pid)
                    upd = await asyncio.to_thread(_get)
                    await self._safe_refresh(m_inter, f"Updated profile **{upd['label'] if upd else updated_pid}**.")

                await inter.response.send_modal(EditProfileModal(prof, refresh_callback=_done_edit, guild_id=gid))

            esel.callback = _edit_prof
            self.add_item(esel)

            # Row 2: Set Default Student Profile
            sel = discord.ui.Select(
                placeholder="Set Default Student Profile…",
                custom_id="aam_prof_default_sel",
                options=[
                    discord.SelectOption(
                        label=f"{'★ ' if p['is_default'] else ''}{p['student_name']} ({p['student_id']})"[:95],
                        value=str(p["id"]),
                        description=f"{p['section'] or 'No section'} · {p['institution'] or 'No uni'}"[:95],
                    )
                    for p in profs[:25]
                ],
                row=2,
            )

            async def _set_def(inter: discord.Interaction):
                await inter.response.defer()
                gid = inter.guild_id or self.guild_id
                pid = int(sel.values[0])

                def _upd():
                    with db.guild_context(gid):
                        return db.update_profile(pid, {"is_default": True})

                p = await asyncio.to_thread(_upd)
                await self._safe_refresh(inter, f"Set **{p['label'] if p else 'profile'}** as default student profile.")

            sel.callback = _set_def
            self.add_item(sel)

            # Row 3: Delete a Student Profile
            dsel = discord.ui.Select(
                placeholder="Delete a Student Profile…",
                custom_id="aam_prof_delete_sel",
                options=[
                    discord.SelectOption(
                        label=f"Delete #{p['id']} {p['student_name']} ({p['student_id']})"[:95],
                        value=str(p["id"]),
                    )
                    for p in profs[:25]
                ],
                row=3,
            )

            async def _del(inter: discord.Interaction):
                await inter.response.defer()
                gid = inter.guild_id or self.guild_id
                pid = int(dsel.values[0])

                def _rm():
                    with db.guild_context(gid):
                        p = db.get_profile(pid)
                        db.delete_profile(pid)
                        return p

                p = await asyncio.to_thread(_rm)
                await self._safe_refresh(inter, f"Deleted student profile **{p['label'] if p else pid}**.")

            dsel.callback = _del
            self.add_item(dsel)


class LogoAssignView(discord.ui.View):
    def __init__(self, logo_filename: str, guild_id: int | None = None):
        super().__init__(timeout=3600)
        self.logo_filename = logo_filename
        self.guild_id = guild_id
        with db.guild_context(guild_id):
            profs = db.list_profiles()
        opts = [
            discord.SelectOption(
                label="Apply to ALL Student Profiles + Default (Recommended)",
                value="all",
                description="Sets this university logo on every profile and default cover page",
            )
        ]
        for p in profs[:24]:
            opts.append(discord.SelectOption(label=p["label"][:95], value=str(p["id"])))
        sel = discord.ui.Select(
            placeholder="Attach this University Logo to which Student Profile(s)?",
            options=opts,
        )

        async def _assign(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            val = sel.values[0]

            def _apply_logo():
                with db.guild_context(gid):
                    db.update_settings({"default_student_details": {"logo_filename": self.logo_filename}})
                    if val == "all":
                        for p in db.list_profiles():
                            db.update_profile(p["id"], {"logo_filename": self.logo_filename})
                        return f"University logo applied to **ALL student profiles** and saved as default (`{self.logo_filename}`)."
                    pid = int(val)
                    p = db.update_profile(pid, {"logo_filename": self.logo_filename})
                    return f"University logo attached to **{p['label']}**."

            msg = await asyncio.to_thread(_apply_logo)
            await inter.edit_original_response(content=msg, view=None)

        sel.callback = _assign
        self.add_item(sel)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: Any) -> None:
        await _safe_report_error(interaction, "Logo assign error", error)


class UniversityInfoPanelView(discord.ui.View):
    def __init__(self, guild_id: int | None = None):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self._defaults: dict[str, Any] = {}
        self._rebuild()

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: Any) -> None:
        msg = f"University info error: `{error}`"
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    def build_embed(self) -> discord.Embed:
        with db.guild_context(self.guild_id):
            d = dict((db.get_public_settings().get("default_student_details") or {}))
        self._defaults = d
        em = discord.Embed(
            title="University Info & Title Page Branding",
            description=(
                "Configure the **University Name**, **Department / Faculty**, and **University Logo** used on every assignment title page in this server.\n"
                "Drop any **PNG/JPG** logo directly in this channel (or run `/logo`) to update the title page crest!\n"
                f"{DEV_CREDIT_MD}"
            ),
            color=discord.Color.from_rgb(37, 78, 219),
        )
        em.add_field(name="University / Institution", value=f"**{d.get('institution') or 'Not set yet'}**", inline=False)
        em.add_field(name="Department / Faculty", value=d.get("department") or "—", inline=True)
        sec_sem = " · ".join(x for x in (d.get("section"), d.get("semester")) if x) or "—"
        em.add_field(name="Default Section / Semester", value=sec_sem, inline=True)
        logo = d.get("logo_filename") or ""
        em.add_field(
            name="University Logo",
            value=f"Set ✓ (`{logo}`)" if logo else "Not set — drop PNG/JPG here or run `/logo`",
            inline=False,
        )
        em.set_footer(text=_db_badge_text(self.guild_id))
        return em

    async def _safe_refresh(self, inter: discord.Interaction, confirm_note: str = "") -> None:
        gid = inter.guild_id or self.guild_id
        if not inter.response.is_done():
            await inter.response.defer()

        def _build():
            fv = UniversityInfoPanelView(guild_id=gid)
            return fv, fv.build_embed()

        fresh, em = await asyncio.to_thread(_build)
        try:
            await inter.edit_original_response(embed=em, view=fresh)
            if confirm_note:
                await inter.followup.send(confirm_note, ephemeral=True)
        except Exception:
            await inter.followup.send(confirm_note or "Updated university info.", embed=em, view=fresh, ephemeral=True)

    def _rebuild(self):
        self.clear_items()
        with db.guild_context(self.guild_id):
            self._defaults = dict((db.get_public_settings().get("default_student_details") or {}))

        btn_edit = discord.ui.Button(
            label="Add / Edit University Info",
            style=discord.ButtonStyle.success,
            custom_id="aam_uni_edit",
            row=0,
        )

        async def _edit(inter: discord.Interaction):
            gid = inter.guild_id or self.guild_id
            async def _done(m_inter: discord.Interaction, note: str):
                await self._safe_refresh(m_inter, note)
            await inter.response.send_modal(
                EditUniversityModal(refresh_callback=_done, guild_id=gid, defaults=self._defaults)
            )

        btn_edit.callback = _edit
        self.add_item(btn_edit)

        btn_logo = discord.ui.Button(
            label="Upload University Logo",
            style=discord.ButtonStyle.primary,
            custom_id="aam_uni_logo",
            row=0,
        )

        async def _logo(inter: discord.Interaction):
            await inter.response.send_message(
                "**Two easy ways to upload your University Logo:**\n"
                f"1. **Drag & drop** your PNG/JPG university logo image right here in `#{CH_UNI_INFO}`!\n"
                "2. Or run **`/logo`** anywhere and attach your PNG/JPG logo.\n"
                "It will automatically appear centered below your university name on every cover page.",
                ephemeral=True,
            )

        btn_logo.callback = _logo
        self.add_item(btn_logo)

        btn_rm = discord.ui.Button(
            label="Remove Logo",
            style=discord.ButtonStyle.danger,
            custom_id="aam_uni_rm_logo",
            row=0,
        )

        async def _rm_logo(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            def _clear():
                with db.guild_context(gid):
                    db.update_settings({"default_student_details": {"logo_filename": ""}})
                    for p in db.list_profiles():
                        db.update_profile(p["id"], {"logo_filename": ""})
            await asyncio.to_thread(_clear)
            await self._safe_refresh(inter, "Removed university logo from this server.")

        btn_rm.callback = _rm_logo
        self.add_item(btn_rm)

        btn_ref = discord.ui.Button(
            label="Refresh",
            style=discord.ButtonStyle.secondary,
            custom_id="aam_uni_refresh",
            row=0,
        )

        async def _ref(inter: discord.Interaction):
            await self._safe_refresh(inter)

        btn_ref.callback = _ref
        self.add_item(btn_ref)


class CoursesPanelView(discord.ui.View):
    def __init__(self, guild_id: int | None = None):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self._rebuild()

    def build_embed(self) -> discord.Embed:
        with db.guild_context(self.guild_id):
            courses = db.list_courses()
        em = discord.Embed(
            title="Saved Courses & Instructors",
            description="Saved courses auto-fill Course Code, Subject, Submitted To (Instructor), and Citation Style when you drop an assignment.",
            color=discord.Color.from_rgb(37, 78, 219),
        )
        if not courses:
            em.add_field(name="No Courses Yet", value="Click **+ Add Course** below to add your semester courses.", inline=False)
        else:
            for c in courses[:15]:
                em.add_field(
                    name=f"{c['course_code']} — {c['course_name']}",
                    value=f"Submitted To: {c['instructor'] or '—'} · Citation: {c['citation_style']}",
                    inline=False,
                )
        em.set_footer(text=_db_badge_text(self.guild_id))
        return em

    def _rebuild(self):
        self.clear_items()
        btn_add = discord.ui.Button(label="+ Add Course", style=discord.ButtonStyle.success, custom_id="aam_crs_add", row=0)

        async def _add(inter: discord.Interaction):
            gid = inter.guild_id or self.guild_id
            async def _done(m_inter: discord.Interaction):
                def _build():
                    fresh_v = CoursesPanelView(guild_id=gid)
                    return fresh_v, fresh_v.build_embed()
                fresh, em = await asyncio.to_thread(_build)
                await m_inter.edit_original_response(embed=em, view=fresh)
            await inter.response.send_modal(AddCourseModal(refresh_callback=_done, guild_id=gid))

        btn_add.callback = _add
        self.add_item(btn_add)

        btn_ref = discord.ui.Button(label="Refresh Courses", style=discord.ButtonStyle.secondary, custom_id="aam_crs_ref", row=0)

        async def _ref(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            def _build():
                fresh_v = CoursesPanelView(guild_id=gid)
                return fresh_v, fresh_v.build_embed()
            fresh, em = await asyncio.to_thread(_build)
            await inter.edit_original_response(embed=em, view=fresh)

        btn_ref.callback = _ref
        self.add_item(btn_ref)

        with db.guild_context(self.guild_id):
            courses = db.list_courses()
        if courses:
            dsel = discord.ui.Select(
                placeholder="Remove a Saved Course…",
                custom_id="aam_crs_del_sel",
                options=[discord.SelectOption(label=f"Remove {c['course_code']} — {c['course_name']}"[:95], value=str(c["id"])) for c in courses[:25]],
                row=1,
            )

            async def _del(inter: discord.Interaction):
                await inter.response.defer()
                gid = inter.guild_id or self.guild_id
                cid = int(dsel.values[0])
                def _rm():
                    with db.guild_context(gid):
                        db.delete_course(cid)
                    fresh_v = CoursesPanelView(guild_id=gid)
                    return fresh_v, fresh_v.build_embed()
                fresh, em = await asyncio.to_thread(_rm)
                await inter.edit_original_response(embed=em, view=fresh)

            dsel.callback = _del
            self.add_item(dsel)


class SettingsPanelView(discord.ui.View):
    def __init__(self, guild_id: int | None = None):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self._rebuild()

    def build_embed(self) -> discord.Embed:
        with db.guild_context(self.guild_id):
            s = db.get_public_settings()
        fp = s["formatting_preferences"]
        em = discord.Embed(
            title="AI Assignment Maker — Bot & App Settings",
            description="Settings below apply exclusively to this Discord server's isolated database.",
            color=discord.Color.from_rgb(37, 78, 219),
        )
        em.add_field(name="AI Provider / Model", value=f"`{s['ai_provider']}` / `{s['ai_model'] or llm.DEFAULT_GEMINI_MODEL}`", inline=True)
        em.add_field(name="Default Template", value=dict(TEMPLATES).get(s["default_template"], s["default_template"]), inline=True)
        em.add_field(name="Default Humanize", value="ON" if s["default_humanize"] else "OFF", inline=True)
        em.add_field(
            name="HEC Formatting & Logo",
            value=(
                f"Cover Page: **{'ON' if fp.get('cover_page', True) else 'OFF'}** · "
                f"TOC: **{'ON' if fp.get('toc', False) else 'OFF'}** · "
                f"Page Numbers: **{'ON' if fp.get('page_numbers', True) else 'OFF'}** · "
                f"University Logo: **{'Set' if (s.get('default_student_details') or {}).get('logo_filename') else 'Not set (run /logo)'}**"
            ),
            inline=False,
        )
        em.set_footer(text=_db_badge_text(self.guild_id))
        return em

    def _rebuild(self):
        self.clear_items()
        with db.guild_context(self.guild_id):
            s = db.get_public_settings()
        fp = s["formatting_preferences"]

        # Row 0: Gemini Model Select
        msel = discord.ui.Select(
            placeholder="Select Gemini AI Model…",
            custom_id="aam_set_model",
            options=[
                discord.SelectOption(label=lbl, value=mid, default=(mid == (s["ai_model"] or llm.DEFAULT_GEMINI_MODEL)))
                for mid, lbl in MODELS
            ],
            row=0,
        )

        async def _on_model(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            val = msel.values[0]
            def _upd():
                with db.guild_context(gid):
                    db.update_settings({"ai_provider": "gemini", "ai_model": val})
                fv = SettingsPanelView(guild_id=gid)
                return fv, fv.build_embed()
            fresh, em = await asyncio.to_thread(_upd)
            await inter.edit_original_response(embed=em, view=fresh)

        msel.callback = _on_model
        self.add_item(msel)

        # Row 1: Default Template Select
        tsel = discord.ui.Select(
            placeholder="Select Default Document Template…",
            custom_id="aam_set_tpl",
            options=[
                discord.SelectOption(label=lbl, value=tid, default=(tid == s["default_template"]))
                for tid, lbl in TEMPLATES
            ],
            row=1,
        )

        async def _on_tpl(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            val = tsel.values[0]
            def _upd():
                with db.guild_context(gid):
                    db.update_settings({"default_template": val})
                fv = SettingsPanelView(guild_id=gid)
                return fv, fv.build_embed()
            fresh, em = await asyncio.to_thread(_upd)
            await inter.edit_original_response(embed=em, view=fresh)

        tsel.callback = _on_tpl
        self.add_item(tsel)

        # Row 2: Toggles & Test Connection
        btn_hum = discord.ui.Button(
            label=f"Default Humanize: {'ON' if s['default_humanize'] else 'OFF'}",
            style=discord.ButtonStyle.success if s["default_humanize"] else discord.ButtonStyle.secondary,
            custom_id="aam_set_hum",
            row=2,
        )

        async def _hum(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            def _upd():
                with db.guild_context(gid):
                    cur = db.get_public_settings()
                    db.update_settings({"default_humanize": not cur["default_humanize"]})
                fv = SettingsPanelView(guild_id=gid)
                return fv, fv.build_embed()
            fresh, em = await asyncio.to_thread(_upd)
            await inter.edit_original_response(embed=em, view=fresh)

        btn_hum.callback = _hum
        self.add_item(btn_hum)

        btn_cov = discord.ui.Button(
            label=f"Cover Page: {'ON' if fp.get('cover_page', True) else 'OFF'}",
            style=discord.ButtonStyle.secondary,
            custom_id="aam_set_cov",
            row=2,
        )

        async def _cov(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            def _upd():
                with db.guild_context(gid):
                    cur_fp = db.get_public_settings()["formatting_preferences"]
                    db.update_settings({"formatting_preferences": {"cover_page": not cur_fp.get("cover_page", True)}})
                fv = SettingsPanelView(guild_id=gid)
                return fv, fv.build_embed()
            fresh, em = await asyncio.to_thread(_upd)
            await inter.edit_original_response(embed=em, view=fresh)

        btn_cov.callback = _cov
        self.add_item(btn_cov)

        btn_toc = discord.ui.Button(
            label=f"TOC: {'ON' if fp.get('toc', False) else 'OFF'}",
            style=discord.ButtonStyle.secondary,
            custom_id="aam_set_toc",
            row=2,
        )

        async def _toc(inter: discord.Interaction):
            await inter.response.defer()
            gid = inter.guild_id or self.guild_id
            def _upd():
                with db.guild_context(gid):
                    cur_fp = db.get_public_settings()["formatting_preferences"]
                    db.update_settings({"formatting_preferences": {"toc": not cur_fp.get("toc", False)}})
                fv = SettingsPanelView(guild_id=gid)
                return fv, fv.build_embed()
            fresh, em = await asyncio.to_thread(_upd)
            await inter.edit_original_response(embed=em, view=fresh)

        btn_toc.callback = _toc
        self.add_item(btn_toc)

        btn_test = discord.ui.Button(label="Test Gemini API", style=discord.ButtonStyle.primary, custom_id="aam_set_test", row=2)

        async def _test(inter: discord.Interaction):
            gid = inter.guild_id or self.guild_id
            await inter.response.defer(ephemeral=True, thinking=True)
            try:
                def _run():
                    with db.guild_context(gid):
                        return llm.test_connection()
                res = await asyncio.to_thread(_run)
                await inter.followup.send(f"OK: {res['message']}", ephemeral=True)
            except Exception as e:
                await inter.followup.send(f"Connection failed: `{e}`", ephemeral=True)

        btn_test.callback = _test
        self.add_item(btn_test)


# ---------------------------------------------------------------------------
# Bot Setup & Event Handlers
# ---------------------------------------------------------------------------

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)


async def provision_guild_channels(guild: discord.Guild) -> list[str]:
    """
    Provision channels per server role:
      - Primary server (AI Assignment Maker): Full admin access — all 5 channels.
      - Secondary / Public server (e.g. AI Assignment by Ehtisham): Restricted clean access —
        ONLY #assignments-drop, #student-info, and read-only #assignment-history (no #bot-settings or #courses-info).
    """
    is_primary = _is_primary_guild(guild.id)
    cat_name = CATEGORY_NAME if is_primary else PUBLIC_CATEGORY_NAME
    cat = discord.utils.get(guild.categories, name=cat_name)
    if not cat:
        cat = await guild.create_category(cat_name)

    if is_primary:
        specs = [
            (CH_DROP, "Upload assignment files (PDF, DOCX, PNG, JPG) or paste instructions here. Output-only workflow.", False),
            (CH_PROFILES, "Create & switch between multiple student profiles and upload university logos.", False),
            (CH_COURSES, "Save your courses (Course Code, Subject, Instructor) for automatic matching.", False),
            (CH_SETTINGS, "Control Gemini model, HEC formatting, Humanize default, Cover Page, and TOC.", False),
            (CH_HISTORY, "Automatic log of generated DOCX and PDF assignment exports.", False),
        ]
    else:
        specs = [
            (CH_DROP, f"Drop your assignment file (PDF, DOCX, PNG, JPG) or paste questions here. {DEV_CREDIT_TEXT}", False),
            (CH_UNI_INFO, f"Set your University Name, Department/Faculty & drop your University Logo PNG/JPG here. {DEV_CREDIT_TEXT}", False),
            (CH_STUDENT_INFO, f"Add/edit student details (Submitted By, Roll No, Section) & drop university logos here. {DEV_CREDIT_TEXT}", False),
            (CH_HISTORY, f"Automatic archive of completed assignment DOCX & PDF exports. {DEV_CREDIT_TEXT}", True),
        ]

    created: list[str] = []
    channels: dict[str, discord.TextChannel] = {}
    for name, topic, read_only in specs:
        ch = discord.utils.get(guild.text_channels, name=name)
        overwrites = None
        if read_only and guild.me:
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(send_messages=False, add_reactions=False),
                guild.me: discord.PermissionOverwrite(send_messages=True, attach_files=True, embed_links=True),
            }
        if not ch:
            kw = {"overwrites": overwrites} if overwrites else {}
            ch = await guild.create_text_channel(name, category=cat, topic=topic, **kw)
            created.append(f"#{name}")
        else:
            try:
                if ch.category_id != cat.id or ch.topic != topic:
                    await ch.edit(category=cat, topic=topic)
                if read_only and overwrites:
                    await ch.set_permissions(guild.default_role, send_messages=False, add_reactions=False)
            except Exception:
                pass
        channels[name] = ch

    # On restricted public servers, remove any leftover admin-only channels (#bot-settings, #courses-info, #student-profiles)
    if not is_primary:
        for unwanted in (CH_SETTINGS, CH_COURSES, CH_PROFILES):
            uch = discord.utils.get(guild.text_channels, name=unwanted)
            if uch:
                try:
                    await uch.delete(reason="Restricted server mode: keep only #assignments-drop, #student-info, #assignment-history")
                except Exception:
                    pass
        old_cat = discord.utils.get(guild.categories, name=CATEGORY_NAME)
        if old_cat and len(old_cat.channels) == 0:
            try:
                await old_cat.delete(reason="Cleanup empty category after moving to AI Assignment by Ehtisham")
            except Exception:
                pass

    # Post OR live-refresh interactive panels so buttons NEVER go stale after bot restarts!
    async def _post_or_refresh(ch: discord.TextChannel, view_cls):
        existing_msg = None
        async for msg in ch.history(limit=15):
            if msg.author.id == bot.user.id and msg.embeds:
                existing_msg = msg
                break
        v = view_cls(guild_id=guild.id)
        if existing_msg is not None:
            try:
                await existing_msg.edit(embed=v.build_embed(), view=v)
                return
            except Exception:
                pass
        m = await ch.send(embed=v.build_embed(), view=v)
        try:
            await m.pin()
        except Exception:
            pass

    if is_primary:
        await _post_or_refresh(channels[CH_PROFILES], ProfilesPanelView)
        await _post_or_refresh(channels[CH_COURSES], CoursesPanelView)
        await _post_or_refresh(channels[CH_SETTINGS], SettingsPanelView)
    else:
        await _post_or_refresh(channels[CH_UNI_INFO], UniversityInfoPanelView)
        await _post_or_refresh(channels[CH_STUDENT_INFO], ProfilesPanelView)

    # Welcome card in #assignments-drop with Developer Credits
    drop = channels[CH_DROP]
    existing_drop = None
    async for msg in drop.history(limit=5):
        if msg.author.id == bot.user.id and msg.embeds:
            existing_drop = msg
            break
    em_drop = discord.Embed(
        title="AI Assignment by Ehtisham — Drop Any Assignment Here" if not is_primary else "Drop Any Assignment Here",
        description=(
            "Upload a **PDF, DOCX, PNG, or JPG** — or paste your assignment text directly in this channel.\n"
            + (
                f"1. Add your student details & university logo in `#{CH_PROFILES}` (or run `/logo`).\n"
                if is_primary
                else f"1. Set your university name & logo in `#{CH_UNI_INFO}` and add student details in `#{CH_STUDENT_INFO}`.\n"
            )
            + "2. Drop your assignment here → verify details with buttons → receive **HEC-formatted DOCX + PDF**.\n\n"
            f"{DEV_CREDIT_MD}"
        ),
        color=discord.Color.from_rgb(37, 78, 219),
    )
    em_drop.set_footer(text=_db_badge_text(guild.id))
    if existing_drop is not None:
        try:
            await existing_drop.edit(embed=em_drop)
        except Exception:
            pass
    else:
        await drop.send(embed=em_drop)
    return created


@bot.event
async def on_ready():
    print(f"[Discord Bot] Logged in as {bot.user} (ID: {bot.user.id}) in {len(bot.guilds)} server(s)")
    # Register persistent views + dynamic post-export buttons so NOTHING ever expires across restarts
    bot.add_dynamic_items(PostExportButton)
    for view_cls in (ProfilesPanelView, UniversityInfoPanelView, CoursesPanelView, SettingsPanelView):
        try:
            bot.add_view(view_cls())
        except Exception as e:
            print(f"[Discord Bot] Persistent view registration warning ({view_cls.__name__}): {e}")
    try:
        synced = await bot.tree.sync()
        print(f"[Discord Bot] Synced {len(synced)} slash command(s)")
    except Exception as e:
        print(f"[Discord Bot] Slash sync error: {e}")

    for guild in bot.guilds:
        try:
            created = await provision_guild_channels(guild)
            print(f"[Discord Bot] Refreshed interactive panels in {guild.name}" + (f" (created {', '.join(created)})" if created else ""))
        except Exception as e:
            print(f"[Discord Bot] Could not auto-provision {guild.name}: {e}")


@bot.event
async def on_guild_join(guild: discord.Guild):
    try:
        await provision_guild_channels(guild)
    except Exception as e:
        print(f"[Discord Bot] Guild join provision error: {e}")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    await bot.process_commands(message)

    ch_name = getattr(message.channel, "name", "")
    gid = message.guild.id if message.guild else None

    # 1. University Logo drop inside #university-info, #student-profiles, or #student-info
    if ch_name in (CH_UNI_INFO, CH_PROFILES, CH_STUDENT_INFO) and message.attachments:
        att = message.attachments[0]
        ext = Path(att.filename).suffix.lower()
        if ext in (".png", ".jpg", ".jpeg"):
            data = await att.read()
            if data.startswith(b"\x89PNG") or data.startswith(b"\xff\xd8"):
                out_name = f"logo_disc_{uuid.uuid4().hex[:10]}{ext}"
                with db.guild_context(gid):
                    (db.active_assets_dir() / out_name).write_bytes(data)
                    db.update_settings({"default_student_details": {"logo_filename": out_name}})
                    profs = db.list_profiles()
                    if ch_name == CH_UNI_INFO:
                        for p in profs:
                            db.update_profile(p["id"], {"logo_filename": out_name})
                        reply_txt = (
                            f"University logo saved (`{out_name}`) and applied as **server default**"
                            + (f" + all **{len(profs)} student profile(s)**" if profs else "")
                            + "!"
                        )
                        view_obj = None
                    elif not profs:
                        reply_txt = f"University logo saved as **Default Logo** (`{out_name}`). It will automatically appear on every new cover page in this server!"
                        view_obj = None
                    elif len(profs) == 1:
                        p = db.update_profile(profs[0]["id"], {"logo_filename": out_name})
                        reply_txt = f"University logo saved to **{p['label']}** and set as default for this server."
                        view_obj = None
                    else:
                        reply_txt = "Select which student profile(s) in this server should use this logo:"
                        view_obj = LogoAssignView(out_name, guild_id=gid)
                if view_obj is not None:
                    await message.reply(reply_txt, view=view_obj)
                else:
                    await message.reply(reply_txt)
                # Refresh the pinned #university-info panel if present
                if ch_name == CH_UNI_INFO:
                    try:
                        async for pmsg in message.channel.history(limit=15):
                            if pmsg.author.id == bot.user.id and pmsg.embeds:
                                uv = UniversityInfoPanelView(guild_id=gid)
                                await pmsg.edit(embed=uv.build_embed(), view=uv)
                                break
                    except Exception:
                        pass
        return

    # 2. Main Output-Only Assignment Drop Zone (#assignments-drop)
    if ch_name == CH_DROP:
        if message.content.startswith("!") or message.content.startswith("/"):
            return
        file_bytes = None
        filename = None
        for att in message.attachments:
            ext = Path(att.filename).suffix.lower()
            if ext in (".pdf", ".docx", ".png", ".jpg", ".jpeg"):
                filename = att.filename
                file_bytes = await att.read()
                break

        text_prompt = (message.content or "").strip()
        if not filename and not text_prompt:
            return

        print(f"[Discord Bot] Assignment drop in '{message.guild.name if message.guild else 'DM'}' by {message.author} (file={filename or 'text'})", flush=True)
        status_msg = await message.reply("Analyzing assignment with Gemini AI…")
        try:
            def _run_ana():
                with db.guild_context(gid):
                    return _sync_create_and_analyze(filename, file_bytes, text_prompt)
            bundle = await asyncio.to_thread(_run_ana)
            view = AssignmentConfirmView(bundle["project"]["id"], bundle, guild_id=gid)
            await status_msg.edit(content=None, embed=view.build_embed(), view=view)
            print(f"[Discord Bot] Analyzed project #{bundle['project']['id']} cleanly.", flush=True)
        except Exception as e:
            print(f"[Discord Bot] Analysis error: {e}", file=sys.stderr, flush=True)
            await status_msg.edit(content=f"Analysis failed: `{e}`")


@bot.tree.error
async def on_app_command_error(inter: discord.Interaction, error: app_commands.AppCommandError):
    print(f"[Discord Bot] Slash command error ({inter.command}): {error}", file=sys.stderr, flush=True)
    msg = f"Command failed: `{error}`"
    try:
        if inter.response.is_done():
            await inter.followup.send(msg, ephemeral=True)
        else:
            await inter.response.send_message(msg, ephemeral=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Slash Commands
# ---------------------------------------------------------------------------

@bot.tree.command(name="setup", description="Create or refresh AI Assignment Maker channels and panels (Admin only on public servers).")
async def cmd_setup(inter: discord.Interaction):
    if not inter.guild:
        await inter.response.send_message("Run `/setup` inside a Discord server.", ephemeral=True)
        return
    if not _is_guild_admin(inter):
        await inter.response.send_message(
            f"Admin only — server setup is managed by **Ehtisham Tahir** ({DEV_CREDIT_MD}).",
            ephemeral=True,
        )
        return
    await inter.response.defer(ephemeral=True, thinking=True)
    created = await provision_guild_channels(inter.guild)
    msg = (
        f"Created channels: {', '.join(created)} and posted all interactive panels ({_db_badge_text(inter.guild_id)})."
        if created
        else f"Refreshed all interactive panels for **{inter.guild.name}** ({_db_badge_text(inter.guild_id)})."
    )
    await inter.followup.send(msg, ephemeral=True)


@bot.tree.command(name="logo", description="Upload a University Logo (PNG/JPG) to appear on your assignment title pages.")
@app_commands.describe(
    image="University logo image file (.png or .jpg)",
    apply_to_all="Apply this logo to all saved student profiles and default settings (default: True)",
)
async def cmd_logo(inter: discord.Interaction, image: discord.Attachment, apply_to_all: bool = True):
    ext = Path(image.filename or "").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        await inter.response.send_message("Please upload a valid **PNG** or **JPG/JPEG** image file.", ephemeral=True)
        return
    await inter.response.defer(ephemeral=True, thinking=True)
    data = await image.read()
    if not data or len(data) > 10 * 1024 * 1024 or not (data.startswith(b"\x89PNG") or data.startswith(b"\xff\xd8")):
        await inter.followup.send("Invalid or oversized image file (must be a valid PNG/JPG under 10 MB).", ephemeral=True)
        return

    gid = inter.guild_id
    out_name = f"logo_disc_{uuid.uuid4().hex[:10]}{ext}"
    with db.guild_context(gid):
        (db.active_assets_dir() / out_name).write_bytes(data)
        db.update_settings({"default_student_details": {"logo_filename": out_name}})
        profs = db.list_profiles()
        if apply_to_all:
            for p in profs:
                db.update_profile(p["id"], {"logo_filename": out_name})

    if apply_to_all:
        em = discord.Embed(
            title="University Logo Updated",
            description=(
                f"Saved `{image.filename}` and applied it to **default settings**"
                + (f" and all **{len(profs)} student profile(s)**" if profs else "")
                + " in this server.\nIt will appear centered below your university name on every generated title page."
            ),
            color=discord.Color.green(),
        )
        em.set_thumbnail(url=image.url)
        em.set_footer(text=_db_badge_text(gid))
        await inter.followup.send(embed=em, ephemeral=True)
    elif profs:
        await inter.followup.send(
            "Choose which student profile(s) should use this university logo:",
            view=LogoAssignView(out_name, guild_id=gid),
            ephemeral=True,
        )
    else:
        await inter.followup.send(f"Saved `{image.filename}` as your **default university logo** for this server.", ephemeral=True)


@bot.tree.command(name="university", description="Set University Name, Department/Faculty, and University Logo for this server.")
async def cmd_university(inter: discord.Interaction):
    await inter.response.defer(ephemeral=True)
    def _build():
        v = UniversityInfoPanelView(guild_id=inter.guild_id)
        return v, v.build_embed()
    v, em = await asyncio.to_thread(_build)
    await inter.followup.send(embed=em, view=v, ephemeral=True)


@bot.tree.command(name="profiles", description="Manage multiple student profiles (Submitted By, Roll No, University Logo).")
async def cmd_profiles(inter: discord.Interaction):
    await inter.response.defer(ephemeral=True)
    def _build():
        v = ProfilesPanelView(guild_id=inter.guild_id)
        return v, v.build_embed()
    v, em = await asyncio.to_thread(_build)
    await inter.followup.send(embed=em, view=v, ephemeral=True)


@bot.tree.command(name="courses", description="Manage saved courses and instructors (Admin only on public servers).")
async def cmd_courses(inter: discord.Interaction):
    if not _is_guild_admin(inter):
        await inter.response.send_message(
            f"Course management is restricted on this server. Drop your assignment in `#{CH_DROP}` and edit course details on the prompt card!\n{DEV_CREDIT_MD}",
            ephemeral=True,
        )
        return
    await inter.response.defer(ephemeral=True)
    def _build():
        v = CoursesPanelView(guild_id=inter.guild_id)
        return v, v.build_embed()
    v, em = await asyncio.to_thread(_build)
    await inter.followup.send(embed=em, view=v, ephemeral=True)


@bot.tree.command(name="settings", description="Control Gemini model, HEC template, Humanize, Cover Page, and TOC (Admin only).")
async def cmd_settings(inter: discord.Interaction):
    if not _is_guild_admin(inter):
        await inter.response.send_message(
            f"Bot settings are locked to Server Administrators only.\n{DEV_CREDIT_MD}",
            ephemeral=True,
        )
        return
    await inter.response.defer(ephemeral=True)
    def _build():
        v = SettingsPanelView(guild_id=inter.guild_id)
        return v, v.build_embed()
    v, em = await asyncio.to_thread(_build)
    await inter.followup.send(embed=em, view=v, ephemeral=True)


@bot.tree.command(name="history", description="Show recent generated assignments.")
async def cmd_history(inter: discord.Interaction):
    await inter.response.defer(ephemeral=True)
    def _load():
        with db.guild_context(inter.guild_id):
            return db.q("SELECT id, title, subject, status, updated_at FROM assignment_projects ORDER BY updated_at DESC LIMIT 10")
    rows = await asyncio.to_thread(_load)
    em = discord.Embed(title="Recent Assignments", color=discord.Color.from_rgb(37, 78, 219))
    if not rows:
        em.description = "No assignments yet in this server. Drop a file or paste instructions in `#assignments-drop`."
    else:
        for r in rows:
            em.add_field(
                name=f"#{r['id']} {r['title']}",
                value=f"{r['subject'] or '—'} · `{r['status']}` · {r['updated_at'][:16].replace('T', ' ')}",
                inline=False,
            )
    em.set_footer(text=_db_badge_text(inter.guild_id))
    await inter.followup.send(embed=em, ephemeral=True)


def main():
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        print("ERROR: DISCORD_BOT_TOKEN not set in .env or environment.", file=sys.stderr)
        sys.exit(1)
    bot.run(token)


if __name__ == "__main__":
    main()
