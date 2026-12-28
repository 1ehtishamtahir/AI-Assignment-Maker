"""Comprehensive API, LangGraph, HEC formatting, and Gemini multimodal analysis tests."""
from __future__ import annotations

import io
import json
import time

import docx
import pymupdf
import pytest
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fastapi.testclient import TestClient

from app import db, llm as llm_mod
from app.main import app
from app.workflow import GRAPH, WORKFLOW_STAGES


@pytest.fixture(autouse=True)
def isolated_test_db(tmp_path, monkeypatch):
    """Run every test against an isolated temporary SQLite DB so real user data & API keys are never touched."""
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(db, "UPLOADS_DIR", tmp_path / "uploads")
    monkeypatch.setattr(db, "EXPORTS_DIR", tmp_path / "exports")
    monkeypatch.setattr(db, "ASSETS_DIR", tmp_path / "assets")
    for d in (db.UPLOADS_DIR, db.EXPORTS_DIR, db.ASSETS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    db.init()
    yield


client = TestClient(app)


def _make_docx() -> bytes:
    d = docx.Document()
    d.add_heading("Computer Networks Assignment 2", level=1)
    d.add_paragraph("Course: CS-301 Computer Networks")
    d.add_paragraph("Submission: Submit PDF and DOCX by Friday. Use APA citation style. Target 600 words.")
    d.add_paragraph("1. Explain the seven layers of the OSI model and include a comparison table.")
    d.add_paragraph("2. Compare TCP and UDP in terms of reliability, overhead, and real-world use cases.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Operating Systems Lab\nCourse: CS-304\n1. Define deadlock and list the four Coffman conditions.\n2. Discuss strategies for deadlock avoidance.",
    )
    data = doc.tobytes()
    doc.close()
    return data


def _make_png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (120, 80), color=(37, 78, 219)).save(buf, format="PNG")
    return buf.getvalue()


def test_langgraph_contains_all_13_stages():
    assert len(WORKFLOW_STAGES) == 13
    expected = {s["id"] for s in WORKFLOW_STAGES}
    assert expected.issubset(set(GRAPH.nodes.keys()))
    res = client.get("/api/workflow/graph")
    assert res.status_code == 200
    assert len(res.json()["stages"]) == 13


