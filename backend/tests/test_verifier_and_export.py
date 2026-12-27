"""Tests for Programmatic Verification Layer, Internal Consistency Audit, Fail/Retry, and Publication-Grade DOCX."""
from __future__ import annotations

import io
import json
from pathlib import Path

import docx
import pytest
from docx.oxml.ns import qn

from app import db, export, llm, verifier, workflow


def test_graph_verifier_exact_greedy_astar_divergence_and_mutation():
    q = (
        "Graph edges (two-way): S–A: 2, S–B: 4, A–C: 2, B–C: 1, C–G: 3, A–G: 7.\n"
        "Heuristic: h(S) = 5, h(A) = 4, h(B) = 3, h(C) = 2, h(G) = 0.\n"
        "Increase the cost of edge S–B from 4 to 5 and re-run Greedy."
    )
    gt = verifier.compute_verified_ground_truth(q)
    g = gt["graph"]
    assert g["greedy"]["path"] == ["S", "B", "C", "G"]
    assert g["greedy"]["cost"] == 8
    assert g["astar"]["path"] == ["S", "A", "C", "G"]
    assert g["astar"]["cost"] == 7
    assert g["divergence_node"] == "S"
    assert g["h_star"] == {"G": 0, "C": 3, "B": 4, "A": 5, "S": 7}
    assert g["admissibility"]["is_admissible"] is True
    assert g["consistency"]["is_consistent"] is True
    assert len(g["mutations"]) == 1
    assert g["mutations"][0]["greedy_path_changed"] is False
    assert g["mutations"][0]["greedy_cost_changed"] is True
    assert g["mutations"][0]["greedy"]["cost"] == 9


def test_graph_verifier_catches_inadmissible_heuristic():
    q = (
        "Edges: S-A: 2, A-G: 3, S-G: 10.\n"
        "Heuristics: h(S) = 5, h(A) = 6, h(G) = 0."
    )
    g = verifier.solve_graph_problem(q)
    assert g["h_star"]["A"] == 3
    assert g["admissibility"]["is_admissible"] is False
    assert g["admissibility"]["inadmissible_nodes"] == ["A"]


def test_nqueens_verifier_exact_pairs_and_move():
    q = (
        "4-Queens board configuration is [2, 4, 1, 3].\n"
        "Move the queen in column 4 to row 2 and check all pairs involving column 4."
    )
    nq = verifier.solve_nqueens_problem(q)
    assert nq["initial"]["h"] == 0
    assert nq["move"]["new_board"] == [2, 4, 1, 2]
    # (1,2)-(4,2) same row; (2,4)-(4,2) diagonal |4-2|==|2-4|==2; (3,1)-(4,2) diagonal |1-2|==|3-4|==1 => 3 pairs!
    assert nq["move"]["new_h"] == 3
    assert nq["move"]["verdict"] == "got worse"


