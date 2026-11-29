"""Trace the packaged photographic patent configurations at the reference d-line.

    python tools/trace_patent_diffraction.py --output backend/app/data/patent_diffraction.json

The process pool runs isolated RayOptics models. Only diagnostics and PSF/OTF
scalars are saved. Select --axial-only for the on-axis study alone.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
import tempfile
import zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import chdir, closing
from importlib.metadata import version
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO_ROOT / "backend"))
WAVELENGTH_NM = 587.6


def _catalog_rows(catalog):
    uri = catalog.expanduser().resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return [(key, record, surfaces) for key, record, surfaces, details in db.execute(
            "SELECT id, record, surfaces, details FROM configurations ORDER BY id"
        ) if json.loads(zlib.decompress(details))["canOpen"]]


def _mtf50(samples, axis):
    for left, right in zip(samples, samples[1:]):
        if left[axis] > 0.5 >= right[axis]:
            fraction = (left[axis] - 0.5) / (left[axis] - right[axis])
            return left["frequency"] + fraction * (right["frequency"] - left["frequency"])
    return None


def _trace_case(source, edge):
    import numpy as np
    from app.studio_diffraction import DiffractionRequest, PupilDiagnosticError, adaptive_diffraction
    from app.studio_patent_model import build_patent_model

    model, _ = build_patent_model(json.loads(zlib.decompress(source[1])),
                                            json.loads(zlib.decompress(source[2])))
    fov = model.optical_spec.field_of_view
    index = len(fov.fields) - 1 if edge else 0
    field = fov.fields[index]
    wvl = float(model.optical_spec.spectral_region.central_wvl)
    if wvl != WAVELENGTH_NM or model.optical_spec.defocus.get_focus() != 0:
        raise ValueError(f"{source[0]} has an unexpected wavelength or focus.")
    _, direction = fov.obj_coords(field)
    angle = math.degrees(math.atan2(np.hypot(*direction[:2]), direction[2]))
    result = dict(fieldIndex=index, angleDeg=angle)
    if fov.key == ("image", "height"):
        result["imageHeightMm"] = math.hypot(field.x, field.y) * (abs(fov.value) if fov.is_relative else 1)
    request = DiffractionRequest(fieldIndex=index)
    try:
        # Rotation only affects export; these metrics use native image x/y axes.
        data, node = adaptive_diffraction(model, request, chief_xy=(0, 0), extended=True)
    except ValueError as exc:
        result.update(status="unresolved", reason=str(exc))
        if isinstance(exc, PupilDiagnosticError):
            result["pupilAccounting"] = exc.accounting
            if str(exc).startswith("Maximum pupil sampling (257"):
                result["sampling"] = 257
        return result

    accounting = data["pupilAccounting"]
    result.update(
        sampling=data["sampling"], attempts=[d["sampling"] for d in data["samplingRetries"]] + [data["sampling"]],
        samplingRetries=data["samplingRetries"], finiteOpdCount=data["validSamples"],
        attemptedOpdCount=data["attemptedSamples"], validPupilFraction=data["validSamples"]/data["attemptedSamples"],
        maxAdjacentOpdWaves=data["maxAdjacentOpdWaves"], pixelSizeUm=node.pitch_um,
        fftSize=data["fftSize"], pupilAccounting=accounting, warnings=data["warnings"],
        borderEnergyFraction=node.edge_energy(),
    )
    if accounting["unresolved"]:
        # Aperture-blocked samples have known zero transmission. An OPD or
        # trace failure does not establish that its pupil amplitude is zero.
        result.update(status="unresolved", reason="The transmitted pupil contains unresolved trace or OPD samples.")
        return result
    coords = np.arange(node.energy.shape[0]) - node.center
    radius_squared = coords[:, None]**2 + coords[None, :]**2
    cumulative = np.cumsum(np.bincount(radius_squared.ravel(), weights=node.energy.ravel()))
    ee80 = node.pitch_um * math.sqrt(int(np.searchsorted(cumulative, 0.8)))
    result.update(
        status="computed", opdRmsWaves=data["opdRmsWaves"], nominalCutoffLpMm=node.cutoff_lpmm,
        mtf50XlpMm=_mtf50(data["mtf"], "x"), mtf50YlpMm=_mtf50(data["mtf"], "y"),
        ee80RadiusUm=ee80,
    )
    return result


def _isolated(source, edge):
    with tempfile.TemporaryDirectory(prefix="patent-wave-") as folder, chdir(folder):
        return _trace_case(source, edge)


def _describe_sampling(field):
    if field["status"] == "computed":
        spacing = 1000.0 / (field["fftSize"] * field["pixelSizeUm"])
        field["mtfFrequencyStepLpMm"] = spacing
        if any(field[key] is not None and field[key] < spacing for key in ("mtf50XlpMm", "mtf50YlpMm")):
            field["warnings"].append("An MTF50 crossing lies between DC and the first nonzero frequency sample.")
    elif field.get("sampling") == 257 and "pupilAccounting" in field:
        accounting = field["pupilAccounting"]
        field.update(
            attempts=[33, 65, 129, 257], finiteOpdCount=accounting["valid"],
            attemptedOpdCount=accounting["attempted"],
            validPupilFraction=accounting["valid"] / accounting["attempted"],
        )
    return field


def main():
    from patent_source_inputs import check_file, studio_data_directory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=studio_data_directory() / "patents.sqlite3",
                        help="Installed Studio catalog to trace.")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=min(7, os.cpu_count() or 1))
    parser.add_argument("--axial-only", action="store_true")
    parser.add_argument("configuration", nargs="*")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    check_file(parser, args.catalog, "Studio catalog (--catalog)")
    all_rows = _catalog_rows(args.catalog)
    selected = set(args.configuration)
    rows = [row for row in all_rows if not selected or row[0] in selected]
    if not rows or selected - {r[0] for r in rows}:
        parser.error("Choose openable configurations from the packaged patent catalog.")
    cases = {r[0]: [] for r in rows}
    # Complete each axial job before scheduling the outer-field stage.
    with ProcessPoolExecutor(max_workers=min(args.workers, len(rows))) as pool:
        for edge in ([False] if args.axial_only else [False, True]):
            pending = {pool.submit(_isolated, row, edge): row[0] for row in rows}
            for count, job in enumerate(as_completed(pending), 1):
                key = pending[job]
                field = _describe_sampling(job.result())
                cases[key].append(field)
                print("edge" if edge else "axial", f"{count}/{len(rows)}", key, field["status"],
                      field.get("sampling"), field.get("reason", ""), flush=True)

    result = {
        "schemaVersion": 1, "engine": "RayOptics", "engineVersion": version("rayoptics"),
        "wavelengthNm": WAVELENGTH_NM,
        "method": "Scalar monochromatic FFT of the uniform-amplitude, aperture-checked native pupil with RayOptics optical-path difference on the configured image plane. Native grids refine from 33 to 65, 129, or 257 samples per pupil diameter when required by Studio OPD or FFT support checks.",
        "metricDefinitions": {
            "mtf50": "First descending 0.5 crossing, linearly interpolated on native image-axis incoherent MTF slices (lp/mm). Null means no crossing in sampled support.",
            "ee80RadiusUm": "Distance from the chief-reference FFT bin enclosing at least 80% of the native unit-sum energy on sampled pixel centers.",
            "nominalCutoffLpMm": "Paraxial full-pupil diffraction cutoff. Clipping can reduce the admitted bandwidth.",
            "borderEnergyFraction": "Energy in the outer 2.5% border band of the native FFT image.",
            "modelScope": "Uniform scalar pupil, modeled refractive dispersion and effective diameters. Absolute throughput, coatings, and detector response are outside this calculation.",
        },
        "cases": [dict(simulationId=key, fields=fields) for key, fields in cases.items()],
    }
    content = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
        path = Path(folder) / args.output.name
        path.write_text(content, encoding="utf-8")
        path.replace(args.output)
    print(Counter(f["status"] for fields in cases.values() for f in fields))


if __name__ == "__main__":
    main()