def test_full_docx_workflow_and_templates():
    r = client.post("/api/projects", json={"title": "Untitled assignment", "template": "simple_university"})
    assert r.status_code == 200
    pid = r.json()["id"]

    # Reject invalid uploads
    assert client.post(f"/api/projects/{pid}/upload", files={"file": ("malware.exe", b"MZ123")}).status_code == 400
    assert client.post(f"/api/projects/{pid}/upload", files={"file": ("fake.pdf", b"not a pdf")}).status_code == 400

    # Upload valid DOCX
    up = client.post(f"/api/projects/{pid}/upload", files={"file": ("assignment.docx", _make_docx())})
    assert up.status_code == 200
    fid = up.json()["id"]
    assert client.get(f"/api/projects/{pid}/files/{fid}/preview").status_code == 200

    # Extract via LangGraph
    ext = client.post(f"/api/projects/{pid}/extract")
    assert ext.status_code == 200
    assert ext.json()["files"][0]["extraction_status"] == "ok"
    assert "OSI model" in ext.json()["extracted_text"]

    # Cannot generate before brief confirmation
    assert client.post(f"/api/projects/{pid}/generate").status_code == 400

    # Analyze via LangGraph
    an = client.post(f"/api/projects/{pid}/analyze")
    assert an.status_code == 200
    brief = an.json()["brief"]
    assert len(brief["questions"]) == 2
    assert brief["citation_style"] == "APA"
    assert brief["word_limit"] == 600
    assert brief["recommended_mode"] == "solve"

    # Confirm brief with Humanize enabled
    brief["humanize"] = True
    conf = client.put(f"/api/projects/{pid}/brief", json={"brief": brief})
    assert conf.status_code == 200
    assert conf.json()["brief_confirmed"] is True
    assert len(conf.json()["sections"]) == 2

    # Generate sections
    assert client.post(f"/api/projects/{pid}/generate").status_code == 200
    for _ in range(30):
        proj = client.get(f"/api/projects/{pid}").json()
        if proj["job_status"] != "running":
            break
        time.sleep(0.15)
    assert proj["job_status"] == "done"
    assert all(s["status"] == "done" for s in proj["sections"])
    assert "Humanized pass applied" in proj["sections"][0]["generated_text"]

    # Edit section 1 and confirm re-running generate does NOT overwrite user edits
    s1_id = proj["sections"][0]["id"]
    s2_id = proj["sections"][1]["id"]
    edited = "## OSI Model Overview\n\n- Physical\n- Data Link\n\n| Layer | Role |\n| --- | --- |\n| 1 | Bits |"
    assert client.put(f"/api/projects/{pid}/sections/{s1_id}", json={"edited_text": edited}).status_code == 200
    client.post(f"/api/projects/{pid}/generate")
    time.sleep(0.3)
    assert client.get(f"/api/projects/{pid}").json()["sections"][0]["edited_text"] == edited

    # Humanize single section & regenerate with adjustments
    assert client.post(f"/api/projects/{pid}/sections/{s1_id}/humanize").status_code == 200
    assert client.post(
        f"/api/projects/{pid}/sections/{s2_id}/regenerate",
        json={"tone": "formal", "detail": "in-depth", "length": "longer", "instruction": "Add HTTP/3 note", "humanize": False},
    ).status_code == 200

    # Quality check & Export DOCX
    assert client.post(f"/api/projects/{pid}/quality-check").json()["ready_for_export"] is True
    exp = client.post(f"/api/projects/{pid}/export", json={"formats": ["docx"]})
    assert exp.status_code == 200
    eid = exp.json()["project"]["exports"][0]["id"]
    assert client.get(f"/api/exports/{eid}/download").status_code == 200

    # Duplicate & Delete
    dup_id = client.post(f"/api/projects/{pid}/duplicate").json()["id"]
    assert client.delete(f"/api/projects/{pid}").status_code == 200
    assert client.delete(f"/api/projects/{dup_id}").status_code == 200


def test_pdf_extraction_and_settings_security():
    pid = client.post("/api/projects", json={"title": "OS Lab"}).json()["id"]
    assert client.post(f"/api/projects/{pid}/upload", files={"file": ("lab.pdf", _make_pdf())}).status_code == 200
    ext = client.post(f"/api/projects/{pid}/extract").json()
    assert ext["files"][0]["extraction_status"] == "ok"
    assert "Coffman" in ext["extracted_text"]

    # Settings must never leak API keys back to frontend
    s = client.put(
        "/api/settings",
        json={
            "ai_provider": "mock",
            "api_key": "sk-test-secret-key",
            "default_template": "hec_standard",
            "default_humanize": True,
            "default_student_details": {"student_name": "Jordan"},
        },
    ).json()
    assert s["has_api_key"] is True
    assert "sk-test-secret-key" not in str(s)
    assert client.post("/api/settings/test-connection").status_code == 200

    s2 = client.put("/api/settings", json={"api_key": "__CLEAR__", "default_humanize": False}).json()
    assert s2["has_api_key"] is False


