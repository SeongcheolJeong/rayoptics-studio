"""Build the optional Studio 1.3.1 archives from local Studio 1.3.0 release products.

Example: python tools/package_studio_data.py --source-release /path/to/1.3.0/release
Requires Python 3.11+ and rayoptics==0.9.8. The published byte-for-byte build used
CPython 3.12.13, SQLite 3.52.0 and zlib 1.3.1. Reads only the local release inputs
and the installed RayOptics distribution.
"""

import argparse
import base64
import hashlib
import io
import json
import re
import sqlite3
import struct
import tempfile
import zlib
from dataclasses import dataclass
from importlib import metadata
from itertools import zip_longest
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

VERSION = "1.3.1"
APP = Path(__file__).resolve().parents[1]
STUDIO = "RayOptics-Studio-1.3.0-source.zip"
TABLES = "Patent-Lens-Full-Analysis.zip"
EXAMPLE = "Sasian-Triplet-focus20.zip"
SOURCE_HASH = {
    STUDIO: "d9632a57184f5fdaf5680de42fcd66e452d960506f9d44428ef22d77d151b1ec",
    TABLES: "ac317312e6d1d498f95b7d0cc1c9cc43caf531c846c1197de2b8393970f1c041",
    EXAMPLE: "a5f78653588eff86490ddadf1d38ec073c55d4d13dbefc0f915448e1fe4b3f5f",
}
ORIGINAL_DB = "f7a5c601d1967c9dc0f6bc660692c550bb20fa3b18aaf3f518a14f40b06a4b83"
FOCUS = "examples/sasian-triplet/focus20/"
STOCK = "examples/sasian-triplet/original/"
FOCUS_SOURCE = "Sasian-Triplet-focus20/"
PUPIL = "Sasian-Triplet-focus20.pupil.diffraction.optics.json"
PUPIL_REPORT = "Sasian-Triplet-focus20-pupil-diagnostics.json"
ZOOM_REPORT = "Patent-lens-comparison.html"
STOCK_DIFFRACTION = "Sasian-Triplet-thermal.diffraction.optics.json"
STOCK_GEOMETRIC = "Sasian-Triplet-thermal.geometric.optics.json"
LOOSE_INPUTS = {
    ZOOM_REPORT: "9b6632629a4ea102433d85dc68da2b980a7316035094497deec884f98d42ab43",
    PUPIL: "c5efb5a6c3881cfe61c31cb4db4bf5c9e665ac83afab4194c6055a3692f6b000",
    PUPIL_REPORT: "a11e1edd048d6d87304805960731a17e7fd13c34ff159c7ec8c35b62b0371a09",
    STOCK_DIFFRACTION: "f495fc25e7f9414e70a33f87d5504fa200ba1928c22582c5e0bbaf981c6662b3",
    STOCK_GEOMETRIC: "15b4010536f1668a8cb2f311f3152917e1ee3ab99143a41fa646943ce1d49ee2",
}
PRIVACY = (
    "Rebased reviewed_gap_source.variables_csv on exports/ in 90 configuration surface records. "
    "All other logical SQLite content matches the original analysis input. "
    "The JSON and tables under patent analysis retain historical input and evidence fingerprints."
)
# Match private workstation paths, embedded credentials and local session/export identifiers.
PRIVATE = re.compile(
    rb"(?i)(?:/(?:Users|home|private|tmp|var/folders)/|[A-Z]:\\+Users\\+|file://|"
    rb"~/(?:Documents|\.rayoptics-studio)/|https?://(?:localhost|127\.0\.0\.1)|"
    rb"https?://[^/@\s\]\x22]+:[^/@\s\]\x22]+@|"
    rb"\b(?:sourceSessionId|studioProjectPath)\b|gh[pousr]_[A-Za-z0-9]{25,}|"
    rb"sk-[A-Za-z0-9_-]{25,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16})"
)
CANONICAL = (
    "patent_case_studies.json",
    "patent_diffraction.json",
    "patent_documents.json",
    "patent_legacy_audit.json",
    "patent_paraxial.json",
    "patent_source_analysis.json",
    "patent_report.html",
)
TABLE_FILES = (
    "summary.json",
    "records.json",
    "records.csv",
    "native_configurations.csv",
    "native_geometric_fields.csv",
    "source_configurations.csv",
    "source_geometric_fields.csv",
    "official_specifications.csv",
    "diffraction_fields.csv",
    "README.txt",
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def public_text(data, name):
    require(not PRIVATE.search(data), f"Private metadata in {name}")


def check_png(data):
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "Invalid PNG header")
    offset = 8
    while offset < len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        body = data[offset + 8 : offset + 8 + length]
        offset += length + 12
        require(kind in (b"IHDR", b"IDAT", b"IEND", b"pHYs", b"tEXt"), "Unexpected PNG metadata")
        if kind == b"tEXt":
            public_text(body, "PNG text")
    require(offset == len(data), "Invalid PNG chunks")


