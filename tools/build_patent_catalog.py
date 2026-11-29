"""Build the portable Studio patent library from saved, versioned local sources."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import zlib
from collections import defaultdict
from contextlib import ExitStack, closing
from pathlib import Path

from patent_index_metadata import p2p_index_references

STUDIO = Path(__file__).resolve().parents[1]
SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE items(id TEXT PRIMARY KEY, publication TEXT NOT NULL, company TEXT NOT NULL,
    title TEXT NOT NULL, valid_count INTEGER NOT NULL, config_count INTEGER NOT NULL,
    search_text TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE refs(publication TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE unconfigured(item TEXT PRIMARY KEY REFERENCES items(id), raw_rows BLOB NOT NULL);
CREATE TABLE configurations(id TEXT PRIMARY KEY, item TEXT NOT NULL REFERENCES items(id),
    label TEXT NOT NULL, valid INTEGER NOT NULL, details BLOB NOT NULL,
    record BLOB NOT NULL, surfaces BLOB NOT NULL);
CREATE INDEX configurations_item ON configurations(item);
CREATE INDEX items_company ON items(company);
"""
# The Studio library contains conventional civilian optics. Third-party public design
# indices sometimes also list instruments outside this collection.
EXCLUDED = re.compile(
    r"\b(?:weapons?|gun\s?sights?|rifle(?:scope)?s?|sniper|missile|targeting|fire.control|bombsights?|military)\b",
    re.I,
)


def civilian(*labels):
    return not EXCLUDED.search(" ".join(str(x or "") for x in labels))


def dump(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    )


def pack(data):
    return zlib.compress(dump(data).encode(), 6)


def sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def reader(stack, path):
    con = stack.enter_context(
        closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))
    )
    con.row_factory = sqlite3.Row
    return con


def reviewed_surface_identity(path, rows):
    if not path.is_file():
        return None
    with path.open(encoding="utf-8-sig") as handle:
        reviewed = list(csv.DictReader(handle))
    if len(reviewed) != len(rows):
        raise ValueError(f"Reviewed surface count differs: {path}")
    for source, row in zip(reviewed, rows, strict=True):
        raw = json.loads(row["raw_json"])
        for key, value in source.items():
            previous = raw.get(key)
            if isinstance(previous, (dict, list)):
                same = previous == json.loads(value)
            else:
                same = str(previous or "").strip() == value.strip()
            if not same:
                raise ValueError(
                    f"Reviewed CSV differs at {path.name} S{row['surface_order']} {key}"
                )
    return sha(path)


def publication_key(number):
    text = number.strip().upper()
    us = re.fullmatch(r"US0*(\d+)([A-Z]\d?)?", text)
    if us:
        return "US" + us[1] + (us[2] or "")
    return re.sub(r"^((?:JP|WO|KR)\d{4})[-/](\d+)", r"\1\2", text)