def test_auto_metadata_university_logo_and_hec_docx_formatting():
    d = docx.Document()
    d.add_paragraph("COMSATS University Islamabad")
    d.add_paragraph("Department of Computer Science")
    d.add_paragraph("Course Code: CSC-321")
    d.add_paragraph("Subject: Artificial Intelligence")
    d.add_paragraph("Section: BSCS-6A")
    d.add_paragraph("Semester: Fall 2026")
    d.add_paragraph("Instructor: Dr. Salman Tariq")
    d.add_paragraph("Due Date: 2026-12-30")
    d.add_paragraph("1. Explain heuristic search algorithms with a comparison table.")
    buf = io.BytesIO()
    d.save(buf)

    pid = client.post("/api/projects", json={"title": "AI Assignment 3", "template": "hec_standard"}).json()["id"]
    assert client.post(f"/api/projects/{pid}/upload", files={"file": ("ai_brief.docx", buf.getvalue())}).status_code == 200
    client.post(f"/api/projects/{pid}/extract")
    proj = client.post(f"/api/projects/{pid}/analyze").json()

    b = proj["brief"]
    assert b["course_code"] == "CSC-321"
    assert "Artificial Intelligence" in b["subject"]
    assert b["section"] == "BSCS-6A"
    assert "Dr. Salman Tariq" in b["instructor"]
    assert "COMSATS" in b["institution"]

    logo_res = client.post(f"/api/projects/{pid}/logo", files={"file": ("uni_logo.png", _make_png())})
    assert logo_res.status_code == 200
    assert client.get(f"/api/assets/{logo_res.json()['logo_filename']}").status_code == 200

    client.patch(
        f"/api/projects/{pid}",
        json={
            "doc_settings": {
                **logo_res.json()["project"]["doc_settings"],
                "template": "hec_standard",
                "student_name": "Ehtisham Ali",
                "student_id": "FA23-BCS-045",
            }
        },
    )
    proj = client.put(f"/api/projects/{pid}/brief", json={"brief": b}).json()
    sid = proj["sections"][0]["id"]

    img_res = client.post(f"/api/projects/{pid}/images?caption=Search+Tree", files={"file": ("tree.png", _make_png())})
    assert img_res.status_code == 200
    body = (
        "Heuristic search algorithms use domain knowledge to guide state-space exploration efficiently.\n\n"
        "| Algorithm | Optimal | Complete |\n"
        "| --- | --- | --- |\n"
        "| A* | Yes | Yes |\n"
        "| Greedy | No | No |\n"
        + img_res.json()["markdown"]
    )
    assert client.put(f"/api/projects/{pid}/sections/{sid}", json={"edited_text": body}).status_code == 200

    exp = client.post(f"/api/projects/{pid}/export", json={"formats": ["docx"]})
    assert exp.status_code == 200
    eid = exp.json()["project"]["exports"][0]["id"]
    out_doc = docx.Document(io.BytesIO(client.get(f"/api/exports/{eid}/download").content))

    assert out_doc.styles["Normal"].font.name == "Times New Roman"
    assert str(out_doc.styles["Normal"].font.color.rgb) == "000000"
    assert out_doc.styles["Normal"].paragraph_format.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY

    body_paras = [p for p in out_doc.paragraphs if "Heuristic search algorithms" in p.text]
    assert body_paras and body_paras[0].alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert body_paras[0].runs[0].font.name == "Times New Roman"
    assert str(body_paras[0].runs[0].font.color.rgb) == "000000"

    assert len(out_doc.tables) >= 1
    assert all(t.alignment == WD_TABLE_ALIGNMENT.CENTER for t in out_doc.tables)
    content_table = out_doc.tables[-1]
    assert content_table.cell(0, 0).paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert content_table.cell(1, 1).paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER

    assert len(out_doc.inline_shapes) == 2
    fig_caps = [p for p in out_doc.paragraphs if "Figure 1: Search Tree" in p.text]
    assert fig_caps and fig_caps[0].alignment == WD_ALIGN_PARAGRAPH.CENTER


