"""Recompute first-order optics and sampled real rays for SHA-linked public lens sources.

Run in an environment with RayOptics and the CameraE2E parser dependencies.
Pass the archived data root with --workspace. The parser can be installed,
supplied by --parser-src, or loaded from that workspace's src directory.
Only numerical results and compact diagnostics are published.

To rebuild the combined release, pass --p2p-cache ~/.rayoptics-studio/patent-source-cache
--sampling 17 --cross-check-sampling 9. Omitting --cross-check-sampling runs one grid.
Then use --refine-flagged-33 with the same cache to append a bounded 33-grid check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
import tempfile
import warnings
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from urllib.parse import unquote, urlparse


STUDIO = Path(__file__).resolve().parents[1]

D_NM = 587.5618
SOURCE_DIRS = {
    "lens-designs.com": "lens_designs",
    "rayoptics_examples": "rayoptics_examples",
    "deeplens": "deeplens",
    "photons_to_photos": "photons_to_photos",
}
EXCLUDED = re.compile(
    r"\b(projector|projection|eyepiece|ocular|rifle|riflescope|missile|weapon|gunsight|sniper)\b",
    re.I,
)


def issue(code, message):
    return {"code": code, "message": message}


def source_cardinals(parsed):
    """ABCD in (height, reduced angle n*u), between first and last vertices."""
    rows = parsed["surfaces"]
    if len(rows) < 3 or rows[0]["surface_kind"] != "object" or rows[-1]["surface_kind"] != "image":
        raise ValueError("Explicit object and image boundaries are required.")
    n_before = rows[0].get("nd")
    if n_before is None or n_before <= 0:
        raise ValueError("Object medium index is unknown.")
    a, b, c, d = 1.0, 0.0, 0.0, 1.0
    stop_height = None
    for i, row in enumerate(rows[1:-1], 1):
        n_after, radius = row.get("nd"), row.get("radius_mm")
        if n_after is None or n_after <= 0:
            raise ValueError(f"Unknown d-line index at {row['surface_key']} ({row['material']}).")
        if radius is None:
            raise ValueError(f"Unknown radius at {row['surface_key']}.")
        if row["surface_kind"] == "stop" and row.get("semidiameter_mm") and abs(a) > 1e-12:
            stop_height = row["semidiameter_mm"] / abs(a)
        # Terms beyond r² and conic constants do not change paraxial curvature.
        curvature = (1 / radius if radius else 0.0) + 2 * row["coefficients"].get("a2", 0.0)
        power = (n_after - n_before) * curvature
        c, d = c - power * a, d - power * b
        if i < len(rows) - 2:
            if row["thickness_mm"] is None:
                raise ValueError(f"Unknown propagation gap at {row['surface_key']}.")
            step = row["thickness_mm"] / n_after
            a, b = a + step * c, b + step * d
        n_before = n_after
    if not all(math.isfinite(v) for v in (a, b, c, d)) or abs(c) < 1e-12:
        raise ValueError("Afocal or nonfinite cardinal matrix.")
    if not math.isclose(a * d - b * c, 1.0, rel_tol=1e-7, abs_tol=1e-7):
        raise ValueError("ABCD determinant consistency check failed.")
    efl = -n_after / c
    return {
        "eflMm": efl,
        "bflMm": -n_after * a / c,
        "sensorGapMm": rows[-2]["thickness_mm"],
        "stopEntrancePupilDiameterMm": None if stop_height is None else 2 * stop_height,
        "stopFNumberAtInfinity": None if stop_height is None else abs(efl) / (2 * stop_height),
    }


def trace_field(model, field, angle, sampling):
    import numpy as np
    from rayoptics.raytr.trace import trace_ray
    from rayoptics.raytr.traceerror import TraceError, TraceRayBlockedError

    pts = []
    chief = None
    blocked, failed = 0, Counter()
    for y in np.linspace(-1, 1, sampling):
        for x in np.linspace(-1, 1, sampling):
            if x * x + y * y > 1 + 1e-12:
                continue
            try:
                result = trace_ray(
                    model,
                    [x, y],
                    field,
                    D_NM,
                    check_apertures=True,
                    apply_vignetting=False,
                    rayerr_filter="summary",
                )
                if result.err is not None:
                    raise result.err
                if result.pkg is None or len(result.pkg.ray) != len(model.seq_model.ifcs):
                    failed["IncompleteRay"] += 1
                    continue
                last = result.pkg.ray[-1]
                point = np.asarray(last[0][:2], dtype=float)
                direction = np.asarray(last[1], dtype=float)
                if not np.all(np.isfinite(point)) or not np.all(np.isfinite(direction)):
                    failed["NonfiniteRay"] += 1
                    continue
                pts.append(point)
                if x == y == 0:
                    chief = point, direction
            except TraceRayBlockedError:
                blocked += 1
            except (
                TraceError,
                ValueError,
                ArithmeticError,
                TypeError,
                IndexError,
                np.linalg.LinAlgError,
            ) as ex:
                failed[type(ex).__name__] += 1
    attempted = len(pts) + blocked + sum(failed.values())
    rms = None
    if len(pts) >= 3:
        xy = np.asarray(pts)
        rms = 1000 * np.sqrt(np.mean(np.sum((xy - xy.mean(axis=0)) ** 2, axis=1)))
    return {
        "angleDeg": float(angle),
        "attempted": attempted,
        "admitted": len(pts),
        "apertureBlocked": blocked,
        "traceFailed": sum(failed.values()),
        "failureCounts": dict(failed),
        "rmsUm": rms,
        "chiefImageHeightMm": None if chief is None else float(chief[0][1]),
        "craDeg": None
        if chief is None
        else math.degrees(math.atan2(math.hypot(*chief[1][:2]), abs(chief[1][2]))),
    }


def compare_sampling(fine, coarse, coarse_n):
    for key in ("rmsUm", "attempted", "admitted", "apertureBlocked", "traceFailed"):
        fine[f"{key}At{coarse_n}"] = coarse[key]
    primary, previous = fine["rmsUm"], coarse["rmsUm"]
    delta = None if primary is None or previous is None else float(primary - previous)
    percent = 100 * abs(delta) / primary if delta is not None and primary > 0 else None
    fine.update(samplingDeltaUm=delta, samplingChangePct=percent)
    if delta is None:
        fine["samplingQuality"] = "unavailable"
    elif primary == 0:
        fine["samplingQuality"] = "zero_reference"
    else:
        fine["samplingQuality"] = (
            "difference_over_10_percent" if percent > 10 else "within_10_percent"
        )


def native_trace(parsed, cardinals, sampling, cross_check, *, only_angles=None):
    """Trace the source image gap at the d line, using only the known index at this wavelength."""
    import numpy as np
    from opticalglass.opticalmedium import ConstantIndex
    from rayoptics.elem.profiles import EvenPolynomial, RadialPolynomial
    from rayoptics.optical.opticalmodel import OpticalModel
    from rayoptics.raytr.opticalspec import FieldSpec, PupilSpec, WvlSpec

    m, rows = parsed["metadata"], parsed["surfaces"]
    state = rows[0].get("thickness_state")
    if state not in ("infinite", "finite") or (
        state == "finite" and not (rows[0].get("thickness_mm") or 0) > 0
    ):
        raise ValueError("Source object conjugate is unspecified.")
    if rows[0].get("nd") != 1.0 or rows[-2].get("nd") != 1.0:
        raise ValueError("Native pupil calibration requires air object and image spaces.")
    if sum(r["surface_kind"] == "stop" for r in rows) != 1:
        raise ValueError("Exactly one explicit aperture stop is required.")
    if any(r["coefficients"].get("a2", 0) for r in rows):
        raise ValueError(
            "Native first-order pupil setup is unverified for an independent r² sag term."
        )
    angles = [0.0]
    field_scope = "finite_object_on_axis" if state == "finite" else "on_axis_only"
    if parsed["format"] == "photons_to_photos" and state == "infinite":
        full = m.get("angle_of_view_deg")
        if full is not None and 0 < full < 175:
            angles.append(full / 2)
            field_scope = "axis_and_reported_half_field"
        elif full is not None and full >= 175:
            field_scope = "on_axis_only_extreme_angle_not_evaluated"
    epd = cardinals["stopEntrancePupilDiameterMm"]
    specified_fno = m.get("f_number")
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore", RuntimeWarning)
        model = OpticalModel()
        model.radius_mode = True
        seq, spec = model.seq_model, model.optical_spec
        seq.do_apertures = False
        seq.gaps[0].thi = 1e10 if state == "infinite" else rows[0]["thickness_mm"]
        for row in rows[1:-1]:
            if not row.get("semidiameter_mm") or row["semidiameter_mm"] <= 0:
                raise ValueError(f"Unknown physical aperture at {row['surface_key']}.")
            medium = (
                "air"
                if row["nd"] == 1
                else ConstantIndex(row["nd"], row["material"] or f"nd={row['nd']}")
            )
            seq.add_surface(
                [row["radius_mm"], row["thickness_mm"], medium],
                sd=row["semidiameter_mm"],
            )
            if row["conic"] or row["is_aspheric"]:
                terms = {int(k[1:]): v for k, v in row["coefficients"].items()}
                odd = any(n % 2 for n, v in terms.items() if v)
                step = 1 if odd else 2
                coeffs = [
                    terms.get(i, 0.0) for i in range(step, max(terms, default=step) + 1, step)
                ]
                cls = RadialPolynomial if odd else EvenPolynomial
                seq.ifcs[seq.cur_surface].profile = cls(
                    r=row["radius_mm"], cc=row["conic"], coefs=coeffs
                )
            if row["surface_kind"] == "stop":
                seq.set_stop()
        if state == "infinite" and specified_fno and specified_fno > 0:
            spec["pupil"] = PupilSpec(spec, key=("image", "f/#"), value=specified_fno)
            pupil = "reported_infinity_f_number"
        elif epd and epd > 0:
            spec["pupil"] = PupilSpec(spec, key=("object", "epd"), value=epd)
            pupil = "entrance_pupil_from_tabulated_hard_stop"
        else:
            raise ValueError(
                "No source F-number or finite entrance pupil from the explicit physical stop."
            )
        spec["wvls"] = WvlSpec([(D_NM, 1.0)], ref_wl=0)
        spec["fov"] = FieldSpec(
            spec,
            key=("object", "angle" if state == "infinite" else "height"),
            flds=angles,
            is_wide_angle=max(angles) > 45,
        )
        model.update_model()
        fod = model["ar"]["parax_data"].fod
        native_efl, native_bfl = float(fod.efl), float(fod.bfl)
        if not math.isclose(native_efl, cardinals["eflMm"], rel_tol=0.001, abs_tol=0.002):
            raise ValueError(f"RayOptics EFL {native_efl:.7g} mm disagrees with source matrix.")
        if not math.isclose(native_bfl, cardinals["bflMm"], rel_tol=0.001, abs_tol=0.002):
            raise ValueError(f"RayOptics BFL {native_bfl:.7g} mm disagrees with source matrix.")
        fields = []
        for f, a in zip(spec.field_of_view.fields, angles, strict=True):
            if only_angles is not None and a not in only_angles:
                continue
            fine = trace_field(model, f, a, sampling)
            if cross_check is not None:
                coarse = trace_field(model, f, a, cross_check)
                compare_sampling(fine, coarse, cross_check)
            fields.append(fine)
    quality = (
        "computed"
        if all(f["rmsUm"] is not None and f["traceFailed"] == 0 for f in fields)
        else "partial"
    )
    if not any(f["rmsUm"] is not None for f in fields):
        quality = "unavailable"
    return {
        "status": quality,
        "sampling": sampling,
        "crossCheckSampling": cross_check,
        "eflMm": native_efl,
        "bflMm": native_bfl,
        "fieldScope": field_scope,
        "pupilConvention": pupil,
        "objectConjugate": state,
        "objectDistanceMm": rows[0]["thickness_mm"],
        "fields": fields,
    }


def recover_zmx_cardinals(path, parsed, source):
    """Cross-check the explicitly encoded, single-configuration table in an independent reader."""
    from pyisetcam.lens_source_glass import resolve_catalog_glasses
    from pyisetcam.lens_source_parser import parse_lens_configurations
    from rayoptics.raytr.opticalspec import WvlSpec
    from rayoptics.zemax import zmxread

    errors = [i for i in parsed["issues"] if i["severity"] == "error"]
    eligible = {"Unknown optical effect of HYPR.", "Unknown optical effect of FLOA."}
    if not errors or any(
        i["code"] != "unsupported_command" or i["message"] not in eligible for i in errors
    ):
        return None
    content = path.read_bytes().decode(parsed["metadata"]["encoding"])
    controls = [line.strip().split() for line in content.splitlines() if line.strip()]
    for cells in controls:
        if cells[0] == "HYPR" and cells != ["HYPR", "0"]:
            return None
        if cells[0] == "FLOA" and cells != ["FLOA"]:
            return None
        if cells[0] == "MNUM" and int(cells[1]) != 1:
            return None
    working = resolve_catalog_glasses(parsed)
    matrix = source_cardinals(working)
    with tempfile.TemporaryDirectory(prefix="patent-zmx-check-") as temp:
        copy = Path(temp) / path.name
        copy.write_bytes(path.read_bytes())
        native, (_, substitutes) = zmxread.read_lens(copy, content, do_postprocess=False)
    if substitutes:
        raise ValueError("Independent native ZMX import required material substitutions.")
    scale = working["metadata"]["source_to_mm"]
    rows = working["surfaces"]
    seq = native.seq_model
    if len(rows) != len(seq.ifcs) or len(seq.gaps) != len(rows) - 1:
        raise ValueError("Independent native ZMX import changed the number of optical boundaries.")
    for i, row in enumerate(rows[1:-1], 1):
        ifc = seq.ifcs[i]
        curvature = ifc.profile_cv / scale
        expected = 1 / row["radius_mm"] if row["radius_mm"] else 0.0
        if not math.isclose(curvature, expected, rel_tol=1e-8, abs_tol=1e-10):
            raise ValueError(f"S{i}: native ZMX vertex curvature differs.")
        if not math.isclose(
            seq.gaps[i].thi * scale, row["thickness_mm"], rel_tol=1e-8, abs_tol=1e-7
        ):
            raise ValueError(f"S{i}: native ZMX axial gap differs.")
        if not math.isclose(seq.gaps[i].medium.rindex(D_NM), row["nd"], rel_tol=0, abs_tol=2e-5):
            raise ValueError(f"S{i}: native ZMX d-line refractive index differs.")
    spec = native.optical_spec
    spec["wvls"] = WvlSpec([(D_NM, 1.0)], ref_wl=0)
    native.update_model()
    fod = native["ar"]["parax_data"].fod
    for value, key in [(fod.efl, "eflMm"), (fod.bfl, "bflMm")]:
        if not math.isclose(value * scale, matrix[key], rel_tol=0.0005, abs_tol=0.002):
            raise ValueError(f"Independent native ZMX {key} disagrees with the geometric matrix.")
    reference = None
    peer = source.get("peer")
    if peer:
        ref_path, ref_url, ref_sha = peer
        if (
            ref_sha
            and ref_path.exists()
            and hashlib.sha256(ref_path.read_bytes()).hexdigest() == ref_sha
        ):
            for model in parse_lens_configurations(ref_path, source_format="p2p"):
                if model["status"] == "parsed":
                    try:
                        other = source_cardinals(model)
                    except ValueError:
                        continue
                    if all(
                        math.isclose(other[k], matrix[k], rel_tol=0.003, abs_tol=0.01)
                        for k in ("eflMm", "bflMm")
                    ):
                        reference = {
                            "sourceUrl": ref_url,
                            "sourceSha256": ref_sha,
                            "eflMm": other["eflMm"],
                            "bflMm": other["bflMm"],
                        }
                        break
    return {
        **matrix,
        "method": "single_config_zmx_base_table_native_crosscheck",
        "nativeEflMm": fod.efl * scale,
        "nativeBflMm": fod.bfl * scale,
        "independentSourceCheck": reference,
        "remainingControls": list(
            dict.fromkeys(" ".join(v) for v in controls if v[0] in {"HYPR", "FLOA"})
        ),
    }


def analyze_configuration(parsed, index, raytrace, sampling, path, source, cross_check):
    from pyisetcam.lens_source_glass import resolve_catalog_glasses

    m = parsed["metadata"]
    result = {
        "index": m.get("configuration_index", index),
        "label": m.get("configuration_name", "source_default"),
        "surfaceCount": sum(
            r["surface_kind"] not in ("object", "image") for r in parsed["surfaces"]
        ),
        "status": "unavailable",
        "sourceFocalLengthMm": m.get("focal_length_mm"),
        "sourceFNumber": m.get("f_number"),
        "issues": [],
    }
    if parsed["status"] != "parsed":
        seen = set()
        for i in parsed["issues"]:
            if i["severity"] == "error" and (i["code"], i["message"]) not in seen:
                result["issues"].append(issue(i["code"], i["message"]))
                seen.add((i["code"], i["message"]))
        if parsed["format"] == "zmx":
            try:
                recovered = recover_zmx_cardinals(path, parsed, source)
            except Exception as ex:
                result["issues"].append(
                    issue("native_crosscheck_failed", str(ex)[:250] or type(ex).__name__)
                )
                recovered = None
            if recovered is not None:
                result.update(recovered)
                result["status"] = "computed"
                result["raytrace"] = {
                    "status": "unavailable",
                    "reason": (
                        "Base table cardinal values cross-checked. "
                        "Full ZMX optical-control equivalence is unresolved."
                    ),
                }
        return result
    if any(r.get("material_model") == "catalog_required" for r in parsed["surfaces"]):
        parsed = resolve_catalog_glasses(parsed)
    try:
        result.update(source_cardinals(parsed))
    except ValueError as ex:
        result["issues"].append(issue("cardinal_unavailable", str(ex)))
        return result
    result["status"] = "computed"
    source_efl = result["sourceFocalLengthMm"]
    if source_efl:
        result["eflDifferencePct"] = 100 * (result["eflMm"] - source_efl) / abs(source_efl)
        if abs(result["eflDifferencePct"]) > 5:
            result["issues"].append(
                issue(
                    "source_efl_discrepancy",
                    "Recomputed EFL differs from the source label by more than 5%.",
                )
            )
    result["materialModels"] = sorted(
        {
            r.get("material_model") or "source_index"
            for r in parsed["surfaces"][1:-1]
            if r.get("nd") != 1
        }
    )
    if raytrace:
        try:
            result["raytrace"] = native_trace(parsed, result, sampling, cross_check)
        except Exception as ex:
            result["raytrace"] = {
                "status": "unavailable",
                "reason": str(ex)[:250] or type(ex).__name__,
            }
    return result


def analyze_source(
    path: Path,
    source: dict,
    *,
    raytrace: bool = True,
    sampling: int = 9,
    cross_check: int | None = None,
) -> dict:
    """Analyze a local file with sourceKind/sourceUrl and optional sourceSha256."""
    from pyisetcam.lens_source_parser import parse_lens_configurations

    result = {
        k: source.get(k)
        for k in (
            "sourceUrl",
            "sourceSha256",
            "sourceKind",
            "fileName",
            "publicationNumber",
            "acquisition",
        )
    }
    result["configurations"] = []
    if not path.is_file():
        result["issues"] = [
            issue(
                "source_bytes_unavailable",
                source.get("retrievalFailure")
                or "The indexed source bytes were not present in the supplied local archive.",
            )
        ]
        return result
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if result["sourceSha256"] and sha != result["sourceSha256"]:
        result["issues"] = [
            issue("sha256_mismatch", "Local file did not match the recorded SHA-256.")
        ]
        return result
    if source.get("acquisition") == "supplemental_index_url_cache":
        sidecar = path.with_suffix(".source.json")
        if not sidecar.is_file():
            result["issues"] = [
                issue(
                    "missing_retrieval_identity",
                    "A source URL and SHA-256 retrieval record is required for this cached file.",
                )
            ]
            return result
        info = json.loads(sidecar.read_text())
        if info.get("url") != source["sourceUrl"] or info.get("sha256") != sha:
            result["issues"] = [
                issue(
                    "retrieval_identity_mismatch",
                    "Retrieval URL or SHA-256 did not match the cached file.",
                )
            ]
            return result
        result["retrievedAt"] = info.get("retrievedAt")
    result["sourceSha256"] = sha
    if EXCLUDED.search(source.get("title") or ""):
        result["issues"] = [
            issue(
                "outside_camera_scope",
                "The titled source is outside the photographic camera-lens analysis scope.",
            )
        ]
        return result
    fmt = source.get("format") or ("p2p" if source["sourceKind"] == "p2p-index" else None)
    try:
        configurations = parse_lens_configurations(path, source_format=fmt)
        for i, cfg in enumerate(configurations):
            result["configurations"].append(
                analyze_configuration(cfg, i, raytrace, sampling, path, source, cross_check)
            )
    except Exception as ex:
        result["issues"] = [issue("analysis_error", f"{type(ex).__name__}: {str(ex)[:220]}")]
    return result


def jobs(workspace, catalog, cache, only, raytrace, sampling, cross_check=None):
    with closing(sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        refs = [
            {**s, "publicationNumber": pub}
            for pub, js in db.execute("select publication,data from refs order by publication")
            for s in json.loads(js)
            if s["sourceKind"] in (*SOURCE_DIRS, "p2p-index")
        ]
    downloads = {}
    if not only:
        with closing(
            sqlite3.connect(
                (workspace / "camerae2e_db/catalog.sqlite").resolve().as_uri() + "?mode=ro",
                uri=True,
            )
        ) as db:
            downloads = {
                (url, sha): json.loads(meta)["download"]
                for url, sha, meta in db.execute(
                    "select uri,sha256,metadata_json from sources where kind='public_lens_prescription'"
                )
            }
    receipts = {}
    if cache is not None and (cache / "manifest.json").is_file():
        receipts = {r["url"]: r for r in json.loads((cache / "manifest.json").read_text())}
    tasks = []
    peers = {}
    for ref in refs:
        k = ref["sourceKind"]
        if k == "p2p-index":
            if cache is None:
                continue
            name = Path(unquote(urlparse(ref["sourceUrl"]).path)).name
            ref.update(fileName=name, acquisition="supplemental_index_url_cache")
            receipt = receipts.get(ref["sourceUrl"], {})
            if receipt and receipt["status"] != "cached":
                ref["retrievalFailure"] = receipt.get("reason") or receipt["status"]
            path = cache / name
            if not path.is_file() and (cache / "raw" / name).is_file():
                path = cache / "raw" / name
        else:
            if only:
                continue
            d = downloads.get((ref["sourceUrl"], ref.get("sourceSha256")))
            if d is None:
                raise ValueError(
                    f"Catalog URI and raw-source SHA did not match for {ref['sourceUrl']}"
                )
            ref["acquisition"] = "hashed_local_collection"
            base = (workspace / "camerae2e_db/sources" / SOURCE_DIRS[k]).resolve()
            path = (base / d["path"]).resolve()
            if not path.is_relative_to(base):
                raise ValueError("Raw path outside its acquisition directory.")
        tasks.append((path, ref, raytrace, sampling))
        if k in ("p2p-index", "photons_to_photos"):
            sha = ref.get("sourceSha256") or receipts.get(ref["sourceUrl"], {}).get("sha256")
            peers[path.stem.lower()] = (path, ref["sourceUrl"], sha)
    for path, ref, rays, grid in tasks:
        if ref.get("format") == "zmx":
            ref["peer"] = peers.get(path.stem.lower())
        yield path, ref, rays, grid, cross_check


def _work(job):
    path, ref, rays, sampling, cross_check = job
    return analyze_source(path, ref, raytrace=rays, sampling=sampling, cross_check=cross_check)


def _refine_source(job):
    from pyisetcam.lens_source_glass import resolve_catalog_glasses
    from pyisetcam.lens_source_parser import parse_lens_configurations

    path, source, expected_sha, work = job
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha:
        raise ValueError(f"Source does not match the verified baseline: {source['sourceUrl']}")
    configurations = parse_lens_configurations(path, source_format=source.get("format") or "p2p")
    refinements = []
    for position, baseline, angles in work:
        parsed = configurations[position]
        if parsed["status"] != "parsed":
            raise ValueError(f"Source no longer parses at {path.name} configuration {position}.")
        if any(r.get("material_model") == "catalog_required" for r in parsed["surfaces"]):
            parsed = resolve_catalog_glasses(parsed)
        traced = native_trace(parsed, baseline, 33, None, only_angles=set(angles))
        if {f["angleDeg"] for f in traced["fields"]} != set(angles):
            raise ValueError(f"Field selection changed at {path.name} configuration {position}.")
        for fine in traced["fields"]:
            angle = fine["angleDeg"]
            result = {
                k: fine[k]
                for k in (
                    "attempted",
                    "admitted",
                    "apertureBlocked",
                    "traceFailed",
                    "rmsUm",
                )
            }
            result["sampling"] = 33
            result["failureCounts"] = fine["failureCounts"]
            baseline_rms = angles[angle]
            primary = fine["rmsUm"]
            if primary is None:
                pct, status = None, "unavailable"
            elif primary == 0:
                pct, status = None, "zero_reference"
            else:
                pct = 100 * abs(primary - baseline_rms) / primary
                status = "difference_over_10_percent" if pct > 10 else "within_10_percent"
            result.update(changeVs17Pct=pct, status=status)
            refinements.append((position, angle, result))
    return source["sourceUrl"], refinements


def append_refinements(args):
    import numpy as np

    payload = json.loads((args.baseline or args.output).read_bytes())
    counts = payload["summary"].get("samplingComparison", {})
    if counts.get("primarySampling") != 17 or counts.get("crossCheckSampling") != 9:
        raise ValueError("Refinement requires a 17 × 17 baseline checked at 9 × 9.")
    inputs = {
        ref["sourceUrl"]: (path, ref)
        for path, ref, *_ in jobs(args.workspace, args.catalog, args.p2p_cache, False, True, 33)
    }
    records = {r["sourceUrl"]: r for r in payload["sources"]}
    tasks = []
    for source in payload["sources"]:
        work = []
        for position, cfg in enumerate(source["configurations"]):
            angles = {
                f["angleDeg"]: f["rmsUm"]
                for f in cfg.get("raytrace", {}).get("fields", [])
                if f.get("samplingQuality") == "difference_over_10_percent"
            }
            if angles:
                work.append((position, cfg, angles))
        if work:
            path, ref = inputs[source["sourceUrl"]]
            tasks.append((path, ref, source["sourceSha256"], work))
    fields = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for uri, refined in pool.map(_refine_source, tasks, chunksize=2):
            for position, angle, out in refined:
                baseline = records[uri]["configurations"][position]["raytrace"]["fields"]
                field = next(f for f in baseline if f["angleDeg"] == angle)
                field["refinement33"] = out
                fields.append(out)
    if len(fields) != counts["over10PctFields"]:
        raise ValueError("Refinement must cover precisely the flagged baseline fields.")
    changes = [f["changeVs17Pct"] for f in fields if f["changeVs17Pct"] is not None]
    distribution = (
        dict(
            zip(
                ("median", "p95", "max"),
                np.percentile(changes, [50, 95, 100]).tolist(),
                strict=True,
            )
        )
        if changes
        else None
    )
    payload["summary"]["refinement33"] = {
        "sampling": 33,
        "comparedSampling": 17,
        "thresholdPct": 10,
        "attemptedFields": len(fields),
        "finiteFields": sum(f["rmsUm"] is not None for f in fields),
        "within10PctFields": sum(f["status"] == "within_10_percent" for f in fields),
        "over10PctFields": sum(f["status"] == "difference_over_10_percent" for f in fields),
        "zeroReferenceFields": sum(f["status"] == "zero_reference" for f in fields),
        "unavailableFields": sum(f["status"] == "unavailable" for f in fields),
        "attemptedRays": sum(f["attempted"] for f in fields),
        "admittedRays": sum(f["admitted"] for f in fields),
        "absoluteChangePct": distribution,
        "definition": (
            "Only fields with a baseline 9/17 RMS difference over 10% were refined. "
            "Change is 100 × |RMS33 − RMS17| / RMS33. Results use the same prescription and "
            "object, field, pupil and image plane as the baseline."
        ),
    }
    return payload


def write_results(path, payload):
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    tmp.replace(path)
    print(json.dumps(payload["summary"]))


def main():
    from patent_source_inputs import check_file, enclosing_source_workspace

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--p2p-cache", type=Path)
    p.add_argument("--supplement-only", action="store_true")
    p.add_argument(
        "--workspace",
        type=Path,
        default=enclosing_source_workspace(),
        help="Acquisition checkout containing camerae2e_db/catalog.sqlite and sources.",
    )
    p.add_argument(
        "--parser-src",
        type=Path,
        help="Source directory containing pyisetcam, if separate from the acquisition checkout.",
    )
    p.add_argument("--catalog", type=Path, default=STUDIO / "backend/app/data/patents.sqlite3")
    p.add_argument(
        "--output",
        type=Path,
        default=STUDIO / "backend/app/data/patent_source_analysis.json",
    )
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--paraxial-only", action="store_true")
    p.add_argument("--sampling", type=int, choices=(9, 17, 33), default=9)
    p.add_argument(
        "--cross-check-sampling",
        type=int,
        choices=(9, 17),
        help="Trace a second, coarser pupil grid for each field.",
    )
    p.add_argument(
        "--refine-flagged-33",
        action="store_true",
        help="Append 33-grid results for baseline 17/9 differences over 10 percent.",
    )
    p.add_argument(
        "--baseline",
        type=Path,
        help="Existing JSON for --refine-flagged-33; defaults to --output.",
    )
    args = p.parse_args()
    check_file(p, args.catalog, "Studio catalog (--catalog)")
    if not args.supplement_only or args.refine_flagged_33:
        archive = args.workspace / "camerae2e_db/catalog.sqlite" if args.workspace else None
        check_file(p, archive, "Acquisition catalog in --workspace")
    parser_src = args.parser_src or (args.workspace / "src" if args.workspace else None)
    if args.parser_src:
        check_file(
            p,
            parser_src / "pyisetcam/lens_source_parser.py",
            "pyisetcam in --parser-src",
        )
    if parser_src and (parser_src / "pyisetcam/lens_source_parser.py").is_file():
        sys.path.insert(0, str(parser_src.resolve()))
    try:
        from pyisetcam.lens_source_glass import resolve_catalog_glasses as _resolve  # noqa: F401
        from pyisetcam.lens_source_parser import PARSER_SCHEMA
    except ImportError as exc:
        p.error(
            f"The optional CameraE2E parser could not be imported ({exc}). "
            "Use a Python environment with the CameraE2E dependencies. For a source checkout, "
            "set --parser-src to its src directory."
        )
    if args.refine_flagged_33:
        write_results(args.output, append_refinements(args))
        return
    if args.baseline:
        p.error("--baseline is only used with --refine-flagged-33.")
    if args.cross_check_sampling is not None and (
        args.cross_check_sampling >= args.sampling or args.paraxial_only
    ):
        p.error("--cross-check-sampling requires ray tracing at a finer --sampling grid.")
    if args.supplement_only and args.p2p_cache is None:
        p.error("--supplement-only requires --p2p-cache")
    pending = list(
        jobs(
            args.workspace,
            args.catalog,
            args.p2p_cache,
            args.supplement_only,
            not args.paraxial_only,
            args.sampling,
            args.cross_check_sampling,
        )
    )
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(_work, pending, chunksize=2))
    if len({s["sourceUrl"] for s in results}) != len(results):
        raise ValueError("Catalog contains duplicate source identities.")
    configs = [c for r in results for c in r["configurations"]]
    totals = {
        "sources": len(results),
        "computedSources": sum(
            any(c["status"] == "computed" for c in s["configurations"]) for s in results
        ),
        "configurations": len(configs),
        "computedConfigurations": sum(c["status"] == "computed" for c in configs),
        "nativeConfigurations": sum(
            any(f.get("rmsUm") is not None for f in c.get("raytrace", {}).get("fields", []))
            for c in configs
        ),
        "sourcesByKind": dict(Counter(r["sourceKind"] for r in results)),
        "nativeFields": sum(len(c.get("raytrace", {}).get("fields", [])) for c in configs),
        "rmsFields": sum(
            f.get("rmsUm") is not None
            for c in configs
            for f in c.get("raytrace", {}).get("fields", [])
        ),
    }
    if args.cross_check_sampling is not None:
        import numpy as np

        fields = [f for c in configs for f in c.get("raytrace", {}).get("fields", [])]
        pct = [f["samplingChangePct"] for f in fields if f["samplingChangePct"] is not None]
        changes = [abs(f["samplingDeltaUm"]) for f in fields if f["samplingDeltaUm"] is not None]

        def distribution(values):
            if not values:
                return {"median": None, "p95": None, "max": None}
            return dict(
                zip(
                    ("median", "p95", "max"),
                    np.percentile(values, (50, 95, 100)).tolist(),
                    strict=True,
                )
            )

        totals["samplingComparison"] = {
            "primarySampling": args.sampling,
            "crossCheckSampling": args.cross_check_sampling,
            "pairedFields": len(changes),
            "relativeChangeFields": len(pct),
            "over10PctFields": sum(1 for v in pct if v > 10),
            "absoluteChangeUm": distribution(changes),
            "absoluteChangePct": distribution(pct),
            "definition": (
                "Signed RMS difference is finer grid minus coarser grid. Percentage uses the "
                "absolute difference divided by the finer RMS. A zero finer RMS has no "
                "relative percentage."
            ),
        }
    payload = {
        "schemaVersion": 1,
        "method": {
            "parser": PARSER_SCHEMA,
            "wavelengthNm": D_NM,
            "rayopticsVersion": version("rayoptics"),
            "paraxial": (
                "Reduced-angle ABCD from source radii, quadratic sag coefficients, d-line indices "
                "and resolved axial gaps. Signed image-space EFL and infinity BFL referenced to "
                "the last physical vertex."
            ),
            "raytrace": (
                "Monochromatic centroid-referenced geometric RMS radius in the source image plane. "
                "The operating pupil uses the source infinity F-number when stated, otherwise "
                "the entrance pupil derived from the tabulated physical stop. Circular apertures "
                "are enforced in the traced model. The object conjugate and fixed image gap "
                "follow the prescription. Finite conjugates are sampled on axis. Infinity "
                "OpticalBench models include half the reported full angle where available. "
                "Admitted rays are unweighted pupil samples. RMS is a sampled geometric diagnostic "
                "with the reported pupil grid. Convergence and measured image quality "
                "are unverified."
            ),
        },
        "summary": totals,
        "sources": results,
    }
    write_results(args.output, payload)


if __name__ == "__main__":
    main()
