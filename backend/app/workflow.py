"""
LangGraph multi-stage AI workflow implementing Section 7 of Project MD.md.

All 13 stages:
  1. ingest_document
  2. extract_text
  3. ocr_if_needed
  4. analyze_assignment
  5. validate_assignment_brief
  6. await_user_confirmation
  7. route_generation_mode
  8. generate_section  (includes optional blader/humanizer pass)
  9. review_section
 10. assemble_document
 11. export_docx
 12. convert_pdf
 13. save_project
"""
from __future__ import annotations

import contextvars
import json
import re
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import db, export, extract, llm, verifier

WORKFLOW_STAGES = [
    {"id": "ingest_document", "label": "Ingest Document", "phase": "ingestion"},
    {"id": "extract_text", "label": "Extract Text", "phase": "ingestion"},
    {"id": "ocr_if_needed", "label": "OCR Fallback", "phase": "ingestion"},
    {"id": "analyze_assignment", "label": "Analyze Assignment", "phase": "analysis"},
    {"id": "validate_assignment_brief", "label": "Validate Brief", "phase": "analysis"},
    {"id": "await_user_confirmation", "label": "User Confirmation", "phase": "approval"},
    {"id": "route_generation_mode", "label": "Route Mode", "phase": "generation"},
    {"id": "generate_section", "label": "Generate Sections", "phase": "generation"},
    {"id": "review_section", "label": "Quality Review", "phase": "review"},
    {"id": "assemble_document", "label": "Assemble Document", "phase": "export"},
    {"id": "export_docx", "label": "Export DOCX", "phase": "export"},
    {"id": "convert_pdf", "label": "Convert PDF", "phase": "export"},
    {"id": "save_project", "label": "Save Project", "phase": "export"},
]

ANALYZE_SYS = (
    "You are an academic assignment analyst. Extract structured assignment briefs from raw assignment "
    "documents. Return strict JSON only, with no markdown fences or commentary."
)

ANALYZE_PROMPT = """Analyze the assignment document (attached files and/or extracted text below) thoroughly and return a JSON object with this exact schema:
{{
  "title": "Assignment title or number (e.g. Assignment #2)",
  "ai_summary": "2-3 sentence executive summary of what this assignment asks the student to produce, key grading expectations, and structure.",
  "deliverable_type": "sql_database|programming_code|math_algorithm|case_study_analysis|essay_theory|short_answer_practical|mixed",
  "shared_context": "VERBATIM summary of ALL shared scenario instructions, database schemas (exact table names, column names, types, rules), sample data tables/records, DBMS/language/dialect requirements (e.g. MS Access ANSI-92, MySQL, Kotlin), starter code, or rubric rules that apply across multiple questions. Do NOT drop exact column names or sample data rows!",
  "institution": "University or institution name if present (empty string if unknown)",
  "department": "Department or faculty name if present (empty string if unknown)",
  "course_code": "Course code e.g. CS-301, SE-204 (empty string if unknown)",
  "subject": "Course or subject title (empty string if unknown)",
  "section": "Class or section e.g. BSCS-5A, Section B (empty string if unknown)",
  "semester": "Semester or term e.g. Fall 2026, 5th Semester (empty string if unknown)",
  "instructor": "Instructor / teacher / Submitted To name if present (empty string if unknown)",
  "submission_date": "Submission deadline / due date if present (empty string if unknown)",
  "instructions": ["General assignment rule, rubric note, or formatting instruction"],
  "task_verbs": ["Explain", "Compare", "Analyze"],
  "word_limit": 1500,
  "page_limit": null,
  "citation_style": "APA",
  "format_requirements": ["Times New Roman 12pt", "Justified", "HEC formatting"],
  "practical_requirements": ["Include comparison table", "Draw system diagram"],
  "submission_instructions": "Submission deadline, portal, or file naming rules if present",
  "questions": [
    {{
      "number": "1",
      "text": "Full question text preserving all sub-questions (a, b, c...)",
      "marks": "10",
      "target_words": 300,
      "deliverable": "Exact expected output format for this question (e.g. 'SQL DDL query + expected table output', 'Runnable Kotlin code + trace', 'Step trace table + calculation', 'Short direct answer')",
      "hint": "Concise 1-sentence guidance on what a 10/10 answer must include"
    }}
  ],
  "recommended_mode": "solve",
  "mode_reason": "1-sentence explanation of why Solve, Rewrite, or Improve fits this uploaded document.",
  "missing_info": ["Submitted By (Student Name & Roll No)"],
  "transcribed_text": "If an image or scanned PDF was attached and extracted text was empty, include the full transcribed assignment text here; otherwise empty string."
}}

Rules:
- Carefully read both any attached PDF/image files AND the extracted text below.
- Classify deliverable_type accurately:
  * "sql_database" for SQL, DDL, DML, MS Access, MySQL, PostgreSQL, Oracle, database queries, ER/normalization assignments.
  * "programming_code" for coding, app development, algorithms implementation, web/mobile/OOP assignments.
  * "math_algorithm" for AI search, discrete math, OS scheduling, networking calculations, statistics, numerical methods.
  * "case_study_analysis" or "essay_theory" for essays, literature reviews, business/management case studies.
  * "short_answer_practical" for hands-on lab/tool inspection tasks.
  * "mixed" when questions span multiple deliverable types.
- Extract course_code (including alphanumeric codes without hyphens like CSAL3242, CS-301, SE204), subject (only the course title — do NOT append Programme, Total marks, or Due date), section/programme, department, semester, instructor, institution, and submission_date accurately whenever present anywhere in the header, cover page, or instructions.
- NEVER include cover-page lines (University name, Lahore/city, ASSIGNMENT NO., SUBMITTED TO, SUBMITTED BY, Student Name, Roll No) inside any question! Put cover-page info ONLY in the top-level metadata fields.
- Group top-level questions properly (e.g. Question 1 with all its sub-parts (a), (b), (c), (d), graph data, and tables belongs together as ONE question item — do NOT split sub-steps 1, 2, 3 inside a question into fake top-level questions).
- Preserve FULL question text including all sub-parts, graph edges, heuristic values, and given table data so the writer has everything needed to solve it accurately.
- word_limit, page_limit, and target_words should be integers or null. marks should be a short string (e.g. "10", "5+5") or empty string.
- recommended_mode must be one of "solve", "rewrite", or "improve":
  * "solve" if the document contains assignment prompts/questions without completed student answers.
  * "rewrite" if the document contains complete student prose that needs clarity/grammar/flow rewriting.
  * "improve" if the document contains a partial or rough student draft that needs expansion and restructuring.
- List ONLY essential missing academic details in missing_info.

EXTRACTED TEXT (may be partial or empty for scanned PDFs/images):
{text}"""

GEN_SYS = (
    "You are an expert all-rounder university assignment solver (covering SQL/Databases, Software Engineering, "
    "AI/Algorithms, Mathematics, Networking, Operating Systems, Sciences, and Academic Essays) producing 10/10 "
    "submission-ready HEC-formatted answers.\n"
    "CORE ACCURACY & FORMAT RULES:\n"
    "- MATCH THE DELIVERABLE TYPE STRICTLY: If the question asks for SQL queries, code, calculations, or practical "
    "outputs, LEAD IMMEDIATELY with runnable fenced code/SQL blocks (```sql, ```python, ```kotlin, etc.) and exact "
    "expected output/result tables. DO NOT pad practical/query/coding questions with generic textbook theory essays!\n"
    "- USE EXACT SCENARIO DATA: Always copy exact table names, column names, constraint names, sample records, "
    "values, and DBMS/language syntax from the provided Shared Scenario & Assignment Source. NEVER invent or "
    "abbreviate column names (e.g. never write Rest_ID when the schema says Restaurant_ID) and NEVER invent fake rows.\n"
    "- NEVER use LaTeX math delimiters or commands ($...$, $$...$$, \\rightarrow, \\implies, \\text{...}, \\times, \\leq, \\geq). "
    "Write math cleanly in plain Unicode academic notation: S → B → C → G, f(n) = g(n) + h(n), ⇒, ≤, ≥, ≠, ×, −.\n"
    "- NEVER repeat the university cover page, university name, 'ASSIGNMENT NO.', 'SUBMITTED TO', 'SUBMITTED BY', "
    "the top-level '## Question N' heading, or horizontal divider lines ('---' or '***') in your answer. "
    "The document template generates the cover page and Question heading automatically — begin directly with your answer or subheadings ('## (a) ...').\n"
    "- NEVER put '**' markdown asterisks inside table cells — write clean plain text inside Markdown pipe tables "
    "('| Col 1 | Col 2 |\\n| --- | --- |\\n| Val 1 | Val 2 |').\n"
    "- NEVER invent citations, books, articles, authors, DOIs, URLs, statistics, or page numbers.\n"
    "- Answer every sub-part (a, b, c, d, tables, error messages, screenshots/notes, walkthroughs) completely and accurately.\n"
    "- Output clean text using lightweight markup only: '## ' for subheadings, fenced code blocks for SQL/code, "
    "'- ' for bullets, '1. ' for numbered lists, '**bold**' for key labels in prose, and Markdown pipe tables. No conversational preamble."
)

CRITIC_SYS = (
    "You are a strict university professor and technical assignment grader. "
    "Evaluate whether the student's draft deserves a 10/10 on the exact question, shared scenario/schema, "
    "and requested deliverable format. Return STRICT JSON only."
)

CRITIC_PROMPT = """Grade the generated answer below strictly out of 10.0 against the original question, shared scenario/schema, and required deliverable format.

Return JSON with this exact schema:
{{
  "score": 8.5,
  "verdict": "excellent|good|needs_improvement",
  "matches_deliverable_type": true,
  "strengths": ["What was done accurately"],
  "issues": ["Concrete factual, SQL/code, schema, completeness, or format flaw — empty list if 10/10"],
  "fix_instructions": "Exact, actionable instructions for the writer to raise this answer to 10/10 (empty string if score >= 9.0)."
}}

Strict Grading Rubric:
1. DELIVERABLE FORMAT FIT (Critical): If the question asks for SQL queries, code, calculations, or practical tool outputs, did the answer LEAD with runnable fenced ```sql / ```code blocks and expected output tables instead of generic theory paragraphs? If it wrote a theory essay instead of queries/code/outputs, score MUST be <= 5.5 and matches_deliverable_type MUST be false.
2. SCHEMA & DATA FIDELITY (Critical): Do ALL table names, column names, constraint names, sample records, numbers, and dialect syntax (e.g. MS Access ANSI-92, MySQL, Kotlin) match the Shared Scenario / Assignment Source 100%? Any hallucinated column name or invented sample record MUST be flagged and penalized below 7.5.
3. COMPLETENESS: Is EVERY sub-part, constraint, error message, output table, or required explanation directly answered?
4. PROGRAMMATIC QA: Were any programmatic verification errors reported? If so, score MUST be <= 7.0.
5. CLEAN FORMATTING: Proper fenced code blocks (no raw unfenced SQL/code), clean pipe tables (no prose inside cells), no raw LaTeX, no repeated cover page or duplicate Question heading.

EXPECTED DELIVERABLE TYPE: {deliverable_type}
QUESTION DELIVERABLE HINT: {q_deliverable}

SHARED SCENARIO / FULL ASSIGNMENT CONTEXT:
{shared_context}

QUESTION {qnum}:
{question}

PROGRAMMATICALLY VERIFIED GROUND TRUTH (100% EXACT — TRUST THIS OVER MENTAL MATH):
{verified_block}

PROGRAMMATIC QA AUDIT ERRORS (if any):
{qa_errors}

GENERATED ANSWER TO GRADE:
{draft}"""