def test_gemini_multimodal_analysis_and_models(monkeypatch):
    # 1. Thinking parts skipped cleanly for Gemini 2.5 / 3 models
    extracted = llm_mod._extract_gemini_text({
        "candidates": [{
            "content": {
                "parts": [
                    {"thought": True, "text": "Internal reasoning..."},
                    {"text": '{"ok": true}'},
                ]
            }
        }]
    })
    assert extracted == '{"ok": true}'

    # 2. Curated Gemini models returned cleanly
    mres = client.post("/api/settings/models", json={})
    assert mres.status_code == 200
    assert any(m["id"] == "gemini-3.8-flash" for m in mres.json()["models"])

    # 3. Direct Gemini multimodal analysis of an uploaded PNG image (without local OCR)
    fake_ai_json = json.dumps({
        "title": "Software Engineering Assignment 1",
        "ai_summary": "Compare Agile and Waterfall models and design a UML diagram.",
        "institution": "NUST Islamabad",
        "department": "Department of Software Engineering",
        "course_code": "SE-204",
        "subject": "Software Engineering",
        "section": "BSSE-4B",
        "semester": "Spring 2026",
        "instructor": "Dr. Ayesha Malik",
        "submission_date": "2026-12-31",
        "instructions": ["Follow HEC formatting rules", "Use APA 7th citations"],
        "task_verbs": ["Compare", "Design"],
        "word_limit": 1000,
        "page_limit": None,
        "citation_style": "APA",
        "format_requirements": ["Times New Roman 12pt", "Justified"],
        "practical_requirements": ["Comparison table", "UML use-case diagram"],
        "submission_instructions": "Upload PDF to LMS",
        "questions": [
            {
                "number": "1",
                "text": "Compare Agile and Waterfall SDLC models in a table.",
                "marks": "10",
                "target_words": 500,
                "hint": "Contrast iteration cadence, risk handling, and requirements volatility.",
            }
        ],
        "recommended_mode": "solve",
        "mode_reason": "The uploaded sheet lists assignment tasks without student answers.",
        "missing_info": ["Submitted By (Student Name & Roll No)"],
        "transcribed_text": "NUST Islamabad — SE-204 Software Engineering — 1. Compare Agile and Waterfall.",
    })

    seen_attachments = []

    def _fake_complete(system, prompt, json_mode=False, timeout=180, attachments=None):
        seen_attachments.extend(attachments or [])
        return fake_ai_json

    monkeypatch.setattr(llm_mod, "active_model_label", lambda: ("gemini", "gemini-2.5-flash"))
    monkeypatch.setattr(llm_mod, "complete", _fake_complete)

    pid = client.post("/api/projects", json={"title": "Untitled assignment"}).json()["id"]
    assert client.post(f"/api/projects/{pid}/upload", files={"file": ("sheet.png", _make_png())}).status_code == 200

    proj = client.post(f"/api/projects/{pid}/analyze").json()
    assert len(seen_attachments) == 1
    assert seen_attachments[0]["mime_type"] == "image/png"
    b = proj["brief"]
    assert b["analysis_source"] == "ai"
    assert "gemini-2.5-flash" in b["analysis_model"]
    assert b["course_code"] == "SE-204"
    assert b["section"] == "BSSE-4B"
    assert b["ai_summary"].startswith("Compare Agile")
    assert b["questions"][0]["marks"] == "10"
    assert b["questions"][0]["target_words"] == 500
    assert "NUST Islamabad" in proj["extracted_text"]
    assert proj["doc_settings"]["course_code"] == "SE-204"
    assert proj["doc_settings"]["section"] == "BSSE-4B"


