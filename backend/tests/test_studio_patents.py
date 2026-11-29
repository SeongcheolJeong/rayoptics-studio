"""Packaged catalog lookup, original prescription rows, and editable import."""

import tempfile
import unittest

from patent_assets import DATA, HAS_DB, DB_REASON
from pathlib import Path

from app.studio_platform import create_platform
from fastapi.testclient import TestClient


@unittest.skipUnless(HAS_DB, DB_REASON)
class StudioPatentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.client = TestClient(create_platform(Path(temp.name), data_dir=DATA))
        self.base = "/api/studio/patents"

    def test_search_has_bounded_paging_and_distinguishes_evidence(self):
        summary = self.client.get(self.base, params={"q": "p0248:wide-angle"}).json()
        self.assertEqual([r["id"] for r in summary["items"]], ["p0248"])
        self.assertEqual(summary["summary"]["prescriptions"], 430)
        self.assertEqual(summary["summary"]["configurations"], 822)
        self.assertEqual(summary["summary"]["validatedConfigurations"], 610)
        for status in ("reference", "openable", "validated"):
            result = self.client.get(self.base, params={"status": status, "limit": 2})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(len(result.json()["items"]), 2)
            if status == "reference":
                self.assertTrue(
                    all(r["validatedConfigurations"] == 0 for r in result.json()["items"])
                )
            if status == "openable":
                self.assertTrue(
                    all(r["openableConfigurations"] > 0 for r in result.json()["items"])
                )
        self.assertEqual(self.client.get(self.base, params={"q": "%_' OR 1=1"}).json()["total"], 0)
        self.assertEqual(self.client.get(self.base, params={"limit": 101}).status_code, 422)

    def test_public_document_provenance_and_model_example_identity(self):
        ep = self.client.get(self.base + "/pub-EP1357414A1").json()
        self.assertEqual(ep["configurationCount"], 0)
        self.assertIn("epo-document", [r["sourceKind"] for r in ep["sources"]])
        corrected = self.client.get(self.base + "/pub-US583336").json()
        self.assertTrue(
            any(s.get("fileName") == "US00583336-2-scaled.zmx" for s in corrected["sources"])
        )
        self.assertEqual(self.client.get(self.base + "/pub-US005833362").status_code, 404)

    def test_formatted_publications_and_korean_company_queries(self):
        def results(q):
            result = self.client.get(self.base, params={"q": q, "limit": 2}).json()
            return result["total"], [row["id"] for row in result["items"]]

        for query, equivalent in (
            ("캐논 US 2020/0174235 A1", "Canon US20200174235A1"),
            ("US 10,310,255 B2 캐논", "US10310255B2 Canon"),
            ("JP2015-114366", "JP2015114366"),
            ("니콘 zoom", "Nikon zoom"),
            ("소니", "Sony"),
            ("삼성", "Samsung"),
            ("LG이노텍", "LG Innotek"),
            ("캐논 p0248:wide-angle", "Canon p0248:wide-angle"),
        ):
            with self.subTest(query=query):
                expected = results(equivalent)
                self.assertGreater(expected[0], 0)
                self.assertEqual(results(query), expected)

    def test_historical_geometric_asset_and_corrected_source_table(self):
        data = self.client.get(self.base + "/p0248").json()
        shape = next(c for c in data["configurations"] if c["id"] == "p0248:wide-angle")
        self.assertTrue(shape["canOpen"])
        self.assertAlmostEqual(shape["fNumber"], 4.12)
        v2 = next(a for a in shape["previousAnalysis"]["psfAssets"] if a["contractValidated"])
        self.assertEqual(v2["archivedTrace"]["wavelengthsNm"], [450, 550, 650])
        self.assertEqual(len(v2["archivedTrace"]["chiefRayAngleDeg"]), 5)
        self.assertFalse(v2["imageQualityValidated"])
        self.assertEqual(
            self.client.get(self.base + "/p0192").json()["exampleLabel"], "Numerical Embodiment 2"
        )
        rows = self.client.get(
            self.base + "/p0192/configurations/p0192:intermediate/surfaces"
        ).json()
        self.assertEqual(len(rows["surfaces"]), 48)
        self.assertAlmostEqual(rows["surfaces"][0]["effectiveDiameterMm"], 130.169)
        self.assertAlmostEqual(rows["surfaces"][0]["sourceEffectiveDiameterMm"], 0.5373)
        self.assertTrue(rows["surfaces"][0]["raw"]["raw_surface"])

    def test_opens_only_requested_config_and_surface_data_remain_inspectable(self):
        def open_config(item, config):
            return self.client.post(
                self.base + "/" + item + "/open", json={"configurationId": config}
            )

        result = open_config("p0248", "p0248:wide-angle")
        self.assertEqual(result.status_code, 200, result.content[:220])
        self.assertEqual(
            result.json()["workbench"]["lensPatent"]["simulationId"], "p0248:wide-angle"
        )
        self.assertEqual(open_config("p0014", "p0248:wide-angle").status_code, 404)
        # Projector prescriptions remain inspectable references.
        self.assertEqual(open_config("p0282", "p0282:base").status_code, 422)
        blocked = self.client.get(self.base + "/p0282/configurations/p0282:base/surfaces")
        self.assertEqual(blocked.status_code, 200)
        self.assertGreater(len(blocked.json()["surfaces"]), 1)