def source_references(official, components, workspace):
    refs = defaultdict(list)

    def add(pub, record):
        if pub and civilian(record.get("title"), record.get("notes"), record.get("exampleLabel")):
            refs[publication_key(pub)].append({"sourcePublicationLabel": pub, **record})

    for row in official.execute("SELECT * FROM official_documents ORDER BY publication_number"):
        add(
            row["publication_number"],
            dict(
                sourceKind="uspto-document",
                title=row["title"],
                company=row["company"],
                sourceUrl=row["source_url"],
                pdfUrl=row["pdf_url"],
                office=row["patent_office"],
                publicationDate=row["publication_date"],
                localSource=True,
                notes=row["prescription_status"],
            ),
        )
    ep = json.loads((workspace / "camerae2e_db/sources/nonus_patents/manifest.json").read_text())
    for row in [*ep["documents"], *ep["bibliographic_records"]]:
        files = {f["format"]: f for f in row["files"]}
        titles = row.get("titles", [])
        add(
            row["publication_number"],
            dict(
                sourceKind="epo-document",
                title=titles[min(1, len(titles) - 1)] if titles else row["publication_number"],
                company=", ".join(row["applicants"]),
                office="EP",
                publicationDate=row["publication_date"],
                sourceUrl=files["xml"]["source_url"],
                pdfUrl=files.get("pdf", {}).get("source_url"),
                localSource=True,
                sourceSha256=files["xml"]["sha256"],
                tableCount=row["table_count"],
                notes=row["normalization_status"],
            ),
        )
    query = """
        SELECT DISTINCT c.component_id,c.model,c.manufacturer,s.uri,s.sha256,s.metadata_json
        FROM components c JOIN model_revisions r USING(component_id) JOIN sources s USING(source_id)
        WHERE c.entity_kind='published_optical_design' ORDER BY s.uri,c.component_id
    """
    for row in components.execute(query):
        info = json.loads(row["metadata_json"])
        d = info.get("download", {})
        number = d.get("publication_number") or d.get("patent_number")
        if not number:
            continue
        example_label = d.get("example_label")
        notes = "Patent attribution from the source model catalog."
        file_name = (
            d.get("filename") or d.get("data_filename") or Path(d.get("repository_path", "")).name
        )
        if info["source_name"] == "rayoptics_examples":
            # These ZMX fixtures encode the example after the hyphen; the
            # source catalog's digit-only extractor accidentally joined it.
            name = re.fullmatch(r"(US\d+)-(\d+)(-scaled)?\.zmx", file_name, re.I)
            if not name:
                continue
            number, example_label = name[1], f"Example {name[2]}"
            notes = "Patent and example attributed by the original RayOptics filename."
            if name[3]:
                notes += " Scaled ZMX. Source notes report substituted modern Schott glasses."
        add(
            number,
            dict(
                sourceKind=info["source_name"],
                title=row["model"],
                sourceUrl=row["uri"],
                company=d.get("brand_from_title")
                or (row["manufacturer"] if row["manufacturer"] != "unknown" else ""),
                companyRole="source-branded model"
                if d.get("brand_from_title")
                else "source metadata",
                sourceSha256=row["sha256"],
                localSource=True,
                exampleLabel=example_label,
                format=d.get("format"),
                viewerUrl=d.get("viewer_url"),
                fileName=file_name,
                notes=notes,
            ),
        )
    for ref in p2p_index_references(workspace):
        add(ref["publicationNumber"], {**ref, "localSource": False})
    return refs


def assets_by_simulation(source, source_dir):
    import numpy as np

    history = defaultdict(list)
    for r in source.execute("SELECT * FROM camerae2e_psf_assets ORDER BY simulation_id,asset_tier"):
        history[r["simulation_id"]].append(
            dict(
                tier=r["asset_tier"],
                status=r["status"],
                contractValidated=False,
                fileName=r["file"],
                shape=json.loads(r["psf_shape_json"] or "null"),
                wavelengthsNm=json.loads(r["wavelength_nm_json"] or "null"),
                failure=r["error_type"] or None,
            )
        )
    for r in source.execute(
        "SELECT * FROM raytrace_asset_validation WHERE valid_contract=1 "
        "ORDER BY simulation_id,asset_relative_path"
    ):
        path = source_dir / r["asset_relative_path"]
        if sha(path) != r["asset_sha256"]:
            raise ValueError(f"The archived PSF does not match its validation hash: {path.name}")
        columns = {
            "fieldHeightMm": "field_height_mm",
            "wavelengthsNm": "wavelength_nm",
            "imageHeightMm": "geometry_function",
            "chiefRayAngleDeg": "chief_ray_angle_deg",
            "admitted": "success_counts",
            "attempted": "requested_counts",
            "retainedEnergyFraction": "retained_energy_fraction",
        }
        with np.load(path, allow_pickle=False) as asset:
            saved_trace = {name: asset[key].tolist() for name, key in columns.items()}
        history[r["simulation_id"]].append(
            dict(
                archivedTrace=saved_trace,
                tier="v2",
                status="validated_geometric_preview",
                contractValidated=True,
                fileName=r["asset_relative_path"],
                assetSha256=r["asset_sha256"],
                sourcePrescriptionSha256=r["source_prescription_sha256"],
                radiometry=r["radiometry_status"],
                sampling=r["sampling_status"],
                imageQualityValidated=False,
            )
        )
    return history


def minmax(values):
    values = [v for v in values if v is not None]
    return [min(values), max(values)] if values else None


