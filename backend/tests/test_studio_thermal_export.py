"""Check traced thermal LUTs, portable temperature identity and real CameraE2E readback."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from app.studio_platform import create_platform
from fastapi.testclient import TestClient


class ThermalExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = TestClient(create_platform(Path(self.tmp.name)))
        self.addCleanup(self.client.close)
        model = self.client.post("/api/models/new", json={}).json()["model"]
        self.base = "/api/models/" + model["id"]
        self.export = self.base + "/studio/export"

    def test_geometric_nodes_and_common_pitch(self):
        settings = dict(temperaturesC=[65, 20, -25], referenceTemperatureC=20)
        saved = self.client.patch(self.base + "/studio/thermal-settings", json=settings)
        self.assertEqual(saved.status_code, 200, saved.text[:240])
        data = self.client.post(
            self.export, json={"acceptApproximateRadiometry": True, "temperatureMode": "all"}
        )
        self.assertEqual(data.status_code, 200, data.text[:240])
        bundle = data.json()
        thermal = bundle["thermal"]
        self.assertEqual(thermal["temperatures_c"], [-25, 20, 65])
        by_temperature = {
            20.0: bundle,
            **{record["temperature_c"]: record["optics"] for record in thermal["states"]},
        }
        nominal = bundle["raytrace"]
        reference_kernel = np.array(nominal["psf"]["function"])
        for temperature, state in by_temperature.items():
            rt = state["raytrace"]
            psf = rt["psf"]
            kernels = np.array(psf["function"])
            self.assertEqual(rt["temperature_c"], temperature)
            self.assertEqual(kernels.shape, (65, 65, 3, 3))
            np.testing.assert_allclose(kernels.sum(axis=(0, 1)), 1.0, atol=1e-12)
            self.assertTrue((kernels >= 0).all())
            self.assertTrue(np.isfinite(kernels).all())
            self.assertTrue((np.diff(rt["geometry"]["function"], axis=0) > 0).all())
            np.testing.assert_equal(psf["sample_spacing_mm"], nominal["psf"]["sample_spacing_mm"])
            if temperature != 20:
                self.assertGreater(np.max(np.abs(reference_kernel - kernels)), 1e-8)
                self.assertNotEqual(
                    psf["field_height_mm"][-1], nominal["psf"]["field_height_mm"][-1]
                )
                self.assertNotEqual(state["focal_length_m"], bundle["focal_length_m"])
        requested = self.client.post(
            self.export, json={"acceptApproximateRadiometry": True, "temperatureMode": "nominal"}
        )
        self.assertEqual(requested.status_code, 200)
        self.assertNotIn("thermal", requested.json())
        self.assertEqual(requested.json()["raytrace"]["temperature_c"], 20)

        try:
            from pyisetcam.optics import oi_compute, oi_create, rt_psf_interp
            from pyisetcam.types import Scene
        except ModuleNotFoundError as exc:
            if exc.name == "pyisetcam":
                self.skipTest("Optional CameraE2E consumer required for readback.")
            raise
        path = Path(self.tmp.name) / "thermal.optics.json"
        path.write_bytes(data.content)
        wave = np.array(nominal["psf"]["wavelength_nm"])
        photons = np.ones((24, 24, len(wave))) * 1e11
        photons[11:13, 11:13, :] *= 10.0
        scene = Scene(
            fields=dict(
                wave=wave,
                rows=24,
                cols=24,
                fov_deg=4.0,
                vfov_deg=4.0,
                distance_m=float(nominal["object_distance_m"]),
            ),
            data=dict(photons=photons),
        )
        images = {}
        for temperature, state in by_temperature.items():
            oi = oi_create("raytrace", path, temperature_c=temperature)
            rt = oi.fields["optics"]["raytrace"]
            self.assertEqual(rt["temperature_c"], temperature)
            self.assertEqual(rt["available_temperatures_c"], [-25, 20, 65])
            self.assertNotIn("thermal", oi.fields["optics"])
            np.testing.assert_allclose(
                rt_psf_interp(oi, 0.0, 0.0, wave[1]),
                np.array(state["raytrace"]["psf"]["function"])[:, :, 0, 1],
            )
            img = oi_compute(oi, scene, crop=True).data["photons"]
            self.assertTrue(np.isfinite(img).all())
            images[temperature] = img
        self.assertFalse(np.allclose(images[-25], images[65]))
        self.assertEqual(
            oi_create("raytrace", path).fields["optics"]["raytrace"]["temperature_c"], 20
        )
        self.assertEqual(
            oi_create("raytrace", bundle, temperature_c=65).fields["optics"]["raytrace"][
                "temperature_c"
            ],
            65,
        )
        for t in (0, 200, float("nan"), True):
            with self.subTest(temperature=t), self.assertRaises(ValueError):
                oi_create("raytrace", path, temperature_c=t)
        damaged = json.loads(data.content)
        damaged["thermal"]["states"].pop()
        with self.assertRaisesRegex(ValueError, "missing"):
            oi_create("raytrace", damaged)

    def test_invalid_settings_and_legacy_export(self):
        old = self.client.post(self.export, json={"acceptApproximateRadiometry": True})
        self.assertEqual(old.status_code, 200)
        self.assertNotIn("thermal", old.json())
        for params in (
            {"temperatureMode": "blend"},
            {"thermal": {"temperaturesC": [10, 30]}},
            {"thermal": {"temperaturesC": [20, 20]}},
        ):
            with self.subTest(payload=params):
                self.assertEqual(
                    self.client.post(
                        self.export, json={"acceptApproximateRadiometry": True, **params}
                    ).status_code,
                    422,
                )

    def test_uncharacterized_glass_requires_nominal_or_material_data(self):
        updated = self.client.patch(
            self.base + "/surfaces/1", json={"glass": "S-BSL7", "catalog": "Ohara"}
        )
        self.assertFalse(updated.json()["errors"])
        request = {"acceptApproximateRadiometry": True, "temperatureMode": "all"}
        rejected = self.client.post(self.export, json=request)
        self.assertEqual(rejected.status_code, 422)
        self.assertIn(updated.json()["model"]["surfaces"][1]["glass"], rejected.json()["detail"])
        nominal = self.client.post(self.export, json={**request, "temperatureMode": "nominal"})
        self.assertEqual(nominal.status_code, 200)
        self.assertNotIn("thermal", nominal.json())

    def test_scalar_fft_multitemperature_camera_input(self):
        source = next(
            example["path"]
            for example in self.client.get("/api/examples").json()["examples"]
            if "Sasian Triplet" in example["label"]
        )
        model = self.client.post("/api/models/open", json={"path": source}).json()["model"]
        route = "/api/models/" + model["id"] + "/studio/export"
        result = self.client.post(
            route,
            json={
                "psfKind": "diffraction",
                "temperatureMode": "all",
                "acceptApproximateRadiometry": True,
            },
        )
        self.assertEqual(result.status_code, 200, result.content[:240])
        path = Path(self.tmp.name) / "triplet.diffraction.optics.json"
        path.write_bytes(result.content)
        bundle = result.json()
        states = {
            bundle["thermal"]["reference_temperature_c"]: bundle,
            **{record["temperature_c"]: record["optics"] for record in bundle["thermal"]["states"]},
        }
        self.assertEqual(sorted(states), [-20, 20, 60])
        pitch = bundle["raytrace"]["psf"]["sample_spacing_mm"]
        for state in states.values():
            trace = state["raytrace"]
            self.assertEqual(trace["psf_kind"], "diffraction")
            self.assertTrue(trace["diffraction_included"])
            self.assertEqual(trace["psf"]["sample_spacing_mm"], pitch)
            kernels = np.asarray(trace["psf"]["function"])
            self.assertEqual(kernels.shape[2:], (2, 3))
            self.assertEqual(kernels.shape[0] % 2, 1)
            np.testing.assert_allclose(kernels.sum(axis=(0, 1)), 1, atol=1e-12)
            self.assertTrue((kernels >= 0).all())
            self.assertEqual(len(trace["wave_nodes"]), 6)
            for node in trace["wave_nodes"]:
                info = node["pupilAccounting"]
                self.assertEqual(info["attempted"], node["attemptedOpdCount"])
                self.assertEqual(info["valid"], node["finiteOpdCount"])
                self.assertEqual(info["attempted"], info["valid"] + info["apertureBlocked"])
                self.assertEqual(info["unresolved"], 0)
                self.assertLess(node["maxAdjacentOpdWaves"], 0.5)
                self.assertEqual(bool(node["samplingRetryReason"]), node["pupilSampling"] == 65)
                self.assertGreaterEqual(node["retainedEnergyFraction"], 0.99 - 2e-7)
                self.assertLessEqual(node["nominalCutoffLpMm"], 0.5 / pitch[0] + 1e-8)
            self.assertIn(65, [node["pupilSampling"] for node in trace["wave_nodes"]])
        self.assertGreater(
            np.max(
                np.abs(
                    np.asarray(states[-20]["raytrace"]["psf"]["function"])
                    - np.asarray(states[60]["raytrace"]["psf"]["function"])
                )
            ),
            1e-5,
        )
        try:
            from pyisetcam.optics import oi_compute, oi_create, rt_psf_interp
            from pyisetcam.types import Scene
        except ModuleNotFoundError as exc:
            if exc.name == "pyisetcam":
                self.skipTest("Optional CameraE2E consumer required for readback.")
            raise
        wave = np.asarray(bundle["raytrace"]["psf"]["wavelength_nm"])
        photons = np.full((24, 24, len(wave)), 1e11)
        photons[10:14, 10:14] *= 10
        scene = Scene(
            fields=dict(
                wave=wave,
                rows=24,
                cols=24,
                fov_deg=0.4,
                vfov_deg=0.4,
                distance_m=float(bundle["raytrace"]["object_distance_m"]),
            ),
            data=dict(photons=photons),
        )
        images = []
        for temperature, state in sorted(states.items()):
            oi = oi_create("raytrace", path, temperature_c=temperature)
            self.assertTrue(oi.fields["optics"]["raytrace"]["diffraction_included"])
            mono = rt_psf_interp(oi, 0.0, 0.0, wave[1])
            np.testing.assert_allclose(
                mono, np.asarray(state["raytrace"]["psf"]["function"])[:, :, 0, 1]
            )
            image = oi_compute(oi, scene, crop=True).data["photons"]
            self.assertEqual(image.shape, (24, 24, 3))
            self.assertTrue(np.isfinite(image).all())
            images.append(image)
        self.assertFalse(np.allclose(images[0], images[-1]))

    def test_wave_alias_rejects_export_instead_of_returning_geometric_psfs(self):
        edited = self.client.patch(self.base + "/system", json={"focusShift": 10})
        self.assertFalse(edited.json()["errors"])
        response = self.client.post(
            self.export,
            json={
                "temperatureMode": "all",
                "psfKind": "diffraction",
                "acceptApproximateRadiometry": True,
            },
        )
        self.assertEqual(response.status_code, 422)
        message = response.json()["detail"]
        self.assertIn("°C", message)
        self.assertIn("nm", message)
        self.assertIn("65 × 65", message)
        self.assertGreater(response.json()["pupilAccounting"]["attempted"], 0)

    def test_partial_export_and_terminal_nonfinite_opd_report_unresolved_samples(self):
        from rayoptics.raytr import waveabr

        source = next(
            example["path"]
            for example in self.client.get("/api/examples").json()["examples"]
            if "Sasian Triplet" in example["label"]
        )
        model = self.client.post("/api/models/open", json={"path": source}).json()["model"]
        base = "/api/models/" + model["id"]
        original = waveabr.wave_abr_full_calc
        count = 0

        def intermittent_opd(*args, **kwargs):
            nonlocal count
            count += 1
            return np.nan if count % 173 == 3 else original(*args, **kwargs)

        with patch.object(waveabr, "wave_abr_full_calc", intermittent_opd):
            response = self.client.post(
                base + "/studio/export",
                json={"acceptApproximateRadiometry": True, "psfKind": "diffraction"},
            )
        self.assertEqual(response.status_code, 200, response.content[:240])
        rt = response.json()["raytrace"]
        self.assertEqual(rt["pupil_accounting_status"], "partial")
        for node in rt["wave_nodes"]:
            info = node["pupilAccounting"]
            self.assertGreater(info["opdFailed"], 0)
            self.assertEqual(info["unresolved"], info["opdFailed"])
            self.assertEqual(
                info["attempted"], info["valid"] + info["apertureBlocked"] + info["unresolved"]
            )
            self.assertTrue(any("transmission is unknown" in msg for msg in node["warnings"]))

        with patch.object(waveabr, "wave_abr_full_calc", return_value=np.nan):
            terminal = self.client.post(base + "/analysis/diffraction", json={"sampling": 17})
        self.assertEqual(terminal.status_code, 422)
        payload = terminal.json()
        self.assertIn("pupil rays", payload["detail"])
        self.assertEqual(payload["pupilAccounting"]["valid"], 0)
        self.assertEqual(payload["pupilAccounting"]["unresolved"], 197)

    def test_extended_sampling_resolves_manual_analysis_and_export_aliasing(self):
        source = next(
            example["path"]
            for example in self.client.get("/api/examples").json()["examples"]
            if "Sasian Triplet" in example["label"]
        )
        model = self.client.post("/api/models/open", json={"path": source}).json()["model"]
        base = "/api/models/" + model["id"]
        updated = self.client.patch(base + "/system", json={"focusShift": 0.35})
        self.assertFalse(updated.json()["errors"])
        route = base + "/analysis/diffraction"
        field = {"fieldIndex": 1, "wavelengthIndex": 0, "temperatureC": 20}
        insufficient = self.client.post(route, json={**field, "sampling": 65})
        self.assertEqual(insufficient.status_code, 422)
        self.assertEqual(insufficient.json()["pupilAccounting"]["unresolved"], 0)
        auto = self.client.post(route, json={**field, "autoSampling": True})
        self.assertEqual(auto.status_code, 200, auto.content[:240])
        plot = auto.json()
        self.assertEqual(plot["temperatureC"], 20)
        self.assertEqual(plot["sampling"], 129)
        self.assertEqual([retry["sampling"] for retry in plot["samplingRetries"]], [33, 65])
        self.assertLess(plot["maxAdjacentOpdWaves"], 0.5)
        self.assertAlmostEqual(np.asarray(plot["psf"]).sum(), 1.0)
        request = {"psfKind": "diffraction", "acceptApproximateRadiometry": True}
        self.assertEqual(self.client.post(base + "/studio/export", json=request).status_code, 422)
        extended = self.client.post(
            base + "/studio/export", json={**request, "diffractionSampling": "extended"}
        )
        self.assertEqual(extended.status_code, 200, extended.content[:240])
        trace = extended.json()["raytrace"]
        self.assertEqual(trace["diffraction_sampling"], "extended")
        node = next(
            n for n in trace["wave_nodes"] if n["fieldIndex"] == 1 and n["wavelengthIndex"] == 0
        )
        self.assertEqual(node["pupilSampling"], plot["sampling"])
        self.assertAlmostEqual(node["maxAdjacentOpdWaves"], plot["maxAdjacentOpdWaves"])

    def test_oversized_diffraction_bundle_is_rejected_before_rebinning(self):
        source = next(
            example["path"]
            for example in self.client.get("/api/examples").json()["examples"]
            if "Sasian Triplet" in example["label"]
        )
        model = self.client.post("/api/models/open", json={"path": source}).json()["model"]
        route = "/api/models/" + model["id"] + "/studio/export"
        request = {
            "psfKind": "diffraction",
            "temperatureMode": "all",
            "acceptApproximateRadiometry": True,
        }
        with (
            patch("app.studio_export.MAX_WAVE_OUTPUT_CELLS", 32_000),
            patch("app.studio_wave_grid.radial_wave_kernel") as rebin,
        ):
            response = self.client.post(route, json=request)
            self.assertEqual(response.status_code, 422)
            self.assertIn("32,000", response.json()["detail"])
            self.assertIn("18 nodes", response.json()["detail"])
            rebin.assert_not_called()
        with patch("app.studio_export.MAX_NATIVE_FFT_CELLS", 1):
            response = self.client.post(route, json=request)
            self.assertEqual(response.status_code, 422)
            self.assertIn("memory limit", response.json()["detail"])
