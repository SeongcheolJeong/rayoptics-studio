"""Locate optional acquisition inputs for the patent maintenance commands."""

import os
from pathlib import Path


def enclosing_source_workspace():
    """Keep nested-checkout commands usable without assuming a fixed parent depth."""
    for root in Path(__file__).resolve().parents:
        if (root / "camerae2e_db/catalog.sqlite").is_file():
            return root
    return None


def studio_data_directory():
    """Match Studio's data location, including the old bundled source checkout."""
    configured = os.environ.get("RAYOPTICS_STUDIO_DATA_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    state = os.environ.get("RAYOPTICS_STUDIO_HOME")
    if state:
        return Path(state).expanduser().resolve() / "data"
    old = Path(__file__).resolve().parents[1] / "backend/app/data"
    if (old / "patents.sqlite3").is_file():
        return old
    return Path.home() / ".rayoptics-studio/data"


def check_file(parser, path, label):
    if path is None or not path.is_file():
        parser.error(f"{label} is required; supply its path explicitly.")
