"""SQLite + optional hosted Turso (LibSQL Hrana HTTP) persistence matching Section 8 of Project MD.md."""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx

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

# Primary Discord guild keeps using the default backend/data/app.db; every other Discord server
# automatically gets its own completely isolated SQLite DB & storage under backend/data/guilds/<guild_id>/.
PRIMARY_GUILD_ID = int(os.environ.get("PRIMARY_DISCORD_GUILD_ID", "1586756641620230234"))

_CTX_DB_PATH: ContextVar[Path | None] = ContextVar("aam_db_path", default=None)
_CTX_UPLOADS_DIR: ContextVar[Path | None] = ContextVar("aam_uploads_dir", default=None)
_CTX_EXPORTS_DIR: ContextVar[Path | None] = ContextVar("aam_exports_dir", default=None)
_CTX_ASSETS_DIR: ContextVar[Path | None] = ContextVar("aam_assets_dir", default=None)
_INITIALIZED_GUILDS: set[str] = set()
_INITIALIZED_TARGETS: set[str] = set()
_TURSO_CLIENT: httpx.Client | None = None
_TURSO_CLIENT_KEY: tuple[str, str] | None = None


def _turso_config() -> tuple[str, str]:
    """Return (https_pipeline_url, auth_token) if hosted Turso is configured for the active context."""
    # Per-guild local SQLite override (Discord isolated servers) stays on local SQLite unless explicitly overridden
    if _CTX_DB_PATH.get() is not None:
        return "", ""
    raw_url = (os.environ.get("TURSO_DATABASE_URL") or "").strip()
    token = (os.environ.get("TURSO_AUTH_TOKEN") or "").strip()
    if not raw_url or not token:
        return "", ""
    if raw_url.startswith("libsql://"):
        base = "https://" + raw_url[len("libsql://"):]
    elif raw_url.startswith(("http://", "https://")):
        base = raw_url
    else:
        base = "https://" + raw_url
    base = base.rstrip("/")
    if not base.endswith("/v2/pipeline"):
        base = base + "/v2/pipeline"
    return base, token


def use_turso() -> bool:
    url, token = _turso_config()
    return bool(url and token)


def _get_turso_client(url: str, token: str) -> httpx.Client:
    global _TURSO_CLIENT, _TURSO_CLIENT_KEY
    key = (url, token)
    if _TURSO_CLIENT is None or _TURSO_CLIENT_KEY != key:
        if _TURSO_CLIENT is not None:
            try:
                _TURSO_CLIENT.close()
            except Exception:
                pass
        _TURSO_CLIENT = httpx.Client(
            timeout=15.0,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        _TURSO_CLIENT_KEY = key
    return _TURSO_CLIENT


def _hrana_encode_arg(val: Any) -> dict[str, Any]:
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    if isinstance(val, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(val)).decode("ascii")}
    return {"type": "text", "value": str(val)}


def _hrana_decode_val(cell: dict[str, Any]) -> Any:
    t = cell.get("type")
    if t == "null" or t is None:
        return None
    if t == "integer":
        return int(cell["value"])
    if t == "float":
        return float(cell["value"])
    if t == "blob":
        return base64.b64decode(cell.get("base64") or "")
    return cell.get("value", "")


