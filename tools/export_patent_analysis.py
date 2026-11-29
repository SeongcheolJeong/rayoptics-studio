"""Build the same portable results ZIP offered by the Studio patent library."""

import argparse
import sys
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO / "backend"))

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--catalog", type=Path, default=STUDIO / "backend/app/data/patents.sqlite3")
    p.add_argument("--output", type=Path, default=STUDIO / "release/Patent-Lens-Full-Analysis.zip")
    args = p.parse_args()
    from app.studio_patent_results import get_analysis

    library = get_analysis(args.catalog)
    payload = library.export()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    temporary = args.output.with_suffix(".zip.tmp")
    temporary.write_bytes(payload)
    temporary.replace(args.output)
    print(args.output, len(payload), library.summary)