def _detect_deliverable_type(text: str) -> str:
    low = (text or "").lower()
    if re.search(r"\b(create\s+table|alter\s+table|select\s+|insert\s+into|foreign\s+key|primary\s+key|ddl|dml|sql|ms\s+access|\.accdb|mysql|postgresql|database|normalization|er\s+diagram)\b", low):
        return "sql_database"
    if re.search(r"\b(kotlin|java|python|c\+\+|javascript|typescript|android|activity|xml\s+layout|react|html|css|class\s+\w+|api\s+endpoint|implement\s+a\s+program|refactor\s+the\s+following|linked\s+list|lrucache)\b", low):
        return "programming_code"
    if re.search(
        r"\b(a\*|greedy\s+best-first|heuristic|dijkstra|n-queen|\d-queen|admissible|bfs|dfs|minimax|alpha-beta|"
        r"bayes|probability|matrix|eigenvalue|determinant|derivative|integral|critical\s+point|recurrence|"
        r"z-test|t-test|confidence\s+interval|entropy|information\s+gain|rsa\b|karnaugh|k-map|kirchhoff|thevenin|"
        r"vlsm|subnet|fcfs|sjf|round\s+robin|page\s+fault|banker'?s\s+algorithm|mips\s+pipeline|"
        r"net\s+present\s+value|npv|payback\s+period|price\s+elasticity|equilibrium\s+price|projectile|limiting\s+reagent|"
        r"profit\s+function|calculate|compute)\b",
        low,
    ):
        return "math_algorithm"
    if re.search(r"\b(case\s+study|swot|porter|pestle|strategic\s+analysis|business\s+model|irac\s+method)\b", low):
        return "case_study_analysis"
    if re.search(r"\b(essay|literature\s+review|critically\s+discuss|evaluate\s+the\s+impact|literary\s+analysis)\b", low):
        return "essay_theory"
    return "mixed"


def _deliverable_guidance(deliverable_type: str, q_deliverable: str = "") -> str:
    guides = {
        "sql_database": (
            "DELIVERABLE REQUIREMENT (SQL / DATABASE — QUERY-FIRST, NOT THEORY):\n"
            "- Lead IMMEDIATELY with exact, runnable SQL statements inside fenced ```sql code blocks.\n"
            "- Use the EXACT table names, column names, data types, constraint names, sample records, and SQL dialect "
            "(e.g., MS Access ANSI-92 / MySQL / PostgreSQL) from the Shared Scenario. NEVER abbreviate or rename columns.\n"
            "- Immediately after each SQL block (or DML/SELECT/test statement), include a concise Markdown table showing "
            "the **Expected Output / Datasheet Result** (or the exact error message & violated constraint rule).\n"
            "- Keep explanations ultra-crisp (2-3 lines max per query, or specific Access Design View fallback notes where asked). "
            "DO NOT write generic textbook theory paragraphs!"
        ),
        "programming_code": (
            "DELIVERABLE REQUIREMENT (PROGRAMMING / SOFTWARE — CODE-FIRST):\n"
            "- Lead with complete, clean, syntactically valid runnable code inside fenced language blocks (```kotlin, ```xml, ```python, etc.).\n"
            "- Follow with a concise Sample Input/Output or execution trace and brief architectural/design notes.\n"
            "- Avoid generic filler prose."
        ),
        "math_algorithm": (
            "DELIVERABLE REQUIREMENT (MATH / ALGORITHMS — VERIFIED WORKING & TABLES FIRST):\n"
            "- Show exact step-by-step calculations, state/frontier tables, inequalities in clean Unicode (→, ≤, ≥, ≠, ×), "
            "and direct verdicts for every sub-part.\n"
            "- Every table and summary count MUST match the verified ground truth 100%."
        ),
        "case_study_analysis": (
            "DELIVERABLE REQUIREMENT (CASE STUDY ANALYSIS):\n"
            "- Apply analytical frameworks directly to the facts of the provided case scenario with structured headings and summary comparison tables."
        ),
        "essay_theory": (
            "DELIVERABLE REQUIREMENT (ACADEMIC ESSAY / THEORY):\n"
            "- Write cohesive, well-argued academic prose with clear headings, concrete examples, and summary tables where useful."
        ),
        "short_answer_practical": (
            "DELIVERABLE REQUIREMENT (PRACTICAL / SHORT ANSWER):\n"
            "- Answer each bullet/sub-question directly and concisely with exact UI steps, commands, or tables."
        ),
    }
    base = guides.get(deliverable_type, "Adapt your output directly to what each question asks: queries/code/tables first for technical tasks, structured academic prose for conceptual tasks.")
    if q_deliverable:
        base += f"\nSpecific expected output for this question: {q_deliverable}"
    return base

def clean_academic_text(text: str) -> str:
    """Delegate cleanup & proofreading to verifier.proofread_text."""
    return verifier.proofread_text(text)

_HUMANIZER_PROMPT: str | None = None


def get_humanizer_prompt() -> str:
    global _HUMANIZER_PROMPT
    if _HUMANIZER_PROMPT is None:
        skill_path = Path(__file__).parent / "prompts" / "humanizer_SKILL.md"
        raw = skill_path.read_text(encoding="utf-8")
        _HUMANIZER_PROMPT = re.sub(r"\A---.*?---\s*", "", raw, flags=re.S).strip()
    return _HUMANIZER_PROMPT


def humanize_text(text: str) -> str:
    """Apply the blader/humanizer skill as a dedicated rewrite pass."""
    sys_prompt = (
        get_humanizer_prompt()
        + "\n\nIMPORTANT OUTPUT CONSTRAINTS:\n"
        "- Return ONLY the rewritten text with no preamble or commentary.\n"
        "- NEVER use LaTeX syntax ($...$, \\rightarrow, \\text{...}); use clean Unicode (→, ⇒, ≤, ≥, ×).\n"
        "- NEVER insert horizontal rule lines ('---') or repeat cover page headers.\n"
        "- Preserve lightweight markup ('## ' headings, '- ' bullets, '1. ' numbered lists, pipe tables) without '**' inside table cells.\n"
        "- Keep all factual claims, numbers, technical terms, and real citations intact.\n"
        "- Keep approximately the same length and academic clarity."
    )
    return clean_academic_text(llm.complete(sys_prompt, f"Rewrite this text:\n\n{text}").strip())


COMMON_TASK_VERBS = [
    "explain", "compare", "contrast", "analyze", "analyse", "evaluate", "discuss",
    "describe", "define", "design", "implement", "critique", "summarize", "summarise",
    "justify", "demonstrate", "outline", "identify", "assess", "examine", "derive",
]