def _turso_pipeline(statements: list[tuple[str, tuple[Any, ...]]]) -> list[dict[str, Any]]:
    """Execute one or more SQL statements in a single Turso Hrana HTTP /v2/pipeline round-trip."""
    url, token = _turso_config()
    if not url or not token:
        raise RuntimeError("Turso is not configured.")
    reqs: list[dict[str, Any]] = []
    for sql, args in statements:
        stmt: dict[str, Any] = {"sql": sql}
        if args:
            stmt["args"] = [_hrana_encode_arg(a) for a in args]
        reqs.append({"type": "execute", "stmt": stmt})
    reqs.append({"type": "close"})

    client = _get_turso_client(url, token)
    resp = client.post(url, json={"requests": reqs})
    resp.raise_for_status()
    data = resp.json()
    results = data.get("results") or []
    out: list[dict[str, Any]] = []
    for idx in range(len(statements)):
        item = results[idx] if idx < len(results) else {}
        if item.get("type") == "error":
            err = item.get("error") or {}
            raise RuntimeError(f"Turso SQL error ({err.get('code', 'ERR')}): {err.get('message', 'unknown')}")
        res_obj = ((item.get("response") or {}).get("result")) or {}
        cols = [c.get("name") or f"col_{i}" for i, c in enumerate(res_obj.get("cols") or [])]
        rows = [
            {cols[i]: _hrana_decode_val(cell) for i, cell in enumerate(row)}
            for row in (res_obj.get("rows") or [])
        ]
        raw_lid = res_obj.get("last_insert_rowid")
        out.append({
            "rows": rows,
            "lastrowid": int(raw_lid) if raw_lid not in (None, "") else 0,
            "affected": int(res_obj.get("affected_row_count") or 0),
        })
    return out


def active_db_path() -> Path:
    return _CTX_DB_PATH.get() or DB_PATH


def active_uploads_dir() -> Path:
    return _CTX_UPLOADS_DIR.get() or UPLOADS_DIR


def active_exports_dir() -> Path:
    return _CTX_EXPORTS_DIR.get() or EXPORTS_DIR


def active_assets_dir() -> Path:
    return _CTX_ASSETS_DIR.get() or ASSETS_DIR


@contextmanager
def guild_context(guild_id: int | str | None) -> Iterator[None]:
    """Bind the active async task / thread to an isolated per-server SQLite DB & file directory."""
    if guild_id is None or str(guild_id).strip() == "" or str(guild_id) == str(PRIMARY_GUILD_ID):
        yield
        return

    gid_str = "".join(ch for ch in str(guild_id) if ch.isalnum() or ch in "-_")
    if not gid_str:
        yield
        return

    g_root = DATA_DIR / "guilds" / gid_str
    g_db = g_root / "app.db"
    g_up = g_root / "uploads"
    g_ex = g_root / "exports"
    g_as = g_root / "assets"
    for _d in (g_root, g_up, g_ex, g_as):
        _d.mkdir(parents=True, exist_ok=True)

    # Read ONLY AI provider/key from primary DB before switching context (never copy student profiles/courses/projects!)
    need_seed = str(g_db) not in _INITIALIZED_GUILDS
    primary_ai: dict[str, str] | None = None
    if need_seed and not g_db.exists() and DB_PATH.exists():
        try:
            pcon = sqlite3.connect(DB_PATH, timeout=10)
            pcon.row_factory = sqlite3.Row
            prow = pcon.execute("SELECT ai_provider, ai_model, api_key, local_endpoint FROM user_settings WHERE id = 1").fetchone()
            if prow:
                primary_ai = dict(prow)
            pcon.close()
        except Exception:
            primary_ai = None

    t_db = _CTX_DB_PATH.set(g_db)
    t_up = _CTX_UPLOADS_DIR.set(g_up)
    t_ex = _CTX_EXPORTS_DIR.set(g_ex)
    t_as = _CTX_ASSETS_DIR.set(g_as)
    try:
        if need_seed:
            init()
            if primary_ai and primary_ai.get("api_key"):
                cur_s = get_raw_settings()
                if not cur_s.get("api_key"):
                    update_settings({
                        "ai_provider": primary_ai.get("ai_provider") or "gemini",
                        "ai_model": primary_ai.get("ai_model") or "gemini-3.8-flash",
                        "api_key": primary_ai.get("api_key") or "",
                        "local_endpoint": primary_ai.get("local_endpoint") or "",
                    })
            _INITIALIZED_GUILDS.add(str(g_db))
        yield
    finally:
        _CTX_DB_PATH.reset(t_db)
        _CTX_UPLOADS_DIR.reset(t_up)
        _CTX_EXPORTS_DIR.reset(t_ex)
        _CTX_ASSETS_DIR.reset(t_as)