def test_consistency_audit_catches_contradictions():
    q_graph = (
        "Edges: S-A: 2, S-B: 4, A-C: 2, B-C: 1, C-G: 3, A-G: 7.\n"
        "Heuristic: h(S) = 5, h(A) = 4, h(B) = 3, h(C) = 2, h(G) = 0."
    )
    gt_graph = verifier.compute_verified_ground_truth(q_graph)

    # Swapped h(n) and h*(n) columns + wrong divergence node (B instead of S)
    bad_graph_text = (
        "Greedy went wrong at node B because of heuristics.\n\n"
        "| Node | h(n) | h*(n) | Admissible |\n"
        "| --- | --- | --- |\n"
        "| S | 7 | 5 | Yes |\n"
    )
    errs = verifier.audit_section_output(bad_graph_text, gt_graph)
    assert any("swapped h(n) and h*(n)" in e for e in errs)
    assert any("admissibility contradiction" in e for e in errs)
    assert any("divergence node is S" in e for e in errs)

    # Boolean contradiction in N-Queens table (Diagonal Attack = Yes, Attacking = No) + wrong h count
    q_nq = "4-Queens board is [1, 2, 4, 3]."
    gt_nq = verifier.compute_verified_ground_truth(q_nq)
    assert gt_nq["initial"]["h"] == 2 if "initial" in gt_nq else gt_nq["nqueens"]["initial"]["h"] == 2
    bad_nq_text = (
        "Initial h = 1.\n\n"
        "| Pair | Same Row | Diagonal Attack | Attacking |\n"
        "| --- | --- | --- | --- |\n"
        "| Q1 vs Q2 | No | Yes | No |\n"
    )
    nq_errs = verifier.audit_section_output(bad_nq_text, gt_nq)
    assert any("boolean contradiction" in e for e in nq_errs)
    assert any("contradicting verified h = 2" in e for e in nq_errs)

    # Placeholder text caught
    ph_errs = verifier.audit_section_output("TODO: [Insert diagram] right-click and select Update Field.")
    assert any("placeholder" in e.lower() for e in ph_errs)


def test_proofreading_unicode_and_duplicate_stutter():
    raw = "The the search process ocess moves S->B and checks h(n) <= h*(n) and a != b => done."
    clean = verifier.proofread_text(raw)
    assert "The search process moves" in clean
    assert "process ocess" not in clean
    assert "S → B" in clean
    assert "h(n) ≤ h*(n)" in clean
    assert "a ≠ b ⇒ done." in clean


def test_safe_python_sandbox_allows_math_and_blocks_unsafe():
    out = verifier.safe_exec_python("import math\nprint(math.factorial(5))")
    assert out == "120"
    with pytest.raises(ValueError):
        verifier.safe_exec_python("import os\nprint(os.getcwd())")
    with pytest.raises(ValueError):
        verifier.safe_exec_python("open('secret.txt')")


def test_auto_retry_on_qa_failure(monkeypatch):
    q_nq = "4-Queens board is [1, 2, 4, 3]. Evaluate all pairs."
    calls = {"gen": 0, "critic": 0}

    def _fake_complete(system, prompt, json_mode=False, timeout=180, attachments=None):
        if json_mode:
            calls["critic"] += 1
            if calls["gen"] == 1:
                return json.dumps({
                    "score": 5.5,
                    "verdict": "needs_improvement",
                    "matches_deliverable_type": True,
                    "strengths": ["Has table"],
                    "issues": ["Initial h = 1 is wrong; must be 2."],
                    "fix_instructions": "Correct h to 2 and mark Q1 vs Q2 Attacking = Yes.",
                })
            return json.dumps({
                "score": 9.8,
                "verdict": "excellent",
                "matches_deliverable_type": True,
                "strengths": ["All 4-Queens pairs and h = 2 match verified math."],
                "issues": [],
                "fix_instructions": "",
            })
        calls["gen"] += 1
        if calls["gen"] == 1:
            # First attempt has boolean contradiction + wrong h
            return (
                "Initial h = 1.\n\n"
                "| Pair | Same Row | Diagonal Attack | Attacking |\n"
                "| --- | --- | --- | --- |\n"
                "| Q1 vs Q2 | No | Yes | No |\n"
            )
        # Second attempt receives Critic + QA feedback and fixes it!
        assert "PREVIOUS DRAFT FAILED CRITIC / QA REVIEW" in prompt
        return (
            "Initial h = 2.\n\n"
            "| Pair | Same Row | Diagonal Attack | Attacking |\n"
            "| --- | --- | --- | --- |\n"
            "| Q1 vs Q2 | No | Yes | Yes |\n"
            "| Q3 vs Q4 | No | Yes | Yes |\n"
        )

    monkeypatch.setattr(llm, "active_model_label", lambda: ("gemini", "gemini-3.8-flash"))
    monkeypatch.setattr(llm, "complete", _fake_complete)

    text, errs, critique = workflow._generate_verified_section_text(
        "solve",
        {"title": "N-Queens", "subject": "AI"},
        {"question_number": "1", "source_text": q_nq},
        1,
        humanize=False,
    )
    assert calls["gen"] == 2
    assert calls["critic"] == 2
    assert errs == []
    assert critique["score"] == 9.8
    assert critique["iterations"] == 2
    assert "Initial h = 2." in text


