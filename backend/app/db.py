"""SQLite persistence matching Section 8 of Project MD.md."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IS_VERCEL = bool(os.environ.get("VERCEL"))
DATA_DIR = (
    Path(os.environ["ASSIGNMENT_DATA_DIR"])
    if os.environ.get("ASSIGNMENT_DATA_DIR")
    else (Path("/tmp/assignment_maker_data") if IS_VERCEL else Path(__file__).resolve().parent.parent / "data")
)
UPLOADS_DIR = DATA_DIR / "uploads"
EXPORTS_DIR = DATA_DIR / "exports"
ASSETS_DIR = DATA_DIR / "assets"
DB_PATH = DATA_DIR / "app.db"

for _d in (DATA_DIR, UPLOADS_DIR, EXPORTS_DIR, ASSETS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

SCHEMA_VERSION = 2

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assignment_projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT 'Untitled assignment',
    subject TEXT NOT NULL DEFAULT '',
    generation_mode TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'draft',
    extracted_text TEXT NOT NULL DEFAULT '',
    doc_settings_json TEXT NOT NULL DEFAULT '{}',
    quality_report_json TEXT NOT NULL DEFAULT '{}',
    job_status TEXT NOT NULL DEFAULT 'idle',
    job_stage TEXT NOT NULL DEFAULT '',
    job_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS uploaded_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES assignment_projects(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL,
    file_type TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    storage_path TEXT NOT NULL,
    extraction_status TEXT NOT NULL DEFAULT 'pending',
    extraction_note TEXT NOT NULL DEFAULT '',
    page_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assignment_briefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL UNIQUE REFERENCES assignment_projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    instructions_json TEXT NOT NULL DEFAULT '[]',
    task_verbs_json TEXT NOT NULL DEFAULT '[]',
    questions_json TEXT NOT NULL DEFAULT '[]',
    formatting_requirements_json TEXT NOT NULL DEFAULT '{}',
    practical_requirements_json TEXT NOT NULL DEFAULT '[]',
    submission_instructions TEXT NOT NULL DEFAULT '',
    missing_info_json TEXT NOT NULL DEFAULT '[]',
    recommended_mode TEXT NOT NULL DEFAULT 'solve',
    humanize INTEGER NOT NULL DEFAULT 0,
    confirmed_by_user INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assignment_sections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES assignment_projects(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL DEFAULT 0,
    question_number TEXT NOT NULL DEFAULT '1',
    heading TEXT NOT NULL DEFAULT '',
    source_text TEXT NOT NULL DEFAULT '',
    generated_text TEXT NOT NULL DEFAULT '',
    edited_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_exports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES assignment_projects(id) ON DELETE CASCADE,
    format TEXT NOT NULL,
    template_used TEXT NOT NULL DEFAULT 'clean_academic',
    renderer TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    storage_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    default_student_details_json TEXT NOT NULL DEFAULT '{}',
    default_template TEXT NOT NULL DEFAULT 'clean_academic',
    ai_provider TEXT NOT NULL DEFAULT 'mock',
    ai_model TEXT NOT NULL DEFAULT '',
    api_key TEXT NOT NULL DEFAULT '',
    local_endpoint TEXT NOT NULL DEFAULT '',
    formatting_preferences_json TEXT NOT NULL DEFAULT '{}',
    default_humanize INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""

DEFAULT_STUDENT_DETAILS = {
    "institution": "",
    "department": "",
    "student_name": "",
    "student_id": "",
    "section": "",
    "semester": "",
    "course_code": "",
    "course": "",
    "instructor": "",
    "logo_filename": "",
}

DEFAULT_FORMATTING_PREFS = {
    "font": "Times New Roman",
    "font_size": 12,
    "heading_style": "hec",
    "alignment": "justify",
    "text_color": "black",
    "line_spacing": 1.5,
    "margin_cm": 2.54,
    "center_tables": True,
    "center_images": True,
    "page_numbers": True,
    "cover_page": True,
    "toc": False,
    "citation_style": "APA",
    "custom_instructions": "",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    c.execute("PRAGMA busy_timeout = 15000")
    return c


def init() -> None:
    with conn() as c:
        if not IS_VERCEL:
            c.execute("PRAGMA journal_mode = WAL")
        c.executescript(SCHEMA)
        c.execute(
            "INSERT INTO schema_meta(key, value) VALUES('version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        exists = c.execute("SELECT id FROM user_settings WHERE id = 1").fetchone()
        if not exists:
            env_gemini = os.environ.get("GEMINI_API_KEY", "").strip()
            env_openai = os.environ.get("OPENAI_API_KEY", "").strip()
            env_provider = os.environ.get("AI_PROVIDER", "").strip().lower()
            if not env_provider:
                env_provider = "gemini" if env_gemini else ("openai" if env_openai else "mock")
            env_key = env_gemini if env_provider == "gemini" else (env_openai if env_provider == "openai" else "")
            env_model = os.environ.get("AI_MODEL", "").strip() or (
                "gemini-2.5-flash" if env_provider == "gemini" else ""
            )
            c.execute(
                """INSERT INTO user_settings(
                    id, default_student_details_json, default_template,
                    ai_provider, ai_model, api_key, local_endpoint,
                    formatting_preferences_json, default_humanize, updated_at
                ) VALUES (1, ?, 'hec_standard', ?, ?, ?, '', ?, 0, ?)""",
                (
                    json.dumps(DEFAULT_STUDENT_DETAILS),
                    env_provider,
                    env_model,
                    env_key,
                    json.dumps(DEFAULT_FORMATTING_PREFS),
                    now(),
                ),
            )


def q(sql: str, args: tuple = (), one: bool = False) -> Any:
    with conn() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    return (rows[0] if rows else None) if one else rows


def run(sql: str, args: tuple = ()) -> int:
    with conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid or 0


def touch(pid: int) -> None:
    run("UPDATE assignment_projects SET updated_at=? WHERE id=?", (now(), pid))


def jload(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except Exception:
        return default


def get_raw_settings() -> dict[str, Any]:
    row = q("SELECT * FROM user_settings WHERE id = 1", one=True)
    if not row:
        init()
        row = q("SELECT * FROM user_settings WHERE id = 1", one=True)
    return {
        "ai_provider": row["ai_provider"],
        "ai_model": row["ai_model"],
        "api_key": row["api_key"],
        "local_endpoint": row["local_endpoint"],
        "default_template": row["default_template"],
        "default_humanize": bool(row["default_humanize"]),
        "default_student_details": {
            **DEFAULT_STUDENT_DETAILS,
            **jload(row["default_student_details_json"], {}),
        },
        "formatting_preferences": {
            **DEFAULT_FORMATTING_PREFS,
            **jload(row["formatting_preferences_json"], {}),
        },
    }


def get_public_settings() -> dict[str, Any]:
    s = get_raw_settings()
    has_key = bool(s.pop("api_key"))
    s["has_api_key"] = has_key
    return s


def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
    cur = get_raw_settings()
    ai_provider = patch.get("ai_provider", cur["ai_provider"])
    ai_model = patch.get("ai_model", cur["ai_model"])
    local_endpoint = patch.get("local_endpoint", cur["local_endpoint"])
    default_template = patch.get("default_template", cur["default_template"])
    default_humanize = int(bool(patch.get("default_humanize", cur["default_humanize"])))

    api_key = cur["api_key"]
    if "api_key" in patch and patch["api_key"] is not None:
        if patch["api_key"] == "__CLEAR__":
            api_key = ""
        elif patch["api_key"] != "":
            api_key = patch["api_key"]

    student = cur["default_student_details"]
    if "default_student_details" in patch and isinstance(patch["default_student_details"], dict):
        student = {**student, **patch["default_student_details"]}

    fmt = cur["formatting_preferences"]
    if "formatting_preferences" in patch and isinstance(patch["formatting_preferences"], dict):
        fmt = {**fmt, **patch["formatting_preferences"]}

    run(
        """UPDATE user_settings SET
            ai_provider=?, ai_model=?, api_key=?, local_endpoint=?,
            default_template=?, default_humanize=?,
            default_student_details_json=?, formatting_preferences_json=?, updated_at=?
           WHERE id = 1""",
        (
            ai_provider,
            ai_model,
            api_key,
            local_endpoint,
            default_template,
            default_humanize,
            json.dumps(student),
            json.dumps(fmt),
            now(),
        ),
    )
    return get_public_settings()
