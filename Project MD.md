# AI Assignment Maker
## Product Requirements & Technical Blueprint

**Project type:** Personal AI-powered assignment/document production web app  
**Version:** 1.0  
**Status:** Initial product specification

---

## 1. Product overview

AI Assignment Maker is a personal web application that turns uploaded assignment instructions or existing assignment documents into well-structured, editable academic documents.

The user uploads a PDF, DOCX, or image. The system extracts the instructions, identifies the questions and requirements, asks for any missing academic details, generates or rewrites the content, checks the result, formats it, and exports it as DOCX and PDF.

The product should behave like a document production workflow—not merely a chatbot.

## 2. Product goals

- Reduce the time required to prepare and format assignments.
- Understand assignment instructions before generating content.
- Support both solving questions and rewriting/improving existing assignments.
- Produce editable DOCX files and clean PDF exports.
- Keep generated work organized in assignment history.
- Allow the user to review and edit content before export.
- Make AI provider selection configurable, with cloud and local model support as future-compatible options.

## 3. Core user workflow

1. **Create assignment:** Start a new assignment project.
2. **Upload source:** Upload PDF, DOCX, PNG, or JPG files.
3. **Extract content:** Parse text, headings, tables, and relevant document structure. Use OCR for scanned pages and images.
4. **Analyze instructions:** Identify questions, task verbs, subject, word/page limits, formatting rules, citation style, and submission requirements.
5. **Confirm details:** Show the extracted brief to the user for review. Ask only for essential missing information, such as student/course details or required citation style.
6. **Choose operation:** Solve, rewrite, improve, or automatically detect the appropriate operation.
7. **Generate content:** Generate answers section by section, preserving the original question order and requirements.
8. **Review and edit:** Display the generated content in an editor. Allow regeneration of an individual answer or section.
9. **Quality checks:** Check completeness, relevance, consistency, unsupported claims, citation formatting, and approximate word count.
10. **Format document:** Apply the selected template, cover page, headings, page numbers, tables, and references.
11. **Export:** Generate DOCX and/or PDF.
12. **Save project:** Store the assignment, source files, generated content, and export history.

## 4. Functional requirements

### 4.1 File upload and extraction

Supported input formats:
- PDF
- DOCX
- PNG
- JPG/JPEG

Requirements:
- Drag-and-drop and browse-to-upload.
- Validate file type and size.
- Extract text from digital PDFs and DOCX files.
- Use OCR for scanned PDFs and images.
- Preserve question numbering and basic section structure.
- Detect extraction failures and let the user review or correct extracted text.
- Never silently skip unreadable pages.

### 4.2 Assignment analysis

The analysis stage should produce a structured assignment brief containing:

- Assignment title
- Subject/course
- Questions and sub-questions
- Instructions and task verbs
- Word or page limits
- Required format and citation style
- Tables, diagrams, or practical-work requirements
- Submission instructions
- Missing information requiring user confirmation

The user must be able to edit the extracted brief before generation.

### 4.3 Generation modes

**Solve**
- Answer each question in the supplied order.
- Follow the requested depth and word limits.
- Explain concepts clearly and use examples where appropriate.
- Preserve technical terminology.

**Rewrite**
- Improve clarity, grammar, flow, and structure.
- Rephrase content without changing its intended meaning.
- Avoid superficial synonym replacement.
- Flag statements that appear incorrect or unsupported rather than silently changing facts.

**Improve**
- Expand incomplete sections.
- Improve organization and academic tone.
- Identify gaps against the assignment instructions.

**Auto mode**
- Analyze the uploaded file and recommend Solve, Rewrite, or Improve.
- Show the recommendation and let the user confirm it before generation.

### 4.4 Content review and editing

- Display the assignment in an editable document-style interface.
- Edit individual sections.
- Regenerate a selected answer or section.
- Adjust tone, detail, and approximate length.
- Add or remove sections.
- Preserve user edits when regenerating other sections.
- Show generation status and errors clearly.

### 4.5 Formatting and document export

Provide configurable document settings:

- Institution/university name
- Student name and ID/roll number
- Course/subject
- Instructor name
- Assignment title
- Submission date
- Font family and size
- Heading styles
- Line spacing
- Margins
- Page numbering
- Cover page on/off
- Table of contents on/off
- References/bibliography section

Initial templates:
- Clean academic template
- Simple university assignment template
- Custom template based on user-provided formatting instructions