def check_output(name, data):
    if name.endswith(".png"):
        check_png(data)
    elif name.endswith((".roa", ".json", ".csv", ".html", ".md", ".py", ".txt")):
        if name.endswith(".html"):

            def screen_image(match):
                check_png(base64.b64decode(match[1], validate=True))
                return b""

            data = re.sub(rb"data:image/png;base64,([a-zA-Z0-9+/=]+)", screen_image, data)
        public_text(data, name)


@dataclass
class Asset:
    data: bytes
    source: str
    source_sha: str
    change: str = ""

    def manifest_row(self, path):
        row = dict(
            path=path,
            bytes=len(self.data),
            sha256=digest(self.data),
            source=self.source,
            sourceSha256=self.source_sha,
        )
        if self.change:
            row["transformation"] = self.change
        return row


def asset(data, source, *, original=None, change=""):
    return Asset(data, source, digest(data if original is None else original), change)


def member(archive, name):
    return asset(archive.read(name), f"{Path(archive.filename).name}!{name}")


def scrub_surfaces(blob):
    """Return a logical copy with only the enclosing home/collection prefix removed."""
    rows = json.loads(zlib.decompress(blob))
    n = 0
    for row in rows:
        raw = row.get("raw_json")
        if not raw or "/Users/" not in raw:
            continue
        reviewed = json.loads(raw)["reviewed_gap_source"]
        old = reviewed["variables_csv"]
        path = Path(old)
        require(
            path.parts[:2] == ("/", "Users") and path.name == "variable_distances.csv",
            "Unexpected source metadata in surfaces",
        )
        relative = Path(*path.parts[path.parts.index("exports") :]).as_posix()
        require(raw.count(old) == 1, "Ambiguous source path")
        rewritten = raw.replace(old, relative)
        reviewed["variables_csv"] = relative
        expected = json.loads(raw)
        expected["reviewed_gap_source"] = reviewed
        require(json.loads(rewritten) == expected, "A value other than source path changed")
        row["raw_json"] = rewritten
        n += 1
    return rows, n


def check_catalog(original, public):
    """Compare every column and deeply check each changed compressed surface table."""
    counts = {}
    require(public.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity")
    schema = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
    require(
        original.execute(schema).fetchall() == public.execute(schema).fetchall(), "SQLite schema"
    )
    for (name,) in original.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ):
        query = f'SELECT * FROM "{name}" ORDER BY rowid'
        columns = [x[1] for x in public.execute(f'PRAGMA table_info("{name}")')]
        n = 0
        for a, b in zip_longest(original.execute(query), public.execute(query)):
            require(a is not None and b is not None, f"{name} row count mismatch")
            for col, old, new in zip(columns, a, b, strict=True):
                if new != old:
                    require((name, col) == ("configurations", "surfaces"), f"Changed {name}.{col}")
                    expected, changes = scrub_surfaces(old)
                    require(
                        changes and expected == json.loads(zlib.decompress(new)),
                        "Optical data changed",
                    )
                if isinstance(new, bytes):
                    public_text(zlib.decompress(new), f"{name}.{col}")
                elif isinstance(new, str):
                    public_text(new.encode(), f"{name}.{col}")
            n += 1
        counts[name] = n
    return counts


