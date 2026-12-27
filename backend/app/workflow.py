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
      "hint": "Concise 1-sentence guidance on what a high-scoring answer should cover"
    }}
  ],
  "recommended_mode": "solve",
  "mode_reason": "1-sentence explanation of why Solve, Rewrite, or Improve fits this uploaded document.",
  "missing_info": ["Submitted By (Student Name & Roll No)"],
  "transcribed_text": "If an image or scanned PDF was attached and extracted text was empty, include the full transcribed assignment text here; otherwise empty string."
}}

Rules:
- Carefully read both any attached PDF/image files AND the extracted text below.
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
    "You are an academic writing assistant helping a student produce a clean, submission-ready assignment "
    "that follows HEC academic standards (Times New Roman, black, justified, centered tables).\n"
    "STRICT FORMATTING RULES:\n"
    "- NEVER use LaTeX math delimiters or commands ($...$, $$...$$, \\rightarrow, \\implies, \\text{...}, \\times, \\leq, \\geq). "
    "Write math cleanly in plain Unicode academic notation: S → B → C → G, f(n) = g(n) + h(n), ⇒, ≤, ≥, ≠, ×, −.\n"
    "- NEVER repeat the university cover page, university name, 'ASSIGNMENT NO.', 'SUBMITTED TO', 'SUBMITTED BY', "
    "the top-level '## Question N' heading, or horizontal divider lines ('---' or '***') in your answer. "
    "The document template generates the cover page and Question heading automatically — begin directly with your answer or subheadings ('## (a) ...').\n"
    "- NEVER put '**' markdown asterisks inside table cells — write clean plain text inside Markdown pipe tables "
    "('| Col 1 | Col 2 |\\n| --- | --- |\\n| Val 1 | Val 2 |').\n"
    "- NEVER invent citations, books, articles, authors, DOIs, URLs, statistics, or page numbers.\n"
    "- Answer every sub-part (a, b, c, d, walkthrough, tables, etc.) completely and accurately. "
    "If the prompt asks for a step table or summary table, ALWAYS include a complete Markdown pipe table.\n"
    "- Output clean academic text using lightweight markup only: '## ' for subheadings, '- ' for bullets, "
    "'1. ' for numbered lists, '**bold**' for key labels in prose, and Markdown pipe tables. No conversational preamble."
)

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
                "hint": str(q_item.get("hint") or "").strip(),
            })
        elif isinstance(q_item, str) and q_item.strip():
            norm_qs.append({"number": str(idx), "text": q_item.strip(), "marks": "", "target_words": None, "hint": ""})
    if not norm_qs:
        norm_qs = fallback["questions"]

    rec = str(raw.get("recommended_mode") or fallback["recommended_mode"]).lower()
    if rec not in ("solve", "rewrite", "improve"):
        rec = "solve"

    return {
        "title": str(raw.get("title") or fallback["title"]).strip(),
        "ai_summary": str(raw.get("ai_summary") or fallback.get("ai_summary") or "").strip(),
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
            "pair checks, divergence node, and counts. Every table row, boolean column (e.g., Row/Diagonal/Attacking), "
            "h(n) vs h*(n) column, and summary count MUST agree 100% with the verified facts above. "
            "Never put narrative paragraphs inside table cells.\n"
        )

    retry_block = ""
    if qa_feedback:
        retry_block = (
            "\n\nPREVIOUS DRAFT FAILED AUTOMATED QA AUDIT — FIX EVERY ISSUE BELOW:\n- "
            + "\n- ".join(qa_feedback)
            + "\nRewrite the full section cleanly so ALL QA checks pass.\n"
        )

    ctx = "\n".join(ctx_lines) + adj_block + truth_block + retry_block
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
            f"TASK (Improve Mode): Expand incomplete arguments, strengthen organization and academic tone, "
            f"and fill gaps against the assignment instructions. Preserve correct user content. If a requirement "
            f"cannot be fulfilled without external verified data, note it with 'FLAG:'.\n\n"
            f"SOURCE CONTENT:\n{sec['source_text']}"
        )
    return (
        f"{ctx}\n\n"
        f"TASK (Solve Mode): Answer EVERY sub-question below thoroughly, accurately, and in order, following all "
        f"instructions and task verbs. Use clean Markdown pipe tables for tabular data and clean Unicode symbols (→, ≤, ≥, ≠, ×).\n\n"
        f"{q_block}"
    )


