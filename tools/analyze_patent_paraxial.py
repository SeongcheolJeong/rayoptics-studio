"""Compute the monochromatic first-order properties of the archived patent configurations."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import zlib
from collections import Counter
from contextlib import closing
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1]
D_LINE_NM = 587.5618
FIT_LIMIT_PCT = 1.0
PLANE = {"infinity", "inf", "+inf", "∞", "plano", "plane", ".infin."}
FLOAT_TOKEN = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
ASP_GAP = re.compile(rf"(?P<radius>{FLOAT_TOKEN})\s+\(ASP\)\s+(?P<gap>{FLOAT_TOKEN})(?=\s|$)", re.I)
UNSUPPORTED = re.compile(
    r"mirror|reflect(?:ion|ive|or)|grating|diffractive|fresnel|gradient.index|decenter|freeform|folded",
    re.I,
)
INVALID_STRUCTURE = {"merged_surface_rows", "duplicate_surface_key", "spurious_asphere_surface"}
FILTER_PAIR = re.compile(
    rf"^(?P<first>\d+)\s+(?P<r>{FLOAT_TOKEN})\s+\(ASP\)\s+(?P<gap>{FLOAT_TOKEN})\s+"
    rf"(?P<second>\d+)\s+IR-?\s*filter\s+Plano\s+(?P<t>{FLOAT_TOKEN})\s+Glass\s+"
    rf"(?P<n>{FLOAT_TOKEN})\s+(?P<vd>{FLOAT_TOKEN})(?:\s+(?:--|—))?\s*$",
    re.I,
)


class GeometryError(ValueError):
    def __init__(self, code, message, order=None):
        super().__init__(message)
        self.issue = {"code": code, "message": message}
        if order is not None:
            self.issue["surfaceOrder"] = order


def _as_float(token):
    if token is None:
        return None
    try:
        value = float(str(token).strip().replace("−", "-").replace("D", "E").replace("d", "e"))
    except (ValueError, TypeError):
        return None
    return value if math.isfinite(value) else None


def _gap(row, raw, radius, repairs):
    gap = _as_float(row["thickness_mm"])
    text = str(raw.get("thickness") or "").strip()
    printed = _as_float(text)
    if printed is not None:
        if gap != printed:
            repairs.append(
                dict(
                    surfaceOrder=row["surface_order"],
                    valueMm=printed,
                    sourceText=raw["raw_surface"],
                    code="numeric_gap_from_exact_source_token",
                )
            )
        return printed
    # D5, for example, is a distance identifier. The digit is not 5 mm.
    gap = None
    if text.upper() == "(ASP)":
        # The asphere marker intervenes between radius and the physical gap
        # in this specific published table format. Match both original tokens.
        match = ASP_GAP.search(raw["raw_surface"])
        if match and _as_float(match["radius"]) == radius:
            gap = _as_float(match["gap"])
            repairs.append(
                {
                    "surfaceOrder": row["surface_order"],
                    "valueMm": gap,
                    "sourceText": raw["raw_surface"],
                    "code": "asphere_marker_displaced_gap",
                }
            )
    return gap


def _interfaces(record, surfaces):
    if not surfaces:
        raise GeometryError("no_surfaces", "No surface rows were archived.")
    expanded, repairs, fixed_orders = [], [], set()
    for index, row in enumerate(surfaces):
        raw = json.loads(row["raw_json"])
        match = FILTER_PAIR.fullmatch(raw.get("raw_surface", ""))
        if not (
            match
            and index + 1 < len(surfaces)
            and int(match["second"]) == int(match["first"]) + 1
            and str(row["surface_label"]) == match["first"]
            and str(surfaces[index + 1]["surface_label"]) == str(int(match["second"]) + 1)
            and _as_float(match["r"]) == row["radius_mm"]
            and 1 < _as_float(match["n"]) < 3
        ):
            expanded.append(row)
            continue
        fixed_orders.add(row["surface_order"])
        repairs.append(
            dict(
                code="separate_explicit_ir_filter",
                surfaceOrder=row["surface_order"],
                sourceText=raw["raw_surface"],
                filterLabel=match["second"],
            )
        )
        first_raw = {**raw, "thickness": match["gap"]}
        expanded.append(
            {
                **row,
                "thickness_mm": _as_float(match["gap"]),
                "nd": None,
                "vd": None,
                "material": "",
                "raw_json": json.dumps(first_raw),
            }
        )
        filter_raw = dict(
            surface_kind="surface",
            radius="Plano",
            thickness=match["t"],
            descriptors_json='["IR-filter"]',
            raw_surface=raw["raw_surface"],
        )
        expanded.append(
            {
                **row,
                "surface_label": match["second"],
                "radius_mm": None,
                "thickness_mm": _as_float(match["t"]),
                "nd": _as_float(match["n"]),
                "vd": _as_float(match["vd"]),
                "coefficients_json": "{}",
                "conic": None,
                "is_aspheric": False,
                "material": "Glass",
                "raw_json": json.dumps(filter_raw),
            }
        )
    surfaces = expanded
    for issue in record["validation"]["issues"]:
        if issue["code"] == "merged_surface_rows" and issue.get("surface_order") in fixed_orders:
            continue
        if issue["code"] in INVALID_STRUCTURE:
            raise GeometryError(issue["code"], issue["message"], issue.get("surface_order"))
    if re.search(r"projection|projector|eyepiece|ocular", record["title"], re.I):
        raise GeometryError(
            "non_camera_optics", "The archived design is outside the camera imaging scope."
        )
    # A sequence starting at lens 2/3 is not a complete optical system.
    if "missing front" in str(record.get("notes", "")).lower():
        raise GeometryError(
            "missing_front_surfaces", "The source identifies missing front surfaces."
        )
    rows = []
    previous_number = 0
    previous_position = 0
    object_distance = None
    conjugate = (
        "configuration-infinity"
        if record["configuration"].startswith("infinity")
        else (
            "finite-unspecified"
            if record["configuration"].startswith(("short", "close"))
            or record["configuration"] in ("50f", "1m")
            else "unspecified"
        )
    )
    for index, s in enumerate(surfaces):
        raw = json.loads(s["raw_json"])
        if s["lens_id"] != record["lens_id"] or s["configuration"] != record["configuration"]:
            raise GeometryError(
                "identity_mismatch", "Surface belongs to a different configuration."
            )
        order = s["surface_order"]
        kind = raw.get("surface_kind", "")
        label = str(s["surface_label"] or "").strip().lower()
        desc = " ".join(json.loads(raw.get("descriptors_json") or "[]"))
        if UNSUPPORTED.search(desc + " " + str(s["material"] or "")):
            raise GeometryError(
                "unsupported_optical_element",
                "A non-centered, diffractive or reflective element requires another model.",
                order,
            )
        if kind == "object":
            if index != 0:
                raise GeometryError(
                    "object_order", "An internal object marker interrupts the sequence.", order
                )
            if str(raw.get("thickness", "")).lower() in PLANE or re.search(
                r"\bObject\b.*(?:∞|Infinity)", raw.get("raw_surface", ""), re.I
            ):
                conjugate = "explicit-infinity"
            elif (distance := _as_float(s["thickness_mm"])) is not None and distance > 0:
                conjugate, object_distance = "explicit-finite", distance
            continue
        if kind not in ("surface", "image", "stop", "aspheric"):
            raise GeometryError(
                "unsupported_surface_kind", "Unrecognized sequential surface type.", order
            )
        radius = _as_float(raw.get("radius"))
        if radius is None:
            if str(raw.get("radius") or "").casefold().strip() not in PLANE:
                raise GeometryError(
                    "unresolved_radius",
                    "Vertex radius was not disclosed or explicitly planar.",
                    order,
                )
            radius = 0.0
        elif radius == 0 and kind != "stop":
            raise GeometryError(
                "ambiguous_zero_radius",
                "A numeric zero radius on a non-stop surface needs source interpretation.",
                order,
            )
        nd = _as_float(s["nd"])
        if nd is None:
            if str(s["material"] or "").strip().lower() not in ("", "air") or _as_float(
                s["vd"]
            ) not in (None, 0):
                raise GeometryError(
                    "missing_medium_index", "Disclosed material has no usable d-line index.", order
                )
            nd = 1.0
        if not 1 <= nd <= 3:
            raise GeometryError(
                "invalid_refractive_index",
                "D-line refractive index is outside the supported conventional-material range.",
                order,
            )
        gap = _gap(s, raw, radius, repairs)
        last = index == len(surfaces) - 1
        # A separate image marker follows the rear spacing and lies in air.
        # A numbered last refracting surface containing the text 'image plane'
        # still changes reduced angle and must remain in the matrix.
        previous_nd = rows[-1]["n"] if rows else 1.0
        image_marker = kind == "image" and label in {"image", "image plane", "im", "ima"}
        image_marker |= (
            label.startswith("(image") and "pickup surface" in raw.get("raw_surface", "").lower()
        )
        if last and previous_nd == 1 and nd == 1 and radius == 0 and (image_marker or gap is None):
            continue
        # Stop rows sometimes carry a symbol in lieu of a number. They may
        # account for a print-number jump of one, but cannot hide a missing group.
        printed = re.fullmatch(r"\*?s?(\d+)[.*]*", label)
        if printed:
            number = int(printed[1])
            position = len(rows) + 1
            if number - previous_number > position - previous_position:
                raise GeometryError(
                    "missing_numbered_surfaces",
                    f"The printed sequence jumps from {previous_number} to {number} without intervening interfaces.",
                    order,
                )
            if number <= previous_number:
                raise GeometryError(
                    "discontinuous_surface_order",
                    "The printed interface numbering repeats or reverses.",
                    order,
                )
            previous_number, previous_position = number, position
        terms = json.loads(s.get("coefficients_json") or "{}")
        for key, value in [
            (k.lower(), v) for k, v in {**raw, **terms}.items() if k.lower() in ("a1", "a2")
        ]:
            if value not in (None, "") and _as_float(value) != 0.0:
                raise GeometryError(
                    "vertex_polynomial_term",
                    f"{key} changes the vertex geometry and requires an explicit sag convention.",
                    order,
                )
        rows.append(dict(order=order, r=radius, n=nd, gap=gap, kind=kind))
    if not rows or rows[-1]["n"] != 1.0:
        raise GeometryError(
            "unresolved_exit_medium",
            "The completed prescription does not identify an exit into air.",
        )
    return rows, conjugate, object_distance, repairs


def cardinal_points(rows):
    """ABCD from first to last listed interface vertex, in (height, reduced angle n*u)."""
    a, b, c, d = 1.0, 0.0, 0.0, 1.0
    n0 = 1.0
    z = 0.0
    last_power_z = None
    for index, row in enumerate(rows):
        n1 = row["n"]
        power = (n1 - n0) / row["r"] if row["r"] != 0 else 0.0
        if power != 0:
            last_power_z = z
        c, d = c - power * a, d - power * b
        n0 = n1
        if index == len(rows) - 1:
            break
        gap = row["gap"]
        if gap is None:
            raise GeometryError(
                "unresolved_gap",
                "A gap between optical interfaces has no configuration-specific distance.",
                row["order"],
            )
        if gap < 0:
            # A plane zero-power stop can be a signed reference plane. Its
            # position has no effect on cardinal points if physical interface
            # vertices on either side are still monotonically ordered.
            previous = rows[index - 1] if index else None
            following = rows[index + 1]
            current_zero_stop = (
                row["kind"] == "stop"
                and row["r"] == 0
                and n1 == (previous["n"] if previous else 1.0)
            )
            next_zero_stop = (
                following["kind"] == "stop" and following["r"] == 0 and following["n"] == n1
            )
            adjacent_gap = (
                (previous["gap"] if previous else 0.0) if current_zero_stop else following["gap"]
            )
            if not (
                (current_zero_stop or next_zero_stop)
                and (
                    (current_zero_stop and index == 0)
                    or (adjacent_gap is not None and gap + adjacent_gap >= 0)
                )
            ):
                raise GeometryError(
                    "negative_powered_gap",
                    "Negative spacing between optical surfaces needs a verified folded-path or virtual-surface model.",
                    row["order"],
                )
        a, b = a + (gap / n1) * c, b + (gap / n1) * d
        z += gap
    det = a * d - b * c
    if not math.isclose(det, 1, rel_tol=1e-7, abs_tol=1e-7):
        raise GeometryError(
            "matrix_determinant", "The paraxial transfer matrix failed its unit-determinant check."
        )
    if not math.isfinite(c) or abs(c) < 1e-12:
        raise GeometryError("afocal", "The system has no finite cardinal focal length.")
    return dict(
        matrix=[[a, b], [c, d]],
        eflMm=-1 / c,
        bflMm=-a / c,
        vertexSpanMm=z,
        lastSurfaceOrder=rows[-1]["order"],
        sourceImageGapMm=rows[-1]["gap"],
        lastPoweredToLastVertexMm=None if last_power_z is None else z - last_power_z,
    )


def analyze(record, surfaces, evidence):
    sid = record["simulation_id"]
    source = record.get("focal_length_source") or ""
    declared = evidence.get("valueMm")
    result = dict(
        simulationId=sid,
        publicationNumber=record["publication_number"],
        status="blocked",
        sourceUrl=record["source_url"],
        prescriptionSha256=record["validation"].get("prescription_sha256"),
        sourceStructurallyValid=record["validation"]["valid"],
        declaredEflMm=declared,
        sourceEflOrigin=source or None,
        archivedEflMm=record.get("focal_length_mm"),
        referenceEvidence=evidence,
        eflMm=None,
        bflMm=None,
        sourceImageGapMm=None,
        imageGapMinusBflMm=None,
        eflErrorPct=None,
        objectConjugate=None,
        issues=[],
    )
    try:
        rows, conjugate, object_distance, repairs = _interfaces(record, surfaces)
        v = cardinal_points(rows)
    except GeometryError as e:
        result["issues"].append(e.issue)
        return result
    result.update(v)
    result.update(objectConjugate=conjugate, status="computed", sourceRepairs=repairs)
    if declared and declared > 0:
        diff = 100 * (v["eflMm"] / declared - 1)
        result.update(
            eflErrorPct=diff, status="matched" if abs(diff) <= FIT_LIMIT_PCT else "mismatch"
        )
        if result["status"] == "mismatch":
            result["issues"].append(
                dict(
                    code="source_efl_mismatch",
                    message="The matrix focal length differs from the disclosed configuration by more than 1%.",
                )
            )
    gap = v["sourceImageGapMm"]
    if gap is not None and conjugate in ("explicit-infinity", "configuration-infinity"):
        result["imageGapMinusBflMm"] = gap - v["bflMm"]
    if object_distance is not None:
        (a, b), (c, d) = v["matrix"]
        result["objectDistanceFromFirstVertexMm"] = object_distance
        if abs(c * object_distance + d) > 1e-12:
            result["finiteParaxialImageDistanceMm"] = -(a * object_distance + b) / (
                c * object_distance + d
            )
    if gap is None:
        result["issues"].append(
            dict(
                code="sensor_gap_unknown",
                message="Cardinal points are defined, but the archived sensor plane has no resolved rear spacing.",
            )
        )
    if v["eflMm"] <= 0:
        result["issues"].append(
            dict(
                code="nonpositive_imaging_power",
                message="The tabulated system is not converging in air.",
            )
        )
    if record["readiness"] == "needs_variable_distances":
        result["issues"].append(
            dict(
                code="unassigned_zoom_state",
                message="The source does not assign a zoom state. Only the archived vertex geometry is represented.",
            )
        )
    return result


def reference_evidence(sid, record, caption, table_text, variables):
    """Accept a reference only with explicit focal-length tokens tied to this state."""
    cfg = record["configuration"].replace("-", "_")
    candidates = []
    for row in variables:
        order = json.loads(row["configurations_json"])
        if cfg not in order:
            continue
        printed = row["raw"].strip()
        match = re.fullmatch(r"(?:f|focal\s+length)\s+(.+)", printed, re.I)
        if not match:
            continue
        values = match[1].split()
        if len(order) != len(values) or not all(re.fullmatch(FLOAT_TOKEN, v) for v in values):
            continue
        value = _as_float(values[order.index(cfg)])
        if value is not None and value > 0:
            candidates.append(
                dict(
                    valueMm=value,
                    source="configured-focal-length-row",
                    text=printed,
                    configurationOrder=order,
                    sourceTableId=row["source_table_id"],
                )
            )
    if cfg in ("base", "infinity"):
        for match in re.finditer(rf"\bf\s*=\s*({FLOAT_TOKEN})\s*mm", caption[:300], re.I):
            candidates.append(
                dict(valueMm=_as_float(match[1]), source="prescription-caption", text=match[0])
            )
    # Some zoom tables interleave heading text left-to-right across two rows.
    # The upstream extractor can misidentify the subsequent object distances
    # as focal lengths. Require the named zoom/extra column header and FNO boundary.
    header = r"Wide Angle Intermediate Telephoto End Focal Length End Macro\s+"
    group = rf"(?P<n>{FLOAT_TOKEN}(?:\s+{FLOAT_TOKEN}){{3}})"
    m = re.search(header + rf"f\s+{group}\s+FNO\b", table_text, re.I)
    labels = ["wide_angle", "intermediate", "telephoto", "macro"]
    if m and cfg in labels:
        candidates.append(
            dict(
                valueMm=_as_float(m["n"].split()[labels.index(cfg)]),
                source="original-zoom-specification",
                text=m[0],
                configurationOrder=labels,
            )
        )
    values = {r["valueMm"] for r in candidates}
    if len(values) == 1:
        return candidates[0]
    return dict(
        valueMm=None,
        source="unverified",
        reason="conflicting reference rows"
        if values
        else "no unambiguous system focal-length row for this exact configuration",
    )


def run(catalog, upstream):
    sys.path.insert(0, str(STUDIO / "backend"))
    from app.studio_patent_model import build_patent_model
    from rayoptics.raytr.opticalspec import WvlSpec
    from importlib.metadata import version

    uri = catalog.resolve().as_uri() + "?mode=ro&immutable=1"
    results = []
    normalized = upstream / "data/lens_simulation_expanded_v9.sqlite"
    documents = upstream / "data/uspto_official_expanded_v9.sqlite"
    with (
        closing(sqlite3.connect(uri, uri=True)) as db,
        closing(sqlite3.connect(normalized.resolve().as_uri() + "?mode=ro", uri=True)) as norm,
        closing(sqlite3.connect(documents.resolve().as_uri() + "?mode=ro", uri=True)) as docs,
    ):
        norm.row_factory = sqlite3.Row
        fingerprints = json.loads(
            db.execute("SELECT value FROM meta WHERE key='sourceFingerprints'").fetchone()[0]
        )
        for path in (normalized, documents):
            with path.open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != fingerprints[path.name]:
                    raise ValueError(
                        f"The source {path.name} differs from the catalog's recorded snapshot."
                    )
        tables = {
            r[0]: (r[1], r[2])
            for r in docs.execute("SELECT id,publication_number,raw_text FROM official_tables")
        }
        labels = {
            r["id"]: (r["source_table_id"], r["caption"] or "")
            for r in norm.execute("SELECT * FROM simulation_prescriptions")
        }
        vars_by_config = {}
        for row in norm.execute(
            "SELECT * FROM simulation_variable_distances WHERE parameter='focal_length' ORDER BY id"
        ):
            key = (row["prescription_id"], row["configuration"])
            vars_by_config.setdefault(key, []).append(row)
        for sid, raw_record, raw_surfaces, raw_details in db.execute(
            "SELECT id,record,surfaces,details FROM configurations ORDER BY id"
        ):
            record, surfaces, detail = [
                json.loads(zlib.decompress(x)) for x in (raw_record, raw_surfaces, raw_details)
            ]
            pid = int(record["lens_id"][1:])
            table_id, caption = labels[pid]
            publication, table_text = tables[table_id]
            if publication != record["publication_number"]:
                raise ValueError(f"Official source table identity differs for {sid}.")
            variables = vars_by_config.get((pid, record["configuration"].replace("-", "_")), [])
            evidence = reference_evidence(sid, record, caption, table_text or "", variables)
            evidence.setdefault("sourceTableId", table_id)
            data = analyze(record, surfaces, evidence)
            if detail["canOpen"]:
                # Match the declared nd exactly. Studio's normal reference line
                # is rounded to 587.6 nm, producing a small dispersion offset.
                model, _ = build_patent_model(record, surfaces)
                model.optical_spec.spectral_region = WvlSpec([(D_LINE_NM, 1.0)], ref_wl=0)
                model.update_model()
                native = model["ar"]["parax_data"].fod
                if data["eflMm"] is None:
                    raise ValueError(
                        f"Native model opened but the matrix was blocked for {sid}: {data['issues']}"
                    )
                efl, bfl = float(native.efl), float(native.bfl)
                if not (
                    math.isclose(data["eflMm"], efl, rel_tol=1e-7, abs_tol=1e-7)
                    and math.isclose(data["bflMm"], bfl, rel_tol=1e-7, abs_tol=1e-7)
                ):
                    raise ValueError(
                        f"Inconsistent d-line cardinal points for {sid}: {efl}, {bfl} vs {data['eflMm']}, {data['bflMm']}"
                    )
                data["nativeCrossCheck"] = dict(
                    wavelengthNm=D_LINE_NM,
                    eflMm=efl,
                    bflMm=bfl,
                    eflDifferenceMm=data["eflMm"] - efl,
                    bflDifferenceMm=data["bflMm"] - bfl,
                )
            results.append(data)
    summary = dict(
        total=len(results),
        nativeCrossChecked=sum("nativeCrossCheck" in r for r in results),
        statusCounts=dict(Counter(r["status"] for r in results)),
        blockerCounts=dict(
            Counter(r["issues"][0]["code"] for r in results if r["status"] == "blocked")
        ),
    )
    with catalog.open("rb") as fd:
        digest = hashlib.file_digest(fd, "sha256").hexdigest()
    return dict(
        schemaVersion=1,
        sourceCatalogSha256=digest,
        primarySourceSha256={p.name: fingerprints[p.name] for p in (normalized, documents)},
        referenceWavelengthNm=D_LINE_NM,
        rayOpticsVersion=version("rayoptics"),
        sourceAgreementThresholdPct=FIT_LIMIT_PCT,
        method="Sequential centered refraction in air, using disclosed d-line indices, signed vertex radii and configured gaps. Air is the blank post-surface medium when no material or glass index is disclosed. "
        "The ABCD ray vector is [height mm, refractive index × paraxial angle]. The reported BFL is from the last included interface vertex for collimated input; the last image gap is not propagated. "
        "Reference EFL comparisons use only explicit caption/configuration values. Apertures, coatings, spectral/thermal dispersion and higher-order aberrations are outside this calculation.",
        summary=summary,
        results=results,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=STUDIO / "backend/app/data/patents.sqlite3")
    parser.add_argument("--upstream", type=Path, default=Path.home() / "Lens_Patent_DB")
    parser.add_argument(
        "--output", type=Path, default=STUDIO / "backend/app/data/patent_paraxial.json"
    )
    args = parser.parse_args()
    report = run(args.catalog, args.upstream)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temporary:
        path = Path(temporary) / "paraxial.json"
        path.write_text(
            json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        os.replace(path, args.output)
    print(json.dumps(report["summary"], indent=2))
