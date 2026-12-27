# AI Assignment Maker

Full-stack AI-powered academic document production workspace (Next.js + FastAPI + 13-stage LangGraph + Programmatic Verifier + HEC Academic Formatter + Humanize skill).

## Highlights

- **Multimodal AI Assignment Analysis (Google Gemini):** Reads uploaded PDFs, DOCX files, and images/scanned sheets directly to extract Course Code, Subject, Section, Semester, University Name, Submitted To, Due Date, and structured questions with marks & word targets.
- **Programmatic Math/Logic Verification Layer:** Deterministic Python solvers for weighted Graph Search (Dijkstra $h^*$, admissibility, consistency, Greedy, A*, divergence node, edge mutations), N-Queens constraint checks, and a safe Python verification sandbox — plus an automated QA consistency audit with self-correcting retry loop.
- **HEC Standard Publication-Grade Export:** Times New Roman 12pt, pure black (`#000000`), justified body, 1.5 line spacing, centered university logo & cover page (`Submitted By` / `Submitted To`), centered tables with `cantSplit` & `tblHeader`, centered images with captions, monospace code boxes, populated Table of Contents, and DOCX + PDF downloads.
- **Humanize Option:** Integrated `blader/humanizer` skill as an optional second pass per assignment or per section.

## Deploy on Vercel (Unified Next.js + FastAPI)

This repository is structured for one-click Vercel deployment:
- **Root Directory:** `.` (Next.js frontend at root + Python FastAPI serverless entrypoint at `api/index.py` + `vercel.json` + `requirements.txt`).
- **Environment Variables (recommended in Vercel Project Settings):**
  - `GEMINI_API_KEY` — your Google Gemini API key
  - `AI_PROVIDER=gemini`
  - `AI_MODEL=gemini-2.5-flash`

## Run Locally

1. **Backend (http://localhost:8000):**
   ```powershell
   .venv\Scripts\python -m uvicorn app.main:app --app-dir backend --port 8000
   ```
2. **Frontend (http://localhost:3000):**
   ```powershell
   npm run dev
   ```
3. **Run Tests:**
   ```powershell
   cd backend
   ..\.venv\Scripts\python -m pytest -v
   ```