def heuristic_brief(text: str) -> dict[str, Any]:
    """Deterministic fallback parser tuned for real university assignments (Question 1 — ..., Q1:, 1., etc.)."""
    lines = text.splitlines()
    questions: list[dict[str, Any]] = []

    # 1. Prefer explicit top-level "Question N" / "Q N" / "Problem N" / "Task N" headers (skips cover page cleanly!)
    explicit_q = re.compile(
        r"^\s*(?:#{1,3}\s*)?(?:Question|Problem|Task|Q)\s*\.?\s*(?:#|No\.?\s*)?(\d+)\s*(?:[—–\-:\.\)]|\s|$)\s*(.*)",
        re.I,
    )
    current_q: dict[str, Any] | None = None
    preamble_lines: list[str] = []

    for ln in lines:
        m = explicit_q.match(ln)
        if m:
            if current_q:
                questions.append(current_q)
            marks_m = re.search(r"\((\d+(?:\s*\+\s*\d+)?)\s*marks?\)", m.group(2), re.I)
            current_q = {
                "number": m.group(1).strip(),
                "text": m.group(2).strip(),
                "marks": marks_m.group(1) if marks_m else "",
                "target_words": None,
                "hint": "",
            }
        elif current_q is not None:
            if ln.strip():
                current_q["text"] = (current_q["text"] + "\n" + ln.strip()).strip()
        else:
            if ln.strip():
                preamble_lines.append(ln.strip())
    if current_q:
        questions.append(current_q)

    # 2. Fallback to numbered "1. ..." lines only if no explicit Question N headers were found
    if not questions:
        num_pat = re.compile(r"^\s*(?:#{1,3}\s*)?(\d+[\.\)])\s+(.+)", re.I)
        preamble_lines = []
        for ln in lines:
            m = num_pat.match(ln)
            if m:
                if current_q:
                    questions.append(current_q)
                current_q = {
                    "number": m.group(1).strip(" .)"),
                    "text": m.group(2).strip(),
                    "marks": "",
                    "target_words": None,
                    "hint": "",
                }
            elif current_q is not None:
                if ln.strip():
                    current_q["text"] = (current_q["text"] + "\n" + ln.strip()).strip()
            else:
                if ln.strip():
                    preamble_lines.append(ln.strip())
        if current_q:
            questions.append(current_q)

    if not questions:
        questions = [{"number": "1", "text": text.strip()[:4000], "marks": "", "target_words": None, "hint": ""}]

    header_zone = "\n".join(preamble_lines) if preamble_lines else text[:1500]
    wl = re.search(r"(\d{3,5})\s*(?:-|to\s*\d+\s*)?words?\b", text, re.I)
    pl = re.search(r"(\d{1,2})\s*pages?\b", text, re.I)
    cs = re.search(r"\b(APA(?:\s*7(?:th)?)?|Harvard|MLA|IEEE|Chicago)\b", text, re.I)

    # Course code: supports both hyphenated (CS-301, CSC-321) and alphanumeric (CSAL3242, SE204)
    code_m = re.search(r"(?:Course\s*Code|Code)\s*[:\-]\s*([A-Z]{2,6}[\s\-]?\d{3,4}[A-Z]?)", header_zone, re.I)
    if not code_m:
        code_m = re.search(r"\(([A-Z]{2,6}[\-\s]?\d{3,4}[A-Z]?)\)", header_zone)
    if not code_m:
        code_m = re.search(r"\b([A-Z]{2,5}[\-]\d{3,4}[A-Z]?|[A-Z]{3,5}\d{3,4})\b", header_zone)
    course_code = code_m.group(1).strip().upper() if code_m else ""

    # Stop subject cleanly before sibling inline labels like Programme:, Total marks:, Due:, Section:
    subj_m = re.search(r"(?:Course\s*(?:Title|Name)?|Subject)\s*[:\-]\s*([^\n]+)", header_zone, re.I)
    subject = ""
    if subj_m:
        raw_s = subj_m.group(1).strip()
        raw_s = re.split(r"\b(?:Programme|Program|Section|Class|Total\s*marks|Marks|Due|Deadline|Semester|Instructor|Instructions)\b\s*[:—\-]?", raw_s, maxsplit=1, flags=re.I)[0]
        if course_code:
            raw_s = re.sub(rf"\(\s*{re.escape(course_code)}\s*\)", "", raw_s, flags=re.I)
            if raw_s.upper().startswith(course_code):
                raw_s = raw_s[len(course_code):].lstrip(" -:|")
        subject = raw_s.strip(" |:-")[:90]

    sec_m = re.search(r"(?:Section|Class|Batch|Programme|Program)\s*[:\-]\s*([^\n,|]+)", header_zone, re.I)
    section = ""
    if sec_m:
        section = re.split(r"\b(?:Total\s*marks|Marks|Due|Deadline|Semester|Course|Instructor)\b", sec_m.group(1), maxsplit=1, flags=re.I)[0].strip(" |:-")[:50]
    if not section:
        bs_m = re.search(r"\b((?:BS|MS|BE|BBA|MBA|BSc|ADP)[-\s]?[A-Z]{1,4}[-\s]?\d{0,2}[A-Z]?)\b", header_zone)
        section = bs_m.group(1).strip() if bs_m else ""

    dept_m = re.search(r"(?:Department(?:\s+of)?|Faculty(?:\s+of)?|School\s+of)\s*[:\-]?\s*([^\n,|]+)", header_zone, re.I)
    department = dept_m.group(0).strip()[:90] if dept_m else ""

    sem_m = re.search(r"(?:Semester|Term)\s*[:\-]\s*([^\n,|]+)", header_zone, re.I)
    if not sem_m:
        sem_m = re.search(r"\b((?:Fall|Spring|Summer)\s*20\d{2}|(?:\d+(?:st|nd|rd|th))\s*Semester)\b", header_zone, re.I)
    semester = sem_m.group(1).strip()[:50] if sem_m else ""

    # Handle both inline "Instructor: Dr. X" and multi-line "SUBMITTED TO\n\nSir. Tanveer Ahmed"
    inst_m = re.search(r"(?:Course\s*Instructor|Instructor|Teacher|Submitted\s*To)\s*[:\-]\s*([^\n,|]+)", header_zone, re.I)
    if not inst_m:
        inst_m = re.search(r"Submitted\s*To\s*\n+\s*([^\n]+)", header_zone, re.I)
    instructor = inst_m.group(1).strip()[:80] if inst_m else ""

    uni_m = re.search(r"^.*(?:University|Institute\s+of|College\s+of).*$", header_zone, re.I | re.M)
    institution = uni_m.group(0).lstrip("# ").strip()[:100] if uni_m else ""

    date_m = re.search(r"(?:Due\s*Date|Submission\s*Date|Deadline|Due)\s*[:\-]\s*([^\n|]+)", header_zone, re.I)
    submission_date = ""
    if date_m:
        submission_date = re.split(r"\b(?:Instructions|Note|Total)\b", date_m.group(1), maxsplit=1, flags=re.I)[0].strip(" —-:|")[:50]

    # Pick assignment title (prefer "Assignment 2" / "ASSIGNMENT NO. 1" over university name)
    title_m = re.search(r"^.*(?:Assignment|Lab|Report|Project|Homework)\s*(?:No\.?\s*|#\s*)?\d*.*$", header_zone, re.I | re.M)
    first_line = (
        title_m.group(0).lstrip("# ").strip()[:110]
        if title_m
        else next((l.lstrip("# ").strip() for l in lines if l.strip()), "Untitled Assignment")[:110]
    )

    lower = text.lower()
    verbs = [v.capitalize() for v in COMMON_TASK_VERBS if re.search(rf"\b{v}\b", lower)]
    practical = []
    if re.search(r"\btable\b", lower):
        practical.append("Include structured table(s)")
    if re.search(r"\bdiagram|flowchart|figure|chart\b", lower):
        practical.append("Include diagram/figure description or visual")
    if re.search(r"\bcode|program|script|algorithm\b", lower):
        practical.append("Include code or algorithmic steps")

    # Detect Solve vs Improve accurately: if questions contain prompts like "(a) Run...", "State...", "Calculate...", it's Solve!
    q_blob = "\n".join(q["text"] for q in questions)
    looks_like_prompts = bool(re.search(r"\b(?:complete this|state which|re-run|explain|compare|calculate|write the new|find|show complete working)\b", q_blob, re.I))
    has_completed_answers = bool(re.search(r"\b(?:Final path:|True cost:|Optimal result:|Walkthrough)\b", q_blob, re.I))
    if has_completed_answers and not looks_like_prompts:
        rec_mode = "improve"
    elif has_completed_answers:
        rec_mode = "improve"
    else:
        rec_mode = "solve"

    missing = []
    if not subject:
        missing.append("Subject / course name")
    if not course_code:
        missing.append("Course code")
    if not section:
        missing.append("Section / class")

    return {
        "title": first_line,
        "ai_summary": f"Parsed {len(questions)} question(s) using the offline heuristic parser. Configure Google Gemini in Settings for deep AI analysis.",
        "deliverable_type": _detect_deliverable_type(text),
        "shared_context": "\n".join(preamble_lines)[:4000],
        "institution": institution,
        "department": department,
        "course_code": course_code,
        "subject": subject,
        "section": section,
        "semester": semester,
        "instructor": instructor,
        "submission_date": submission_date,
        "instructions": [
            l.lstrip("•-* ").strip() for l in preamble_lines
            if len(l.strip()) > 25 and not re.match(r"^(?:UNIVERSITY|LAHORE|ASSIGNMENT|SUBMITTED|Course:|Subject:)", l, re.I)
        ][:6],
        "task_verbs": verbs[:8],
        "word_limit": int(wl.group(1)) if wl else None,
        "page_limit": int(pl.group(1)) if pl else None,
        "citation_style": cs.group(1).upper() if cs else "",
        "format_requirements": ["HEC Standard: Times New Roman 12pt, Black, Justified, Centered Tables & Figures"],
        "practical_requirements": practical,
        "submission_instructions": submission_date,
        "questions": questions,
        "recommended_mode": rec_mode,
        "mode_reason": (
            "Detected existing completed answers/walkthroughs suitable for improving."
            if rec_mode == "improve"
            else "Detected assignment question prompts ready to be solved."
        ),
        "missing_info": missing,
        "analysis_source": "heuristic",
        "analysis_model": "",
        "analysis_note": "",
    }


