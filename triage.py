#!/usr/bin/env python3
"""Launcher: python triage.py run off-by-one"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from ci_triage.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