def test_publication_grade_docx_toc_and_tables(tmp_path):
    out = tmp_path / "pub.docx"
    sections = [
        {
            "question_number": "1",
            "heading": "Search Algorithms",
            "edited_text": (
                "The the search process ocess compares S->A and checks h(n) <= h*(n).\n\n"
                "| Algorithm | Path | Cost | Optimal |\n"
                "| --- | --- | --- | --- |\n"
                "| Greedy | S->B->C->G | 8 | No |\n"
                "| **A* Search** | S->A->C->G | 7 | Yes |\n"
            ),
            "generated_text": "",
        },
        {
            "question_number": "2",
            "heading": "Heuristic Admissibility",
            "edited_text": "All nodes satisfy h(n) <= h*(n).",
            "generated_text": "",
        },
    ]
    export.build_docx(
        {"title": "AI Assignment 2", "subject": "Artificial Intelligence"},
        sections,
        {
            "template": "hec_standard",
            "institution": "UCP Lahore",
            "student_name": "Ehtisham",
            "cover_page": True,
            "toc": True,
            "page_numbers": True,
        },
        out,
    )

    doc = docx.Document(str(out))
    all_text = "\n".join(p.text for p in doc.paragraphs)

    # 1. Zero Update Field placeholders anywhere in DOCX
    assert "Update Field" not in all_text
    assert "right-click" not in all_text.lower()
    # 2. Proofread text & Unicode symbols
    assert "process ocess" not in all_text
    assert "The search process compares" in all_text
    assert "S → A" in all_text or "S\u00A0→\u00A0A" in all_text
    assert "h(n) ≤ h*(n)" in all_text or "h(n)\u00A0≤\u00A0h*(n)" in all_text
    # 3. Heading keep_with_next enabled
    assert doc.styles["Heading 1"].paragraph_format.keep_with_next is True
    # 4. Cover page has firstPage black frame border + TOC table populated with real section titles
    pg_bdr = doc.sections[0]._sectPr.find(qn("w:pgBorders"))
    assert pg_bdr is not None and pg_bdr.get(qn("w:display")) == "firstPage"
    toc_table = doc.tables[0]  # Cover uses clean framed lines; table 0 is TOC
    toc_text = "\n".join(c.text for r in toc_table.rows for c in r.cells)
    assert "Search Algorithms" in toc_text
    assert "Heuristic Admissibility" in toc_text
    # 5. Content table has fixed layout, cell padding, cantSplit on all rows, tblHeader on row 0
    content_table = doc.tables[-1]
    tbl_pr = content_table._tbl.tblPr
    layout = tbl_pr.find(qn("w:tblLayout"))
    assert layout is not None and layout.get(qn("w:type")) == "fixed"
    assert tbl_pr.find(qn("w:tblCellMar")) is not None
    assert content_table.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None
    for row in content_table.rows:
        assert row._tr.trPr.find(qn("w:cantSplit")) is not None
    # Table cell arrows converted to Unicode and A* preserved cleanly
    row2_cells = [c.text.replace("\u00A0", " ") for c in content_table.rows[2].cells]
    assert row2_cells[0] == "A* Search"
    assert "→" in row2_cells[1]


