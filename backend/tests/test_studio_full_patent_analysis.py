import io
import json
import tempfile
import unittest

from patent_assets import DATA, HAS_RESULTS, RESULT_REASON
import zipfile
from pathlib import Path

from app.studio_platform import create_platform
from fastapi.testclient import TestClient


@unittest.skipUnless(HAS_RESULTS, RESULT_REASON)
class FullPatentAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.api = TestClient(create_platform(Path(temp.name), data_dir=DATA))

    def test_complete_export_and_coverage(self):
        prefix = "/api/studio/patents/analysis"
        summary = self.api.get(prefix + "/summary").json()
        response = self.api.get(prefix + "/download")
        self.assertEqual(
            response.status_code, 200, response.text[:120] if response.status_code != 200 else ""
        )
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(json.loads(archive.read("summary.json")), summary)
            records = json.loads(archive.read("records.json"))
            self.assertEqual(sum(summary["recordCoverage"].values()), len(records))
            self.assertEqual(len({r["id"] for r in records}), 1769)
            self.assertEqual(len({r["publicationNumber"] for r in records}), 1403)
            source = json.loads(archive.read("patent_source_analysis.json"))["sources"]
            docs = json.loads(archive.read("patent_documents.json"))["documents"]
            self.assertEqual(len(source), 1478)
            self.assertEqual(len(docs), 137)
            self.assertEqual(
                {r["sourceUrl"] for r in source + docs},
                {u for r in records for u in r["sourceUrls"]},
            )
            wave = json.loads(archive.read("patent_diffraction.json"))["cases"]
            self.assertEqual(sum(f["status"] == "computed" for w in wave for f in w["fields"]), 100)
            for w in wave:
                for f in w["fields"]:
                    if f["status"] != "computed":
                        self.assertTrue(f["reason"])
                        self.assertIsNone(f.get("mtf50XlpMm"))

    def test_supplemental_publication_and_human_report(self):
        prefix = "/api/studio/patents/analysis"
        archives = self.api.get(prefix + "/archives").json()
        self.assertEqual(
            [p["publicationNumber"] for p in archives["supplementalPublications"]], ["CN101923208B"]
        )
        self.assertEqual(len(archives["supplementalPublications"][0]["configurations"]), 14)
        report = self.api.get(prefix + "/report")
        self.assertEqual(report.status_code, 200)
        self.assertIn("text/html", report.headers["content-type"])
        self.assertIn("CN101923208B", report.text)
        with zipfile.ZipFile(io.BytesIO(self.api.get(prefix + "/download").content)) as f:
            self.assertEqual(f.read("report.html"), report.content)
            self.assertEqual(json.loads(f.read("patent_legacy_audit.json")), archives)

    def test_evidence_filters(self):
        base = "/api/studio/patents"
        summary = self.api.get(base + "/analysis/summary").json()
        counts = summary["recordCoverage"]
        blocked = self.api.get(base, params={"status": "blocked", "limit": 1}).json()
        self.assertEqual(
            blocked["total"],
            sum(
                counts[k]
                for k in (
                    "native_blocked",
                    "no_named_configuration",
                    "publication_source_review_only",
                )
            ),
        )
        for status, result_key in (
            ("mismatch", "paraxialAnalysis"),
            ("unresolved", "diffractionAnalysis"),
        ):
            listing = self.api.get(base, params={"status": status, "limit": 1}).json()
            self.assertGreater(listing["total"], 0)
            detail = self.api.get(base + "/" + listing["items"][0]["id"]).json()
            analyses = [c[result_key] for c in detail["configurations"] if c.get(result_key)]
            if status == "mismatch":
                self.assertTrue(any(a["status"] == "mismatch" for a in analyses))
            else:
                self.assertTrue(
                    any(f["status"] == "unresolved" for a in analyses for f in a["fields"])
                )

    def test_detail_joins_by_configuration_and_exact_file(self):
        d = self.api.get("/api/studio/patents/p0248").json()
        self.assertTrue(
            all(c["paraxialAnalysis"]["simulationId"] == c["id"] for c in d["configurations"])
        )
        wide = next(c for c in d["configurations"] if c["id"].endswith(":wide-angle"))
        self.assertEqual(wide["diffractionAnalysis"]["simulationId"], wide["id"])
        self.assertAlmostEqual(
            wide["diffractionAnalysis"]["fields"][0]["ee80RadiusUm"], 3.259, places=2
        )
        d = self.api.get("/api/studio/patents/pub-EP1357414A1").json()
        doc = next(s for s in d["sources"] if "documentAnalysis" in s)
        self.assertEqual(doc["sourceSha256"], doc["documentAnalysis"]["sourceSha256"])
        self.assertAlmostEqual(
            doc["documentAnalysis"]["specifications"][0]["equivalentEntrancePupilMm"], 3.330 / 2.88
        )
        ref = self.api.get("/api/studio/patents/pub-CH314381").json()["sources"][0]
        self.assertEqual(ref["sourceUrl"], ref["opticalAnalysis"]["sourceUrl"])
        self.assertEqual(len(ref["opticalAnalysis"]["sourceSha256"]), 64)
