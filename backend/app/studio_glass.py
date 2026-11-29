"""Search the manufacturer tables distributed with the installed opticalglass library."""

from __future__ import annotations

import math
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Query
from opticalglass import glassfactory

# These manufacturer catalogs ship as local spreadsheets in opticalglass 1.2.
CATALOGS = ("Schott", "CDGM", "Hikari", "Hoya", "Ohara", "Sumita")


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


@lru_cache(maxsize=len(CATALOGS))
def _catalog_rows(catalog):
    source = glassfactory.get_glass_catalog(catalog)
    # glass_lookup is the manufacturer's canonical resolution map used by create_glass.
    # Some tables contain superseded aliases with the same decoded glass identifier.
    names = sorted({glass for glass, _ in source.glass_lookup.values()}, key=str.casefold)
    rows = []
    for glass in names:
        record = source.get_data_for_glass(glass)
        rows.append(
            {
                "glass": glass,
                "catalog": catalog,
                "nd": _number(record.get(("refractive indices", "d"))),
                "vd": _number(record.get(("abbe number", "vd"))),
            }
        )
    return tuple(rows)


def _normalized(name):
    return "".join(character for character in name.casefold() if character.isalnum())


def glass_catalog_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/studio/glass")
    def search(
        catalog: str = Query("Schott", max_length=32),
        q: str = Query("", max_length=64),
        limit: int = Query(16, ge=1, le=50),
    ):
        selected = next(
            (name for name in CATALOGS if name.casefold() == catalog.strip().casefold()), None
        )
        if selected is None:
            raise HTTPException(422, "Choose an installed manufacturer catalog.")
        query = _normalized(q)
        rows = [row for row in _catalog_rows(selected) if query in _normalized(row["glass"])]
        if query:
            rows.sort(
                key=lambda row: (
                    _normalized(row["glass"]) != query,
                    not _normalized(row["glass"]).startswith(query),
                    row["glass"].casefold(),
                )
            )
        return {"catalogs": CATALOGS, "results": rows[:limit], "total": len(rows)}

    return router