def test_admissibility_only_graph_and_code_block_preservation(tmp_path):
    # 1. Graph without "S" (X-Y-G admissibility question): start must NEVER equal goal G!
    q = (
        "Check a classmate's heuristic: is it admissible? Edges two-way: X–Y: 1, Y– G: 2, X–G: 4.\n"
        "Heuristics: h(X) = 2, h(Y) = 3, h(G) = 0. Compute h*(n) from every node to the goal G."
    )
    gt = verifier.compute_verified_ground_truth(q)
    g = gt["graph"]
    assert g["goal"] == "G"
    assert g["start"] != "G"
    assert g["h_star"] == {"G": 0, "Y": 2, "X": 3}
    assert g["admissibility"]["is_admissible"] is False
    assert g["admissibility"]["inadmissible_nodes"] == ["Y"]
    # Prose mentioning optimal cost 2 for Y->G must NOT trigger false optimal cost 0 error
    errs = verifier.audit_section_output("For node Y, the optimal cost to goal G is 2, while h(Y) = 3.", gt)
    assert errs == []

    # 2. Code blocks & inline code preserved verbatim by proofread_text, no XML URL false positives,
    #    clean monospace box & heading deduplication in DOCX!
    coding_md = (
        "## Question 1: App Screens Requirement\n\n"
        "### 1\n. Activity Setup\n\n"
        "Open `LoginActivity.kt` and verify `x <= 5` while prose arrows S->G become Unicode.\n\n"
        "```kotlin\n"
        "val check = { x: Int -> if (x <= 5 && x != 0) true else false }\n"
        "```\n\n"
        "```xml\n"
        "<LinearLayout xmlns:android=\"http://schemas.android.com/apk/res/android\" />\n"
        "```\n"
    )
    proofed = verifier.proofread_text(coding_md)
    assert "### 1. Activity Setup" in proofed
    assert "x: Int -> if (x <= 5 && x != 0)" in proofed  # Kotlin syntax preserved!
    assert "S → G" in proofed  # Prose arrow upgraded!
    assert "`x <= 5`" in proofed  # Inline code preserved!

    # Android XML namespace URL inside code block must NOT trigger citation warning
    warns = workflow.review_section_text(proofed, {}, 1)
    assert not any("unverified URL" in w for w in warns)

    # Export DOCX and confirm deduplicated Heading 1, monospace code box, and clean inline code
    out = tmp_path / "code.docx"
    export.build_docx(
        {"title": "Android Assessment", "subject": "Mobile App Dev"},
        [{"question_number": "1", "heading": "Question 1", "edited_text": coding_md, "generated_text": ""}],
        {"template": "hec_standard", "cover_page": False},
        out,
    )
    doc = docx.Document(str(out))
    h1s = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert h1s == ["Question 1: App Screens Requirement"]
    # No duplicate Heading 2 repeating Question 1
    assert not any("Question 1" in p.text for p in doc.paragraphs if p.style.name == "Heading 2")
    # Inline backticks stripped cleanly
    prose_text = "\n".join(p.text for p in doc.paragraphs)
    assert "LoginActivity.kt" in prose_text
    assert "`LoginActivity.kt`" not in prose_text
    # Code blocks rendered inside shaded Consolas tables (row 0 = language badge, row 1 = code)
    code_tables = [t for t in doc.tables if any("x: Int ->" in r.cells[0].text for r in t.rows)]
    assert len(code_tables) == 1
    code_row = code_tables[0].rows[-1]
    assert code_row.cells[0].paragraphs[0].runs[0].font.name == "Consolas"


