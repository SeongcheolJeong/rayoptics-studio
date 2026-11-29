"""First-order sign/vertex conventions and the archived source repairs."""

import hashlib
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from patent_assets import DATA, HAS_RESULTS, RESULT_REASON
from app.studio_patent_results import get_analysis
spec = importlib.util.spec_from_file_location(
    "patent_paraxial", ROOT / "tools/analyze_patent_paraxial.py"
)
paraxial = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paraxial)


class PatentParaxialTest(unittest.TestCase):
    def test_signed_thick_lens_focal_lengths_exclude_sensor_translation(self):
        rows = [
            dict(n=1.5, r=50.0, gap=5.0, kind="surface", order=1),
            dict(n=1.0, r=-50.0, gap=40.0, kind="surface", order=2),
        ]
        result = paraxial.cardinal_points(rows)
        self.assertAlmostEqual(result["eflMm"], 3000 / 59)
        self.assertAlmostEqual(result["bflMm"], 2900 / 59)
        self.assertEqual(result["sourceImageGapMm"], 40)
        rows[-1]["gap"] = None
        self.assertEqual(paraxial.cardinal_points(rows)["eflMm"], result["eflMm"])

    def test_gap_symbols_never_become_numeric_spacing(self):
        row = {"thickness_mm": 5, "surface_order": 1}
        self.assertIsNone(paraxial._gap(row, {"thickness": "D5"}, 1.234, []))
        repairs = []
        self.assertEqual(
            paraxial._gap(
                row, {"thickness": ".20000", "raw_surface": "1 1.234 .20000"}, 1.234, repairs
            ),
            0.2,
        )
        self.assertEqual(repairs[0]["code"], "numeric_gap_from_exact_source_token")

    @unittest.skipUnless(HAS_RESULTS, RESULT_REASON)
    def test_packaged_coverage_and_primary_source_identity(self):
        data = json.loads((DATA / "patent_paraxial.json").read_text())
        library = get_analysis(DATA / "patents.sqlite3")
        with (DATA / "patents.sqlite3").open("rb") as handle:
            self.assertEqual(library.catalog_sha, hashlib.file_digest(handle, "sha256").hexdigest())
        self.assertIn(data["sourceCatalogSha256"], library.compatible_source_hashes)
        records = {r["simulationId"]: r for r in data["results"]}
        self.assertEqual(len(records), 822)
        self.assertEqual(sum(data["summary"]["statusCounts"].values()), len(records))
        self.assertTrue(all(r["issues"] for r in records.values() if r["status"] == "blocked"))
        native = [r["nativeCrossCheck"] for r in records.values() if "nativeCrossCheck" in r]
        self.assertEqual(len(native), 59)
        self.assertLess(max(abs(n["eflDifferenceMm"]) for n in native), 1e-7)
        changed = records["p0352:intermediate"]
        self.assertEqual(changed["archivedEflMm"], 1.0)
        self.assertEqual(changed["declaredEflMm"], 37.96)
        self.assertAlmostEqual(changed["eflMm"], 37.964, places=3)
        filtered = records["p0301:base"]
        self.assertTrue(
            any(x["code"] == "separate_explicit_ir_filter" for x in filtered["sourceRepairs"])
        )
        self.assertEqual(filtered["status"], "matched")
        self.assertEqual(records["p0279:wide"]["status"], "blocked")
