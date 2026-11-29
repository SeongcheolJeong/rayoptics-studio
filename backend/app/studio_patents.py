"""Read-only portable patent catalog, linked to the native prescription importer."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import zlib
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .studio_patent_model import open_patent_model, patent_surface_diameter
from .studio_patent_results import OptionalDataError, catalog_release, get_analysis

PUBLICATION = re.compile(
    r"(?<![a-z0-9])(?P<office>us|jp|ep|wo|kr|cn|gb|de|fr|ch|ca)\s*"
    r"(?P<number>\d+(?:[,./-]\d+)*)"
    r"(?:\s*(?P<kind>[abcu]\d?)(?![a-z0-9]))?"
)
COMPANY_ALIASES = {
    "캐논": "canon",
    "니콘": "nikon",
    "소니": "sony",
    "삼성전자": "samsung",
    "삼성": "samsung",
    "lg이노텍": "lg innotek",
    "lg 이노텍": "lg innotek",
    "엘지이노텍": "lg innotek",
    "엘지 이노텍": "lg innotek",
}


def _query_terms(query):
    query = unicodedata.normalize("NFKC", query).casefold()
    for alias, name in COMPANY_ALIASES.items():
        query = query.replace(alias, name)

    def publication_id(match):
        number = re.sub(r"[,./-]", "", match["number"])
        if match["office"] == "us":
            number = number.lstrip("0") or "0"
        return match["office"] + number + (match["kind"] or "")

    return PUBLICATION.sub(publication_id, query).split()


class OpenPatent(BaseModel):
    configuration_id: str = Field(alias="configurationId", min_length=1, max_length=120)


def _unpack(blob):
    return json.loads(zlib.decompress(blob))


def studio_patents_router(store, catalog_path):
    router = APIRouter(prefix="/api/studio/patents")
    catalog = Path(catalog_path)
    uri = catalog.resolve().as_uri() + "?mode=ro&immutable=1"

    def require_db():
        if not catalog.is_file():
            raise HTTPException(
                503,
                f"특허 DB를 설치하세요. GitHub Release의 DB ZIP을 {catalog.parent} 에 풀어 "
                f"{catalog.name}을 설치한 뒤 다시 시도하세요.",
            )
        if catalog.with_name("db-manifest.json").is_file():
            try:
                catalog_release(catalog)
            except (OptionalDataError, OSError) as exc:
                raise HTTPException(503, f"{exc} GitHub Release의 DB ZIP을 {catalog.parent} 에 다시 설치하세요.") from exc

    def analysis(*, optional=False):
        require_db()
        try:
            return get_analysis(catalog)
        except OptionalDataError as exc:
            if optional:
                return None
            raise HTTPException(503, str(exc)) from exc

    @contextmanager
    def connect():
        require_db()
        try:
            with closing(sqlite3.connect(uri, uri=True)) as db:
                db.row_factory = sqlite3.Row
                yield db
        except sqlite3.DatabaseError as exc:
            raise HTTPException(503, f"특허 DB 호환 오류 · {exc}. GitHub Release의 DB ZIP을 {catalog.parent} 에 다시 설치하세요.") from exc

    def item_data(row, measured):
        data = json.loads(row["data"])
        data["measuredConfigurations"] = measured.get(data["id"], 0) if measured is not None else None
        return data

    @router.get("")
    def search(
        q: str = Query("", max_length=160),
        company: str = Query("", max_length=180),
        status: Literal[
            "all",
            "validated",
            "reference",
            "studied",
            "measured",
            "openable",
            "mismatch",
            "unresolved",
            "blocked",
        ] = "all",
        limit: int = Query(24, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100_000),
    ) -> dict:
        needs_results = status in {"studied", "measured", "mismatch", "unresolved", "blocked"}
        library = analysis(optional=not needs_results)
        measured = library.measured_counts if library is not None else None
        conditions, params = [], []
        for term in _query_terms(q):
            conditions.append("instr(search_text, ?) > 0")
            params.append(term)
        if company.strip():
            conditions.append("company = ? COLLATE NOCASE")
            params.append(company.strip())
        if status == "validated":
            conditions.append("valid_count > 0")
        if status == "reference":
            conditions.append("valid_count = 0")
        if status == "openable":
            conditions.append("json_extract(data, '$.openableConfigurations') > 0")
        if status in ("measured", "studied"):
            conditions.append("id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(list(measured or {})))
        if status in ("mismatch", "unresolved", "blocked"):
            if status == "mismatch":
                ids = {
                    sid.split(":")[0]
                    for sid, value in library.indices["paraxial"].items()
                    if value["status"] == "mismatch"
                }
            elif status == "unresolved":
                ids = {
                    sid.split(":")[0]
                    for sid, value in library.indices["diffraction"].items()
                    if any(f["status"] == "unresolved" for f in value["fields"])
                }
            else:
                ids = {
                    r["id"]
                    for r in library.inventory
                    if r["coverage"]
                    in (
                        "native_blocked",
                        "no_named_configuration",
                        "publication_source_review_only",
                    )
                }
            conditions.append("id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(sorted(ids)))
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with connect() as db:
            rows = db.execute(
                "SELECT id,data FROM items"
                + where
                + " ORDER BY (id IN (SELECT value FROM json_each(?))) DESC,"
                " (json_extract(data,'$.openableConfigurations') > 0) DESC, valid_count>0 DESC,"
                " company COLLATE NOCASE,publication,id LIMIT ? OFFSET ?",
                [*params, json.dumps(list(measured or {})), limit, offset],
            ).fetchall()
            total = db.execute("SELECT count(*) FROM items" + where, params).fetchone()[0]
            summary = dict(
                db.execute(
                    "SELECT count(DISTINCT publication) AS publications,"
                    "sum(json_extract(data,'$.sourceKind')='v9-prescription') AS prescriptions,"
                    "sum(config_count) AS configurations,"
                    "sum(valid_count) AS validatedConfigurations,"
                    "sum(json_extract(data,'$.openableConfigurations')) AS openableConfigurations,"
                    "count(DISTINCT company) AS companies FROM items"
                ).fetchone()
            )
            summary["sourceVersion"] = db.execute(
                "SELECT value FROM meta WHERE key='sourceVersion'"
            ).fetchone()[0]
            summary["measuredConfigurations"] = sum(measured.values()) if measured is not None else None
            firms = [
                dict(r)
                for r in db.execute(
                    "SELECT company AS name,count(*) AS count FROM items "
                    "GROUP BY company ORDER BY company COLLATE NOCASE"
                )
            ]
        return dict(
            items=[item_data(r, measured) for r in rows],
            total=total,
            offset=offset,
            limit=limit,
            summary=summary,
            companies=firms,
        )

    @router.get("/analysis/summary")
    def analysis_summary():
        return analysis().summary

    @router.get("/analysis/report")
    def analysis_report():
        analysis()
        report = catalog.with_name("patent_report.html")
        if not report.is_file():
            raise HTTPException(503, "The optical analysis report is unavailable.")
        return FileResponse(report, media_type="text/html")

    @router.get("/analysis/archives")
    def analysis_archives():
        return analysis().archives

    @router.get("/analysis/download")
    def analysis_download():
        try:
            content = analysis().export()
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        return Response(
            content,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="Patent-Lens-Full-Analysis.zip"'},
        )

    @router.get("/{item_id}")
    def detail(item_id: str) -> dict:
        with connect() as db:
            row = db.execute("SELECT data FROM items WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "Unknown patent catalog record.")
            library = analysis(optional=True)
            item = item_data(row, library.measured_counts if library else None)
            record = db.execute(
                "SELECT data FROM refs WHERE publication=?", (item["publicationNumber"],)
            ).fetchone()
            item["sources"] = json.loads(record["data"]) if record else []
            item["configurations"] = [
                _unpack(c["details"])
                for c in db.execute(
                    "SELECT details FROM configurations WHERE item=? ORDER BY label", (item_id,)
                )
            ]
            if not item["configurations"] and item["sourceKind"] == "v9-prescription":
                raw = db.execute(
                    "SELECT raw_rows FROM unconfigured WHERE item=?", (item_id,)
                ).fetchone()
                item["unconfiguredSourceRows"] = _unpack(raw[0]) if raw else []
        if library is not None:
            library.annotate(item)
        item["caseStudies"] = library.cases_by_item.get(item_id, []) if library else []
        return item

    @router.post("/{item_id}/open")
    def open_configuration(item_id: str, request: OpenPatent):
        with connect() as db:
            row = db.execute(
                "SELECT * FROM configurations WHERE item=? AND id=?",
                (item_id, request.configuration_id),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown configuration for this patent prescription.")
        info = _unpack(row["details"])
        if not info["canOpen"]:
            raise HTTPException(422, info["openBlocker"])
        try:
            return open_patent_model(store, _unpack(row["record"]), _unpack(row["surfaces"]))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/{item_id}/configurations/{configuration_id}/surfaces")
    def surface_table(item_id: str, configuration_id: str) -> dict:
        with connect() as db:
            row = db.execute(
                "SELECT record,surfaces FROM configurations WHERE item=? AND id=?",
                (item_id, configuration_id),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown configuration for this patent prescription.")
        record = _unpack(row["record"])
        surfaces = []
        for s in _unpack(row["surfaces"]):
            raw = json.loads(s["raw_json"])
            surfaces.append(
                dict(
                    order=s["surface_order"],
                    label=s["surface_label"],
                    kind=raw.get("surface_kind"),
                    radiusMm=s["radius_mm"],
                    thicknessMm=s["thickness_mm"],
                    nd=s["nd"],
                    vd=s["vd"],
                    material=s["material"],
                    effectiveDiameterMm=patent_surface_diameter(record, s),
                    sourceEffectiveDiameterMm=s["effective_aperture_mm"],
                    conic=s["conic"],
                    aspheric=bool(s["is_aspheric"]),
                    coefficients=json.loads(s["coefficients_json"]),
                    raw=raw,
                )
            )
        return dict(configurationId=configuration_id, units="mm", surfaces=surfaces)

    return router
