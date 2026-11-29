"""Build a native, editable RayOptics model from one resolved patent configuration."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass

from opticalglass.modelglass import ModelGlass
from opticalglass.opticalmedium import Air
from rayoptics.elem import profiles
from rayoptics.optical.opticalmodel import OpticalModel
from rayoptics.raytr.opticalspec import FieldSpec, PupilSpec, WvlSpec

from .studio_analysis import _trace_ray

REFERENCE_NM = 587.6
SPECTRUM_NM = (486.1327, REFERENCE_NM, 656.2725)
INFINITY_CONFIGS = {
    "base", "wide", "wide-angle", "intermediate", "middle", "tele", "telephoto",
    "infinity", "infinity-wide", "infinity-middle", "infinity-tele",
}
PLANE_TOKENS = {"∞", "inf", "+inf", "infinity", "+infinity", "plane"}


# Published Table-US-00002 has a partial-dispersion column between Vd and
# effective diameter. The v9 database retained the full original text even
# though its normalized aperture column and example label are misaligned.
_REVIEWED_TABLES = {("US20150316755A1", "p0192"), ("US9645369B2", "p0405")}
_TABLE_ROWS_SHA256 = "ff961dcd839d371276ea8a6dc0c2bd8174bbd33df49e4084271a99adea53792e"


@dataclass(frozen=True)
class _Surface:
    order: int
    label: str
    kind: str
    radius_mm: float
    gap_mm: float
    nd: float | None
    vd: float | None
    semi_diameter_mm: float
    conic: float | None
    coefficients: dict[int, float]


def _reviewed_table(record):
    return (record.get("publication_number"), record.get("lens_id")) in _REVIEWED_TABLES


def patent_example_label(record):
    if _reviewed_table(record):
        return "Numerical Embodiment 2"
    label = str(record.get("example_label") or "").strip()
    return label if 0 < len(label) <= 60 else None


def patent_surface_diameter(record, row):
    if not _reviewed_table(record):
        return row.get("effective_aperture_mm")
    text = json.loads(row["raw_json"])["raw_surface"].split(" Image plane")[0]
    return _positive(text.split()[-2], f"S{row['surface_order']} reviewed effective diameter")


def _verify_reviewed_table(record, surfaces):
    if _reviewed_table(record):
        lines = [json.loads(row["raw_json"])["raw_surface"] for row in surfaces]
        if len(lines) != 48 or hashlib.sha256("\n".join(lines).encode()).hexdigest() != _TABLE_ROWS_SHA256:
            raise ValueError("The source rows differ from reviewed Numerical Embodiment 2, Table 2.")


def _number(value, label):
    try:
        result = float(str(value).replace("−", "-").replace("D", "E").replace("d", "e"))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} is missing or unresolved.") from exc
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite.")
    return result


def _positive(value, label):
    result = _number(value, label)
    if result <= 0:
        raise ValueError(f"{label} must be positive.")
    return result


def _surface_rows(record, surfaces):
    if re.search(r"projector|projection|eyepiece|ocular|weapon|missile|rifle", record.get("title") or "", re.I):
        raise ValueError("This configuration is outside the photographic imaging-lens adapter.")
    validation = record.get("validation") or {}
    if validation.get("simulation_id") not in (None, record.get("simulation_id")):
        raise ValueError("Validation references a different configuration.")
    if not validation.get("valid"):
        raise ValueError("The archived structural validation did not pass for this configuration.")
    if record["configuration"] not in INFINITY_CONFIGS:
        raise ValueError("This configuration requires a finite object conjugate and field convention.")
    if not str(record.get("f_number_source") or "").startswith(("variable_distance:", "caption:")):
        raise ValueError("A disclosed operating F-number is required; the catalog value is missing or inferred.")
    if not str(record.get("focal_length_source") or "").startswith(("variable_distance:", "caption:")):
        raise ValueError("A disclosed focal length is required to verify the converted prescription.")
    _positive(record.get("f_number"), "Disclosed F-number")
    _positive(record.get("focal_length_mm"), "Disclosed focal length")
    if not record.get("half_field_deg") and not record.get("image_height_mm"):
        raise ValueError("The patent configuration has no supported angle or image height.")
    _verify_reviewed_table(record, surfaces)
    rows = []
    for row in surfaces:
        if (row.get("lens_id") != record["lens_id"] or
                row.get("configuration") != record["configuration"]):
            raise ValueError("Surface rows do not belong to the selected configuration.")
        raw = json.loads(row.get("raw_json") or "{}")
        order = row["surface_order"]
        label = str(row.get("surface_label") or order)
        kind = str(raw.get("surface_kind") or "surface").lower()
        if kind == "object":
            distance = str(raw.get("thickness") or "").strip().lower()
            if distance not in PLANE_TOKENS - {"plane"}:
                raise ValueError("This object row requires a verified finite object conjugate.")
            continue
        if kind == "image" and label.lower() in {"image", "image plane", "im", "ima"}:
            if row.get("radius_mm") in (None, 0) and row.get("thickness_mm") in (None, 0) and row.get("nd") in (None, 1):
                continue
        if kind not in {"surface", "stop", "image", "aspheric"}:
            raise ValueError(f"S{order}: unsupported surface kind {kind}.")
        radius = row.get("radius_mm")
        if radius is None and str(raw.get("radius") or "").strip().lower() in PLANE_TOKENS:
            radius = 0.0
        radius = _number(radius, f"S{order} radius")
        gap = _number(row.get("thickness_mm"), f"S{order} configured gap")
        if gap < 0:
            raise ValueError(f"S{order}: a negative gap requires a folded-path or virtual-conjugate model.")
        diameter = _positive(patent_surface_diameter(record, row), f"S{order} effective aperture diameter")
        nd, vd = row.get("nd"), row.get("vd")
        if nd is not None:
            nd = _number(nd, f"S{order} nd")
        if nd not in (None, 1.0):
            if not 1.0 < nd <= 3.0:
                raise ValueError(f"S{order}: unsupported refractive index.")
            vd = _positive(vd, f"S{order} Abbe number")
        elif str(row.get("material") or "").strip().lower() not in ("", "air"):
            raise ValueError(f"S{order}: named medium lacks a disclosed dispersion model.")
        terms = {str(k).lower(): v for k, v in json.loads(row.get("coefficients_json") or "{}").items()}
        for key, value in raw.items():
            if (re.fullmatch(r"a\d+|k", key.lower()) and value not in (None, "") and
                    key.lower() not in terms):
                terms[key.lower()] = value
        conic = row.get("conic")
        raw_k = terms.pop("k", None)
        if conic is None:
            conic = raw_k
        if conic is not None:
            conic = _number(conic, f"S{order} conic")
        coefficients = {}
        for key, value in terms.items():
            if not re.fullmatch(r"a\d+", key):
                raise ValueError(f"S{order}: unsupported surface-profile term {key}.")
            power = int(key[1:])
            coefficient = _number(value, f"S{order} {key}")
            if coefficient:
                if not 2 <= power <= 20:
                    raise ValueError(f"S{order}: unsupported asphere order {power}.")
                coefficients[power] = coefficient
        if row.get("is_aspheric") and not terms and conic is None:
            raise ValueError(f"S{order}: the asphere coefficients are missing.")
        if kind == "stop" and (radius != 0 or coefficients or conic or nd not in (None, 1.0)):
            raise ValueError(f"S{order}: an explicit plane stop in air is required.")
        rows.append(_Surface(order, label, kind, radius, gap, nd, vd, diameter / 2, conic, coefficients))
    if len(rows) < 2 or sum(row.kind == "stop" for row in rows) != 1:
        raise ValueError("A lens prescription with one explicit aperture stop is required.")
    orders = [row.order for row in rows]
    if orders != sorted(set(orders)):
        raise ValueError("The prescription has duplicate or unordered surface numbers.")
    if rows[-1].nd not in (None, 1.0):
        raise ValueError("The image-space medium is unresolved; check the terminal exit interface.")
    return rows


def patent_open_blocker(record, surfaces):
    """Cheap config-specific preflight, also used when preparing the packaged index."""
    try:
        _surface_rows(record, surfaces)
    except (KeyError, TypeError, ValueError) as exc:
        return str(exc)
    return None


def _profile(ifc, conic, terms):
    if terms:
        radial = any(order % 2 for order in terms)
        profile = profiles.mutate_profile(ifc.profile, "RadialPolynomial" if radial else "EvenPolynomial")
        profile.coefs = [0.0] * (max(terms) if radial else max(terms) // 2)
        for degree, value in terms.items():
            profile.coefs[degree - 1 if radial else degree // 2 - 1] = value
    elif conic is not None:
        profile = profiles.mutate_profile(ifc.profile, "Conic")
    else:
        return
    profile.cc = conic or 0.0
    profile.update()
    ifc.profile = profile


def build_patent_model(record, surfaces):
    """Return model and optical assumptions. No store or external catalog API required."""
    rows = _surface_rows(record, surfaces)
    model = OpticalModel()
    model.radius_mode = True
    label = patent_example_label(record) or record["lens_id"]
    model.system_spec.title = f"{record['company']} {record['publication_number']} · {label} · {record['configuration']}"
    seq, spec = model.seq_model, model.optical_spec
    seq.do_apertures = False
    seq.gaps[0].thi = 1e10  # RayOptics' object-at-infinity convention.
    stop_radius = next(row.semi_diameter_mm for row in rows if row.kind == "stop")
    spec.pupil = PupilSpec(spec, key=("object", "epd"), value=2 * stop_radius)
    half_angle = record.get("half_field_deg")
    if half_angle and not str(record.get("field_source") or "").startswith("derived:"):
        half_angle = _positive(half_angle, "Object half-field angle")
        if half_angle >= 90:
            raise ValueError("This field angle is outside the forward imaging hemisphere.")
        key, extent = ("object", "angle"), half_angle
    else:
        key, extent = ("image", "height"), _positive(record.get("image_height_mm"), "Paraxial image height")
    spec.field_of_view = FieldSpec(spec, key=key, value=extent, flds=[0., 0.5, 1.], is_relative=True)
    spec.spectral_region = WvlSpec([(w, 1.0) for w in SPECTRUM_NM], ref_wl=1)
    for surface in rows:
        medium = Air()
        if surface.nd not in (None, 1.0):
            glass_label = f"nd {surface.nd:g} / Vd {surface.vd:g}"
            medium = ModelGlass(surface.nd, surface.vd, glass_label)
        seq.add_surface([surface.radius_mm, surface.gap_mm, medium], sd=surface.semi_diameter_mm)
        ifc = seq.ifcs[seq.cur_surface]
        ifc.label = surface.label
        _profile(ifc, surface.conic, surface.coefficients)
        if surface.kind == "stop":
            seq.set_stop()
    model.update_model()
    parax = model["ar"]["parax_data"]
    efl = float(parax.fod.efl)
    reference_efl, target = float(record["focal_length_mm"]), float(record["f_number"])
    if not math.isfinite(efl) or efl <= 0 or abs(efl / reference_efl - 1) > 0.05:
        raise ValueError(f"Traced focal length {efl:.5g} mm disagrees with the catalog's {reference_efl:g} mm.")
    stop_height = abs(float(parax.ax_ray[seq.stop_surface][0]))
    if not math.isfinite(stop_height) or stop_height <= 1e-12:
        raise ValueError("The aperture stop has no finite entrance-pupil mapping.")
    source_epd = spec.pupil.value * stop_radius / stop_height
    source_fno = efl / source_epd
    applied_radius = stop_radius * source_fno / target
    if applied_radius > stop_radius:
        # A printed F-number often carries only two decimals. Never enlarge
        # the hard aperture to force agreement with a rounded target.
        if source_fno - target > 0.005 + 1e-10:
            raise ValueError(f"The tabulated stop supports F/{source_fno:.4g}; reaching F/{target:g} would exceed its effective diameter.")
        applied_radius = stop_radius
    spec.pupil.value = source_epd * applied_radius / stop_radius
    seq.ifcs[seq.stop_surface].set_max_aperture(applied_radius)
    model.update_model()
    parax = model["ar"]["parax_data"]
    fno = abs(float(parax.fod.fno))
    if not math.isfinite(fno) or abs(fno - target) > 0.00501:
        raise ValueError("The selected physical iris does not reproduce the reported operating F-number.")
    if not math.isclose(abs(float(parax.ax_ray[seq.stop_surface][0])), applied_radius, rel_tol=1e-7):
        raise ValueError("The updated entrance pupil does not map to the physical stop.")
    for index, field in enumerate(spec.field_of_view.fields):
        if _trace_ray(model, field, REFERENCE_NM, [0.0, 0.0]) is None:
            raise ValueError(f"F{index + 1} has no complete aperture-checked chief ray at {REFERENCE_NM:g} nm.")
    assumption = {
        "sourceCorrections": (
            ["The published Table 2 labels this Numerical Embodiment 2. Effective diameter is the column following relative partial dispersion θgF."]
            if _reviewed_table(record) else []
        ),
        "referenceWavelengthNm": REFERENCE_NM, "dispersionModel": "opticalglass ModelGlass Buchdahl2 from disclosed nd/Vd",
        "fieldConvention": "Object angle in degrees" if key[0] == "object" else "Paraxial image height in mm",
        "fieldMaximum": extent, "objectConjugate": "Infinity", "clearApertureConvention": "Effective diameter interpreted as a circular hard aperture",
        "sourceStopRadiusMm": stop_radius, "operatingStopRadiusMm": applied_radius,
        "sourceStopFNumber": source_fno, "targetFNumber": target, "effectiveFNumber": fno,
        "stopSurface": seq.stop_surface, "entrancePupilDiameterMm": 2 * abs(float(parax.fod.enp_radius)),
        "targetFocalLengthMm": reference_efl, "effectiveFocalLengthMm": float(parax.fod.efl),
        "imagePlane": "Disclosed configured rear gap; no autofocus",
        "focalLengthErrorPct": 100.0 * (efl / reference_efl - 1.0),
        "materialThermalCoefficients": "Not disclosed", "imageQualityValidated": False,
    }
    return model, assumption


def open_patent_model(store, record, surfaces):
    """Register the resolved surface prescription as an editable native session."""
    with store.rayoptics_lock:
        model, assumption = build_patent_model(record, surfaces)
        provenance = {
            "simulationId": record["simulation_id"], "lensId": record["lens_id"],
            "company": record["company"], "publicationNumber": record["publication_number"],
            "exampleLabel": patent_example_label(record), "catalogExampleLabel": record.get("example_label"), "configuration": record["configuration"],
            "title": record.get("title"), "sourceUrl": record.get("source_url"), "pdfUrl": record.get("pdf_url"),
            "sourceSurfacesCsv": record.get("source_surfaces_csv"),
            "reviewedCsvSha256": record.get("reviewed_csv_sha256"),
            "catalogVersion": record.get("source_version"), "catalogSha256": record.get("source_db_sha256"),
            "reviewedSurfaceTextSha256": _TABLE_ROWS_SHA256 if _reviewed_table(record) else None,
            "validatedPrescriptionSha256": record["validation"].get("prescription_sha256"),
            "opticalRowsSha256": hashlib.sha256(json.dumps(surfaces, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest(),
        }
        warnings = [
            "Patent effective diameters define the clear apertures. The operating iris is derived at 587.6 nm.",
            "Glass dispersion is estimated from disclosed nd/Vd. Thermal coefficients and absolute transmission are unknown.",
            *assumption["sourceCorrections"],
        ]
        if abs(assumption["focalLengthErrorPct"]) > 3:
            warnings.append(f"The reference EFL differs from the disclosed focal length by {assumption['focalLengthErrorPct']:+.2f}%.")
        response = store._register(model, None, warnings)
        session = store.sessions[response.model.id]
        session.workbench_metadata = {
            "source": "lensPatentDb", "lensPatent": provenance,
            "prescriptionValidation": record["validation"], "opticalAssumptions": assumption,
        }
        return store.response(session.model_id)