def publishable_db(data, folder):
    require(digest(data) == ORIGINAL_DB, "Unrecognized 1.3.0 database")
    original_path = folder / "original.sqlite3"
    public_path = folder / "public.sqlite3"
    original_path.write_bytes(data)
    public_path.write_bytes(data)
    with sqlite3.connect(original_path) as original, sqlite3.connect(public_path) as public:
        public.execute("PRAGMA secure_delete=ON")
        changes = 0
        for key, blob in original.execute("SELECT id,surfaces FROM configurations ORDER BY id"):
            normalized, updates = scrub_surfaces(blob)
            if updates:
                restored = json.dumps(
                    normalized, separators=(",", ":"), ensure_ascii=False, sort_keys=True
                )
                public.execute(
                    "UPDATE configurations SET surfaces=? WHERE id=?",
                    (zlib.compress(restored.encode(), 6), key),
                )
                changes += updates
        require(changes == 90, "Unexpected count of edited source-path references")
        public.commit()
        public.execute("VACUUM")
        require(public.execute("PRAGMA freelist_count").fetchone() == (0,), "SQLite residual pages")
        counts = check_catalog(original, public)
        src_meta = dict(public.execute("SELECT key,value FROM meta"))
    return public_path.read_bytes(), {
        "schemaVersion": src_meta["schemaVersion"],
        "sourceVersion": src_meta["sourceVersion"],
        "upstreamFingerprints": json.loads(src_meta["sourceFingerprints"]),
        "tableRows": counts,
        "relativizedSourcePaths": changes,
    }


def focus_assets(release, archive):
    files = {}
    corrected = "Sasian-Triplet-focus20.roa"
    for name in (
        corrected,
        "diffraction-psf-comparison.png",
        "camerae2e-thermal-target.png",
        "camerae2e-thermal-target.npz",
        "render_camerae2e_target.py",
    ):
        files[FOCUS + name] = member(archive, FOCUS_SOURCE + name)
    for name in (PUPIL, PUPIL_REPORT):
        files[FOCUS + name] = asset((release / name).read_bytes(), name)
    pupil = files[FOCUS + PUPIL]
    report = json.loads(files[FOCUS + PUPIL_REPORT].data)
    require(
        digest(pupil.data) == report["export_sha256"]
        and digest(files[FOCUS + corrected].data) == report["prescription_sha256"],
        "Pupil provenance",
    )
    require(
        report["all_psf_pixels_equal_previous"]
        and report["camerae2e_frames_equal_previous"]
        and report["psf_kernels_compared"] == 18,
        "Pupil equivalence",
    )
    with ZipFile(io.BytesIO(files[FOCUS + "camerae2e-thermal-target.npz"].data)) as arrays:
        expected = {name + ".npy" for name in report["camerae2e_archive_arrays_compared"]}
        require(set(arrays.namelist()) == expected and len(expected) == 7, "NPZ contents")

    check_name = "camerae2e-thermal-target-checks.json"
    old_checks = member(archive, FOCUS_SOURCE + check_name)
    checks = json.loads(old_checks.data)
    require(
        report["previous_export_sha256"] == checks["lut_sha256"]
        and digest(files[FOCUS + "render_camerae2e_target.py"].data) == checks["builder_sha256"],
        "CameraE2E prior checks",
    )
    checks.update(lut_filename=PUPIL, lut_sha256=report["export_sha256"])
    new_checks = (json.dumps(checks, indent=2, allow_nan=False) + "\n").encode()
    # Independent rerun with the pupil-aware LUT produced identical images and numerical arrays.
    # Pin its check file to guard against inadvertently rebasing unrelated execution evidence.
    require(
        digest(new_checks) == "37e442e87454c385a7fab624b494422d14de6e0a2790cd0ff404f963f6a5c0be",
        "CameraE2E checks do not match the independently rerun pupil-aware case",
    )
    files[FOCUS + check_name] = asset(
        new_checks,
        old_checks.source,
        original=old_checks.data,
        change="Updated LUT filename and SHA. Byte-matches a fresh CameraE2E rerun.",
    )

    focus_name = "focus-verification.json"
    old_focus = member(archive, FOCUS_SOURCE + focus_name)
    focus = json.loads(old_focus.data)
    require(
        focus["diffractionExport"]["sha256"] == report["previous_export_sha256"]
        and focus["correctedNativeSHA256"] == report["prescription_sha256"],
        "Focus verification hashes",
    )
    for key in ("sourceSessionId", "studioProjectPath", "studioProjectName", "sourceDraftSnapshot"):
        del focus[key]
    focus["distributedDiffractionExport"] = {
        "filename": PUPIL,
        "sha256": report["export_sha256"],
        "pupilDiagnostics": PUPIL_REPORT,
        "cameraE2eChecks": check_name,
        "relationship": "The earlier diffractionExport records the original focus verification. "
        "Its 18 PSFs are pixel-identical to the distributed pupil-aware export.",
    }
    files[FOCUS + focus_name] = asset(
        encoded(focus),
        old_focus.source,
        original=old_focus.data,
        change="Removed private selectors and linked the equivalent pupil export.",
    )
    return files


