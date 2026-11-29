import tempfile
import unittest
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.studio_platform import create_platform


class ThermalPreviewTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_platform(Path(folder.name))
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.store = self.app.state.store
        lens = self.store.package_root / "models" / "Sasian Triplet.roa"
        opened = self.client.post("/api/models/open", json={"path": str(lens)}).json()
        self.base = "/api/models/" + opened["model"]["id"]

    def test_sweep_and_consumer_share_the_physical_spot(self):
        before = self.client.get(self.base).json()["model"]
        field = 1
        response = self.client.post(self.base + "/analysis/thermal", json={"fieldIndex": field})
        self.assertEqual(response.status_code, 200, response.text[:240])
        preview = response.json()
        bundle = self.client.post(self.base + "/studio/export", json={
            "temperatureMode": "all", "acceptApproximateRadiometry": True
        }).json()
        nodes = {entry["temperature_c"]: entry["optics"] for entry in bundle["thermal"]["states"]}
        nodes[bundle["thermal"]["reference_temperature_c"]] = bundle
        self.assertEqual(preview["states"][preview["referenceIndex"]]["temperatureC"], 20)
        self.assertGreater(preview["pixelSizeUm"], 0)
        self.assertEqual(len(preview["provenance"]["materials"]), 2)
        center = preview["gridSize"] // 2
        for step in preview["states"]:
            t = step["temperatureC"]
            rt = nodes[t]["raytrace"]
            self.assertAlmostEqual(step["eflMm"], rt["effective_focal_length_m"] * 1000, places=8)
            p = np.asarray(step["psf"])
            self.assertEqual(p.shape, (65, 65))
            self.assertAlmostEqual(p.sum(), 1)
            self.assertTrue(np.all(p >= 0))
            w = rt["psf"]["wavelength_nm"].index(preview["wavelengthNm"])
            q = np.asarray(rt["psf"]["function"])[:, :, field, w]
            self.assertEqual(step["traced"], rt["admitted_pupil_rays"][field][w])
            source_pitch = rt["psf"]["sample_spacing_mm"][0] * 1000
            # Bilinear deposition exactly preserves the first moment at any physical pitch.
            for axis in (0, 1):
                preview_centroid = np.dot(p.sum(axis=axis), np.arange(65) - center) * preview["pixelSizeUm"]
                lut_centroid = np.dot(q.sum(axis=axis), np.arange(65) - center) * source_pitch
                self.assertAlmostEqual(preview_centroid, lut_centroid, places=8)
            yy, xx = np.indices(p.shape)
            spread = (p * ((xx - (p * xx).sum())**2 + (yy - (p * yy).sum())**2)).sum()
            variance = spread * preview["pixelSizeUm"]**2 - step["spotRmsUm"]**2
            self.assertGreaterEqual(variance, -1e-9)
            self.assertLessEqual(variance, 0.5 * preview["pixelSizeUm"]**2 + 1e-9)
        first, _, last = preview["states"]
        self.assertFalse(np.allclose(first["psf"], last["psf"]))
        self.assertGreater(first["focusOffsetUm"], 0)
        self.assertLess(last["focusOffsetUm"], 0)
        self.assertEqual(before, self.client.get(self.base).json()["model"])
        for invalid in ({"fieldIndex": 99}, {"wavelengthIndex": 99},
                        {"thermal": {"temperaturesC": [-40, 20, 60]}}):
            self.assertEqual(self.client.post(self.base + "/analysis/thermal", json=invalid).status_code, 422)

    def test_saved_conditions_round_trip_and_drive_wave_analysis(self):
        self.client.post(self.base + "/draft", json={"workbench": {"studioName": "Thermal lens"}})
        saved = self.client.patch(self.base + "/studio/thermal-settings", json={
            "temperaturesC": [40, -10, 20], "mountCtePpmPerK": 9.1, "sensorMount": "fixed-gap",
        })
        self.assertEqual(saved.status_code, 200, saved.text[:120])
        data = saved.json()
        conditions = data["thermal"]
        self.assertEqual(conditions["temperaturesC"], [-10, 20, 40])
        native = self.client.get(self.base + "/studio/native")
        saved_model = self.client.post(self.base + "/studio/project", json={"name": "Thermal lens"}).json()
        for source in (
            self.client.post("/api/models/drafts/restore", json={"path": data["draft"]["path"]}),
            self.client.post("/api/studio/import", files={"file": ("lens.roa", native.content)}),
            self.client.post("/api/models/open", json={"path": saved_model["model"]["filename"]}),
        ):
            self.assertEqual(source.status_code, 200, source.text[:200])
            self.assertEqual(source.json()["workbench"]["thermal"], conditions)
            self.assertEqual(source.json()["workbench"]["studioName"], "Thermal lens")
        preview = self.client.post(self.base + "/analysis/thermal", json={}).json()
        self.assertEqual([s["temperatureC"] for s in preview["states"]], [-10, 20, 40])
        route = self.base + "/analysis/diffraction"
        native_wave = self.client.post(route, json={}).json()
        ref = self.client.post(route, json={"temperatureC": 20}).json()
        hot = self.client.post(route, json={"temperatureC": 40}).json()
        np.testing.assert_array_equal(ref["psf"], native_wave["psf"])
        self.assertFalse(np.allclose(hot["psf"], ref["psf"]))
        self.assertEqual(hot["temperatureC"], 40)
        self.assertEqual(hot["thermalProvenance"]["sensorMount"], "fixed-gap")
        self.assertEqual(self.client.post(route, json={"temperatureC": 41}).status_code, 422)
        invalid = self.client.patch(self.base + "/studio/thermal-settings", json={"temperaturesC": [-400,20]})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(self.client.get(self.base).json()["workbench"]["thermal"], conditions)

    def test_native_temperature_on_first_open(self):
        session = self.store.sessions[self.base.rsplit("/", 1)[-1]]
        session.opt_model.system_spec.temperature = 25.0
        native = self.client.get(self.base + "/studio/native")
        opened = self.client.post("/api/studio/import", files={"file": ("25C.roa", native.content)}).json()
        self.assertEqual(opened["model"]["system"]["temperatureC"], 25)
        url = "/api/models/" + opened["model"]["id"] + "/analysis/thermal"
        preview = self.client.post(url, json={}).json()
        self.assertEqual(preview["referenceTemperatureC"], 25)
        self.assertEqual([s["temperatureC"] for s in preview["states"]], [-20, 25, 60])