def test_sql_schema_audit_and_deliverable_classification():
    # 1. All-rounder deliverable detection across subjects
    assert workflow._detect_deliverable_type("Create database FoodExpress.accdb using SQL DDL CREATE TABLE RESTAURANT") == "sql_database"
    assert workflow._detect_deliverable_type("Implement a Kotlin Android Activity with XML layout for Login") == "programming_code"
    assert workflow._detect_deliverable_type("Run A* Search and Greedy Best-First Search with admissible heuristic h(n)") == "math_algorithm"
    assert workflow._detect_deliverable_type("Write a critical essay and literature review on globalization") == "essay_theory"

    # 2. Shared FoodExpress.accdb schema extracted verbatim from shared_context
    shared_schema = (
        "Scenario: FoodExpress.accdb MS Access Database.\n"
        "Table: RESTAURANT\n"
        "Columns: Restaurant_ID, Restaurant_Name, City, Rating\n"
        "Table: MENU_ITEM\n"
        "Columns: Item_ID, Restaurant_ID, Item_Name, Price\n"
    )
    question = "Task 1: Write SQL DDL CREATE TABLE statements for RESTAURANT and MENU_ITEM with primary and foreign keys."
    gt = verifier.compute_verified_ground_truth(question, shared_context=shared_schema)
    assert "sql_schema" in gt["solvers"]
    assert "Restaurant_ID" in gt["sql_schema"]["columns"]
    assert "Menu_Item" not in gt["sql_schema"]["columns"]  # sanity check

    # 3. Bad output: raw unfenced SQL + hallucinated column name RestaurantID instead of Restaurant_ID
    bad_sql = (
        "Here is a theoretical overview of databases.\n"
        "CREATE TABLE RESTAURANT (RestaurantID INT PRIMARY KEY, Restaurant_Name VARCHAR(50));\n"
    )
    errs = verifier.audit_section_output(bad_sql, gt)
    assert any("unfenced sql" in e.lower() for e in errs)
    assert any("RestaurantID" in e and "Restaurant_ID" in e for e in errs)

    # 4. Clean output: fenced ```sql with exact schema column names + output table
    good_sql = (
        "```sql\n"
        "CREATE TABLE RESTAURANT (\n"
        "    Restaurant_ID INTEGER PRIMARY KEY,\n"
        "    Restaurant_Name TEXT(100) NOT NULL,\n"
        "    City TEXT(50) NOT NULL,\n"
        "    Rating DOUBLE CHECK (Rating >= 1 AND Rating <= 5)\n"
        ");\n"
        "```\n\n"
        "| Restaurant_ID | Restaurant_Name | City | Rating |\n"
        "| --- | --- | --- | --- |\n"
        "| 1 | Spice Route | Lahore | 4.5 |\n"
    )
    assert verifier.audit_section_output(good_sql, gt) == []