def examples(release, archive):
    result = focus_assets(release, archive)
    dist = metadata.distribution("rayoptics")
    require(
        dist.version == "0.9.8", "Install rayoptics==0.9.8 for the example prescription and license"
    )
    stock_model = "rayoptics/models/Sasian Triplet.roa"
    for name, path, sha in [
        (
            STOCK + "Sasian-Triplet.roa",
            stock_model,
            "09344c2e92b8f00d7805a4fc880968c332d8ef2f758809cbdfeb26b62214821d",
        ),
        (
            "examples/sasian-triplet/RayOptics-LICENSE.txt",
            "rayoptics-0.9.8.dist-info/licenses/LICENSE",
            "34ca8ce9757b2d56d399900989585a53bf946628f30dd24d668828a3ba87eab5",
        ),
    ]:
        data = Path(dist.locate_file(path)).read_bytes()
        require(digest(data) == sha, f"Upstream RayOptics 0.9.8 artifact {path}")
        result[name] = asset(data, "rayoptics 0.9.8 distribution!" + path)
    for name in (STOCK_GEOMETRIC, STOCK_DIFFRACTION):
        result[STOCK + name] = asset((release / name).read_bytes(), name)
    guide = """# Sasian Triplet thermal imaging

The original/ folder contains the RayOptics 0.9.8 Sasian Triplet (about 50 mm EFL)
and geometric and diffraction CameraE2E export examples. The modified focus20/ prescription
(about 65 mm EFL) was refocused at 20 °C. The RayOptics BSD 3-Clause notice is included.

## Focus-corrected system

Open focus20/Sasian-Triplet-focus20.roa in Studio to inspect its surfaces and sensor spacing.
The comparison figure and pupil-aware LUT cover −20, 20 and 60 °C, 0° and 20° object fields,
and 486.1327, 587.5618 and 656.2725 nm. The 18 PSFs share a 333 × 333 grid of 1.011017 µm pixels.
The focus verification contains the before/after measurements and a fingerprint of the historical
input. The distributed file holds the corrected prescription. Pupil diagnostics identify the
equivalence between the original focus export and the current pupil-aware export.

## Reproduce the optical images

From focus20/, run the following in a CameraE2E Python environment with the thermal LUT consumer.

    python render_camerae2e_target.py *.pupil.diffraction.optics.json --output rerun

The target is collimated. All temperatures use 4 µm image sampling and the same 10 ms exposure.
The PNG shows a registered thermal comparison, the NPZ holds spectral optical exposures and
geometry-only controls, and camerae2e-thermal-target-checks.json records the LUT hash, render
conditions, contrast and image differences. Spectral transmittance and relative illumination
are set to unity. These images represent modeled optical irradiance integrated over the exposure.
"""
    result["examples/sasian-triplet/README.md"] = asset(
        guide.encode(), "tools/package_studio_data.py!example guide"
    )
    return result