Export formats:
- DOCX (editable)
- PDF (submission copy)

The DOCX should be the primary generated document. PDF should be rendered from the finalized document to keep formatting consistent.

### 4.6 Assignment history

Each saved project should retain:
- Original uploaded files
- Extracted assignment brief
- Selected generation mode
- Generated sections
- User edits
- Formatting settings
- Exported files
- Created/updated timestamps

Allow the user to reopen, rename, duplicate, and delete projects.

## 5. User interface

Recommended pages:

1. **Dashboard**
   - New assignment button
   - Recent assignments
   - Search and filter
   - Quick access to templates

2. **New assignment**
   - File upload
   - File preview
   - Extraction status

3. **Assignment analysis**
   - Parsed questions and requirements
   - Editable assignment brief
   - Generation mode selection

4. **Assignment editor**
   - Section navigation
   - Main document editor
   - AI actions for selected sections
   - Word count and completion indicators

5. **Document settings**
   - Cover page details
   - Formatting options
   - Citation settings

6. **Export**
   - DOCX and PDF options
   - Final preview
   - Download and save

7. **Settings**
   - AI provider and model
   - API key configuration
   - Local model endpoint (optional)
   - Default document template
   - Default student details

### Visual direction

- Minimal, professional document-workspace aesthetic.
- Light neutral canvas for document editing.
- Dark or neutral navigation/sidebar.
- Clear typography and restrained accent color.
- Avoid a generic chatbot layout.
- Prioritize document preview and editing space.

## 6. Recommended technology stack

| Layer | Recommended technology | Responsibility |
|---|---|---|
| Frontend | Next.js + TypeScript | Web application |
| UI | Tailwind CSS + shadcn/ui | Components and styling |
| Backend | Python + FastAPI | API and workflow orchestration |
| AI workflow | LangGraph | Multi-stage generation pipeline |
| LLM integration | Provider adapter | OpenAI, Gemini, compatible local models |
| PDF extraction | PyMuPDF | PDF text and page processing |
| DOCX extraction | python-docx | Read Word documents |
| OCR | Tesseract or a suitable OCR service | Scanned pages and images |
| DOCX generation | python-docx | Create formatted Word files |
| Database | SQLite initially | Projects and settings |
| File storage | Local filesystem initially | Uploads and exports |
| PDF export | LibreOffice headless or another server-side renderer | DOCX-to-PDF conversion |

Keep AI-provider integration behind a common interface so providers can be changed without rewriting the assignment workflow.

## 7. AI workflow architecture

```mermaid
flowchart TD
    A[Upload PDF / DOCX / Image] --> B[File Validation]
    B --> C[Text Extraction and OCR]
    C --> D[Assignment Analyzer]
    D --> E[Structured Assignment Brief]
    E --> F[User Review and Confirmation]
    F --> G{Generation Mode}
    G -->|Solve| H[Question-by-Question Generation]
    G -->|Rewrite| I[Rewrite Existing Content]
    G -->|Improve| J[Improve Existing Content]
    H --> K[Quality Review]
    I --> K
    J --> K
    K --> L[User Review and Editing]
    L --> M[Document Formatter]
    M --> N[DOCX Export]
    N --> O[PDF Conversion]
    N --> P[Save Project and History]
    O --> P
```

### Suggested LangGraph stages

1. `ingest_document`
2. `extract_text`
3. `ocr_if_needed`
4. `analyze_assignment`
5. `validate_assignment_brief`
6. `await_user_confirmation`
7. `route_generation_mode`
8. `generate_section`
9. `review_section`
10. `assemble_document`
11. `export_docx`
12. `convert_pdf`
13. `save_project`

Use a human approval step after analysis and before final export. Do not let an AI workflow overwrite the user's edited content without confirmation.

## 8. Data model (initial)

### AssignmentProject
- `id`
- `title`
- `subject`
- `generation_mode`
- `status`
- `created_at`
- `updated_at`

### UploadedFile
- `id`
- `project_id`
- `original_filename`
- `file_type`
- `storage_path`
- `extraction_status`

### AssignmentBrief
- `id`
- `project_id`
- `instructions_json`
- `questions_json`
- `formatting_requirements_json`
- `confirmed_by_user`

### AssignmentSection
- `id`
- `project_id`
- `question_number`
- `heading`
- `source_text`
- `generated_text`
- `edited_text`
- `status`