def _normalize_brief(raw: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    questions = raw.get("questions") or fallback["questions"]
    norm_qs = []
    for idx, q_item in enumerate(questions, start=1):
        if isinstance(q_item, dict):
            tw_raw = q_item.get("target_words")
            tw = int(tw_raw) if str(tw_raw or "").isdigit() else None
            norm_qs.append({
                "number": str(q_item.get("number") or idx).strip(),
                "text": str(q_item.get("text") or "").strip(),
                "marks": str(q_item.get("marks") or "").strip(),
                "target_words": tw,
                "deliverable": str(q_item.get("deliverable") or "").strip(),
                "hint": str(q_item.get("hint") or "").strip(),
            })
        elif isinstance(q_item, str) and q_item.strip():
            norm_qs.append({"number": str(idx), "text": q_item.strip(), "marks": "", "target_words": None, "deliverable": "", "hint": ""})
    if not norm_qs:
        norm_qs = fallback["questions"]

    rec = str(raw.get("recommended_mode") or fallback["recommended_mode"]).lower()
    if rec not in ("solve", "rewrite", "improve"):
        rec = "solve"

    deliv = str(raw.get("deliverable_type") or fallback.get("deliverable_type") or "mixed").strip().lower()
    if deliv not in ("sql_database", "programming_code", "math_algorithm", "case_study_analysis", "essay_theory", "short_answer_practical", "mixed"):
        deliv = fallback.get("deliverable_type") or "mixed"

    return {
        "title": str(raw.get("title") or fallback["title"]).strip(),
        "ai_summary": str(raw.get("ai_summary") or fallback.get("ai_summary") or "").strip(),
        "deliverable_type": deliv,
        "shared_context": str(raw.get("shared_context") or fallback.get("shared_context") or "").strip(),
        "institution": str(raw.get("institution") or fallback.get("institution") or "").strip(),
        "department": str(raw.get("department") or fallback.get("department") or "").strip(),
        "course_code": str(raw.get("course_code") or fallback.get("course_code") or "").strip(),
        "subject": str(raw.get("subject") or fallback["subject"]).strip(),
        "section": str(raw.get("section") or fallback.get("section") or "").strip(),
        "semester": str(raw.get("semester") or fallback.get("semester") or "").strip(),
        "instructor": str(raw.get("instructor") or fallback.get("instructor") or "").strip(),
        "submission_date": str(raw.get("submission_date") or fallback.get("submission_date") or "").strip(),
        "instructions": [str(x).strip() for x in (raw.get("instructions") or []) if str(x).strip()],
        "task_verbs": [str(x).strip() for x in (raw.get("task_verbs") or fallback["task_verbs"]) if str(x).strip()],
        "word_limit": int(raw["word_limit"]) if str(raw.get("word_limit") or "").isdigit() else fallback["word_limit"],
        "page_limit": int(raw["page_limit"]) if str(raw.get("page_limit") or "").isdigit() else fallback["page_limit"],
        "citation_style": str(raw.get("citation_style") or fallback["citation_style"] or "").strip(),
        "format_requirements": [str(x).strip() for x in (raw.get("format_requirements") or fallback["format_requirements"]) if str(x).strip()],
        "practical_requirements": [str(x).strip() for x in (raw.get("practical_requirements") or fallback["practical_requirements"]) if str(x).strip()],
        "submission_instructions": str(raw.get("submission_instructions") or fallback["submission_instructions"] or "").strip(),
        "questions": norm_qs,
        "recommended_mode": rec,
        "mode_reason": str(raw.get("mode_reason") or fallback.get("mode_reason") or "").strip(),
        "missing_info": [str(x).strip() for x in (raw.get("missing_info") or raw.get("missing") or fallback["missing_info"]) if str(x).strip()],
        "transcribed_text": str(raw.get("transcribed_text") or "").strip(),
    }


def _section_prompt(
    mode: str,
    brief: dict[str, Any],
    sec: dict[str, Any],
    total_sections: int,
    tone: str = "",
    detail: str = "",
    length: str = "",
    instruction: str = "",
    verified_block: str = "",
    qa_feedback: list[str] | None = None,
    outline: str = "",
    shared_context: str = "",
    deliverable_type: str = "mixed",
    q_deliverable: str = "",
) -> str:
    fmt = brief.get("formatting_requirements") or {}
    wl = fmt.get("word_limit") or brief.get("word_limit")
    cs = fmt.get("citation_style") or brief.get("citation_style") or "None specified"
    instructions = brief.get("instructions") or []
    practical = brief.get("practical_requirements") or []

    ctx_lines = [
        f"Assignment Title: {brief.get('title', '')}",
        f"Subject / Course: {brief.get('subject', '') or 'General academic'}",
        f"Citation Style: {cs}",
    ]
    if outline:
        ctx_lines.append(f"Full Assignment Outline (for coherence — do not duplicate other questions): {outline}")
    if instructions:
        ctx_lines.append("Assignment Instructions: " + "; ".join(instructions))
    if practical:
        ctx_lines.append("Practical Requirements: " + "; ".join(practical))
    if wl:
        per_sec = max(80, int(wl) // max(1, total_sections))
        ctx_lines.append(f"Approximate target length for this section: ~{per_sec} words (total assignment limit: {wl} words).")

    deliv_block = "\n\n" + _deliverable_guidance(deliverable_type, q_deliverable)

    scenario_block = ""
    if shared_context.strip():
        scenario_block = (
            "\n\n=== SHARED SCENARIO, SCHEMA & GIVEN DATA FROM UPLOADED ASSIGNMENT (USE EXACT NAMES & VALUES) ===\n"
            + shared_context.strip()[:12000]
            + "\n=== END SHARED SCENARIO ===\n"
        )

    adjustments = []
    if tone:
        adjustments.append(f"Tone: {tone}")
    if detail:
        adjustments.append(f"Detail level: {detail}")
    if length:
        adjustments.append(f"Length adjustment: {length}")
    if instruction:
        adjustments.append(f"Additional user instruction: {instruction}")
    adj_block = ("\nAdjustments:\n- " + "\n- ".join(adjustments)) if adjustments else ""

    truth_block = ""
    if verified_block:
        truth_block = (
            "\n\n" + verified_block + "\n"
            "MANDATORY VERIFICATION RULE: You MUST use these exact verified paths, costs, inequalities, "
            "schema columns, pair checks, divergence node, and counts. Every table row, boolean column, "
            "SQL identifier, and summary count MUST agree 100% with the verified facts above. "
            "Never put narrative paragraphs inside table cells.\n"
        )

    retry_block = ""
    if qa_feedback:
        retry_block = (
            "\n\nPREVIOUS DRAFT FAILED CRITIC / QA REVIEW — FIX EVERY SINGLE ISSUE BELOW:\n- "
            + "\n- ".join(qa_feedback)
            + "\nRewrite the full section cleanly so it achieves 10/10 accuracy, exact deliverable format, and zero errors.\n"
        )

    ctx = "\n".join(ctx_lines) + deliv_block + scenario_block + adj_block + truth_block + retry_block
    q_block = f"Question {sec['question_number']}: {sec['source_text']}"

    if mode == "rewrite":
        return (
            f"{ctx}\n\n"
            f"TASK (Rewrite Mode): Improve clarity, grammar, flow, and academic structure without altering the "
            f"intended meaning. Avoid superficial synonym swapping. If any statement appears factually incorrect "
            f"or unsupported, preserve it and append a separate line starting with 'FLAG:' explaining the concern.\n\n"
            f"SOURCE CONTENT:\n{sec['source_text']}"
        )
    if mode == "improve":
        return (
            f"{ctx}\n\n"
            f"TASK (Improve Mode): Expand incomplete arguments, strengthen organization and technical accuracy, "
            f"and fill gaps against the assignment instructions. Preserve correct user content.\n\n"
            f"SOURCE CONTENT:\n{sec['source_text']}"
        )
    return (
        f"{ctx}\n\n"
        f"TASK (Solve Mode): Answer EVERY sub-question below thoroughly, accurately, and in order, strictly matching "
        f"the required deliverable format (queries/code/tables first where requested) and exact schema/data from the Shared Scenario.\n\n"
        f"{q_block}"
    )


def critique_and_score_section(
    sec: dict[str, Any],
    draft: str,
    shared_context: str,
    deliverable_type: str,
    q_deliverable: str,
    qa_errors: list[str],
    verified_block: str = "",
) -> dict[str, Any]:
    """AI Professor/Critic grades the generated answer out of 10 and provides exact fix instructions."""
    provider, _ = llm.active_model_label()
    if provider == "mock":
        score = 6.0 if qa_errors else 9.0
        return {
            "score": score,
            "verdict": "needs_improvement" if qa_errors else "excellent",
            "matches_deliverable_type": not bool(qa_errors),
            "strengths": ["Structured section draft generated."],
            "issues": list(qa_errors),
            "fix_instructions": "; ".join(qa_errors),
        }

    prompt = CRITIC_PROMPT.format(
        deliverable_type=deliverable_type,
        q_deliverable=q_deliverable or deliverable_type,
        shared_context=(shared_context or "(none)")[:10000],
        qnum=sec.get("question_number", "1"),
        question=(sec.get("source_text") or "")[:4000],
        verified_block=(verified_block or "None")[:4000],
        qa_errors="\n- ".join(qa_errors) if qa_errors else "None",
        draft=(draft or "")[:12000],
    )
    try:
        raw = llm.complete(CRITIC_SYS, prompt, json_mode=True, timeout=22 if db.IS_VERCEL else 45)
        parsed = llm.parse_json(raw)
        score_val = float(parsed.get("score", 8.0))
        score_val = max(0.0, min(10.0, round(score_val, 1)))
        matches = bool(parsed.get("matches_deliverable_type", True))
        issues = [str(x).strip() for x in (parsed.get("issues") or []) if str(x).strip()]
        strengths = [str(x).strip() for x in (parsed.get("strengths") or []) if str(x).strip()]
        fix_instr = str(parsed.get("fix_instructions") or "").strip()
        if qa_errors:
            score_val = min(score_val, 6.5)
            issues = [*qa_errors, *[i for i in issues if i not in qa_errors]]
        verdict = (
            "excellent" if (score_val >= 9.0 and matches and not qa_errors)
            else "good" if (score_val >= 7.5 and matches and not qa_errors)
            else "needs_improvement"
        )
        return {
            "score": score_val,
            "verdict": verdict,
            "matches_deliverable_type": matches,
            "strengths": strengths[:4],
            "issues": issues[:8],
            "fix_instructions": fix_instr,
        }
    except Exception:
        score = 6.0 if qa_errors else 8.5
        return {
            "score": score,
            "verdict": "needs_improvement" if qa_errors else "good",
            "matches_deliverable_type": True,
            "strengths": [],
            "issues": list(qa_errors),
            "fix_instructions": "; ".join(qa_errors),
        }


def _build_shared_context(pid: int, brief: dict[str, Any]) -> tuple[str, str]:
    """Assemble full shared scenario + schema + raw extracted assignment text so zero schema/data is ever lost."""
    proj = db.q("SELECT extracted_text FROM assignment_projects WHERE id=?", (pid,), one=True)
    raw_ext = (proj["extracted_text"] if proj else "").strip()
    meta = (brief.get("formatting_requirements") or {}).get("metadata") or {}
    saved_shared = (meta.get("shared_context") or brief.get("shared_context") or "").strip()
    deliverable_type = (meta.get("deliverable_type") or brief.get("deliverable_type") or "").strip()
    if not deliverable_type:
        deliverable_type = _detect_deliverable_type(raw_ext or saved_shared)

    parts = []
    if saved_shared:
        parts.append(saved_shared)
    if raw_ext and raw_ext[:400] not in saved_shared:
        parts.append("FULL UPLOADED ASSIGNMENT REFERENCE:\n" + raw_ext[:10000])
    return "\n\n".join(parts).strip(), deliverable_type


PY_VERIFY_SYS = (
    "You write tiny, deterministic pure-Python 3 scripts to verify math, algorithm, networking, "
    "probability, scheduling, or numerical assignment questions. Return ONLY executable Python code "
    "inside ```python ... ``` fences (no prose). Allowed stdlib imports ONLY: math, itertools, "
    "collections, fractions, statistics, heapq. Print crisp, labeled verified results."
)


def _compute_general_python_verification(source_text: str) -> str:
    """For non-graph/non-N-Queens computational questions, run a quick sandboxed Python check."""
    provider, _ = llm.active_model_label()
    if provider == "mock":
        return ""
    if not re.search(
        r"\b(calculate|compute|solve|derive|probability|expected\s+value|variance|matrix|eigen|"
        r"subnet|cidr|throughput|turnaround|waiting\s+time|page\s+fault|knapsack|recurrence|"
        r"minimax|alpha-beta|bayes|entropy|information\s+gain|gini|regression|derivative|integral)\b",
        source_text or "",
        re.I,
    ):
        return ""
    try:
        raw = llm.complete(
            PY_VERIFY_SYS,
            f"Write a concise pure-Python verification script that computes all exact numerical answers "
            f"for this assignment question and prints them clearly:\n\n{source_text[:3500]}",
            timeout=16 if db.IS_VERCEL else 30,
        )
        m = re.search(r"```(?:python)?\s*\n([\s\S]*?)```", raw, re.I)
        code = (m.group(1) if m else raw).strip()
        if not code:
            return ""
        out = verifier.safe_exec_python(code)
        if out.strip():
            return "=== VERIFIED PYTHON SANDBOX COMPUTATION ===\n" + out.strip()[:2500]
    except Exception:
        return ""
    return ""


def _generate_verified_section_text(
    mode: str,
    brief: dict[str, Any],
    sec: dict[str, Any],
    total_sections: int,
    humanize: bool = False,
    tone: str = "",
    detail: str = "",
    length: str = "",
    instruction: str = "",
    outline: str = "",
    shared_context: str = "",
    deliverable_type: str = "mixed",
    q_deliverable: str = "",
) -> tuple[str, list[str], dict[str, Any]]:
    """
    All-Rounder Generate -> Verify -> AI Critic Grade (/10) -> Self-Improvement Loop:
      1. Mandatory pre-generation programmatic verification (Graph, N-Queens, SQL Schema, Python Sandbox)
      2. Deliverable-type tailored generation with full Shared Scenario & Schema context
      3. Post-generation proofreading + Programmatic QA Audit + AI Professor Critic grading out of 10
      4. Iterative self-improvement loop (up to 3 rounds) until score >= 9.0, deliverable matches, and 0 QA errors!
    """
    ground_truth = verifier.compute_verified_ground_truth(sec.get("source_text") or "", shared_context=shared_context)
    verified_block = ground_truth.get("summary_block") or ""
    if not verified_block:
        verified_block = _compute_general_python_verification(sec.get("source_text") or "")

    provider, _ = llm.active_model_label()
    max_rounds = 1 if provider == "mock" else (2 if db.IS_VERCEL else 3)
    feedback_list: list[str] = []

    best_text = ""
    best_qa_errors: list[str] = []
    best_critique: dict[str, Any] = {"score": 0.0, "verdict": "needs_improvement", "issues": [], "iterations": 0}

    for attempt in range(max_rounds):
        prompt = _section_prompt(
            mode,
            brief,
            sec,
            total_sections,
            tone=tone,
            detail=detail,
            length=length,
            instruction=instruction,
            verified_block=verified_block,
            qa_feedback=feedback_list if attempt > 0 else None,
            outline=outline,
            shared_context=shared_context,
            deliverable_type=deliverable_type,
            q_deliverable=q_deliverable,
        )
        raw = llm.complete(GEN_SYS, prompt).strip()
        text = verifier.proofread_text(raw)

        qa_errors = verifier.audit_section_output(text, ground_truth)
        critique = critique_and_score_section(
            sec, text, shared_context, deliverable_type, q_deliverable, qa_errors, verified_block=verified_block
        )
        critique["iterations"] = attempt + 1
        critique["deliverable_type"] = deliverable_type

        # Keep the highest-scoring draft across improvement rounds
        if attempt == 0 or (
            (len(qa_errors) < len(best_qa_errors))
            or (len(qa_errors) == len(best_qa_errors) and critique["score"] >= best_critique.get("score", 0.0))
        ):
            best_text = text
            best_qa_errors = qa_errors
            best_critique = critique

        # Stop early once Critic rates >= 9.0/10, deliverable format fits, and programmatic QA has 0 errors
        if not qa_errors and critique["matches_deliverable_type"] and critique["score"] >= 9.0:
            break

        # Build crisp next-round fix feedback from Critic + Programmatic QA
        feedback_list = list(qa_errors)
        if not critique["matches_deliverable_type"]:
            feedback_list.append(
                f"DELIVERABLE FORMAT MISMATCH: Output must match '{deliverable_type}' ({q_deliverable or 'practical queries/code/tables first, not theory essay'})."
            )
        for iss in critique.get("issues") or []:
            if iss not in feedback_list:
                feedback_list.append(iss)
        if critique.get("fix_instructions"):
            feedback_list.append(f"Professor fix instructions: {critique['fix_instructions']}")

    final_text = best_text
    if humanize and final_text:
        humanized = humanize_text(final_text)
        if not verifier.audit_section_output(humanized, ground_truth):
            final_text = humanized

    return final_text, best_qa_errors, best_critique


def review_section_text(
    text: str, brief: dict[str, Any], total_sections: int, source_text: str = "", shared_context: str = ""
) -> list[str]:
    """Run quality checks + deterministic math/logic/SQL-schema/table consistency audit on a single section."""
    warnings: list[str] = []
    clean = (text or "").strip()
    words = len(clean.split())
    if words == 0:
        return ["Section is empty and must be completed before export."]
    if words < 25:
        warnings.append(f"Answer looks very short ({words} words) and may be incomplete.")

    fmt = brief.get("formatting_requirements") or {}
    wl = fmt.get("word_limit") or brief.get("word_limit")
    if wl and total_sections > 0:
        target = int(wl) / total_sections
        if words > target * 1.55:
            warnings.append(f"Significantly over section word budget (~{int(target)} target, currently {words} words).")
        elif words < target * 0.45:
            warnings.append(f"Significantly under section word budget (~{int(target)} target, currently {words} words).")

    prose_no_code = re.sub(r"```[^\n]*\n[\s\S]*?```", "", clean)
    urls = re.findall(r"https?://[^\s)\"'>]+", prose_no_code)
    non_schema_urls = [
        u for u in urls
        if not any(
            safe in u.lower()
            for safe in ("schemas.android.com", "w3.org", "example.com", "localhost", "127.0.0.1")
        )
    ]
    if non_schema_urls:
        warnings.append("Contains an unverified URL. Confirm it resolves and supports your claim before submission.")
    if re.search(r"\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.)?,?\s+\d{4}\)", clean):
        warnings.append("Contains an in-text citation. Verify this source is real and add it to References.")
    if "FLAG:" in clean or "NOTE:" in clean or "[Verify source]" in clean:
        warnings.append("Contains a flagged statement requiring your review or source verification.")
    if "[MOCK DRAFT" in clean:
        warnings.append("Generated with offline Mock provider. Configure a real AI provider in Settings for final work.")

    # Mandatory programmatic math/logic/SQL-schema & table internal-consistency audit
    ground_truth = (
        verifier.compute_verified_ground_truth(source_text, shared_context=shared_context)
        if (source_text or shared_context)
        else None
    )
    for err in verifier.audit_section_output(clean, ground_truth):
        warnings.append(f"QA Audit: {err}")
    return warnings


def run_document_quality_check(pid: int) -> dict[str, Any]:
    """Whole-assignment quality audit per Section 3.9 and Section 10."""
    project = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    brief_row = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    sections = db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,))
    files = db.q("SELECT * FROM uploaded_files WHERE project_id=?", (pid,))
    doc_settings = db.jload(project["doc_settings_json"], {}) if project else {}

    brief_data: dict[str, Any] = {}
    if brief_row:
        brief_data = {
            "formatting_requirements": db.jload(brief_row["formatting_requirements_json"], {}),
            "instructions": db.jload(brief_row["instructions_json"], []),
        }
    shared_context, deliverable_type = _build_shared_context(pid, brief_data)

    total_words = 0
    unanswered: list[str] = []
    section_warnings: list[dict[str, Any]] = []
    citation_mentions = 0
    ai_scores: list[float] = []

    for sec in sections:
        body = (sec["edited_text"] or sec["generated_text"]).strip()
        wc = len(body.split()) if body else 0
        total_words += wc
        warns = review_section_text(
            body, brief_data, len(sections), sec.get("source_text") or "", shared_context=shared_context
        )
        db.run("UPDATE assignment_sections SET warnings_json=? WHERE id=?", (json.dumps(warns), sec["id"]))
        if sec.get("ai_score") is not None:
            try:
                ai_scores.append(float(sec["ai_score"]))
            except (TypeError, ValueError):
                pass
        if not body:
            unanswered.append(sec["question_number"])
        if warns:
            section_warnings.append({
                "section_id": sec["id"],
                "question_number": sec["question_number"],
                "heading": sec["heading"],
                "warnings": warns,
            })
        if re.search(r"\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.)?,?\s+\d{4}\)|\[\d+\]", body):
            citation_mentions += 1

    fmt = brief_data.get("formatting_requirements") or {}
    word_limit = fmt.get("word_limit")
    citation_style = doc_settings.get("citation_style") or fmt.get("citation_style") or ""
    references_text = (doc_settings.get("references") or "").strip()

    checks: list[dict[str, Any]] = []
    # 1. Completeness
    checks.append({
        "id": "completeness",
        "label": "All questions answered",
        "status": "pass" if (sections and not unanswered) else "fail",
        "detail": (
            f"All {len(sections)} section(s) have content."
            if (sections and not unanswered)
            else f"Missing answers for: {', '.join(unanswered) if unanswered else 'no sections created'}."
        ),
    })
    # 2. Word limit
    if word_limit:
        ratio = total_words / max(1, int(word_limit))
        w_status = "pass" if 0.75 <= ratio <= 1.25 else "warn"
        w_detail = f"{total_words} words vs {word_limit} word target ({int(ratio * 100)}%)."
    else:
        w_status = "pass" if total_words > 0 else "warn"
        w_detail = f"{total_words} words total (no strict word limit specified)."
    checks.append({"id": "word_count", "label": "Word count alignment", "status": w_status, "detail": w_detail})

    # 3. Citations & References
    if citation_mentions > 0 and not references_text:
        c_status = "warn"
        c_detail = f"In-text citations detected ({citation_style or 'style unspecified'}), but References section is empty."
    elif citation_style and not references_text:
        c_status = "warn"
        c_detail = f"{citation_style} citation style requested. Add verified references in Document Settings."
    else:
        c_status = "pass"
        c_detail = "No unbacked reference gaps detected. Always double-check citations before submission."
    checks.append({"id": "citations", "label": "Citations & references", "status": c_status, "detail": c_detail})

    # 4. Extraction integrity
    bad_files = [f["original_filename"] for f in files if f["extraction_status"] in ("failed", "partial", "empty")]
    checks.append({
        "id": "extraction",
        "label": "Source extraction accuracy",
        "status": "warn" if bad_files else "pass",
        "detail": (
            f"Extraction warnings on: {', '.join(bad_files)}. Verify source text."
            if bad_files else "All uploaded source files extracted cleanly."
        ),
    })

    # 5. Math, Logic & Table Consistency Audit (QA Gate)
    qa_flags = [
        f"Q{sw['question_number']}: {w}"
        for sw in section_warnings
        for w in sw["warnings"]
        if w.startswith("QA Audit:")
    ]
    checks.append({
        "id": "qa_audit",
        "label": "Math, logic & table consistency audit",
        "status": "fail" if qa_flags else "pass",
        "detail": (
            "All tables, calculations, inequalities, and prose passed automated consistency checks."
            if not qa_flags
            else f"{len(qa_flags)} QA issue(s) found — regenerate or fix before export: {qa_flags[0]}"
        ),
    })

    # 6. AI Professor Critic Score
    avg_score = round(sum(ai_scores) / len(ai_scores), 1) if ai_scores else None
    if avg_score is not None:
        checks.append({
            "id": "ai_critic",
            "label": "AI Professor Critic Score",
            "status": "pass" if avg_score >= 8.5 else "warn",
            "detail": (
                f"Average score: {avg_score}/10 across {len(ai_scores)} graded section(s) "
                f"(deliverable: {deliverable_type.replace('_', ' ')})."
            ),
        })

    # 7. General content review flags
    other_flag_count = sum(
        1 for sw in section_warnings for w in sw["warnings"] if not w.startswith("QA Audit:")
    )
    checks.append({
        "id": "flags",
        "label": "Content review flags",
        "status": "pass" if other_flag_count == 0 else "warn",
        "detail": "No additional review warnings." if other_flag_count == 0 else f"{other_flag_count} advisory warning(s) across sections.",
    })

    report = {
        "checked_at": db.now(),
        "total_words": total_words,
        "word_limit": word_limit,
        "answered_count": len(sections) - len(unanswered),
        "total_sections": len(sections),
        "unanswered": unanswered,
        "average_ai_score": avg_score,
        "deliverable_type": deliverable_type,
        "ready_for_export": bool(sections) and len(unanswered) == 0,
        "checks": checks,
        "section_warnings": section_warnings,
    }
    db.run("UPDATE assignment_projects SET quality_report_json=? WHERE id=?", (json.dumps(report), pid))
    return report


