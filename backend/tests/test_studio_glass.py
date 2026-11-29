"""Verify real catalog values, bounded lookups and application through a lens edit."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.studio_platform import create_platform
from fastapi.testclient import TestClient
from opticalglass import glassfactory


class StudioGlassTest(unittest.TestCase):
    def test_search_and_trace(self):
        with (
            tempfile.TemporaryDirectory() as workdir,
            TestClient(create_platform(Path(workdir))) as client,
        ):
            found = client.get(
                "/api/studio/glass", params={"catalog": "schott", "q": "nbk7"}
            ).json()
            selected = found["results"][0]
            self.assertEqual((selected["glass"], selected["catalog"]), ("N-BK7", "Schott"))
            self.assertAlmostEqual(selected["nd"], 1.51680, places=5)
            self.assertAlmostEqual(selected["vd"], 64.17, places=2)
            for name in found["catalogs"]:
                listed = client.get(
                    "/api/studio/glass", params={"catalog": name, "limit": 3}
                ).json()
                self.assertEqual(len(listed["results"]), 3)
                self.assertGreater(listed["total"], 3)
                for row in listed["results"]:
                    medium = glassfactory.create_glass(row["glass"], row["catalog"])
                    self.assertEqual(medium.name(), row["glass"])
            for params in [{"catalog": "unknown"}, {"q": "z" * 65}, {"limit": 51}]:
                self.assertEqual(client.get("/api/studio/glass", params=params).status_code, 422)

            created = client.post("/api/models/new", json={}).json()["model"]
            base = "/api/models/" + created["id"]
            # Change from an actual, distinct catalog glass to the selected candidate.
            previous = client.patch(
                base + "/surfaces/1", json={"glass": "N-SF11", "catalog": "Schott"}
            ).json()
            self.assertFalse(previous["errors"])
            efl_before = client.get(base + "/analysis/first-order").json()["values"]["efl"]
            updated = client.patch(
                base + "/surfaces/1",
                json={"glass": selected["glass"], "catalog": selected["catalog"]},
            ).json()
            self.assertFalse(updated["errors"])
            row = updated["model"]["surfaces"][1]
            self.assertEqual((row["glass"], row["catalog"]), ("N-BK7", "Schott"))
            efl_after = client.get(base + "/analysis/first-order").json()["values"]["efl"]
            self.assertGreater(abs(efl_before - efl_after), 1.0)
            self.assertTrue(client.get(base + "/layout").json()["rays"])
