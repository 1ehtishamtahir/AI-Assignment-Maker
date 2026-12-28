"""FastAPI server implementing Section 9 of Project MD.md."""
from __future__ import annotations

import json
import mimetypes
import uuid
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import db, export, extract, llm, verifier, workflow

app = FastAPI(title="AI Assignment Maker API", version="1.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
db.init()


def _project_or_404(pid: int) -> dict[str, Any]:
    row = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    if not row:
        raise HTTPException(404, "Assignment project not found.")
    return row


def _serialize_brief(pid: int) -> dict[str, Any] | None:
    b = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    if not b:
        return None
    fmt = db.jload(b["formatting_requirements_json"], {})
    meta = fmt.get("metadata") or {}
    return {
        "id": b["id"],
        "project_id": b["project_id"],
        "title": b["title"],
        "subject": b["subject"],
        "ai_summary": meta.get("ai_summary") or "",
        "deliverable_type": meta.get("deliverable_type") or "mixed",
        "shared_context": meta.get("shared_context") or "",
        "mode_reason": meta.get("mode_reason") or "",
        "analysis_source": meta.get("analysis_source") or "heuristic",
        "analysis_model": meta.get("analysis_model") or "",
        "analysis_note": meta.get("analysis_note") or "",
        "institution": meta.get("institution") or "",
        "department": meta.get("department") or "",
        "course_code": meta.get("course_code") or "",
        "section": meta.get("section") or "",
        "semester": meta.get("semester") or "",
        "instructor": meta.get("instructor") or "",
        "submission_date": meta.get("submission_date") or "",
        "instructions": db.jload(b["instructions_json"], []),
        "task_verbs": db.jload(b["task_verbs_json"], []),
        "questions": db.jload(b["questions_json"], []),
        "word_limit": fmt.get("word_limit"),
        "page_limit": fmt.get("page_limit"),
        "citation_style": fmt.get("citation_style") or "",
        "format_requirements": fmt.get("format_requirements") or [],
        "practical_requirements": db.jload(b["practical_requirements_json"], []),
        "submission_instructions": b["submission_instructions"],
        "missing_info": db.jload(b["missing_info_json"], []),
        "recommended_mode": b["recommended_mode"],
        "humanize": bool(b["humanize"]),
        "confirmed_by_user": bool(b["confirmed_by_user"]),
        "updated_at": b["updated_at"],
    }


def _full_project(row: dict[str, Any]) -> dict[str, Any]:
    pid = row["id"]
    brief = _serialize_brief(pid)
    files = db.q(
        "SELECT id, project_id, original_filename, file_type, file_size, extraction_status, extraction_note, page_count, created_at "
        "FROM uploaded_files WHERE project_id=? ORDER BY id",
        (pid,),
    )
    sections = db.q(
        "SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord, id",
        (pid,),
    )
    for s in sections:
        s["warnings"] = db.jload(s.pop("warnings_json"), [])
        s["ai_feedback"] = db.jload(s.pop("ai_feedback_json", "{}"), {})
        active = (s["edited_text"] or s["generated_text"] or "").strip()
        s["word_count"] = len(active.split()) if active else 0
    exports = db.q(
        "SELECT id, project_id, format, template_used, renderer, file_size, created_at "
        "FROM document_exports WHERE project_id=? ORDER BY id DESC",
        (pid,),
    )
    return {
        "id": pid,
        "title": row["title"],
        "subject": row["subject"],
        "generation_mode": row["generation_mode"],
        "status": row["status"],
        "extracted_text": row["extracted_text"],
        "doc_settings": db.jload(row["doc_settings_json"], {}),
        "quality_report": db.jload(row["quality_report_json"], {}),
        "job_status": row["job_status"],
        "job_stage": row["job_stage"],
        "job_error": row["job_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "brief": brief,
        "brief_confirmed": bool(brief and brief["confirmed_by_user"]),
        "files": files,
        "sections": sections,
        "exports": exports,
    }


# ---------------------------------------------------------------------------
# Health & Workflow metadata
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return {
        "ok": True,
        "langgraph_stages": len(workflow.WORKFLOW_STAGES),
        "storage": "turso" if db.use_turso() else ("ephemeral_tmp" if db.IS_VERCEL else "local_sqlite"),
    }


@app.get("/api/workflow/graph")
def workflow_graph():
    return {"stages": workflow.WORKFLOW_STAGES}


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

class CreateProjectReq(BaseModel):
    title: str = "Untitled assignment"
    subject: str = ""
    template: str | None = None


@app.post("/api/projects")
def create_project(body: CreateProjectReq):
    settings = db.get_public_settings()
    student = settings.get("default_student_details") or {}
    fmt = settings.get("formatting_preferences") or {}
    initial_doc_settings = {
        **export.DEFAULTS,
        **student,
        **fmt,
        "template": body.template or settings.get("default_template") or "hec_standard",
        "title": "" if body.title == "Untitled assignment" else body.title,
        "course": body.subject or student.get("course") or "",
    }
    ts = db.now()
    pid = db.run(
        "INSERT INTO assignment_projects(title, subject, doc_settings_json, created_at, updated_at) VALUES(?,?,?,?,?)",
        (body.title.strip() or "Untitled assignment", body.subject.strip(), json.dumps(initial_doc_settings), ts, ts),
    )
    return _full_project(_project_or_404(pid))


@app.get("/api/projects")
def list_projects(search: str = "", status: str = "", mode: str = ""):
    clauses = ["(title LIKE ? OR subject LIKE ?)"]
    args: list[Any] = [f"%{search}%", f"%{search}%"]
    if status and status != "all":
        clauses.append("status = ?")
        args.append(status)
    if mode and mode != "all":
        clauses.append("generation_mode = ?")
        args.append(mode)

    rows = db.q(
        f"""SELECT p.id, p.title, p.subject, p.generation_mode, p.status, p.job_status,
                   p.created_at, p.updated_at,
                   (SELECT COUNT(*) FROM assignment_sections s WHERE s.project_id = p.id) AS section_count,
                   (SELECT COUNT(*) FROM document_exports e WHERE e.project_id = p.id) AS export_count,
                   (SELECT COUNT(*) FROM uploaded_files f WHERE f.project_id = p.id) AS file_count
            FROM assignment_projects p
            WHERE {' AND '.join(clauses)}
            ORDER BY p.updated_at DESC""",
        tuple(args),
    )
    return rows


@app.get("/api/projects/{pid}")
def get_project(pid: int):
    return _full_project(_project_or_404(pid))


class PatchProjectReq(BaseModel):
    title: str | None = None
    subject: str | None = None
    generation_mode: str | None = None
    doc_settings: dict[str, Any] | None = None


@app.patch("/api/projects/{pid}")
def patch_project(pid: int, body: PatchProjectReq):
    _project_or_404(pid)
    if body.title is not None and body.title.strip():
        db.run("UPDATE assignment_projects SET title=? WHERE id=?", (body.title.strip(), pid))
    if body.subject is not None:
        db.run("UPDATE assignment_projects SET subject=? WHERE id=?", (body.subject.strip(), pid))
    if body.generation_mode in ("auto", "solve", "rewrite", "improve"):
        db.run("UPDATE assignment_projects SET generation_mode=? WHERE id=?", (body.generation_mode, pid))
    if body.doc_settings is not None:
        db.run("UPDATE assignment_projects SET doc_settings_json=? WHERE id=?", (json.dumps(body.doc_settings), pid))
    db.touch(pid)
    return _full_project(_project_or_404(pid))


@app.post("/api/projects/{pid}/duplicate")
def duplicate_project(pid: int):
    src = _project_or_404(pid)
    ts = db.now()
    new_pid = db.run(
        """INSERT INTO assignment_projects(
            title, subject, generation_mode, status, extracted_text, doc_settings_json, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?)""",
        (
            f"{src['title']} (Copy)",
            src["subject"],
            src["generation_mode"],
            "draft" if src["status"] == "exported" else src["status"],
            src["extracted_text"],
            src["doc_settings_json"],
            ts,
            ts,
        ),
    )
    brief = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    if brief:
        db.run(
            """INSERT INTO assignment_briefs(
                project_id, title, subject, instructions_json, task_verbs_json,
                questions_json, formatting_requirements_json, practical_requirements_json,
                submission_instructions, missing_info_json, recommended_mode, humanize,
                confirmed_by_user, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                new_pid, brief["title"], brief["subject"], brief["instructions_json"], brief["task_verbs_json"],
                brief["questions_json"], brief["formatting_requirements_json"], brief["practical_requirements_json"],
                brief["submission_instructions"], brief["missing_info_json"], brief["recommended_mode"],
                brief["humanize"], brief["confirmed_by_user"], ts,
            ),
        )
    for sec in db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,)):
        db.run(
            """INSERT INTO assignment_sections(
                project_id, ord, question_number, heading, source_text,
                generated_text, edited_text, status, warnings_json, error, ai_score, ai_feedback_json, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                new_pid, sec["ord"], sec["question_number"], sec["heading"], sec["source_text"],
                sec["generated_text"], sec["edited_text"], sec["status"], sec["warnings_json"], "",
                sec.get("ai_score"), sec.get("ai_feedback_json") or "{}", ts,
            ),
        )
    return _full_project(_project_or_404(new_pid))


@app.delete("/api/projects/{pid}")
def delete_project(pid: int):
    _project_or_404(pid)
    for tbl, kind in (("uploaded_files", "upload"), ("document_exports", "export")):
        for r in db.q(f"SELECT storage_path FROM {tbl} WHERE project_id=?", (pid,)):
            Path(r["storage_path"]).unlink(missing_ok=True)
            db.delete_blob(kind, r["storage_path"])
    db.run("DELETE FROM assignment_projects WHERE id=?", (pid,))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Upload & Extraction
# ---------------------------------------------------------------------------

@app.post("/api/projects/{pid}/upload")
async def upload_file(pid: int, file: UploadFile = File(...)):
    _project_or_404(pid)
    data = await file.read()
    try:
        kind = extract.validate_upload(file.filename or "", data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    ext = Path(file.filename or "").suffix.lower()
    mime, _ = mimetypes.guess_type(file.filename or "")
    path = db.save_blob("upload", f"{pid}_{uuid.uuid4().hex}{ext}", data, mime or "")
    fid = db.run(
        "INSERT INTO uploaded_files(project_id, original_filename, file_type, file_size, storage_path, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (pid, Path(file.filename or "file").name, kind, len(data), str(path), db.now()),
    )
    db.touch(pid)
    return {"id": fid, "file_type": kind, "file_size": len(data)}


@app.get("/api/projects/{pid}/files/{fid}/preview")
def preview_file(pid: int, fid: int):
    f = db.q("SELECT * FROM uploaded_files WHERE id=? AND project_id=?", (fid, pid), one=True)
    local_p = db.ensure_local_file("upload", f["storage_path"]) if f else None
    if not f or not local_p:
        raise HTTPException(404, "File not found.")
    mime, _ = mimetypes.guess_type(f["original_filename"])
    return FileResponse(str(local_p), media_type=mime or "application/octet-stream")


@app.delete("/api/projects/{pid}/files/{fid}")
def delete_file(pid: int, fid: int):
    f = db.q("SELECT * FROM uploaded_files WHERE id=? AND project_id=?", (fid, pid), one=True)
    if not f:
        raise HTTPException(404, "File not found.")
    Path(f["storage_path"]).unlink(missing_ok=True)
    db.delete_blob("upload", f["storage_path"])
    db.run("DELETE FROM uploaded_files WHERE id=?", (fid,))
    db.touch(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/extract")
def extract_project_files(pid: int):
    _project_or_404(pid)
    workflow.run_extract_pipeline(pid)
    return _full_project(_project_or_404(pid))


class TextReq(BaseModel):
    text: str


@app.put("/api/projects/{pid}/text")
def update_extracted_text(pid: int, body: TextReq):
    _project_or_404(pid)
    db.run("UPDATE assignment_projects SET extracted_text=?, updated_at=? WHERE id=?", (body.text, db.now(), pid))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Analysis & Brief Confirmation
# ---------------------------------------------------------------------------

@app.post("/api/projects/{pid}/analyze")
def analyze_project(pid: int):
    proj = _project_or_404(pid)
    files = db.q("SELECT id, file_type FROM uploaded_files WHERE project_id=?", (pid,))
    if not proj["extracted_text"].strip() and files:
        workflow.run_extract_pipeline(pid)
        proj = _project_or_404(pid)
    provider, _ = llm.active_model_label()
    has_visual_files = any(f["file_type"] in ("pdf", "image") for f in files)
    if not proj["extracted_text"].strip() and not (provider == "gemini" and has_visual_files):
        raise HTTPException(400, "No assignment text available. Upload a file or enter instructions first.")
    workflow.run_analyze_pipeline(pid)
    return _full_project(_project_or_404(pid))


class BriefSaveReq(BaseModel):
    brief: dict[str, Any]


@app.put("/api/projects/{pid}/brief")
def confirm_brief(pid: int, body: BriefSaveReq):
    proj = _project_or_404(pid)
    b = body.brief
    questions = b.get("questions") or []
    if not questions:
        raise HTTPException(400, "Assignment brief must contain at least one question.")

    fmt_req = {
        "word_limit": b.get("word_limit"),
        "page_limit": b.get("page_limit"),
        "citation_style": b.get("citation_style") or "",
        "format_requirements": b.get("format_requirements") or [],
        "metadata": {
            "ai_summary": b.get("ai_summary") or "",
            "deliverable_type": b.get("deliverable_type") or "mixed",
            "shared_context": b.get("shared_context") or "",
            "mode_reason": b.get("mode_reason") or "",
            "analysis_source": b.get("analysis_source") or "heuristic",
            "analysis_model": b.get("analysis_model") or "",
            "analysis_note": b.get("analysis_note") or "",
            "institution": b.get("institution") or "",
            "department": b.get("department") or "",
            "course_code": b.get("course_code") or "",
            "section": b.get("section") or "",
            "semester": b.get("semester") or "",
            "instructor": b.get("instructor") or "",
            "submission_date": b.get("submission_date") or "",
        },
    }
    ts = db.now()
    db.run(
        """INSERT INTO assignment_briefs(
            project_id, title, subject, instructions_json, task_verbs_json,
            questions_json, formatting_requirements_json, practical_requirements_json,
            submission_instructions, missing_info_json, recommended_mode, humanize,
            confirmed_by_user, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?)
        ON CONFLICT(project_id) DO UPDATE SET
            title=excluded.title, subject=excluded.subject,
            instructions_json=excluded.instructions_json, task_verbs_json=excluded.task_verbs_json,
            questions_json=excluded.questions_json, formatting_requirements_json=excluded.formatting_requirements_json,
            practical_requirements_json=excluded.practical_requirements_json,
            submission_instructions=excluded.submission_instructions,
            missing_info_json=excluded.missing_info_json,
            recommended_mode=excluded.recommended_mode, humanize=excluded.humanize,
            confirmed_by_user=1, updated_at=excluded.updated_at""",
        (
            pid,
            b.get("title") or proj["title"],
            b.get("subject") or "",
            json.dumps(b.get("instructions") or []),
            json.dumps(b.get("task_verbs") or []),
            json.dumps(questions),
            json.dumps(fmt_req),
            json.dumps(b.get("practical_requirements") or []),
            b.get("submission_instructions") or "",
            json.dumps(b.get("missing_info") or []),
            b.get("recommended_mode") or "solve",
            int(bool(b.get("humanize"))),
            ts,
        ),
    )

    # Preserve user edits and generated text for unchanged questions; derive clean descriptive headings
    existing = {s["question_number"]: s for s in db.q("SELECT * FROM assignment_sections WHERE project_id=?", (pid,))}
    db.run("DELETE FROM assignment_sections WHERE project_id=?", (pid,))

    def _derive_heading(qnum: str, qtext: str) -> str:
        first_line = (qtext.splitlines()[0] if qtext else "").strip()
        # Strip trailing "(10 marks)" and stop at first sentence boundary
        title_part = re.sub(r"\(\s*\d+(?:\s*\+\s*\d+)?\s*marks?\s*\)", "", first_line, flags=re.I).strip()
        title_part = re.split(r"[.?!]\s+", title_part, maxsplit=1)[0].strip(" —–-:")
        if 4 <= len(title_part) <= 68 and not re.match(r"^(?:explain|compare|describe|discuss|calculate|write|run|find|define)\b", title_part, re.I):
            return f"Question {qnum}: {title_part}"
        return f"Question {qnum}"

    import re
    for idx, q_item in enumerate(questions):
        qnum = str(q_item.get("number") or idx + 1).strip()
        qtext = str(q_item.get("text") or "").strip()
        prev = existing.get(qnum)
        keep = prev is not None and prev["source_text"].strip() == qtext
        db.run(
            """INSERT INTO assignment_sections(
                project_id, ord, question_number, heading, source_text,
                generated_text, edited_text, status, warnings_json, error, ai_score, ai_feedback_json, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pid,
                idx,
                qnum,
                prev["heading"] if keep else _derive_heading(qnum, qtext),
                qtext,
                prev["generated_text"] if keep else "",
                prev["edited_text"] if keep else "",
                prev["status"] if keep else "pending",
                prev["warnings_json"] if keep else "[]",
                "",
                prev.get("ai_score") if keep else None,
                (prev.get("ai_feedback_json") or "{}") if keep else "{}",
                ts,
            ),
        )

    # Sync extracted/confirmed metadata & cover fields into project & doc_settings
    doc_settings = db.jload(proj["doc_settings_json"], {})
    for src_k, dst_k in (
        ("institution", "institution"),
        ("department", "department"),
        ("course_code", "course_code"),
        ("subject", "course"),
        ("section", "section"),
        ("semester", "semester"),
        ("instructor", "instructor"),
        ("submission_date", "date"),
        ("citation_style", "citation_style"),
    ):
        if b.get(src_k):
            doc_settings[dst_k] = b[src_k]
    db.run(
        "UPDATE assignment_projects SET title=?, subject=?, status='confirmed', doc_settings_json=?, updated_at=? WHERE id=?",
        (b.get("title") or proj["title"], b.get("subject") or proj["subject"], json.dumps(doc_settings), ts, pid),
    )
    return _full_project(_project_or_404(pid))


# ---------------------------------------------------------------------------
# Generation, Sections & Quality Checks
# ---------------------------------------------------------------------------

@app.post("/api/projects/{pid}/generate")
def generate_project(pid: int, bg: BackgroundTasks, force: bool = False):
    proj = _project_or_404(pid)
    brief = _serialize_brief(pid)
    if not brief or not brief["confirmed_by_user"]:
        raise HTTPException(400, "Please confirm the assignment brief before generating content.")
    if proj["job_status"] == "running" and not db.IS_VERCEL:
        raise HTTPException(409, "Generation is already in progress.")
    db.run(
        "UPDATE assignment_projects SET job_status='running', job_stage='route_generation_mode', job_error='' WHERE id=?",
        (pid,),
    )
    if db.IS_VERCEL:
        # Serverless functions freeze after returning response; run parallel generation inline on Vercel
        workflow.run_generate_pipeline(pid, force)
        return {"started": True, "completed": True}
    bg.add_task(workflow.run_generate_pipeline, pid, force)
    return {"started": True}


class SectionUpdateReq(BaseModel):
    edited_text: str | None = None
    heading: str | None = None


@app.put("/api/projects/{pid}/sections/{sid}")
def update_section(pid: int, sid: int, body: SectionUpdateReq):
    sec = db.q("SELECT * FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True)
    if not sec:
        raise HTTPException(404, "Section not found.")
    ts = db.now()
    if body.edited_text is not None:
        db.run(
            "UPDATE assignment_sections SET edited_text=?, status='edited', updated_at=? WHERE id=?",
            (body.edited_text, ts, sid),
        )
    if body.heading is not None:
        db.run("UPDATE assignment_sections SET heading=?, updated_at=? WHERE id=?", (body.heading.strip(), ts, sid))
    workflow.run_document_quality_check(pid)
    db.touch(pid)
    return _full_project(_project_or_404(pid))


class NewSectionReq(BaseModel):
    heading: str = "New Section"
    question_number: str = ""
    source_text: str = ""


@app.post("/api/projects/{pid}/sections")
def add_section(pid: int, body: NewSectionReq | None = None):
    _project_or_404(pid)
    nxt = db.q("SELECT COALESCE(MAX(ord), -1) + 1 AS n FROM assignment_sections WHERE project_id=?", (pid,), one=True)["n"]
    heading = (body.heading if body else "New Section").strip() or f"Section {nxt + 1}"
    qnum = (body.question_number if body and body.question_number else str(nxt + 1)).strip()
    src = body.source_text if body else ""
    db.run(
        "INSERT INTO assignment_sections(project_id, ord, question_number, heading, source_text, status, updated_at) "
        "VALUES(?,?,?,?,?,'edited',?)",
        (pid, nxt, qnum, heading, src, db.now()),
    )
    db.touch(pid)
    return _full_project(_project_or_404(pid))


class ReorderSectionsReq(BaseModel):
    section_ids: list[int]


@app.post("/api/projects/{pid}/sections/reorder")
def reorder_sections(pid: int, body: ReorderSectionsReq):
    _project_or_404(pid)
    for idx, sid in enumerate(body.section_ids):
        db.run("UPDATE assignment_sections SET ord=? WHERE id=? AND project_id=?", (idx, sid, pid))
    db.touch(pid)
    return _full_project(_project_or_404(pid))


@app.delete("/api/projects/{pid}/sections/{sid}")
def delete_section(pid: int, sid: int):
    db.run("DELETE FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid))
    workflow.run_document_quality_check(pid)
    db.touch(pid)
    return _full_project(_project_or_404(pid))


class RegenerateReq(BaseModel):
    tone: str = ""
    detail: str = ""
    length: str = ""
    instruction: str = ""
    humanize: bool | None = None


@app.post("/api/projects/{pid}/sections/{sid}/regenerate")
def regenerate_section(pid: int, sid: int, body: RegenerateReq | None = None):
    _project_or_404(pid)
    if not db.q("SELECT id FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True):
        raise HTTPException(404, "Section not found.")
    req = body or RegenerateReq()
    try:
        workflow.regenerate_single_section(
            pid,
            sid,
            tone=req.tone,
            detail=req.detail,
            length=req.length,
            instruction=req.instruction,
            apply_humanize=req.humanize,
        )
    except llm.LLMError as e:
        raise HTTPException(502, str(e))
    return _full_project(_project_or_404(pid))


@app.post("/api/projects/{pid}/sections/{sid}/humanize")
def humanize_section(pid: int, sid: int):
    _project_or_404(pid)
    sec = db.q("SELECT * FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True)
    if not sec:
        raise HTTPException(404, "Section not found.")
    text = (sec["edited_text"] or sec["generated_text"] or "").strip()
    if not text:
        raise HTTPException(400, "Nothing to humanize in this section yet.")
    try:
        rewritten = workflow.humanize_text(text)
    except llm.LLMError as e:
        raise HTTPException(502, str(e))
    db.run(
        "UPDATE assignment_sections SET edited_text=?, status='edited', updated_at=? WHERE id=?",
        (rewritten, db.now(), sid),
    )
    workflow.run_document_quality_check(pid)
    db.touch(pid)
    return _full_project(_project_or_404(pid))


@app.post("/api/projects/{pid}/sections/{sid}/revert")
def revert_section(pid: int, sid: int):
    sec = db.q("SELECT * FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True)
    if not sec:
        raise HTTPException(404, "Section not found.")
    if not sec["generated_text"].strip():
        raise HTTPException(400, "No AI-generated draft available to revert to.")
    db.run(
        "UPDATE assignment_sections SET edited_text='', status='done', updated_at=? WHERE id=?",
        (db.now(), sid),
    )
    workflow.run_document_quality_check(pid)
    db.touch(pid)
    return _full_project(_project_or_404(pid))


@app.post("/api/projects/{pid}/sections/{sid}/critique-improve")
def critique_improve_section(pid: int, sid: int):
    _project_or_404(pid)
    if not db.q("SELECT id FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True):
        raise HTTPException(404, "Section not found.")
    try:
        workflow.improve_section_with_critic(pid, sid)
    except llm.LLMError as e:
        raise HTTPException(502, str(e))
    return _full_project(_project_or_404(pid))


@app.get("/api/projects/{pid}/sections/{sid}/verification")
def get_section_verification(pid: int, sid: int):
    sec = db.q("SELECT * FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True)
    if not sec:
        raise HTTPException(404, "Section not found.")
    brief_row = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    brief_dict = (
        {"formatting_requirements": db.jload(brief_row["formatting_requirements_json"], {})}
        if brief_row
        else {}
    )
    shared_context, deliverable_type = workflow._build_shared_context(pid, brief_dict)
    gt = verifier.compute_verified_ground_truth(sec.get("source_text") or "", shared_context=shared_context)
    active = (sec["edited_text"] or sec["generated_text"] or "").strip()
    qa_errors = verifier.audit_section_output(active, gt) if active else []
    return {
        "section_id": sid,
        "deliverable_type": deliverable_type,
        "solvers": gt.get("solvers") or [],
        "summary_block": gt.get("summary_block") or "",
        "qa_errors": qa_errors,
        "passed": len(qa_errors) == 0,
        "ai_score": sec.get("ai_score"),
        "ai_feedback": db.jload(sec.get("ai_feedback_json") or "{}", {}),
    }


@app.post("/api/projects/{pid}/quality-check")
def quality_check(pid: int):
    _project_or_404(pid)
    report = workflow.run_document_quality_check(pid)
    return report


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

class ExportReq(BaseModel):
    formats: list[str] = ["docx", "pdf"]


@app.post("/api/projects/{pid}/export")
def export_project(pid: int, body: ExportReq):
    _project_or_404(pid)
    formats = [f for f in body.formats if f in ("docx", "pdf")]
    if not formats:
        raise HTTPException(400, "Select at least one export format (DOCX or PDF).")
    sections = db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,))
    unanswered = [s["question_number"] for s in sections if not (s["edited_text"] or s["generated_text"]).strip()]
    if not sections or unanswered:
        raise HTTPException(400, f"Cannot export with unanswered sections: {', '.join(unanswered) or 'none created'}.")

    res = workflow.run_export_pipeline(pid, formats)
    return {
        "notes": res.get("export_notes") or [],
        "stages": res.get("stage_log") or [],
        "project": _full_project(_project_or_404(pid)),
    }


@app.get("/api/projects/{pid}/exports")
def list_exports(pid: int):
    return _full_project(_project_or_404(pid))["exports"]


@app.get("/api/exports/{eid}/download")
def download_export(eid: int):
    exp = db.q("SELECT * FROM document_exports WHERE id=?", (eid,), one=True)
    local_p = db.ensure_local_file("export", exp["storage_path"]) if exp else None
    if not exp or not local_p:
        raise HTTPException(404, "Export file not found.")
    proj = db.q("SELECT title, doc_settings_json FROM assignment_projects WHERE id=?", (exp["project_id"],), one=True)
    cfg = db.jload(proj["doc_settings_json"], {}) if proj else {}
    parts = [
        str(cfg.get("course_code") or "").strip(),
        str(cfg.get("title") or (proj["title"] if proj else "assignment")).strip(),
        str(cfg.get("student_id") or "").strip(),
    ]
    raw_name = "_".join(p for p in parts if p)
    safe = "".join(ch for ch in raw_name if ch.isalnum() or ch in " -_")[:75].strip().replace(" ", "_") or "assignment"
    return FileResponse(str(local_p), filename=f"{safe}.{exp['format']}")


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

class SettingsUpdateReq(BaseModel):
    ai_provider: str | None = None
    ai_model: str | None = None
    api_key: str | None = None
    local_endpoint: str | None = None
    default_template: str | None = None
    default_humanize: bool | None = None
    default_student_details: dict[str, Any] | None = None
    formatting_preferences: dict[str, Any] | None = None


@app.get("/api/settings")
def get_settings():
    return db.get_public_settings()


@app.put("/api/settings")
def put_settings(body: SettingsUpdateReq):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return db.update_settings(patch)


@app.post("/api/settings/test-connection")
def test_ai_connection():
    try:
        return llm.test_connection()
    except llm.LLMError as e:
        raise HTTPException(502, str(e))


class FetchModelsReq(BaseModel):
    api_key: str = ""


@app.post("/api/settings/models")
def fetch_gemini_models(body: FetchModelsReq | None = None):
    try:
        models = llm.list_gemini_models((body.api_key if body else "") or "")
        return {"models": models, "default": llm.DEFAULT_GEMINI_MODEL}
    except llm.LLMError as e:
        raise HTTPException(502, str(e))


# ---------------------------------------------------------------------------
# University Logos & Centered Section Images (Assets)
# ---------------------------------------------------------------------------

def _save_image_asset(prefix: str, filename: str, data: bytes) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        raise HTTPException(400, "Only PNG and JPG/JPEG images are supported.")
    if not data or len(data) > 10 * 1024 * 1024:
        raise HTTPException(400, "Image must be non-empty and under 10 MB.")
    if not (data.startswith(b"\x89PNG") or data.startswith(b"\xff\xd8")):
        raise HTTPException(400, "File content does not match a valid PNG or JPEG image.")
    out_name = f"{prefix}_{uuid.uuid4().hex[:10]}{ext}"
    mime, _ = mimetypes.guess_type(out_name)
    db.save_blob("asset", out_name, data, mime or "image/png")
    return out_name


@app.get("/api/assets/{filename}")
def get_asset(filename: str):
    safe = Path(filename).name
    path = db.ensure_local_file("asset", safe)
    if not path or not path.is_file():
        raise HTTPException(404, "Asset not found.")
    mime, _ = mimetypes.guess_type(safe)
    return FileResponse(str(path), media_type=mime or "image/png")


@app.post("/api/projects/{pid}/logo")
async def upload_project_logo(pid: int, file: UploadFile = File(...)):
    proj = _project_or_404(pid)
    data = await file.read()
    name = _save_image_asset(f"logo_p{pid}", file.filename or "logo.png", data)
    cfg = db.jload(proj["doc_settings_json"], {})
    cfg["logo_filename"] = name
    db.run("UPDATE assignment_projects SET doc_settings_json=?, updated_at=? WHERE id=?", (json.dumps(cfg), db.now(), pid))
    return {"logo_filename": name, "url": f"/api/assets/{name}", "project": _full_project(_project_or_404(pid))}


@app.delete("/api/projects/{pid}/logo")
def remove_project_logo(pid: int):
    proj = _project_or_404(pid)
    cfg = db.jload(proj["doc_settings_json"], {})
    cfg["logo_filename"] = ""
    db.run("UPDATE assignment_projects SET doc_settings_json=?, updated_at=? WHERE id=?", (json.dumps(cfg), db.now(), pid))
    return _full_project(_project_or_404(pid))


@app.post("/api/settings/logo")
async def upload_default_logo(file: UploadFile = File(...)):
    data = await file.read()
    name = _save_image_asset("logo_default", file.filename or "logo.png", data)
    updated = db.update_settings({"default_student_details": {"logo_filename": name}})
    return {"logo_filename": name, "url": f"/api/assets/{name}", "settings": updated}


@app.delete("/api/settings/logo")
def remove_default_logo():
    updated = db.update_settings({"default_student_details": {"logo_filename": ""}})
    return updated


@app.post("/api/projects/{pid}/images")
async def upload_section_image(pid: int, file: UploadFile = File(...), caption: str = ""):
    _project_or_404(pid)
    data = await file.read()
    name = _save_image_asset(f"fig_p{pid}", file.filename or "figure.png", data)
    cap = caption.strip() or Path(file.filename or "Figure").stem.replace("_", " ").replace("-", " ")
    return {
        "filename": name,
        "url": f"/api/assets/{name}",
        "markdown": f"\n![{cap}](asset://{name})\n",
    }


# ---------------------------------------------------------------------------
# Multiple Student Profiles & Saved Courses API
# ---------------------------------------------------------------------------

class ProfileCreateReq(BaseModel):
    label: str
    student_name: str = ""
    student_id: str = ""
    institution: str = ""
    department: str = ""
    section: str = ""
    semester: str = ""
    logo_filename: str = ""
    is_default: bool = False


class ProfilePatchReq(BaseModel):
    label: str | None = None
    student_name: str | None = None
    student_id: str | None = None
    institution: str | None = None
    department: str | None = None
    section: str | None = None
    semester: str | None = None
    logo_filename: str | None = None
    is_default: bool | None = None


@app.get("/api/profiles")
def api_list_profiles():
    return db.list_profiles()


@app.post("/api/profiles")
def api_create_profile(body: ProfileCreateReq):
    return db.create_profile(**body.model_dump())


@app.patch("/api/profiles/{profile_id}")
def api_patch_profile(profile_id: int, body: ProfilePatchReq):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    updated = db.update_profile(profile_id, patch)
    if not updated:
        raise HTTPException(404, "Student profile not found.")
    return updated


@app.post("/api/profiles/{profile_id}/logo")
async def api_upload_profile_logo(profile_id: int, file: UploadFile = File(...)):
    if not db.get_profile(profile_id):
        raise HTTPException(404, "Student profile not found.")
    data = await file.read()
    name = _save_image_asset(f"logo_prof{profile_id}", file.filename or "logo.png", data)
    updated = db.update_profile(profile_id, {"logo_filename": name})
    return {"logo_filename": name, "url": f"/api/assets/{name}", "profile": updated}


@app.delete("/api/profiles/{profile_id}")
def api_delete_profile(profile_id: int):
    if not db.delete_profile(profile_id):
        raise HTTPException(404, "Student profile not found.")
    return {"ok": True}


class CourseCreateReq(BaseModel):
    course_code: str = ""
    course_name: str
    instructor: str = ""
    citation_style: str = "APA"


@app.get("/api/courses")
def api_list_courses():
    return db.list_courses()


@app.post("/api/courses")
def api_create_course(body: CourseCreateReq):
    if not body.course_name.strip():
        raise HTTPException(400, "Course name is required.")
    return db.create_course(body.course_code, body.course_name, body.instructor, body.citation_style)


@app.delete("/api/courses/{course_id}")
def api_delete_course(course_id: int):
    if not db.delete_course(course_id):
        raise HTTPException(404, "Course not found.")
    return {"ok": True}