def result_files(release, studio, tables, example):
    files = {
        name: member(studio, "RayOptics-Studio/backend/app/data/" + name) for name in CANONICAL
    }
    for name in TABLE_FILES:
        files["tables/" + name] = member(tables, name)
    require(
        json.loads(files["tables/summary.json"].data)["catalogSha256"] == ORIGINAL_DB,
        "Human tables are not for the canonical 1.3.0 catalog",
    )
    for name in CANONICAL:
        if name.endswith(".json"):
            require(
                json.loads(tables.read(name)) == json.loads(files[name].data),
                f"Table source disagrees on {name}",
            )
    require(
        tables.read("report.html") == files["patent_report.html"].data, "Report variants disagree"
    )
    auxiliary = ZOOM_REPORT
    original = (release / auxiliary).read_bytes()
    old_link = (
        '<a href="http://127.0.0.1:8766/#patents?status=measured">Studio에서 추적 사례 열기</a>'
    ).encode()
    new_link = '<a href="../patent_report.html">특허 렌즈 전체 분석 보기</a>'.encode()
    require(original.count(old_link) == 1, "Unexpected earlier case report link")
    comparison, links = re.subn(
        rb"<a href='http://127[.]0[.]0[.]1:8766/[^']*'>(p[0-9]{4}:[\w-]+)</a>",
        rb"\1",
        original.replace(old_link, new_link),
    )
    require(links == 8, "Unexpected count of historical Studio configuration links")
    files["reports/patent-zoom-comparison.html"] = asset(
        comparison,
        auxiliary,
        original=original,
        change="Replaced local Studio links with the full report and configuration labels.",
    )
    files.update(examples(release, example))
    files["examples/sasian-triplet/Studio-LICENSE.txt"] = member(studio, "RayOptics-Studio/LICENSE")
    return files


def write_package(folder, kind, files, catalog_sha, evidence):
    manifest_name = kind + "-manifest.json"
    manifest = {
        "schemaVersion": 1,
        "version": VERSION,
        "kind": kind,
        "catalogSha256": catalog_sha,
        "sourceCatalogSha256": ORIGINAL_DB,
        "catalogTransformation": PRIVACY,
        "catalog": evidence,
        "sourceArchives": {
            name: sha for name, sha in SOURCE_HASH.items() if kind != "db" or name == STUDIO
        },
        "provenance": (
            "Normalized patent catalog with source-publication URLs and model evidence. "
            "The source catalog and third-party references retain their original provenance."
            if kind == "db"
            else "Root JSON/HTML are identical to Studio 1.3.0. tables/ contains "
            "historical human tables for sourceCatalogSha256. Optical model predictions "
            "use the documented material, pupil and radiometry assumptions. "
            "The RayOptics notice applies to the stock and modified Sasian Triplet."
        ),
        "files": [entry.manifest_row(path) for path, entry in sorted(files.items())],
    }
    path = folder / f"rayoptics-studio-{kind}-{VERSION}.zip"
    members = {name: result.data for name, result in files.items()}
    members[manifest_name] = encoded(manifest)
    with ZipFile(path, "w") as archive:
        for name, data in sorted(members.items()):
            check_output(name, data)
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(path) as archive:
        require(
            len(archive.infolist()) == len(members) and not archive.testzip(),
            "Failed package integrity",
        )
        for row in manifest["files"]:
            require(digest(archive.read(row["path"])) == row["sha256"], "Archived SHA mismatch")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-release", type=Path, required=True, help="Local 1.3.0 release directory."
    )
    parser.add_argument("--output", type=Path, default=APP / "release")
    args = parser.parse_args()
    release = args.source_release
    args.output.mkdir(parents=True, exist_ok=True)
    for name, sha in (SOURCE_HASH | LOOSE_INPUTS).items():
        require(
            digest((release / name).read_bytes()) == sha, f"Unexpected source release file {name}"
        )
    with (
        tempfile.TemporaryDirectory(dir=args.output) as tmp,
        ZipFile(release / STUDIO) as studio,
        ZipFile(release / TABLES) as tables,
        ZipFile(release / EXAMPLE) as example,
    ):
        folder = Path(tmp)
        old = member(studio, "RayOptics-Studio/backend/app/data/patents.sqlite3")
        with tempfile.TemporaryDirectory() as private_tmp:
            clean, evidence = publishable_db(old.data, Path(private_tmp))
        clean_sha = digest(clean)
        published = asset(clean, old.source, original=old.data, change=PRIVACY)
        db = write_package(folder, "db", {"patents.sqlite3": published}, clean_sha, evidence)
        results = write_package(
            folder, "results", result_files(release, studio, tables, example), clean_sha, evidence
        )
        for path in (db, results):
            final = path.replace(args.output / path.name)
            print(f"{digest(final.read_bytes())}  {final.name} ({final.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