def test_real_university_question_parsing_and_latex_asterisk_cleanup():
    from app.workflow import clean_academic_text, heuristic_brief

    sample = (
        "UNIVERSITY OF CENTRAL PUNJAB\n\nLAHORE, PAKISTAN\n\nAssignment 2\n\n"
        "Course: Artificial Intelligence (CSAL3242) Programme: ADP-CS Total marks: 30 Due: 24-12-2026\n\n"
        "SUBMITTED TO\n\nSir. Tanveer Ahmed\n\n"
        "Question 1 — Two searches, one map: greedy first, then A* (10 marks)\n"
        "Edges: S–A: 2, S–B: 4.\n(a) Run greedy best-first search.\n(b) Run A* search.\n\n"
        "Question 2 — Check a classmate's heuristic (10 marks)\n"
        "1. Move the queen in column 4 to row 6.\n2. Calculate the new h.\n"
    )
    b = heuristic_brief(sample)
    assert b["course_code"] == "CSAL3242"
    assert b["subject"] == "Artificial Intelligence"
    assert b["section"] == "ADP-CS"
    assert b["instructor"] == "Sir. Tanveer Ahmed"
    assert b["submission_date"] == "24-12-2026"
    assert b["recommended_mode"] == "solve"
    assert len(b["questions"]) == 2
    assert "UNIVERSITY OF CENTRAL PUNJAB" not in b["questions"][0]["text"]
    assert "Move the queen" in b["questions"][1]["text"]

    # Clean LaTeX, ---, A* asterisks, and **bold** inside table cells
    messy = (
        "---\n\n"
        "During the A* execution, path $S \\rightarrow A \\rightarrow C \\rightarrow G$ gives "
        "$\\text{Cost}(S \\rightarrow A) = 2$ and $h(n) \\implies f(n) = 7$ in A* search.\n\n"
        "| Algorithm | Path |\n| --- | --- |\n| **A* Search** | $S \\rightarrow G$ |\n"
    )
    cleaned = clean_academic_text(messy)
    assert "$" not in cleaned
    assert "\\rightarrow" not in cleaned
    assert "---\n" not in cleaned
    assert "S → A → C → G" in cleaned
    assert "During the A* execution" in cleaned
    assert "in A* search." in cleaned

    # Verify DOCX preserves both A* occurrences and strips raw ** inside table cells
    pid = client.post("/api/projects", json={"title": "Clean Export Test"}).json()["id"]
    client.put(f"/api/projects/{pid}/brief", json={"brief": {"title": "Clean Export Test", "questions": [{"number": "1", "text": "Q1"}]}})
    sid = client.get(f"/api/projects/{pid}").json()["sections"][0]["id"]
    client.put(f"/api/projects/{pid}/sections/{sid}", json={"edited_text": messy})
    exp = client.post(f"/api/projects/{pid}/export", json={"formats": ["docx"]})
    eid = exp.json()["project"]["exports"][0]["id"]
    out_doc = docx.Document(io.BytesIO(client.get(f"/api/exports/{eid}/download").content))
    all_para_text = "\n".join(p.text for p in out_doc.paragraphs)
    assert "During the A* execution" in all_para_text
    assert "in A* search." in all_para_text
    assert "$" not in all_para_text
    assert "---" not in all_para_text
    content_tbl = out_doc.tables[-1]
    assert content_tbl.cell(1, 0).text == "A* Search"
    assert "**" not in content_tbl.cell(1, 0).text
    assert content_tbl.cell(1, 0).paragraphs[0].runs[0].bold is True