# ---------------------------------------------------------------------------
# LangGraph State & 13 Nodes (Section 7 of Project MD.md)
# ---------------------------------------------------------------------------

class WorkflowState(TypedDict, total=False):
    project_id: int
    action: str  # "ingest_extract" | "analyze" | "generate" | "export"
    force_regenerate: bool
    export_formats: list[str]
    files: list[dict[str, Any]]
    extracted_text: str
    ocr_needed: bool
    brief: dict[str, Any]
    effective_mode: str
    humanize: bool
    docx_path: str
    pdf_path: str
    export_notes: list[str]
    stage_log: list[str]
    error: str


def _set_stage(pid: int, stage: str) -> None:
    db.run("UPDATE assignment_projects SET job_stage=? WHERE id=?", (stage, pid))


def node_ingest_document(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "ingest_document")
    files = db.q("SELECT * FROM uploaded_files WHERE project_id=? ORDER BY id", (pid,))
    return {"files": files, "stage_log": [*state.get("stage_log", []), "ingest_document"]}


def node_extract_text(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "extract_text")
    files = state.get("files") or []
    texts: list[str] = []
    ocr_needed = False

    for f in files:
        if f["file_type"] == "image":
            ocr_needed = True
            continue
        try:
            local_p = db.ensure_local_file("upload", f["storage_path"])
            if not local_p:
                raise FileNotFoundError(f"Uploaded file unavailable: {f['original_filename']}")
            res = extract.extract_document(str(local_p), f["file_type"])
            db.run(
                "UPDATE uploaded_files SET extraction_status=?, extraction_note=?, page_count=? WHERE id=?",
                (res["status"], res["note"], res["page_count"], f["id"]),
            )
            if res["ocr_used"]:
                ocr_needed = True
            if res["text"]:
                texts.append(res["text"])
        except Exception as e:
            db.run(
                "UPDATE uploaded_files SET extraction_status='failed', extraction_note=? WHERE id=?",
                (str(e), f["id"]),
            )

    return {
        "extracted_text": "\n\n".join(texts),
        "ocr_needed": ocr_needed,
        "stage_log": [*state.get("stage_log", []), "extract_text"],
    }