for _d in (DATA_DIR, UPLOADS_DIR, EXPORTS_DIR, ASSETS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

SCHEMA_VERSION = 3

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS assignment_projects (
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
    )""",
    """CREATE TABLE IF NOT EXISTS uploaded_files (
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
    )""",
    """CREATE TABLE IF NOT EXISTS assignment_briefs (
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
    )""",
    """CREATE TABLE IF NOT EXISTS assignment_sections (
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
        ai_score REAL DEFAULT NULL,
        ai_feedback_json TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS document_exports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES assignment_projects(id) ON DELETE CASCADE,
        format TEXT NOT NULL,
        template_used TEXT NOT NULL DEFAULT 'clean_academic',
        renderer TEXT NOT NULL DEFAULT '',
        file_size INTEGER NOT NULL DEFAULT 0,
        storage_path TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS user_settings (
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
    )""",
    """CREATE TABLE IF NOT EXISTS student_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        label TEXT NOT NULL,
        student_name TEXT NOT NULL DEFAULT '',
        student_id TEXT NOT NULL DEFAULT '',
        institution TEXT NOT NULL DEFAULT '',
        department TEXT NOT NULL DEFAULT '',
        section TEXT NOT NULL DEFAULT '',
        semester TEXT NOT NULL DEFAULT '',
        logo_filename TEXT NOT NULL DEFAULT '',
        is_default INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS courses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        course_code TEXT NOT NULL DEFAULT '',
        course_name TEXT NOT NULL,
        instructor TEXT NOT NULL DEFAULT '',
        citation_style TEXT NOT NULL DEFAULT 'APA',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS blob_storage (
        key TEXT PRIMARY KEY,
        mime_type TEXT NOT NULL DEFAULT '',
        data_base64 TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
)

SCHEMA = "PRAGMA foreign_keys = ON;\n" + ";\n".join(SCHEMA_STATEMENTS) + ";\n"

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
    c = sqlite3.connect(active_db_path(), timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    c.execute("PRAGMA busy_timeout = 15000")
    return c


def _default_settings_seed_tuple() -> tuple[Any, ...]:
    env_gemini = os.environ.get("GEMINI_API_KEY", "").strip()
    env_openai = os.environ.get("OPENAI_API_KEY", "").strip()
    env_provider = os.environ.get("AI_PROVIDER", "").strip().lower()
    if not env_provider:
        env_provider = "gemini" if env_gemini else ("openai" if env_openai else "mock")
    env_key = env_gemini if env_provider == "gemini" else (env_openai if env_provider == "openai" else "")
    env_model = os.environ.get("AI_MODEL", "").strip() or (
        "gemini-3.8-flash" if env_provider == "gemini" else ""
    )
    return (
        json.dumps(DEFAULT_STUDENT_DETAILS),
        env_provider,
        env_model,
        env_key,
        json.dumps(DEFAULT_FORMATTING_PREFS),
        now(),
    )


def _target_cache_key() -> str:
    url, _ = _turso_config()
    return f"turso:{url}" if url else f"sqlite:{active_db_path()}"


def batch(statements: list[tuple[str, tuple[Any, ...]]]) -> list[dict[str, Any]]:
    """Execute multiple SQL statements in a single batched round-trip (Turso pipeline or local transaction)."""
    if not statements:
        return []
    if use_turso():
        return _turso_pipeline(statements)
    out: list[dict[str, Any]] = []
    with conn() as c:
        for sql, args in statements:
            cur = c.execute(sql, args)
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            out.append({"rows": rows, "lastrowid": cur.lastrowid or 0, "affected": cur.rowcount or 0})
    return out


def init(force: bool = False) -> None:
    """
    Fast-path schema initializer:
      - Warm container: 0 queries (cached per DB target).
      - Cold container on an already-migrated DB: 1 single query checking schema_meta.version & user_settings.
      - Fresh / legacy DB: 1 single batched pipeline call instead of a 20-30 query migration waterfall.
    """
    tkey = _target_cache_key()
    if not force and tkey in _INITIALIZED_TARGETS:
        return

    # 1. Fast-path single-query version check (skips all CREATE TABLE / PRAGMA checks when up-to-date)
    current_ver: int | None = None
    has_settings = False
    try:
        res = q(
            "SELECT (SELECT value FROM schema_meta WHERE key = 'version') AS v, "
            "(SELECT id FROM user_settings WHERE id = 1) AS s",
            one=True,
        )
        if res:
            if res.get("v") is not None and str(res["v"]).isdigit():
                current_ver = int(res["v"])
            has_settings = res.get("s") is not None
        if current_ver == SCHEMA_VERSION and has_settings:
            _INITIALIZED_TARGETS.add(tkey)
            return
    except Exception:
        # Fresh database where schema_meta or user_settings does not exist yet
        current_ver = None

    # 2. Single batched migration call (1 HTTP pipeline on Turso, 1 transaction on SQLite)
    if not use_turso() and not IS_VERCEL:
        try:
            with conn() as c:
                c.execute("PRAGMA journal_mode = WAL")
        except Exception:
            pass

    stmts: list[tuple[str, tuple[Any, ...]]] = [(s, ()) for s in SCHEMA_STATEMENTS]
    stmts.append((
        "INSERT INTO schema_meta(key, value) VALUES('version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),),
    ))
    stmts.append((
        """INSERT OR IGNORE INTO user_settings(
            id, default_student_details_json, default_template,
            ai_provider, ai_model, api_key, local_endpoint,
            formatting_preferences_json, default_humanize, updated_at
        ) VALUES (1, ?, 'hec_standard', ?, ?, ?, '', ?, 0, ?)""",
        _default_settings_seed_tuple(),
    ))
    batch(stmts)

    # 3. Additive column migrations ONLY when upgrading a legacy DB (< v2)
    if current_ver is not None and current_ver < 2:
        cols_rows = q("PRAGMA table_info(assignment_sections)")
        sec_cols = {r.get("name") for r in cols_rows}
        alter_stmts: list[tuple[str, tuple[Any, ...]]] = []
        if "ai_score" not in sec_cols:
            alter_stmts.append(("ALTER TABLE assignment_sections ADD COLUMN ai_score REAL DEFAULT NULL", ()))
        if "ai_feedback_json" not in sec_cols:
            alter_stmts.append(("ALTER TABLE assignment_sections ADD COLUMN ai_feedback_json TEXT NOT NULL DEFAULT '{}'", ()))
        if alter_stmts:
            batch(alter_stmts)

    _INITIALIZED_TARGETS.add(tkey)


def q(sql: str, args: tuple = (), one: bool = False) -> Any:
    if use_turso():
        rows = _turso_pipeline([(sql, args)])[0]["rows"]
        return (rows[0] if rows else None) if one else rows
    with conn() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    return (rows[0] if rows else None) if one else rows


def run(sql: str, args: tuple = ()) -> int:
    if use_turso():
        return _turso_pipeline([(sql, args)])[0]["lastrowid"]
    with conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid or 0


# ---------------------------------------------------------------------------
# Cross-Container Persistent Blob Storage (prevents /tmp 404s on Vercel)
# ---------------------------------------------------------------------------

def _kind_dir(kind: str) -> Path:
    if kind == "asset":
        d = active_assets_dir()
    elif kind == "export":
        d = active_exports_dir()
    else:
        d = active_uploads_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_blob(kind: str, filename: str, data: bytes, mime_type: str = "") -> Path:
    """Save binary file locally AND persist data_base64 in DB when running on Turso/Vercel."""
    safe = Path(filename).name
    target = _kind_dir(kind) / safe
    target.write_bytes(data)
    if (use_turso() or IS_VERCEL) and len(data) <= 8 * 1024 * 1024:
        mime = mime_type or mimetypes.guess_type(safe)[0] or "application/octet-stream"
        b64 = base64.b64encode(data).decode("ascii")
        try:
            run(
                """INSERT INTO blob_storage(key, mime_type, data_base64, created_at)
                   VALUES(?,?,?,?)
                   ON CONFLICT(key) DO UPDATE SET
                       mime_type=excluded.mime_type,
                       data_base64=excluded.data_base64,
                       created_at=excluded.created_at""",
                (f"{kind}/{safe}", mime, b64, now()),
            )
        except Exception:
            pass
    return target


def ensure_local_file(kind: str, path_or_name: str) -> Path | None:
    """Return local file path, automatically hydrating from blob_storage if /tmp vanished on another container."""
    if not path_or_name:
        return None
    p = Path(path_or_name)
    if p.exists() and p.is_file():
        return p
    safe = p.name
    candidate = _kind_dir(kind) / safe
    if candidate.exists() and candidate.is_file():
        return candidate
    try:
        row = q("SELECT data_base64 FROM blob_storage WHERE key=?", (f"{kind}/{safe}",), one=True)
        if row and row.get("data_base64"):
            raw = base64.b64decode(row["data_base64"])
            candidate.write_bytes(raw)
            return candidate
    except Exception:
        pass
    return None


def delete_blob(kind: str, path_or_name: str) -> None:
    if not path_or_name:
        return
    safe = Path(path_or_name).name
    try:
        (_kind_dir(kind) / safe).unlink(missing_ok=True)
    except Exception:
        pass
    if use_turso() or IS_VERCEL:
        try:
            run("DELETE FROM blob_storage WHERE key=?", (f"{kind}/{safe}",))
        except Exception:
            pass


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


# ---------------------------------------------------------------------------
# Multiple Student Profiles & Saved Courses
# ---------------------------------------------------------------------------

def list_profiles() -> list[dict[str, Any]]:
    rows = q("SELECT * FROM student_profiles ORDER BY is_default DESC, id ASC")
    # Auto-seed from existing default_student_details if profiles table is empty and user already filled details
    if not rows:
        cur = get_raw_settings().get("default_student_details") or {}
        if any(str(cur.get(k) or "").strip() for k in ("student_name", "student_id", "institution", "section")):
            label = " — ".join(p for p in (cur.get("student_name") or "Default Student", cur.get("section") or "") if p)
            create_profile(
                label=label,
                student_name=cur.get("student_name") or "",
                student_id=cur.get("student_id") or "",
                institution=cur.get("institution") or "",
                department=cur.get("department") or "",
                section=cur.get("section") or "",
                semester=cur.get("semester") or "",
                logo_filename=cur.get("logo_filename") or "",
                is_default=True,
            )
            rows = q("SELECT * FROM student_profiles ORDER BY is_default DESC, id ASC")
    for r in rows:
        r["is_default"] = bool(r["is_default"])
    return rows


def get_profile(pid: int) -> dict[str, Any] | None:
    r = q("SELECT * FROM student_profiles WHERE id=?", (pid,), one=True)
    if r:
        r["is_default"] = bool(r["is_default"])
    return r


def get_default_profile() -> dict[str, Any] | None:
    profs = list_profiles()
    return profs[0] if profs else None


def create_profile(
    label: str,
    student_name: str = "",
    student_id: str = "",
    institution: str = "",
    department: str = "",
    section: str = "",
    semester: str = "",
    logo_filename: str = "",
    is_default: bool = False,
) -> dict[str, Any]:
    existing = q("SELECT COUNT(*) AS c FROM student_profiles", one=True)["c"]
    make_def = bool(is_default or existing == 0)
    if make_def:
        run("UPDATE student_profiles SET is_default = 0")
    ts = now()
    new_id = run(
        """INSERT INTO student_profiles(
            label, student_name, student_id, institution, department,
            section, semester, logo_filename, is_default, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            label.strip() or student_name.strip() or "Student Profile",
            student_name.strip(),
            student_id.strip(),
            institution.strip(),
            department.strip(),
            section.strip(),
            semester.strip(),
            logo_filename.strip(),
            1 if make_def else 0,
            ts,
            ts,
        ),
    )
    if make_def:
        _sync_default_profile_to_settings(new_id)
    return get_profile(new_id)  # type: ignore


def update_profile(pid: int, patch: dict[str, Any]) -> dict[str, Any] | None:
    cur = get_profile(pid)
    if not cur:
        return None
    fields = ("label", "student_name", "student_id", "institution", "department", "section", "semester", "logo_filename")
    vals = {f: str(patch.get(f, cur[f]) or "").strip() for f in fields}
    make_def = patch.get("is_default")
    if make_def is True:
        run("UPDATE student_profiles SET is_default = 0")
    is_def_int = 1 if (make_def is True or (make_def is None and cur["is_default"])) else 0
    run(
        """UPDATE student_profiles SET
            label=?, student_name=?, student_id=?, institution=?, department=?,
            section=?, semester=?, logo_filename=?, is_default=?, updated_at=?
           WHERE id=?""",
        (
            vals["label"] or vals["student_name"] or cur["label"],
            vals["student_name"],
            vals["student_id"],
            vals["institution"],
            vals["department"],
            vals["section"],
            vals["semester"],
            vals["logo_filename"],
            is_def_int,
            now(),
            pid,
        ),
    )
    if is_def_int:
        _sync_default_profile_to_settings(pid)
    return get_profile(pid)


def delete_profile(pid: int) -> bool:
    cur = get_profile(pid)
    if not cur:
        return False
    run("DELETE FROM student_profiles WHERE id=?", (pid,))
    if cur["is_default"]:
        nxt = q("SELECT id FROM student_profiles ORDER BY id ASC LIMIT 1", one=True)
        if nxt:
            run("UPDATE student_profiles SET is_default=1 WHERE id=?", (nxt["id"],))
            _sync_default_profile_to_settings(nxt["id"])
    return True


def _sync_default_profile_to_settings(pid: int) -> None:
    p = get_profile(pid)
    if not p:
        return
    update_settings({
        "default_student_details": {
            "institution": p["institution"],
            "department": p["department"],
            "student_name": p["student_name"],
            "student_id": p["student_id"],
            "section": p["section"],
            "semester": p["semester"],
            "logo_filename": p["logo_filename"],
        }
    })


def list_courses() -> list[dict[str, Any]]:
    return q("SELECT * FROM courses ORDER BY id ASC")


def create_course(course_code: str, course_name: str, instructor: str = "", citation_style: str = "APA") -> dict[str, Any]:
    cid = run(
        "INSERT INTO courses(course_code, course_name, instructor, citation_style, created_at) VALUES(?,?,?,?,?)",
        (course_code.strip().upper(), course_name.strip(), instructor.strip(), citation_style.strip() or "APA", now()),
    )
    return q("SELECT * FROM courses WHERE id=?", (cid,), one=True)


def delete_course(cid: int) -> bool:
    if not q("SELECT id FROM courses WHERE id=?", (cid,), one=True):
        return False
    run("DELETE FROM courses WHERE id=?", (cid,))
    return True


def match_saved_course(course_code: str = "", subject: str = "") -> dict[str, Any] | None:
    """Match an extracted course code or subject name against saved courses."""
    cc = (course_code or "").strip().upper().replace(" ", "").replace("-", "")
    sub = (subject or "").strip().lower()
    for c in list_courses():
        saved_cc = (c["course_code"] or "").strip().upper().replace(" ", "").replace("-", "")
        saved_name = (c["course_name"] or "").strip().lower()
        if cc and saved_cc and cc == saved_cc:
            return c
        if sub and saved_name and (saved_name in sub or sub in saved_name):
            return c
    return None
