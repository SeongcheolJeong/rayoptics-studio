"""Photons to Photos index references not already covered by the acquisition manifest."""

import json
from collections.abc import Iterator
from pathlib import Path


def p2p_index_references(root: Path) -> Iterator[dict]:
    directory = root / "camerae2e_db/sources/photons_to_photos"
    index = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    downloaded = {entry["source_url"] for entry in manifest["files"]}
    for entry in index["entries"]:
        if entry["source_url"] in downloaded:
            continue
        yield {
            "publicationNumber": entry["publication_number"],
            "company": entry["brand_from_title"],
            "title": entry["title"],
            "sourceUrl": entry["source_url"],
            "viewerUrl": entry["viewer_url"],
            "exampleLabel": entry["example_label"],
            "sourceKind": "p2p-index",
            "notes": "Optical Bench 색인에 기록된 실시예입니다. 브랜드는 색인의 제품명에서 추출했습니다.",
        }
