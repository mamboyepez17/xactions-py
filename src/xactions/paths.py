"""Process-scoped storage. Select a profile before importing xactions."""
import os
import re
from pathlib import Path

ROOT = Path(os.getenv("XACTIONS_HOME", str(Path.home() / ".xactions"))).expanduser()
PROFILE = os.getenv("XACTIONS_PROFILE", "")
if PROFILE and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", PROFILE):
    raise ValueError("XACTIONS_PROFILE must be a lowercase slug (1–40 characters)")
HOME = ROOT / "profiles" / PROFILE if PROFILE else ROOT
DB_PATH = Path(os.getenv("XACTIONS_DB", str(HOME / "xactions.db"))).expanduser()