def test_ai_critic_rating_and_self_improvement_loop(monkeypatch):
    """When Round 1 generates theory instead of SQL queries, Critic scores <= 5.5 and loops until Round 2 returns query-first 9.6/10."""
    shared_schema = (
        "Database: FoodExpress.accdb (MS Access ANSI-92).\n"
        "Table: RESTAURANT (Restaurant_ID, Restaurant_Name, City, Rating)\n"
        "Table: MENU_ITEM (Item_ID, Restaurant_ID, Item_Name, Price)\n"
    )
    q_sql = "Question 1: Write SQL DDL queries to create RESTAURANT and MENU_ITEM tables and show sample datasheet output."
    calls = {"gen": 0, "critic": 0}

    def _fake_complete(system, prompt, json_mode=False, timeout=180, attachments=None):
        if json_mode:
            calls["critic"] += 1
            if calls["gen"] == 1:
                return json.dumps({
                    "score": 4.8,
                    "verdict": "needs_improvement",
                    "matches_deliverable_type": False,
                    "strengths": ["Mentions relational databases."],
                    "issues": ["Wrote a theory essay instead of runnable fenced SQL DDL queries and output table."],
                    "fix_instructions": "Lead immediately with fenced ```sql CREATE TABLE statements using Restaurant_ID and Item_ID plus a Markdown expected output table.",
                })
            return json.dumps({
                "score": 9.6,
                "verdict": "excellent",
                "matches_deliverable_type": True,
                "strengths": ["Runnable fenced SQL DDL with exact column names and expected output table."],
                "issues": [],
                "fix_instructions": "",
            })

        calls["gen"] += 1
        assert "Restaurant_ID" in prompt  # Shared schema MUST be injected into every prompt!
        if calls["gen"] == 1:
            return "Relational databases organize data into tables using primary and foreign keys to enforce integrity."
        # Round 2 receives Critic's deliverable mismatch feedback & fix instructions!
        assert "DELIVERABLE FORMAT MISMATCH" in prompt
        assert "Professor fix instructions:" in prompt
        return (
            "```sql\n"
            "CREATE TABLE RESTAURANT (\n"
            "    Restaurant_ID INTEGER PRIMARY KEY,\n"
            "    Restaurant_Name TEXT(100) NOT NULL,\n"
            "    City TEXT(50) NOT NULL,\n"
            "    Rating DOUBLE\n"
            ");\n"
            "```\n\n"
            "| Restaurant_ID | Restaurant_Name | City | Rating |\n"
            "| --- | --- | --- | --- |\n"
            "| 1 | Spice Route | Lahore | 4.5 |\n"
        )

    monkeypatch.setattr(llm, "active_model_label", lambda: ("gemini", "gemini-3.8-flash"))
    monkeypatch.setattr(llm, "complete", _fake_complete)

    text, errs, critique = workflow._generate_verified_section_text(
        "solve",
        {"title": "DBMS Lab Assignment", "subject": "Database Management Systems"},
        {"question_number": "1", "source_text": q_sql},
        1,
        humanize=False,
        shared_context=shared_schema,
        deliverable_type="sql_database",
        q_deliverable="SQL DDL queries + expected datasheet output table",
    )
    assert calls["gen"] == 2
    assert calls["critic"] == 2
    assert errs == []
    assert critique["score"] == 9.6
    assert critique["matches_deliverable_type"] is True
    assert critique["iterations"] == 2
    assert "```sql" in text
    assert "Restaurant_ID" in text


def test_formatting_regression_code_fences_dates_1col_tables_headings_and_toc(tmp_path):
    """Regression suite for real-world DOCX/PDF formatting flaws found in DBMS exports."""
    md = (
        "## (a) Update Price\n"
        "```sql\n"
        "UPDATE MENU_ITEM\n"
        "SET Price = Price * 1.10\n"
        "WHERE Restaurant_\n"
        "ID = 1;\n"
        "```\n\n"
        "| Datasheet Result / Action Status |\n"
        "| --- |\n"
        "| Column Phone added successfully |\n\n"
        "## (b) Set Opened_On\n"
        "```sql\n"
        "UPDATE RESTAURANT SET Opened_On = #2020-05-15# WHERE Restaurant_ID = 1;\n"
        "```\n\n"
        "| Restaurant_ID | Opened_On |\n"
        "| --- | --- |\n"
        "| 1 | 2020-05-15 |\n\n"
        "- Parent Bullet:\n"
        "  - Nested Sub-Bullet\n"
    )
    # 1. proofread_text MUST preserve newlines around fenced blocks and repair Restaurant_\nID
    proofed = verifier.proofread_text(md)
    assert "(a) Update Price```sql" not in proofed
    assert "(b) Set Opened_On```sql" not in proofed
    assert "WHERE Restaurant_ID = 1;" in proofed

    out = tmp_path / "fmt_reg.docx"
    export.build_docx(
        {"title": "Assignment_2", "subject": "Database Management Systems"},
        [{"question_number": "1", "heading": "Question 1: UPDATE", "edited_text": md, "generated_text": ""}],
        {"template": "hec_standard", "institution": "UCP", "cover_page": True, "toc": True},
        out,
    )
    doc = docx.Document(str(out))
    para_texts = [p.text for p in doc.paragraphs]

    # 2. Cover title cleans underscores (Assignment_2 -> Assignment 2)
    assert "Assignment 2" in para_texts
    assert "Assignment_2" not in para_texts

    # 3. ZERO headings glued with ```sql and ZERO raw pipe tables in paragraphs
    assert not any("```" in t for t in para_texts)
    assert not any("| Datasheet Result" in t for t in para_texts)

    # 4. Headings strip Word theme-font overrides so Word renders genuine Times New Roman (never Calibri)
    for lvl in ("Heading 1", "Heading 2", "Heading 3"):
        r_fonts = doc.styles[lvl]._element.rPr.find(qn("w:rFonts"))
        assert r_fonts is not None
        assert r_fonts.get(qn("w:ascii")) == "Times New Roman"
        assert r_fonts.get(qn("w:asciiTheme")) is None
        assert r_fonts.get(qn("w:hAnsiTheme")) is None

    # 5. 1-column table parsed as a real DOCX table (NOT raw paragraph)
    one_col_tables = [t for t in doc.tables if len(t.columns) == 1 and "Datasheet Result" in t.cell(0, 0).text]
    assert len(one_col_tables) == 1

    # 6. ISO date 2020-05-15 NOT broken into "2020 - 05-15"
    date_tables = [t for t in doc.tables if len(t.columns) == 2 and "Opened_On" in t.cell(0, 1).text]
    assert len(date_tables) == 1
    date_val = date_tables[0].cell(1, 1).text.replace("\u2011", "-")
    assert date_val == "2020-05-15"

    # 7. Nested sub-bullet uses List Bullet 2
    assert any(p.style.name == "List Bullet 2" and "Nested Sub-Bullet" in p.text for p in doc.paragraphs)

    # 8. TOC contains live PAGEREF field referencing _toc_sec_1 bookmark
    toc_xml = doc.tables[0]._tbl.xml  # Cover uses framed lines; table 0 is TOC
    assert "PAGEREF _toc_sec_1" in toc_xml


