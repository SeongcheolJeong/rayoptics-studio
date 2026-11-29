"""Run with python -m unittest discover -s tests from this backend directory."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from app.schemas import NewModelRequest, SurfacePatchRequest, SystemPatchRequest
from app.service import RayOpticsStore
from app.studio_tools import studio_tools_router
from fastapi import FastAPI
from fastapi.testclient import TestClient


class StudioToolsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = RayOpticsStore(state_dir=Path(self.temp.name))
        self.original = self.store.new_model(NewModelRequest())
        self.model_id = self.original.model.id
        app = FastAPI()
        app.include_router(studio_tools_router(self.store))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.base = "/api/models/" + self.model_id + "/studio"

    def proposal(self):
        result = self.client.post(
            self.base + "/optimize", json={"objective": "spot", "maxEvaluations": 12}
        )
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertEqual(data["status"], "improved")
        self.assertEqual(len(data["history"]), 12)
        self.assertLess(data["after"]["spotRmsUm"], data["before"]["spotRmsUm"])
        self.assertLessEqual(abs(data["after"]["eflMm"] / data["before"]["eflMm"] - 1), 0.03)
        self.assertGreaterEqual(data["after"]["minThroughput"], data["before"]["minThroughput"])
        return {"proposalId": data["proposalId"]}

    def test_preview_apply_undo_and_replay(self):
        payload = self.proposal()
        self.assertEqual(self.store.response(self.model_id), self.original)
        result = self.client.post(self.base + "/apply", json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json()["canUndo"])
        self.assertEqual(self.client.post(self.base + "/apply", json=payload).status_code, 409)
        self.assertEqual(
            self.store.undo(self.model_id).model.surfaces, self.original.model.surfaces
        )

    def test_edited_proposal_is_stale(self):
        payload = self.proposal()
        edit = self.store.patch_surface(self.model_id, 1, SurfacePatchRequest(radius=56))
        self.assertEqual(self.client.post(self.base + "/apply", json=payload).status_code, 409)
        self.assertEqual(self.store.response(self.model_id), edit)

    def test_export_and_optical_image(self):
        self.assertEqual(self.client.post(self.base + "/export", json={}).status_code, 422)
        result = self.client.post(self.base + "/export", json={"acceptApproximateRadiometry": True})
        self.assertEqual(result.status_code, 200, result.text[:200])
        data = result.json()
        rt = data["raytrace"]
        kernels = np.asarray(rt["psf"]["function"])
        self.assertEqual(kernels.shape, (65, 65, 3, 3))
        np.testing.assert_allclose(kernels.sum(axis=(0, 1)), 1.0)
        self.assertTrue(np.all(np.diff(rt["geometry"]["function"], axis=0) > 0))
        self.assertEqual(rt["radiometry_status"], "unknown")
        self.assertFalse(rt["diffraction_included"])
        self.assertEqual(self.store.response(self.model_id), self.original)

        try:
            from pyisetcam.optics import (
                oi_compute,
                oi_create,
                rt_psf_interp,
                validate_raytrace_contract,
            )
            from pyisetcam.types import Scene
        except ModuleNotFoundError as exc:
            if exc.name == "pyisetcam":
                self.skipTest("Consumer round trip requires an optional CameraE2E checkout.")
            raise
        path = Path(self.temp.name) / "lens.optics.json"
        path.write_bytes(result.content)
        optical_image = oi_create("raytrace", path)
        validate_raytrace_contract(optical_image.fields["optics"])
        response = rt_psf_interp(optical_image, 0.0, 0.0, rt["reference_wavelength_nm"])
        self.assertAlmostEqual(float(response.sum()), 1.0)
        wave = np.asarray(rt["psf"]["wavelength_nm"])
        photons = np.ones((16, 16, len(wave))) * 1e11
        photons[7:9, 7:9, :] *= 10.0
        scene = Scene(
            fields={
                "wave": wave,
                "rows": 16,
                "cols": 16,
                "fov_deg": 3.0,
                "vfov_deg": 3.0,
                "distance_m": float(rt["object_distance_m"]),
            },
            data={"photons": photons},
        )
        output = oi_compute(optical_image, scene).data["photons"]
        self.assertEqual(output.shape[2], len(wave))
        self.assertTrue(np.isfinite(output).all())
        self.assertGreater(np.ptp(output), 0.0)

    def test_axis_only_export_is_rejected(self):
        edited = self.store.patch_system(
            self.model_id,
            SystemPatchRequest(fieldXValues=[0.0], fieldYValues=[0.0], fieldWeights=[1.0]),
        )
        self.assertFalse(edited.errors, edited.errors)
        result = self.client.post(self.base + "/export", json={"acceptApproximateRadiometry": True})
        self.assertEqual(result.status_code, 422)
        self.assertIn("off-axis", result.json()["detail"])


if __name__ == "__main__":
    unittest.main()