def test_verification_endpoint_revert_and_lms_export_filename():
    pid = client.post("/api/projects", json={"title": "Assignment 2"}).json()["id"]
    brief = {
        "title": "Assignment 2",
        "course_code": "CSAL3242",
        "questions": [
            {
                "number": "1",
                "text": "Two searches, one map: greedy first, then A* (10 marks)\nEdges: S–A: 2, S–B: 4, A–C: 2, B–C: 1, C–G: 3, A–G: 7.\nHeuristic: h(S)=5, h(A)=4, h(B)=3, h(C)=2, h(G)=0.",
            }
        ],
    }
    proj = client.put(f"/api/projects/{pid}/brief", json={"brief": brief}).json()
    sec = proj["sections"][0]
    # Descriptive heading derived cleanly from title phrase
    assert sec["heading"] == "Question 1: Two searches, one map: greedy first, then A*"

    # Verification endpoint returns Python-computed graph ground truth
    vres = client.get(f"/api/projects/{pid}/sections/{sec['id']}/verification")
    assert vres.status_code == 200
    assert "graph_search" in vres.json()["solvers"]
    assert "S → A → C → G" in vres.json()["summary_block"]

    # Generate, edit, then revert back to AI draft cleanly
    client.post(f"/api/projects/{pid}/generate")
    for _ in range(25):
        p = client.get(f"/api/projects/{pid}").json()
        if p["job_status"] != "running":
            break
        time.sleep(0.15)
    orig_gen = p["sections"][0]["generated_text"]
    assert orig_gen
    client.put(f"/api/projects/{pid}/sections/{sec['id']}", json={"edited_text": "My manual edit"})
    reverted = client.post(f"/api/projects/{pid}/sections/{sec['id']}/revert").json()
    assert reverted["sections"][0]["edited_text"] == ""
    assert reverted["sections"][0]["generated_text"] == orig_gen

    # LMS export filename includes course code + title + roll no
    client.patch(
        f"/api/projects/{pid}",
        json={"doc_settings": {**reverted["doc_settings"], "course_code": "CSAL3242", "student_id": "FA23-BCS-045"}},
    )
    exp = client.post(f"/api/projects/{pid}/export", json={"formats": ["docx"]}).json()
    eid = exp["project"]["exports"][0]["id"]
    dl = client.get(f"/api/exports/{eid}/download")
    assert dl.status_code == 200
    cd = dl.headers.get("content-disposition", "")
    assert "CSAL3242_Assignment_2_FA23-BCS-045.docx" in cd


def test_multiple_student_profiles_and_courses_api():
    p1 = client.post(
        "/api/profiles",
        json={
            "label": "Ehtisham (ADPCS-3)",
            "student_name": "Ehtisham Tahir",
            "student_id": "FA23-BCS-045",
            "institution": "UCP Lahore",
            "section": "ADPCS-3",
        },
    ).json()
    p2 = client.post(
        "/api/profiles",
        json={
            "label": "Ali (BSCS-6A)",
            "student_name": "Ali Raza",
            "student_id": "FA23-BCS-099",
            "institution": "NUST Islamabad",
            "section": "BSCS-6A",
        },
    ).json()
    assert p1["is_default"] is True
    assert p2["is_default"] is False
    assert len(client.get("/api/profiles").json()) == 2

    # Upload logo to profile 2 & switch default
    lres = client.post(f"/api/profiles/{p2['id']}/logo", files={"file": ("nust.png", _make_png())})
    assert lres.status_code == 200
    assert lres.json()["profile"]["logo_filename"]
    upd = client.patch(f"/api/profiles/{p2['id']}", json={"is_default": True}).json()
    assert upd["is_default"] is True

    # Courses CRUD + match
    c1 = client.post(
        "/api/courses",
        json={
            "course_code": "CSAL3242",
            "course_name": "Artificial Intelligence",
            "instructor": "Sir Tanveer Ahmed",
            "citation_style": "APA",
        },
    ).json()
    assert c1["course_code"] == "CSAL3242"
    matched = db.match_saved_course("CSAL3242", "")
    assert matched and matched["instructor"] == "Sir Tanveer Ahmed"
    assert client.delete(f"/api/courses/{c1['id']}").status_code == 200
    assert client.delete(f"/api/profiles/{p1['id']}").status_code == 200
    assert client.delete(f"/api/profiles/{p2['id']}").status_code == 200