def _compute_general_python_verification(source_text: str) -> str:
    """For non-graph/non-N-Queens math/algorithmic questions, ask AI for a short pure-Python verifier and execute it safely."""
    provider, _ = llm.active_model_label()
    if provider == "mock":
        return ""
    if not re.search(
        r"\b(calculate|compute|trace|probability|bayes|matrix|minimax|alpha-beta|recurrence|equation|truth table|heap|sort|dynamic programming|knapsack|dijkstra|bfs|dfs)\b",
        source_text,
        re.I,
    ):
        return ""
    try:
        code_prompt = (
            "Write a short, self-contained pure-Python 3 script (under 40 lines, using only builtins or "
            "math/heapq/itertools/fractions/statistics/collections) that computes and prints the exact numerical "
            "or algorithmic answer to verify this academic question. Return ONLY Python code, no markdown fences or explanation.\n\n"
            f"QUESTION:\n{source_text[:4000]}"
        )
        raw = llm.complete("Return pure Python 3 verification code only.", code_prompt, json_mode=False, timeout=45)
        code = re.sub(r"^```(?:python)?\s*|\s*```$", "", raw.strip(), flags=re.M).strip()
        if not code:
            return ""
        out = verifier.safe_exec_python(code)
        if out:
            return f"=== PYTHON SANDBOX VERIFIED COMPUTATION ===\n{out}"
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
) -> tuple[str, list[str]]:
    """
    Generate section content with:
      1. Mandatory pre-generation programmatic verification (deterministic Python solvers + safe Python sandbox)
      2. Cross-section outline awareness so sections stay cohesive
      3. Post-generation proofreading & Unicode normalization
      4. Internal Consistency & QA audit with automatic fail-and-retry (up to 2 retries)
    """
    ground_truth = verifier.compute_verified_ground_truth(sec.get("source_text") or "")
    verified_block = ground_truth.get("summary_block") or ""
    if not verified_block:
        verified_block = _compute_general_python_verification(sec.get("source_text") or "")

    provider, _ = llm.active_model_label()
    max_attempts = 1 if provider == "mock" else 3
    qa_errors: list[str] = []
    text = ""

    for attempt in range(max_attempts):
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
            qa_feedback=qa_errors if attempt > 0 else None,
            outline=outline,
        )
        raw = llm.complete(GEN_SYS, prompt).strip()
        text = verifier.proofread_text(raw)
        if humanize and text:
            humanized = humanize_text(text)
            # Only accept humanized output if it did not introduce QA contradictions
            hum_errors = verifier.audit_section_output(humanized, ground_truth)
            if not hum_errors:
                text = humanized
            else:
                # Re-proofread original verified draft if humanizer broke table/math consistency
                text = verifier.proofread_text(raw)

        qa_errors = verifier.audit_section_output(text, ground_truth)
        if not qa_errors:
            break

    return text, qa_errors


def review_section_text(
    text: str, brief: dict[str, Any], total_sections: int, source_text: str = ""
) -> list[str]:
    """Run quality checks + deterministic math/logic/table consistency audit on a single section."""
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

    # Mandatory programmatic math/logic & table internal-consistency audit
    ground_truth = verifier.compute_verified_ground_truth(source_text) if source_text else None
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

    total_words = 0
    unanswered: list[str] = []
    section_warnings: list[dict[str, Any]] = []
    citation_mentions = 0

    for sec in sections:
        body = (sec["edited_text"] or sec["generated_text"]).strip()
        wc = len(body.split()) if body else 0
        total_words += wc
        warns = review_section_text(body, brief_data, len(sections), sec.get("source_text") or "")
        db.run("UPDATE assignment_sections SET warnings_json=? WHERE id=?", (json.dumps(warns), sec["id"]))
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

    # 6. General content review flags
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
            res = extract.extract_document(f["storage_path"], f["file_type"])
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
        res = extract.extract_document(f["storage_path"], "image")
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
        p = Path(f["storage_path"])
        if not p.exists():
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

    targets = []
    for sec in sections:
        # Never silently overwrite user edits unless explicit force=True
        if sec["edited_text"].strip() and not force:
            continue
        if sec["generated_text"].strip() and sec["status"] == "done" and not force:
            continue
        targets.append(sec)

    if not targets:
        return {"stage_log": [*state.get("stage_log", []), "generate_section"]}

    for sec in targets:
        db.run("UPDATE assignment_sections SET status='generating', error='' WHERE id=?", (sec["id"],))
    _set_stage(pid, f"Generating 0/{len(targets)} section(s) in parallel (with verification)…")

    def _work(sec: dict[str, Any]) -> tuple[int, str | None, str | None]:
        try:
            text, _ = _generate_verified_section_text(
                mode, brief, sec, total, humanize=humanize, outline=outline
            )
            return sec["id"], text, None
        except llm.LLMError as e:
            return sec["id"], None, str(e)
        except Exception as e:
            return sec["id"], None, str(e)

    completed = 0
    errors: list[str] = []
    workers = min(3, len(targets))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_work, s): s for s in targets}
        for fut in as_completed(futures):
            sid, text, err = fut.result()
            completed += 1
            if err:
                errors.append(err)
                db.run(
                    "UPDATE assignment_sections SET status='error', error=?, updated_at=? WHERE id=?",
                    (err, db.now(), sid),
                )
            else:
                # Clear edited_text only when force=True so fresh regeneration displays cleanly
                if force:
                    db.run(
                        "UPDATE assignment_sections SET generated_text=?, edited_text='', status='done', error='', updated_at=? WHERE id=?",
                        (text, db.now(), sid),
                    )
                else:
                    db.run(
                        "UPDATE assignment_sections SET generated_text=?, status='done', error='', updated_at=? WHERE id=?",
                        (text, db.now(), sid),
                    )
            _set_stage(pid, f"Generated {completed}/{len(targets)} section(s)…")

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

    base = db.EXPORTS_DIR / f"project_{pid}_{uuid.uuid4().hex[:8]}"
    docx_path = base.with_suffix(".docx")
    export.build_docx(proj, sections, cfg, docx_path)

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
    db.run("UPDATE assignment_sections SET status='generating', error='' WHERE id=?", (sid,))
    try:
        text, _ = _generate_verified_section_text(
            mode,
            brief_dict,
            sec,
            total,
            humanize=use_humanize,
            tone=tone,
            detail=detail,
            length=length,
            instruction=instruction,
        )
    except llm.LLMError as e:
        db.run("UPDATE assignment_sections SET status='error', error=?, updated_at=? WHERE id=?", (str(e), db.now(), sid))
        raise

    warnings = review_section_text(text, brief_dict, total, sec.get("source_text") or "")
    db.run(
        "UPDATE assignment_sections SET generated_text=?, edited_text='', status='done', warnings_json=?, error='', updated_at=? WHERE id=?",
        (text, json.dumps(warnings), db.now(), sid),
    )
    run_document_quality_check(pid)
    db.touch(pid)
    return {"ok": True, "warnings": warnings}
