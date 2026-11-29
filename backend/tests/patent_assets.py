"""Find optional release fixtures through the same data-directory setting as Studio."""
import os
from pathlib import Path

from app.studio_patent_results import RESULT_FILES

home = Path(os.environ.get("RAYOPTICS_STUDIO_HOME", "~/.rayoptics-studio")).expanduser()
DATA = Path(os.environ.get("RAYOPTICS_STUDIO_DATA_DIR") or home / "data").expanduser().resolve()
if os.environ.get("RAYOPTICS_STUDIO_DATA_DIR") and not DATA.is_dir():
    raise RuntimeError(f"RAYOPTICS_STUDIO_DATA_DIR is set but is not an existing test data directory: {DATA}")
HAS_DB = (DATA / "patents.sqlite3").is_file()
HAS_RESULTS = any((DATA / name).is_file() for name in RESULT_FILES)
DB_REASON = "Install the optional patent DB ZIP and set RAYOPTICS_STUDIO_DATA_DIR for catalog tests."
RESULT_REASON = "Install the optional DB and Results ZIPs and set RAYOPTICS_STUDIO_DATA_DIR for full-library tests."
