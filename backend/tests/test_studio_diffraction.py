import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from rayoptics.raytr import trace, waveabr
from rayoptics.raytr.traceerror import TraceMissedSurfaceError
from app.schemas import SurfacePatchRequest, SystemPatchRequest
from app.service import RayOpticsStore
from app.studio_diffraction import DiffractionRequest, diffraction, propagate_pupil
from app.studio_analysis import _image_hit, _trace_ray, pupil_grid


class DiffractionTest(unittest.TestCase):
    def test_clear_pupil_matches_incoherent_circular_mtf_and_f_number_scale(self):
        nodes = np.linspace(-1, 1, 65)
        disk = nodes[None, :]**2 + nodes[:, None]**2 <= 1
        waves = np.where(disk, 0.0, np.nan)
        # F/4 in air at 500 nm gives 500 cycles/mm and a 2.44 µm Airy radius.
        response = propagate_pupil(waves, 2 / 64, 5, 40, 0.0005)
        psf = np.array(response["psf"])
        self.assertAlmostEqual(psf.sum(), 1.0)
        self.assertEqual(np.unravel_index(np.argmax(psf), psf.shape), (128, 128))
        self.assertAlmostEqual(response["cutoffLpMm"], 500)
        self.assertAlmostEqual(response["pixelSizeUm"], 0.5)
        mtf = response["mtf"]
        self.assertAlmostEqual(mtf[0]["x"], 1)
        for i in (0, 8, 16, 32, 48, 56, 64):
            f = mtf[i]["frequency"] / 500
            expected = (2 / np.pi) * (np.arccos(f) - f * np.sqrt(1 - f*f))
            self.assertAlmostEqual(mtf[i]["x"], expected, delta=0.009)
            self.assertAlmostEqual(mtf[i]["y"], expected, delta=0.009)
        radial = psf[128, 128:]
        self.assertAlmostEqual(np.argmin(radial[:7])*response["pixelSizeUm"], 2.44, delta=0.26)

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = RayOpticsStore(state_dir=Path(self.folder.name))
        self.model_id = self.store.open_model(self.store.package_root / "models" / "Sasian Triplet.roa").model.id
        self.model = self.store.sessions[self.model_id].opt_model

    def test_real_opd_varies_with_field_and_selected_wavelength(self):
        before = self.store.response(self.model_id).model
        axial = diffraction(self.model, DiffractionRequest())
        edge = diffraction(self.model, DiffractionRequest(fieldIndex=1))
        blue = diffraction(self.model, DiffractionRequest(wavelengthIndex=0))
        self.assertEqual(axial["validSamples"], 797)
        self.assertGreater(edge["opdRmsWaves"], axial["opdRmsWaves"])
        self.assertGreater(blue["cutoffLpMm"], axial["cutoffLpMm"])
        self.assertNotAlmostEqual(blue["mtf"][16]["y"], axial["mtf"][16]["y"])
        self.assertAlmostEqual(axial["cutoffLpMm"], 425.5, delta=0.2)
        self.assertEqual(self.store.response(self.model_id).model, before)

    def test_psf_orientation_agrees_with_native_offaxis_ray_centroid(self):
        field, wavelength, focus = self.model.optical_spec.lookup_fld_wvl_focus(1)
        edge = diffraction(self.model, DiffractionRequest(fieldIndex=1, sampling=65))
        psf = np.array(edge["psf"])
        y = (np.arange(edge["fftSize"]) - edge["centerIndex"]) * edge["pixelSizeUm"]
        centroid = (psf * y[:, None]).sum()
        chief = _image_hit(_trace_ray(self.model, field, wavelength, [0., 0.]), focus)
        hits = [_image_hit(_trace_ray(self.model, field, wavelength, p), focus) for p in pupil_grid(33)]
        geometric_centroid = (np.mean(hits, axis=0) - chief)[1] * 1000
        self.assertAlmostEqual(centroid, geometric_centroid, delta=1.1)

    def test_aperture_sampling_and_optical_scope_failures_are_explicit(self):
        self.store.patch_surface(self.model_id, 1, SurfacePatchRequest(semiDiameter=5.0))
        vignetted = diffraction(self.model, DiffractionRequest())
        self.assertLess(vignetted["validSamples"], vignetted["attemptedSamples"])
        self.assertTrue(vignetted["warnings"])
        counts = vignetted["pupilAccounting"]
        self.assertEqual(counts["apertureBlocked"], counts["attempted"] - counts["valid"])
        self.assertEqual(counts["unresolved"], 0)
        self.assertEqual(counts["status"], "complete")
        self.assertEqual([s["surfaceIndex"] for s in counts["blockedBySurface"]], [1])
        self.assertEqual(counts["blockedBySurface"][0]["count"], counts["apertureBlocked"])
        self.store.patch_surface(self.model_id, 1, SurfacePatchRequest(semiDiameter=0.1))
        with self.assertRaisesRegex(ValueError, "pupil rays"):
            diffraction(self.model, DiffractionRequest())
        ideal_id = self.store.open_model(self.store.package_root / "models" / "thinlens.roa").model.id
        with self.assertRaisesRegex(ValueError, "Phase elements"):
            diffraction(self.store.sessions[ideal_id].opt_model, DiffractionRequest())

    def test_undersampled_wavefront_is_rejected_before_the_fft(self):
        self.store.patch_system(self.model_id, SystemPatchRequest(focusShift=1.0))
        with self.assertRaisesRegex(ValueError, "waves per sample"):
            diffraction(self.model, DiffractionRequest())

    def test_unresolved_trace_path_and_opd_are_distinguished_with_one_trace_per_sample(self):
        original_trace = trace.trace_ray
        original_opd = waveabr.wave_abr_full_calc
        attempts = 0
        opd_calls = 0

        def trace_with_failures(*args, **kwargs):
            nonlocal attempts
            if kwargs.get("check_apertures"):
                self.assertEqual(kwargs["rayerr_filter"], "summary")
                attempts += 1
                if attempts == 1:
                    missed = TraceMissedSurfaceError()
                    missed.surf = 2
                    return trace.RayResult(None, missed)
                if attempts == 2:
                    return trace.RayResult(None, None)
                if attempts == 3:
                    return trace.RayResult(SimpleNamespace(ray=[None]), None)
            return original_trace(*args, **kwargs)

        def opd_with_failures(*args, **kwargs):
            nonlocal opd_calls
            opd_calls += 1
            if opd_calls == 1:
                return np.nan
            if opd_calls == 2:
                raise ArithmeticError("undefined reference-sphere intersection")
            return original_opd(*args, **kwargs)

        with (
            patch.object(trace, "trace_ray", trace_with_failures),
            patch.object(waveabr, "wave_abr_full_calc", opd_with_failures),
        ):
            data = diffraction(self.model, DiffractionRequest(), array_psf=True)

        info = data["pupilAccounting"]
        self.assertEqual(attempts, info["attempted"])
        self.assertEqual(info["apertureBlocked"], 0)
        self.assertEqual(info["unresolved"], 5)
        self.assertEqual(info["traceFailed"], 1)
        self.assertEqual(info["incompleteRay"], 2)
        self.assertEqual(info["opdFailed"], 2)
        self.assertEqual(info["valid"] + info["unresolved"], attempts)
        self.assertEqual(info["status"], "partial")
        causes = {failure["kind"]: failure for failure in info["failures"]}
        self.assertEqual(causes["TraceMissedSurfaceError"]["surfaceIndex"], 2)
        self.assertEqual(causes["NonfiniteOPD"]["category"], "opd")
        self.assertEqual(causes["IncompleteRay"]["category"], "incomplete")
        self.assertEqual(causes["MissingRay"]["category"], "incomplete")
        self.assertIn("reference-sphere", causes["ArithmeticError"]["message"])
        self.assertIn("physical transmission is unknown", " ".join(data["warnings"]))
        self.assertAlmostEqual(data["psf"].sum(), 1)