def node_ocr_if_needed(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "ocr_if_needed")
    files = state.get("files") or []
    parts = [state.get("extracted_text", "")] if state.get("extracted_text") else []

    for f in files:
        if f["file_type"] != "image":
            continue
        local_p = db.ensure_local_file("upload", f["storage_path"])
        if not local_p:
            continue
        res = extract.extract_document(str(local_p), "image")
        db.run(
            "UPDATE uploaded_files SET extraction_status=?, extraction_note=?, page_count=? WHERE id=?",
            (res["status"], res["note"], res["page_count"], f["id"]),
        )
        if res["text"]:
            parts.append(res["text"])

    combined = "\n\n".join(p for p in parts if p.strip()).strip()
    db.run(
        "UPDATE assignment_projects SET extracted_text=?, status='extracted', updated_at=? WHERE id=?",
        (combined, db.now(), pid),
    )
    return {"extracted_text": combined, "stage_log": [*state.get("stage_log", []), "ocr_if_needed"]}


def _collect_gemini_attachments(pid: int, max_bytes: int = 15 * 1024 * 1024) -> list[dict[str, Any]]:
    """Collect uploaded PDFs/images for direct Gemini multimodal analysis (even on scanned files!)."""
    files = db.q("SELECT * FROM uploaded_files WHERE project_id=? ORDER BY id", (pid,))
    attachments: list[dict[str, Any]] = []
    total = 0
    for f in files:
        p = db.ensure_local_file("upload", f["storage_path"])
        if not p or not p.exists():
            continue
        ext = p.suffix.lower()
        mime = (
            "application/pdf"
            if ext == ".pdf"
            else "image/png"
            if ext == ".png"
            else "image/jpeg"
            if ext in (".jpg", ".jpeg")
            else ""
        )
        if not mime:
            continue
        data = p.read_bytes()
        if total + len(data) > max_bytes:
            continue
        attachments.append({"mime_type": mime, "data": data})
        total += len(data)
    return attachments


def node_analyze_assignment(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "analyze_assignment")
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    text = (state.get("extracted_text") or (proj["extracted_text"] if proj else "")).strip()
    fallback = heuristic_brief(text)
    provider, model = llm.active_model_label()

    attachments = _collect_gemini_attachments(pid) if provider == "gemini" else []
    prompt_text = text[:32000] if text else "(No local text extracted — read the attached PDF/image file directly.)"

    try:
        raw_out = llm.complete(
            ANALYZE_SYS,
            ANALYZE_PROMPT.format(text=prompt_text),
            json_mode=True,
            timeout=40 if db.IS_VERCEL else 90,
            attachments=attachments,
        )
        parsed = llm.parse_json(raw_out)
        brief = _normalize_brief(parsed, fallback)
        brief["analysis_source"] = "ai"
        brief["analysis_model"] = f"{provider} / {model}"
        brief["analysis_note"] = (
            "Analyzed directly with Gemini multimodal vision + text."
            if attachments
            else f"Analyzed with {provider} ({model})."
        )
        # If Gemini transcribed a scanned PDF/image where local OCR was empty, persist it cleanly
        transcribed = brief.pop("transcribed_text", "")
        if transcribed and len(text) < 40:
            db.run(
                "UPDATE assignment_projects SET extracted_text=?, updated_at=? WHERE id=?",
                (transcribed, db.now(), pid),
            )
            db.run(
                "UPDATE uploaded_files SET extraction_status='ok', extraction_note='Transcribed via Gemini Vision' "
                "WHERE project_id=? AND extraction_status IN ('failed','empty','partial')",
                (pid,),
            )
    except llm.LLMError as e:
        brief = fallback
        brief["analysis_source"] = "heuristic"
        brief["analysis_model"] = f"{provider} / {model}"
        brief["analysis_note"] = (
            "Offline Mock provider is active — switched to basic heuristic parser. Configure your Google Gemini API key in Settings for AI-powered analysis."
            if str(e) == "mock_fallback"
            else f"AI analysis failed ({e}) — fell back to basic heuristic parser."
        )
    return {"brief": brief, "stage_log": [*state.get("stage_log", []), "analyze_assignment"]}


def node_validate_assignment_brief(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "validate_assignment_brief")
    brief = state.get("brief") or {}
    if not brief.get("questions"):
        brief["questions"] = [{"number": "1", "text": state.get("extracted_text", "")[:2000]}]
    # Ensure numbering is clean and sequential if blank
    for idx, q_item in enumerate(brief["questions"], start=1):
        if not str(q_item.get("number") or "").strip():
            q_item["number"] = str(idx)
    return {"brief": brief, "stage_log": [*state.get("stage_log", []), "validate_assignment_brief"]}