### DocumentExport
- `id`
- `project_id`
- `format`
- `storage_path`
- `created_at`

### UserSettings
- `id`
- `default_student_details_json`
- `default_template`
- `ai_provider`
- `ai_model`
- `formatting_preferences_json`

For a personal MVP, SQLite is sufficient. Add authentication and a multi-user database only if the application later becomes a shared product.

## 9. API outline

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/projects` | Create project |
| GET | `/api/projects` | List projects |
| GET | `/api/projects/{id}` | Get project |
| DELETE | `/api/projects/{id}` | Delete project |
| POST | `/api/projects/{id}/upload` | Upload source file |
| POST | `/api/projects/{id}/analyze` | Extract and analyze |
| PUT | `/api/projects/{id}/brief` | Save confirmed brief |
| POST | `/api/projects/{id}/generate` | Generate assignment |
| PUT | `/api/projects/{id}/sections/{section_id}` | Save edited section |
| POST | `/api/projects/{id}/sections/{section_id}/regenerate` | Regenerate section |
| POST | `/api/projects/{id}/export` | Create DOCX/PDF |
| GET | `/api/projects/{id}/exports` | List exports |

## 10. Quality, reliability, and safety

- Never invent citations, books, articles, URLs, statistics, or page numbers.
- Clearly distinguish sourced facts from generated explanations.
- If web research is enabled, retain source URLs and verify that each source supports the cited claim.
- If reliable sources cannot be found, flag the claim instead of fabricating a reference.
- Preserve the assignment's actual questions and constraints.
- Check that every question has an answer before export.
- Show approximate word counts and any unmet requirements.
- Warn when source text could not be extracted accurately.
- Keep API keys out of frontend code and source control.
- Validate uploads and restrict file access to the application.
- Provide deletion controls for uploaded files and generated projects.
- Treat AI output as a draft that the student must review, verify, and understand.
- Follow the institution's academic integrity and AI-use rules.

## 11. MVP scope

Build these features first:

- [ ] Dashboard and create-project flow
- [ ] PDF, DOCX, and image upload
- [ ] Text extraction and basic OCR
- [ ] Assignment instruction/question analysis
- [ ] Editable analysis confirmation screen
- [ ] Solve and Rewrite modes
- [ ] Section-by-section generation
- [ ] Basic document editor
- [ ] Academic DOCX template
- [ ] PDF export
- [ ] Local assignment history
- [ ] Configurable AI provider

Do not start with advanced RAG, multi-agent collaboration, complex citation databases, or multi-user accounts. Add them only when the core workflow is reliable.

## 12. Development phases

### Phase 1 — Foundation
Set up the Next.js frontend, FastAPI backend, SQLite database, file storage, and project dashboard.

**Verification:** A project can be created, reopened, and deleted.

### Phase 2 — Document ingestion
Implement upload, file validation, PDF/DOCX extraction, and OCR fallback.

**Verification:** The extracted text can be reviewed and corrected.

### Phase 3 — Assignment intelligence
Build assignment analysis and structured question extraction.

**Verification:** The system correctly identifies questions and key requirements from sample assignments.

### Phase 4 — AI generation
Implement Solve, Rewrite, Improve, and Auto modes with section-level generation.

**Verification:** The output follows the confirmed brief and preserves question order.

### Phase 5 — Editing and formatting
Build the document editor, cover page, formatting settings, and DOCX generation.

**Verification:** The exported Word document opens correctly and is editable.

### Phase 6 — PDF and history
Add PDF conversion, export history, and project persistence.

**Verification:** DOCX and PDF exports are readable and saved against the correct project.

## 13. MVP acceptance criteria

The first release is ready when:

1. A user can upload a supported assignment file.
2. The system can extract its questions and instructions or clearly report extraction issues.
3. The user can review and correct the extracted brief.
4. The user can generate or rewrite answers section by section.
5. The user can edit the generated content.
6. The system can create a properly formatted DOCX.
7. The system can export a matching PDF.
8. The user can reopen a saved assignment project.
9. No fabricated references are silently presented as real sources.

---

## 14. Product principle

**Upload → Understand → Generate → Review → Format → Export**

The most important design decision is to keep analysis, generation, review, and document formatting as separate stages. This makes the application easier to debug, improves output quality, and gives the user control over the final assignment.
