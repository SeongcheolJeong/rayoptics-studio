"""Reproduce the Studio patent comparison through fresh, isolated native Studio sessions.

    python tools/trace_patent_cases.py --all-openable --workers 6 --output backend/app/data/patent_case_studies.json

Use --base-url to trace a selection on a running Studio instance instead.
"""

import argparse
import json
import math
import os
import sqlite3
import sys
import tempfile
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import chdir, closing
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen


def request(base, path, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    req = Request(base.rstrip("/") + path, data=body, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=120) as response:
        return json.load(response)


def trace_case(fetch, simulation_id):
    entry = simulation_id.split(":", 1)[0]
    url = "/api/studio/patents/" + quote(entry, safe="")
    detail = fetch(url)
    source = next(config for config in detail["configurations"] if config["id"] == simulation_id)
    opened = fetch(url + "/open", {"configurationId": simulation_id})
    model = opened["model"]
    system = model["system"]
    field = system["field"]
    is_angle = field["key"] == ["object", "angle"]
    if not (is_angle or field["key"] == ["image", "height"]) or model["lengthUnit"] != "mm":
        raise ValueError(f"{simulation_id} has an unsupported field or length unit.")
    if system["focus"]["focusShift"] != 0:
        raise ValueError(f"{simulation_id} does not use the source image plane")
    analysis = "/api/models/" + model["id"] + "/analysis/"
    first = fetch(analysis + "first-order")["values"]
    f_number = abs(first["efl"] / (2 * first["enp_radius"]))
    waves = system["wavelengths"]
    reference = waves["reference"]
    wavelength = waves["values"][reference]
    if not math.isclose(wavelength, 587.6, abs_tol=1e-7):
        raise ValueError(f"{simulation_id} has a different reference wavelength ({wavelength:g} nm).")
    grids = {}
    for sampling in (33, 49):
        result = fetch(analysis + "samples", {"sampling": sampling, "wavelengthIndex": reference})
        if result["wavelengthNm"] != wavelength:
            raise ValueError("Wavelength selection changed during tracing")
        grids[sampling] = result["fields"]
    fields = []
    for point, coarse, fine in zip(field["fields"], grids[33], grids[49], strict=True):
        if point["x"] != 0:
            raise ValueError("Study expects a meridional field")
        if fine["rmsUm"] is None or coarse["rmsUm"] is None:
            raise ValueError(f"{simulation_id} had insufficient image-plane samples")
        coordinate = abs(point["y"]) * (field["value"] if field["isRelative"] else 1)
        # For a paraxial image-height field retain the physical source coordinate.
        # RayOptics distributes object angles linearly across fractional field
        # height for an object at infinity (FieldSpec.obj_coords).
        if is_angle:
            position = {"angleDeg": coordinate}
        else:
            fraction = abs(point["y"]) if field["isRelative"] else coordinate / abs(field["value"])
            position = {"imageHeightMm": coordinate, "angleDeg": abs(first["obj_ang"]) * fraction}
        fields.append({
            **position, "rmsUm": fine["rmsUm"], "admitted": fine["traced"],
            "attempted": fine["attempted"], "craDeg": fine["craDeg"],
            "distortionPct": fine["distortionPct"], "rmsUmAt33": coarse["rmsUm"],
            "admittedAt33": coarse["traced"], "attemptedAt33": coarse["attempted"],
        })
    center, edge = fields[0], fields[-1]
    edge_label = f"{edge['angleDeg']:g}°" if is_angle else f"상고 {edge['imageHeightMm']:g} mm"
    note = (f"축상 RMS {center['rmsUm']:.2f} µm, {edge_label} RMS {edge['rmsUm']:.2f} µm. "
            f"최외곽 시야에서는 입사동공 샘플의 {100*edge['admitted']/edge['attempted']:.1f}%가 센서에 도달했습니다.")
    meta = opened.get("workbench") or {}
    return {
        "simulationId": simulation_id, "publicationNumber": detail["publicationNumber"],
        "exampleLabel": detail["exampleLabel"], "sourceUrl": detail["sourceUrl"],
        "configuration": source["label"], "wavelengthNm": wavelength,
        "eflMm": first["efl"], "fNumber": f_number, "sourceEflMm": source["focalLengthMm"],
        "sourceFNumber": source["fNumber"], "paraxialBflMm": first["bfl"],
        "opticalAssumptions": meta.get("opticalAssumptions"), "provenance": meta.get("lensPatent"),
        "fields": fields, "note": note,
    }


def trace_isolated(simulation_id, data_directory):
    from fastapi.testclient import TestClient

    # Third-party importers can create log files in their process cwd.
    with tempfile.TemporaryDirectory(prefix="studio-patent-") as folder, chdir(folder):
        from app.studio_platform import create_platform

        app = create_platform(home=Path(folder), data_dir=data_directory)
        with TestClient(app) as client:
            def fetch(path, payload=None):
                response = client.get(path) if payload is None else client.post(path, json=payload)
                if response.is_error:
                    raise ValueError(f"{simulation_id}: {path} returned {response.status_code}: {response.text[:280]}")
                return response.json()

            return trace_case(fetch, simulation_id), app.version


def openable_ids(catalog):
    uri = catalog.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return [key for key, blob in db.execute("SELECT id, details FROM configurations ORDER BY id")
                if json.loads(zlib.decompress(blob))["canOpen"]]


def main():
    from patent_source_inputs import check_file, studio_data_directory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=studio_data_directory(),
                        help="Directory holding the installed Studio patents.sqlite3.")
    parser.add_argument("--base-url", help="Optional running Studio API. Default uses isolated local sessions.")
    parser.add_argument("--all-openable", action="store_true", help="Read exactly the marked configurations from the packaged catalog.")
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("configuration", nargs="*", help="Patent configuration IDs, e.g. p0248:wide-angle")
    args = parser.parse_args()
    if args.all_openable == bool(args.configuration):
        parser.error("Select --all-openable or provide configuration IDs.")
    if args.workers < 1:
        parser.error("--workers must be positive")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    data_directory = args.data_dir.expanduser().resolve()
    catalog = data_directory / "patents.sqlite3"
    if args.all_openable or not args.base_url:
        check_file(parser, catalog, "Studio catalog in --data-dir")
    identifiers = openable_ids(catalog) if args.all_openable else list(dict.fromkeys(args.configuration))
    if not identifiers:
        raise ValueError("No openable configurations were found.")
    if args.base_url:
        def fetch(path, payload=None):
            return request(args.base_url, path, payload)
        cases = [trace_case(fetch, key) for key in identifiers]
        engine = fetch("/openapi.json")["info"]["version"]
    else:
        results = {}
        versions = set()
        with ProcessPoolExecutor(max_workers=min(args.workers, len(identifiers))) as pool:
            pending = {pool.submit(trace_isolated, key, data_directory): key for key in identifiers}
            for future in as_completed(pending):
                case, version = future.result()
                key = pending[future]
                if case["simulationId"] != key:
                    raise ValueError(f"The trace for {key} returned an unexpected identity.")
                results[key] = case
                versions.add(version)
                print(f"{len(results)}/{len(identifiers)} {key}  {case['note']}", flush=True)
        if len(versions) != 1:
            raise ValueError("Studio versions changed between traces.")
        engine = versions.pop()
        cases = [results[key] for key in identifiers]

    data = {
        "schemaVersion": 1, "engine": engine,
        "method": "Uniform circular entrance pupil at the reference wavelength. Clear apertures enabled. Geometric RMS radius about the centroid on the disclosed image plane, without refocus. Sample throughput is a count fraction. No coating or irradiance weights.",
        "sampling": 49, "crossCheckSampling": 33, "cases": cases,
    }
    output = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
        staged = Path(folder) / args.output.name
        staged.write_text(output, encoding="utf-8")
        staged.replace(args.output)
    fields = [(case["simulationId"], i, field)
              for case in cases for i, field in enumerate(case["fields"], 1)]
    worst = max(fields, key=lambda row: abs(row[2]["rmsUmAt33"] / row[2]["rmsUm"] - 1)
                if row[2]["rmsUm"] else 0.0)
    key, index, field = worst
    rays = sum(f["attempted"] + f["attemptedAt33"] for _, _, f in fields)
    print(f"Published {len(cases)} configurations, {len(fields)} fields, {rays:,} pupil samples. "
          f"Largest relative RMS sampling difference: {key} F{index}, "
          f"{field['rmsUmAt33']:.5g} to {field['rmsUm']:.5g} µm.")


if __name__ == "__main__":
    main()