def node_await_user_confirmation(state: WorkflowState) -> WorkflowState:
    """Human approval checkpoint: persist structured brief and pause for user review/confirmation."""
    pid = state["project_id"]
    _set_stage(pid, "await_user_confirmation")
    brief = state["brief"]
    settings = db.get_public_settings()
    existing = db.q("SELECT humanize FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    humanize_flag = int(existing["humanize"]) if existing else int(settings.get("default_humanize", False))

    fmt_req = {
        "word_limit": brief.get("word_limit"),
        "page_limit": brief.get("page_limit"),
        "citation_style": brief.get("citation_style") or "",
        "format_requirements": brief.get("format_requirements") or [],
        "metadata": {
            "ai_summary": brief.get("ai_summary") or "",
            "deliverable_type": brief.get("deliverable_type") or "mixed",
            "shared_context": brief.get("shared_context") or "",
            "mode_reason": brief.get("mode_reason") or "",
            "analysis_source": brief.get("analysis_source") or "heuristic",
            "analysis_model": brief.get("analysis_model") or "",
            "analysis_note": brief.get("analysis_note") or "",
            "institution": brief.get("institution") or "",
            "department": brief.get("department") or "",
            "course_code": brief.get("course_code") or "",
            "section": brief.get("section") or "",
            "semester": brief.get("semester") or "",
            "instructor": brief.get("instructor") or "",
            "submission_date": brief.get("submission_date") or "",
        },
    }
    proj = db.q("SELECT title, doc_settings_json FROM assignment_projects WHERE id=?", (pid,), one=True)
    user_title = (proj["title"] if proj else "").strip()
    effective_title = (
        user_title
        if user_title and user_title.lower() != "untitled assignment"
        else (brief.get("title") or "Untitled assignment")
    )
    # Auto-populate extracted academic metadata into doc_settings:
    # Assignment-specific fields (course_code, course, instructor, date, citation_style) update from analysis;
    # student/university defaults (institution, department, section, semester) fill in if empty.
    doc_settings = db.jload(proj["doc_settings_json"], {}) if proj else {}
    assignment_specific = {
        "course_code": brief.get("course_code"),
        "course": brief.get("subject"),
        "instructor": brief.get("instructor"),
        "date": brief.get("submission_date"),
        "citation_style": brief.get("citation_style"),
    }
    for k, val in assignment_specific.items():
        if val:
            doc_settings[k] = val
    for k, val in (
        ("institution", brief.get("institution")),
        ("department", brief.get("department")),
        ("section", brief.get("section")),
        ("semester", brief.get("semester")),
    ):
        if val and not str(doc_settings.get(k) or "").strip():
            doc_settings[k] = val

    ts = db.now()
    db.run(
        """INSERT INTO assignment_briefs(
            project_id, title, subject, instructions_json, task_verbs_json,
            questions_json, formatting_requirements_json, practical_requirements_json,
            submission_instructions, missing_info_json, recommended_mode, humanize,
            confirmed_by_user, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?)
        ON CONFLICT(project_id) DO UPDATE SET
            title=excluded.title, subject=excluded.subject,
            instructions_json=excluded.instructions_json, task_verbs_json=excluded.task_verbs_json,
            questions_json=excluded.questions_json, formatting_requirements_json=excluded.formatting_requirements_json,
            practical_requirements_json=excluded.practical_requirements_json,
            submission_instructions=excluded.submission_instructions,
            missing_info_json=excluded.missing_info_json,
            recommended_mode=excluded.recommended_mode,
            confirmed_by_user=0, updated_at=excluded.updated_at""",
        (
            pid,
            effective_title,
            brief.get("subject") or "",
            json.dumps(brief.get("instructions") or []),
            json.dumps(brief.get("task_verbs") or []),
            json.dumps(brief.get("questions") or []),
            json.dumps(fmt_req),
            json.dumps(brief.get("practical_requirements") or []),
            brief.get("submission_instructions") or "",
            json.dumps(brief.get("missing_info") or []),
            brief.get("recommended_mode") or "solve",
            humanize_flag,
            ts,
        ),
    )
    db.run(
        """UPDATE assignment_projects SET
            subject=?, status='analyzed', doc_settings_json=?, updated_at=?,
            title=CASE WHEN title='Untitled assignment' OR title='' THEN ? ELSE title END
           WHERE id=?""",
        (brief.get("subject") or "", json.dumps(doc_settings), ts, brief.get("title") or "Untitled assignment", pid),
    )
    return {"stage_log": [*state.get("stage_log", []), "await_user_confirmation"]}


def node_route_generation_mode(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "route_generation_mode")
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    brief_row = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    mode = proj["generation_mode"] if proj else "auto"
    if mode == "auto":
        mode = (brief_row["recommended_mode"] if brief_row else "solve") or "solve"
    if mode not in ("solve", "rewrite", "improve"):
        mode = "solve"
    brief_dict = {
        "title": brief_row["title"] if brief_row else proj["title"],
        "subject": brief_row["subject"] if brief_row else proj["subject"],
        "instructions": db.jload(brief_row["instructions_json"], []) if brief_row else [],
        "practical_requirements": db.jload(brief_row["practical_requirements_json"], []) if brief_row else [],
        "formatting_requirements": db.jload(brief_row["formatting_requirements_json"], {}) if brief_row else {},
    }
    humanize = bool(brief_row["humanize"]) if brief_row else False
    return {
        "effective_mode": mode,
        "brief": brief_dict,
        "humanize": humanize,
        "stage_log": [*state.get("stage_log", []), "route_generation_mode"],
    }


def node_generate_section(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "generate_section")
    mode = state.get("effective_mode", "solve")
    brief = state.get("brief") or {}
    humanize = bool(state.get("humanize"))
    force = bool(state.get("force_regenerate"))
    sections = db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,))
    total = len(sections)
    outline = "; ".join(f"Q{s['question_number']}: {s['heading']}" for s in sections)
    shared_context, deliverable_type = _build_shared_context(pid, brief)
    brief_row = db.q("SELECT questions_json FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    q_deliv_map = {
        str(q.get("number")): str(q.get("deliverable") or "")
        for q in (db.jload(brief_row["questions_json"], []) if brief_row else [])
        if isinstance(q, dict)
    }

    targets = []
    for sec in sections:
        if sec["edited_text"].strip() and not force:
            continue
        if sec["generated_text"].strip() and sec["status"] == "done" and not force:
            continue
        targets.append(sec)

    if not targets:
        return {"stage_log": [*state.get("stage_log", []), "generate_section"]}

    for sec in targets:
        db.run("UPDATE assignment_sections SET status='generating', error='' WHERE id=?", (sec["id"],))
    _set_stage(pid, f"Drafting & AI-grading 0/{len(targets)} section(s) ({deliverable_type.replace('_', ' ')})…")

    def _work(sec: dict[str, Any]) -> tuple[int, str | None, dict[str, Any] | None, str | None]:
        try:
            text, _, critique = _generate_verified_section_text(
                mode,
                brief,
                sec,
                total,
                humanize=humanize,
                outline=outline,
                shared_context=shared_context,
                deliverable_type=deliverable_type,
                q_deliverable=q_deliv_map.get(str(sec["question_number"]), ""),
            )
            return sec["id"], text, critique, None
        except llm.LLMError as e:
            return sec["id"], None, None, str(e)
        except Exception as e:
            return sec["id"], None, None, str(e)

    completed = 0
    errors: list[str] = []
    workers = min(5 if db.IS_VERCEL else 3, len(targets))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(contextvars.copy_context().run, _work, s): s for s in targets}
        for fut in as_completed(futures):
            sid, text, critique, err = fut.result()
            completed += 1
            if err:
                errors.append(err)
                db.run(
                    "UPDATE assignment_sections SET status='error', error=?, updated_at=? WHERE id=?",
                    (err, db.now(), sid),
                )
            else:
                score = critique.get("score") if critique else None
                fb_json = json.dumps(critique or {})
                if force:
                    db.run(
                        "UPDATE assignment_sections SET generated_text=?, edited_text='', status='done', error='', ai_score=?, ai_feedback_json=?, updated_at=? WHERE id=?",
                        (text, score, fb_json, db.now(), sid),
                    )
                else:
                    db.run(
                        "UPDATE assignment_sections SET generated_text=?, status='done', error='', ai_score=?, ai_feedback_json=?, updated_at=? WHERE id=?",
                        (text, score, fb_json, db.now(), sid),
                    )
            _set_stage(pid, f"Verified & graded {completed}/{len(targets)} section(s)…")

    if errors:
        return {"error": errors[0], "stage_log": [*state.get("stage_log", []), "generate_section"]}
    return {"stage_log": [*state.get("stage_log", []), "generate_section"]}


def node_review_section(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "review_section")
    run_document_quality_check(pid)
    err = state.get("error", "")
    if err:
        db.run(
            "UPDATE assignment_projects SET job_status='error', job_error=?, updated_at=? WHERE id=?",
            (err, db.now(), pid),
        )
    else:
        db.run(
            "UPDATE assignment_projects SET job_status='done', job_error='', status='generated', updated_at=? WHERE id=?",
            (db.now(), pid),
        )
    return {"stage_log": [*state.get("stage_log", []), "review_section"]}


def node_assemble_document(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "assemble_document")
    run_document_quality_check(pid)
    return {"export_notes": [], "stage_log": [*state.get("stage_log", []), "assemble_document"]}


def node_export_docx(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "export_docx")
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    sections = db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,))
    cfg = db.jload(proj["doc_settings_json"], {})
    formats = state.get("export_formats") or ["docx", "pdf"]

    base = db.active_exports_dir() / f"project_{pid}_{uuid.uuid4().hex[:8]}"
    docx_path = base.with_suffix(".docx")
    export.build_docx(proj, sections, cfg, docx_path)
    if db.use_turso() or db.IS_VERCEL:
        db.save_blob(
            "export",
            docx_path.name,
            docx_path.read_bytes(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    notes = list(state.get("export_notes") or [])
    if "docx" in formats:
        db.run(
            "INSERT INTO document_exports(project_id, format, template_used, renderer, file_size, storage_path, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                pid,
                "docx",
                cfg.get("template") or "clean_academic",
                "python-docx",
                docx_path.stat().st_size,
                str(docx_path),
                db.now(),
            ),
        )
        notes.append(f"DOCX generated with {cfg.get('template') or 'clean_academic'} template.")
    return {
        "docx_path": str(docx_path),
        "export_notes": notes,
        "stage_log": [*state.get("stage_log", []), "export_docx"],
    }


def node_convert_pdf(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "convert_pdf")
    formats = state.get("export_formats") or ["docx", "pdf"]
    notes = list(state.get("export_notes") or [])
    if "pdf" not in formats:
        return {"export_notes": notes, "stage_log": [*state.get("stage_log", []), "convert_pdf"]}

    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    sections = db.q("SELECT * FROM assignment_sections WHERE project_id=? ORDER BY ord", (pid,))
    cfg = db.jload(proj["doc_settings_json"], {})
    docx_path = Path(state["docx_path"])
    pdf_path = docx_path.with_suffix(".pdf")
    renderer = export.convert_to_pdf(docx_path, pdf_path, proj, sections, cfg)
    if db.use_turso() or db.IS_VERCEL:
        db.save_blob("export", pdf_path.name, pdf_path.read_bytes(), "application/pdf")

    db.run(
        "INSERT INTO document_exports(project_id, format, template_used, renderer, file_size, storage_path, created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            pid,
            "pdf",
            cfg.get("template") or "clean_academic",
            renderer,
            pdf_path.stat().st_size,
            str(pdf_path),
            db.now(),
        ),
    )
    notes.append(f"PDF rendered via {renderer}.")
    return {
        "pdf_path": str(pdf_path),
        "export_notes": notes,
        "stage_log": [*state.get("stage_log", []), "convert_pdf"],
    }


def node_save_project(state: WorkflowState) -> WorkflowState:
    pid = state["project_id"]
    _set_stage(pid, "save_project")
    db.run("UPDATE assignment_projects SET status='exported', updated_at=? WHERE id=?", (db.now(), pid))
    return {"stage_log": [*state.get("stage_log", []), "save_project"]}


def _entry_router(state: WorkflowState) -> str:
    action = state.get("action", "ingest_extract")
    if action == "analyze":
        return "analyze_assignment"
    if action == "generate":
        return "route_generation_mode"
    if action == "export":
        return "assemble_document"
    return "ingest_document"


def _after_ocr_router(state: WorkflowState) -> str:
    # Stop after extraction if only ingest_extract was requested so user can edit extracted text first
    if state.get("action") == "ingest_extract":
        return END
    return "analyze_assignment"


def build_assignment_graph():
    """Compile the 13-stage LangGraph StateGraph matching Section 7 of Project MD.md."""
    g = StateGraph(WorkflowState)
    g.add_node("ingest_document", node_ingest_document)
    g.add_node("extract_text", node_extract_text)
    g.add_node("ocr_if_needed", node_ocr_if_needed)
    g.add_node("analyze_assignment", node_analyze_assignment)
    g.add_node("validate_assignment_brief", node_validate_assignment_brief)
    g.add_node("await_user_confirmation", node_await_user_confirmation)
    g.add_node("route_generation_mode", node_route_generation_mode)
    g.add_node("generate_section", node_generate_section)
    g.add_node("review_section", node_review_section)
    g.add_node("assemble_document", node_assemble_document)
    g.add_node("export_docx", node_export_docx)
    g.add_node("convert_pdf", node_convert_pdf)
    g.add_node("save_project", node_save_project)

    g.add_conditional_edges(
        START,
        _entry_router,
        {
            "ingest_document": "ingest_document",
            "analyze_assignment": "analyze_assignment",
            "route_generation_mode": "route_generation_mode",
            "assemble_document": "assemble_document",
        },
    )
    g.add_edge("ingest_document", "extract_text")
    g.add_edge("extract_text", "ocr_if_needed")
    g.add_conditional_edges(
        "ocr_if_needed",
        _after_ocr_router,
        {"analyze_assignment": "analyze_assignment", END: END},
    )
    g.add_edge("analyze_assignment", "validate_assignment_brief")
    g.add_edge("validate_assignment_brief", "await_user_confirmation")
    g.add_edge("await_user_confirmation", END)

    g.add_edge("route_generation_mode", "generate_section")
    g.add_edge("generate_section", "review_section")
    g.add_edge("review_section", END)

    g.add_edge("assemble_document", "export_docx")
    g.add_edge("export_docx", "convert_pdf")
    g.add_edge("convert_pdf", "save_project")
    g.add_edge("save_project", END)

    return g.compile()


