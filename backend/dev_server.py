"""Starts the API from any folder (used by the preview launcher). Settings and the dev database are
resolved relative to backend/, so we change into it first."""
import os
import sys
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
sys.path.insert(0, os.getcwd())
os.environ.setdefault("INLINE_PERIODIC", "false")  # no background emails while previewing

import uvicorn  # noqa: E402

uvicorn.run("app.main:app", port=8000)