def build(out, workspace, upstream):
    primary = (
        workspace
        / "camerae2e_db/lens_db/CameraE2E_Lens_DB_v9_20260627/data/lens_patents"
        / "lens_patent_simulation_v9.sqlite"
    )
    norm = upstream / "data/lens_simulation_expanded_v9.sqlite"
    docs = upstream / "data/uspto_official_expanded_v9.sqlite"
    catalog = workspace / "camerae2e_db/catalog.sqlite"
    sys.path.insert(0, str(STUDIO / "backend"))
    from app.studio_patent_model import (
        build_patent_model,
        patent_example_label,
        patent_open_blocker,
    )

    with ExitStack() as stack:
        v9, normalized, official, public = [
            reader(stack, p) for p in (primary, norm, docs, catalog)
        ]
        db = stack.enter_context(closing(sqlite3.connect(out)))
        fingerprints = {p: sha(p) for p in (primary, norm, docs, catalog)}
        db.executescript(SCHEMA)
        refs = source_references(official, public, workspace)
        history = assets_by_simulation(v9, primary.parent)
        designs = {r["lens_id"]: dict(r) for r in v9.execute("SELECT * FROM lenses")}
        source_rows = {
            r["id"]: dict(r) for r in normalized.execute("SELECT * FROM simulation_prescriptions")
        }
        seen = set()
        for row in sorted(source_rows.values(), key=lambda r: r["id"]):
            key = f"p{row['id']:04d}"
            if not civilian(row["title"], row["company"]):
                continue
            lens = designs.get(key, {})
            pub = row["publication_number"]
            seen.add(pub)
            configs = [
                dict(r)
                for r in v9.execute(
                    "SELECT * FROM simulation_results WHERE lens_id=? ORDER BY simulation_id",
                    (key,),
                )
            ]
            example = row["example_label"] or f"Table {row['source_table_index']}"
            item = dict(
                id=key,
                publicationNumber=pub,
                title=row["title"],
                company=row["company"],
                exampleLabel=patent_example_label(
                    dict(lens_id=key, publication_number=pub, example_label=example)
                ),
                catalogExampleLabel=example,
                sourceKind="v9-prescription",
                sourceUrl=row["source_url"],
                pdfUrl=row["pdf_url"],
                surfaceCount=row["surface_row_count"],
                asphereCount=row["asphere_row_count"],
                tableIndex=row["source_table_index"],
                sourceTableId=row["source_table_id"],
                caption=row["caption"],
                notes=lens.get("notes")
                or ("No configured export available." if not configs else ""),
                readiness=lens.get("readiness") or "not_exported",
            )
            valid_count = 0
            if item["exampleLabel"] != example:
                item["sourceCorrections"] = [
                    "The reviewed patent Table 2 identifies Numerical Embodiment 2. "
                    "Its effective diameter follows the partial-dispersion column. "
                    "The source table retains the original catalog label and aperture values."
                ]
            open_count = 0
            for record in configs:
                sid = record["simulation_id"]
                surfaces = [
                    dict(r)
                    for r in v9.execute(
                        "SELECT * FROM lens_surfaces WHERE lens_id=? AND configuration=? "
                        "ORDER BY surface_order",
                        (key, record["configuration"]),
                    )
                ]
                val = v9.execute(
                    "SELECT * FROM prescription_validation WHERE simulation_id=?",
                    (sid,),
                ).fetchone()
                validation = json.loads(val["result_json"])
                approved = bool(validation["valid"])
                valid_count += approved
                record.update(
                    title=row["title"],
                    source_url=row["source_url"],
                    pdf_url=row["pdf_url"],
                    example_label=example,
                    validation=validation,
                    prescription_sha256=val["prescription_sha256"],
                    source_version="expanded_v9",
                    source_db_sha256=fingerprints[primary],
                    reviewed_csv_sha256=reviewed_surface_identity(
                        primary.parent / "reviewed_prescriptions" / record["source_surfaces_csv"],
                        surfaces,
                    ),
                )
                reason = None
                if not approved:
                    reason = "The source prescription failed structural validation."
                elif re.search(r"projector|projection", row["title"], re.I):
                    reason = "Projection-system reference outside the camera imaging import scope."
                else:
                    reason = patent_open_blocker(record, surfaces)
                if reason is None:
                    try:
                        build_patent_model(record, surfaces)
                    except (ValueError, ArithmeticError) as exc:
                        reason = str(exc)
                open_count += reason is None
                det = dict(
                    id=sid,
                    label=record["configuration"],
                    status="validated" if approved else "reference",
                    canOpen=reason is None,
                    openBlocker=reason,
                    validationIssues=validation["issues"],
                    validationScope=validation.get("validation_scope"),
                    prescriptionSha256=val["prescription_sha256"],
                    reviewedCsvSha256=record["reviewed_csv_sha256"],
                    focalLengthMm=record["focal_length_mm"],
                    fNumber=record["f_number"],
                    halfFieldDeg=record["half_field_deg"],
                    imageHeightMm=record["image_height_mm"],
                    focalLengthSource=record["focal_length_source"],
                    fNumberSource=record["f_number_source"],
                    surfaceCount=record["surface_count"],
                    asphereCount=record["asphere_count"],
                    previousAnalysis=dict(
                        model=record["simulation_model"],
                        status=record["simulation_status"],
                        airyDiskUm550=record["airy_disk_diameter_um_550"],
                        cutoffLpMm550=record["diffraction_cutoff_lpmm_550"],
                        psfAssets=history[sid],
                    ),
                )
                db.execute(
                    "INSERT INTO configurations VALUES(?,?,?,?,?,?,?)",
                    (
                        sid,
                        key,
                        record["configuration"],
                        int(approved),
                        pack(det),
                        pack(record),
                        pack(surfaces),
                    ),
                )
            item.update(
                configurationCount=len(configs),
                validatedConfigurations=valid_count,
                openableConfigurations=open_count,
                focalLengthRangeMm=minmax(x["focal_length_mm"] for x in configs),
                fNumberRange=minmax(x["f_number"] for x in configs),
            )
            insert_item(db, item, refs.get(pub, []), [c["simulation_id"] for c in configs])
            if not configs:
                raw_rows = [
                    dict(
                        order=r["surface_order"],
                        label=r["surface_label"],
                        text=r["raw"],
                    )
                    for r in normalized.execute(
                        "SELECT surface_order,surface_label,raw FROM simulation_surfaces "
                        "WHERE prescription_id=? ORDER BY surface_order",
                        (row["id"],),
                    )
                ]
                db.execute("INSERT INTO unconfigured VALUES(?,?)", (key, pack(raw_rows)))
        for pub, links in sorted(refs.items()):
            db.execute("INSERT INTO refs VALUES(?,?)", (pub, dump(links)))
            if pub in seen:
                continue
            r = links[0]
            company = next((e["company"] for e in links if e.get("company")), None) or "Unknown"
            item = dict(
                id="pub-" + pub,
                publicationNumber=pub,
                title=r["title"],
                company=company,
                exampleLabel=r.get("exampleLabel") or "",
                sourceKind=r["sourceKind"],
                sourceUrl=r["sourceUrl"],
                pdfUrl=r.get("pdfUrl"),
                notes=r.get("notes") or "",
                surfaceCount=0,
                asphereCount=0,
                configurationCount=0,
                validatedConfigurations=0,
                openableConfigurations=0,
                focalLengthRangeMm=None,
                fNumberRange=None,
            )
            insert_item(db, item, links, [])
        db.executemany(
            "INSERT INTO meta VALUES(?,?)",
            [
                ("schemaVersion", "1"),
                ("sourceVersion", "expanded_v9"),
                (
                    "sourceFingerprints",
                    dump({p.name: fingerprints[p] for p in (primary, norm, docs, catalog)}),
                ),
            ],
        )
        db.commit()
        print(
            f"{db.execute('SELECT count(*) FROM items').fetchone()[0]} records; "
            f"{db.execute('SELECT count(*) FROM configurations').fetchone()[0]} configurations; "
            f"{out.stat().st_size:,} bytes."
        )
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def insert_item(db, item, refs, ids):
    search = " ".join(
        str(x or "")
        for x in [
            item["id"],
            item["publicationNumber"],
            item["company"],
            item["title"],
            item["exampleLabel"],
            *ids,
            *[r.get("company", "") + " " + (r.get("title") or "") for r in refs],
        ]
    ).casefold()
    db.execute(
        "INSERT INTO items VALUES(?,?,?,?,?,?,?,?)",
        (
            item["id"],
            item["publicationNumber"],
            item["company"],
            item["title"],
            item["validatedConfigurations"],
            item["configurationCount"],
            search,
            dump(item),
        ),
    )


if __name__ == "__main__":
    from patent_source_inputs import check_file, enclosing_source_workspace

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workspace",
        type=Path,
        default=enclosing_source_workspace(),
        help="Acquisition checkout containing camerae2e_db/",
    )
    parser.add_argument("--upstream", type=Path, default=Path.home() / "Lens_Patent_DB")
    parser.add_argument("--output", type=Path, default=STUDIO / "backend/app/data/patents.sqlite3")
    args = parser.parse_args()
    check_file(
        parser,
        args.workspace / "camerae2e_db/catalog.sqlite" if args.workspace else None,
        "Acquisition catalog in --workspace",
    )
    check_file(
        parser,
        args.upstream / "data/lens_simulation_expanded_v9.sqlite",
        "Normalized prescriptions in --upstream",
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        staging = Path(temp) / "patents.sqlite3"
        build(staging, args.workspace, args.upstream)
        os.replace(staging, args.output)