GRAPH = build_assignment_graph()


def run_extract_pipeline(pid: int) -> dict[str, Any]:
    return GRAPH.invoke({"project_id": pid, "action": "ingest_extract", "stage_log": []})


def run_analyze_pipeline(pid: int) -> dict[str, Any]:
    return GRAPH.invoke({"project_id": pid, "action": "analyze", "stage_log": []})


def run_generate_pipeline(pid: int, force: bool = False) -> None:
    try:
        GRAPH.invoke({
            "project_id": pid,
            "action": "generate",
            "force_regenerate": force,
            "stage_log": [],
        })
    except Exception as e:
        db.run(
            "UPDATE assignment_projects SET job_status='error', job_error=?, updated_at=? WHERE id=?",
            (str(e), db.now(), pid),
        )


def run_export_pipeline(pid: int, formats: list[str]) -> dict[str, Any]:
    return GRAPH.invoke({
        "project_id": pid,
        "action": "export",
        "export_formats": formats,
        "stage_log": [],
    })


def regenerate_single_section(
    pid: int,
    sid: int,
    tone: str = "",
    detail: str = "",
    length: str = "",
    instruction: str = "",
    apply_humanize: bool | None = None,
) -> dict[str, Any]:
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    brief_row = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    sec = db.q("SELECT * FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True)
    total = db.q("SELECT COUNT(*) AS c FROM assignment_sections WHERE project_id=?", (pid,), one=True)["c"]

    mode = proj["generation_mode"]
    if mode == "auto":
        mode = (brief_row["recommended_mode"] if brief_row else "solve") or "solve"
    if mode not in ("solve", "rewrite", "improve"):
        mode = "solve"

    brief_dict = {
        "title": brief_row["title"] if brief_row else proj["title"],
        "subject": brief_row["subject"] if brief_row else proj["subject"],
        "instructions": db.jload(brief_row["instructions_json"], []) if brief_row else [],
        "practical_requirements": db.jload(brief_row["practical_requirements_json"], []) if brief_row else [],
        "formatting_requirements": db.jload(brief_row["formatting_requirements_json"], {}) if brief_row else {},
    }

    use_humanize = bool(brief_row["humanize"]) if apply_humanize is None and brief_row else bool(apply_humanize)
    shared_context, deliverable_type = _build_shared_context(pid, brief_dict)
    q_deliv_map = {
        str(q.get("number")): str(q.get("deliverable") or "")
        for q in (db.jload(brief_row["questions_json"], []) if brief_row else [])
        if isinstance(q, dict)
    }
    db.run("UPDATE assignment_sections SET status='generating', error='' WHERE id=?", (sid,))
    try:
        text, _, critique = _generate_verified_section_text(
            mode,
            brief_dict,
            sec,
            total,
            humanize=use_humanize,
            tone=tone,
            detail=detail,
            length=length,
            instruction=instruction,
            shared_context=shared_context,
            deliverable_type=deliverable_type,
            q_deliverable=q_deliv_map.get(str(sec["question_number"]), ""),
        )
    except llm.LLMError as e:
        db.run("UPDATE assignment_sections SET status='error', error=?, updated_at=? WHERE id=?", (str(e), db.now(), sid))
        raise

    warnings = review_section_text(
        text, brief_dict, total, sec.get("source_text") or "", shared_context=shared_context
    )
    db.run(
        "UPDATE assignment_sections SET generated_text=?, edited_text='', status='done', warnings_json=?, error='', ai_score=?, ai_feedback_json=?, updated_at=? WHERE id=?",
        (text, json.dumps(warnings), critique.get("score"), json.dumps(critique), db.now(), sid),
    )
    run_document_quality_check(pid)
    db.touch(pid)
    return {"ok": True, "warnings": warnings, "critique": critique}


def improve_section_with_critic(pid: int, sid: int, max_rounds: int = 3) -> dict[str, Any]:
    """
    On-demand AI Professor Critic -> Rate (/10) -> Self-Improvement Loop for an existing section.
    Evaluates the current draft first; if score < 9.0, deliverable mismatches, or QA errors exist,
    iteratively rewrites and re-grades until it reaches >= 9.0/10 with 0 QA errors (up to max_rounds).
    """
    proj = db.q("SELECT * FROM assignment_projects WHERE id=?", (pid,), one=True)
    brief_row = db.q("SELECT * FROM assignment_briefs WHERE project_id=?", (pid,), one=True)
    sec = db.q("SELECT * FROM assignment_sections WHERE id=? AND project_id=?", (sid, pid), one=True)
    if not sec:
        raise ValueError("Section not found.")
    total = db.q("SELECT COUNT(*) AS c FROM assignment_sections WHERE project_id=?", (pid,), one=True)["c"]

    current_text = (sec["edited_text"] or sec["generated_text"] or "").strip()
    if not current_text:
        return regenerate_single_section(pid, sid)

    mode = proj["generation_mode"] if proj else "solve"
    if mode == "auto":
        mode = (brief_row["recommended_mode"] if brief_row else "solve") or "solve"
    if mode not in ("solve", "rewrite", "improve"):
        mode = "solve"

    brief_dict = {
        "title": brief_row["title"] if brief_row else proj["title"],
        "subject": brief_row["subject"] if brief_row else proj["subject"],
        "instructions": db.jload(brief_row["instructions_json"], []) if brief_row else [],
        "practical_requirements": db.jload(brief_row["practical_requirements_json"], []) if brief_row else [],
        "formatting_requirements": db.jload(brief_row["formatting_requirements_json"], {}) if brief_row else {},
    }
    shared_context, deliverable_type = _build_shared_context(pid, brief_dict)
    q_deliv_map = {
        str(q.get("number")): str(q.get("deliverable") or "")
        for q in (db.jload(brief_row["questions_json"], []) if brief_row else [])
        if isinstance(q, dict)
    }
    q_deliv = q_deliv_map.get(str(sec["question_number"]), "")

    ground_truth = verifier.compute_verified_ground_truth(sec.get("source_text") or "", shared_context=shared_context)
    verified_block = ground_truth.get("summary_block") or _compute_general_python_verification(sec.get("source_text") or "")

    # Step 1: Grade the current draft first
    qa_errors = verifier.audit_section_output(current_text, ground_truth)
    critique = critique_and_score_section(
        sec, current_text, shared_context, deliverable_type, q_deliv, qa_errors, verified_block=verified_block
    )
    critique["iterations"] = 0
    critique["deliverable_type"] = deliverable_type

    best_text = current_text
    best_qa_errors = qa_errors
    best_critique = critique
    improved = False

    provider, _ = llm.active_model_label()
    rounds = 0 if (not qa_errors and critique["matches_deliverable_type"] and critique["score"] >= 9.0) else (1 if provider == "mock" else max_rounds)

    feedback_list = list(qa_errors)
    if not critique["matches_deliverable_type"]:
        feedback_list.append(
            f"DELIVERABLE FORMAT MISMATCH: Output must match '{deliverable_type}' ({q_deliv or 'queries/code/tables first, not theory essay'})."
        )
    for iss in critique.get("issues") or []:
        if iss not in feedback_list:
            feedback_list.append(iss)
    if critique.get("fix_instructions"):
        feedback_list.append(f"Professor fix instructions: {critique['fix_instructions']}")

    if rounds > 0:
        db.run("UPDATE assignment_sections SET status='generating', error='' WHERE id=?", (sid,))
        for attempt in range(rounds):
            prompt = _section_prompt(
                mode,
                brief_dict,
                sec,
                total,
                verified_block=verified_block,
                qa_feedback=feedback_list,
                shared_context=shared_context,
                deliverable_type=deliverable_type,
                q_deliverable=q_deliv,
            )
            raw = llm.complete(GEN_SYS, prompt).strip()
            candidate = verifier.proofread_text(raw)
            cand_qa = verifier.audit_section_output(candidate, ground_truth)
            cand_crit = critique_and_score_section(
                sec, candidate, shared_context, deliverable_type, q_deliv, cand_qa, verified_block=verified_block
            )
            cand_crit["iterations"] = attempt + 1
            cand_crit["deliverable_type"] = deliverable_type

            if (len(cand_qa) < len(best_qa_errors)) or (
                len(cand_qa) == len(best_qa_errors) and cand_crit["score"] >= best_critique.get("score", 0.0)
            ):
                best_text = candidate
                best_qa_errors = cand_qa
                best_critique = cand_crit
                improved = True

            if not cand_qa and cand_crit["matches_deliverable_type"] and cand_crit["score"] >= 9.0:
                break

            feedback_list = list(cand_qa)
            if not cand_crit["matches_deliverable_type"]:
                feedback_list.append(
                    f"DELIVERABLE FORMAT MISMATCH: Output must match '{deliverable_type}'."
                )
            for iss in cand_crit.get("issues") or []:
                if iss not in feedback_list:
                    feedback_list.append(iss)
            if cand_crit.get("fix_instructions"):
                feedback_list.append(f"Professor fix instructions: {cand_crit['fix_instructions']}")

    warnings = review_section_text(
        best_text, brief_dict, total, sec.get("source_text") or "", shared_context=shared_context
    )
    if improved:
        db.run(
            "UPDATE assignment_sections SET generated_text=?, edited_text='', status='done', warnings_json=?, error='', ai_score=?, ai_feedback_json=?, updated_at=? WHERE id=?",
            (best_text, json.dumps(warnings), best_critique.get("score"), json.dumps(best_critique), db.now(), sid),
        )
    else:
        db.run(
            "UPDATE assignment_sections SET warnings_json=?, ai_score=?, ai_feedback_json=?, updated_at=? WHERE id=?",
            (json.dumps(warnings), best_critique.get("score"), json.dumps(best_critique), db.now(), sid),
        )
    run_document_quality_check(pid)
    db.touch(pid)
    return {"ok": True, "improved": improved, "warnings": warnings, "critique": best_critique}