def test_deliverable_type_shared_context_and_critique_improve_endpoint():
    pid = client.post("/api/projects", json={"title": "DBMS Lab"}).json()["id"]
    raw_text = (
        "Course: Database Management Systems\n"
        "Scenario: FoodExpress.accdb MS Access Database.\n"
        "Table: RESTAURANT (Restaurant_ID, Restaurant_Name, City, Rating)\n"
        "Table: MENU_ITEM (Item_ID, Restaurant_ID, Item_Name, Price)\n\n"
        "Question 1: Write SQL DDL CREATE TABLE statements for RESTAURANT and MENU_ITEM.\n"
    )
    assert client.put(f"/api/projects/{pid}/text", json={"text": raw_text}).status_code == 200
    proj = client.post(f"/api/projects/{pid}/analyze").json()
    b = proj["brief"]
    assert b["deliverable_type"] == "sql_database"
    assert "Restaurant_ID" in b["shared_context"]

    proj = client.put(f"/api/projects/{pid}/brief", json={"brief": b}).json()
    sid = proj["sections"][0]["id"]

    # Put a weak unfenced draft, then invoke the critique-improve endpoint
    assert client.put(
        f"/api/projects/{pid}/sections/{sid}",
        json={"edited_text": "CREATE TABLE RESTAURANT (RestaurantID INT PRIMARY KEY);"},
    ).status_code == 200

    res = client.post(f"/api/projects/{pid}/sections/{sid}/critique-improve")
    assert res.status_code == 200
    updated = res.json()
    sec = updated["sections"][0]
    assert sec["ai_score"] is not None
    assert isinstance(sec["ai_feedback"], dict)
    assert updated["quality_report"]["deliverable_type"] == "sql_database"
    assert updated["quality_report"]["average_ai_score"] is not None


def test_per_guild_database_isolation_zero_conflict():
    """Verify two Discord servers get 100% isolated SQLite databases, profiles, courses, projects, and asset dirs."""
    # Seed AI key in primary DB
    db.update_settings({"ai_provider": "gemini", "ai_model": "gemini-3.8-flash", "api_key": "fake-key-123"})

    # Server 1 (Primary Guild)
    with db.guild_context(db.PRIMARY_GUILD_ID):
        p1 = db.create_profile(label="Server1 Student", student_name="Ehtisham", student_id="S1-001", institution="UCP")
        c1 = db.create_course("CS101", "Databases", "Dr. A")
        assert db.active_db_path() == db.DB_PATH

    # Server 2 (AI Assignment by Ehtisham — dedicated isolated DB!)
    guild2 = 999888777666
    with db.guild_context(guild2):
        assert db.active_db_path() != db.DB_PATH
        assert str(guild2) in str(db.active_db_path())
        assert str(guild2) in str(db.active_assets_dir())
        # Inherits ONLY AI API key/model, ZERO student profiles or courses from Server 1!
        s2 = db.get_raw_settings()
        assert s2["api_key"] == "fake-key-123"
        assert db.list_profiles() == []
        assert db.list_courses() == []

        # Create separate profile & course in Server 2
        db.create_profile(label="Server2 Student", student_name="Hafsa", student_id="S2-005", institution="NUST")
        db.create_course("SE202", "Mobile Dev", "Prof. B")
        assert len(db.list_profiles()) == 1
        assert db.list_profiles()[0]["student_name"] == "Hafsa"

    # Confirm Server 1 was NOT affected in any way
    with db.guild_context(db.PRIMARY_GUILD_ID):
        profs1 = db.list_profiles()
        assert len(profs1) == 1
        assert profs1[0]["id"] == p1["id"]
        assert profs1[0]["student_name"] == "Ehtisham"
        courses1 = db.list_courses()
        assert len(courses1) == 1 and courses1[0]["id"] == c1["id"]


