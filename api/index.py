"""Vercel Python Serverless entrypoint exposing the FastAPI `app` at /api/*."""
from __future__ import annotations

import sys
from pathlib import Path

# Ensure repo root & backend/ are importable on Vercel Lambda
ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
for p in (str(ROOT), str(BACKEND)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.main import app  # noqa: E402, F401