def test_supertest_50_edge_cases_nested_code_currency_mips_and_calculus(tmp_path):
    """Regression test locking in edge cases discovered by the 50-assignment multi-subject super test."""
    # 1. Calculus "profit function" must classify as math_algorithm, NOT programming_code
    assert workflow._detect_deliverable_type(
        "A company's daily profit function is P(x) = -2x^2 + 120x - 800. Compute P'(x) and maximum profit."
    ) == "math_algorithm"

    # 2. Finance currency ($36,363.64 + $41,322.31), table headers ($), MIPS registers ($t1, $t2), and opcode "and AND"
    md = (
        "## Implementation using `OrderedDict`\n\n"
        "- **Abstract Class (`Vehicle`):** Uses `calculateRental(int days)`.\n"
        "- Instruction 3 (`LW`) reads $t2 and writes to $t3, and AND reads $t3 and $t1.\n\n"
        "| Year | Cash Inflow ($) | Present Value ($) |\n"
        "| --- | --- | --- |\n"
        "| 1 | $40,000 | $36,363.64 |\n\n"
        "NPV = $36,363.64 + $41,322.31 = $77,685.95.\n"
    )
    proofed = verifier.proofread_text(md)
    assert "$t2" in proofed and "$t3" in proofed
    assert "and AND" in proofed
    assert "$36,363.64 + $41,322.31 = $77,685.95" in proofed
    # Must pass QA audit with ZERO false LaTeX errors
    assert verifier.audit_section_output(proofed, None) == []

    # 3. DOCX renders nested `code` inside **bold** and inside Heading 2 with ZERO raw backticks
    out = tmp_path / "edge50.docx"
    export.build_docx(
        {"title": "Edge Cases", "subject": "Mixed"},
        [{"question_number": "1", "heading": "Question 1", "edited_text": md, "generated_text": ""}],
        {"template": "hec_standard", "cover_page": False},
        out,
    )
    doc = docx.Document(str(out))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "`" not in all_text
    assert "**" not in all_text
    assert "Implementation using OrderedDict" in all_text
    assert "Abstract Class (Vehicle):" in all_text