def test_gemini_fast_503_failover_and_cooldown(monkeypatch):
    """When primary model returns HTTP 503, llm.complete must immediately failover & cool it down."""
    import httpx

    db.update_settings({"ai_provider": "gemini", "ai_model": "gemini-3.8-flash", "api_key": "fake-key-503"})
    llm_mod._MODEL_COOLDOWN_UNTIL.clear()
    called_models: list[str] = []

    def _fake_post(url, json=None, headers=None, timeout=None):
        model_id = url.split("/models/", 1)[1].split(":generateContent", 1)[0]
        called_models.append(model_id)
        req = httpx.Request("POST", url)
        if model_id == "gemini-3.8-flash":
            return httpx.Response(503, json={"error": {"code": 503, "message": "high demand"}}, request=req)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "OK_FAST_FAILOVER"}]}}]},
            request=req,
        )

    monkeypatch.setattr(httpx, "post", _fake_post)

    # First call hits 3.8-flash ONCE (no wasted 3x retries!), gets 503, immediately fails over to 3.1-flash-lite
    out1 = llm_mod.complete("Sys", "Say OK", timeout=30)
    assert out1 == "OK_FAST_FAILOVER"
    assert called_models == ["gemini-3.8-flash", "gemini-3.1-flash-lite"]
    assert llm_mod._MODEL_COOLDOWN_UNTIL.get("gemini-3.8-flash", 0) > time.time()

    # Second call skips cooled-down 3.8-flash completely and goes straight to healthy 3.1-flash-lite!
    called_models.clear()
    out2 = llm_mod.complete("Sys", "Say OK again", timeout=30)
    assert out2 == "OK_FAST_FAILOVER"
    assert called_models == ["gemini-3.1-flash-lite"]
    llm_mod._MODEL_COOLDOWN_UNTIL.clear()


def test_turso_pipeline_schema_fast_path_and_blob_recovery(monkeypatch):
    """Verify (1) 1-query cold-start schema fast-path, (2) Turso /v2/pipeline batching, and (3) blob_storage /tmp recovery."""
    import httpx

    # 1. Cross-container /tmp vanish recovery via blob_storage (data_base64)
    monkeypatch.setattr(db, "IS_VERCEL", True)
    png_bytes = _make_png()
    saved_path = db.save_blob("asset", "logo_cloud_test.png", png_bytes, "image/png")
    assert saved_path.exists()
    # Simulate a brand-new serverless container where /tmp file does not exist
    saved_path.unlink()
    assert not saved_path.exists()
    recovered = db.ensure_local_file("asset", "logo_cloud_test.png")
    assert recovered is not None and recovered.exists()
    assert recovered.read_bytes() == png_bytes
    db.delete_blob("asset", "logo_cloud_test.png")
    assert db.ensure_local_file("asset", "logo_cloud_test.png") is None

    # 2. Turso Hrana HTTP /v2/pipeline + 1-query cold-start schema_meta fast-path
    monkeypatch.setenv("TURSO_DATABASE_URL", "libsql://demo-db.turso.io")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "test-turso-token")
    db._INITIALIZED_TARGETS.clear()

    pipeline_calls: list[list[str]] = []

    class _FakeTursoClient:
        def post(self, url, json=None):
            assert url == "https://demo-db.turso.io/v2/pipeline"
            sqls = [r["stmt"]["sql"] for r in json["requests"] if r["type"] == "execute"]
            pipeline_calls.append(sqls)
            req = httpx.Request("POST", url)
            # First call simulates an already-migrated DB at SCHEMA_VERSION -> 1 single query, ZERO CREATE TABLEs!
            if "schema_meta" in sqls[0] and len(sqls) == 1:
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "type": "ok",
                                "response": {
                                    "type": "execute",
                                    "result": {
                                        "cols": [{"name": "v"}, {"name": "s"}],
                                        "rows": [[{"type": "text", "value": str(db.SCHEMA_VERSION)}, {"type": "integer", "value": "1"}]],
                                        "affected_row_count": 0,
                                        "last_insert_rowid": None,
                                    },
                                },
                            }
                        ]
                    },
                    request=req,
                )
            return httpx.Response(200, json={"results": []}, request=req)

    monkeypatch.setattr(db, "_get_turso_client", lambda u, t: _FakeTursoClient())
    assert db.use_turso() is True
    db.init()
    # Cold start on up-to-date Turso DB must execute EXACTLY 1 query (no 20-30 query migration waterfall!)
    assert len(pipeline_calls) == 1
    assert len(pipeline_calls[0]) == 1
    assert "schema_meta" in pipeline_calls[0][0]

    # Warm container repeat init() must execute ZERO queries!
    db.init()
    assert len(pipeline_calls) == 1

    db._INITIALIZED_TARGETS.clear()





