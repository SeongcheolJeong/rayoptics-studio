import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from app.service import RayOpticsStore
from app.studio_diffraction import DiffractionRequest, diffraction
from app.studio_wave_grid import WaveNode, WaveSupportSamplingError, common_wave_grid, radial_wave_kernel


def node_from(energy, axis=(1, 0), pitch=1.0, cutoff=200):
    return WaveNode.from_diffraction(dict(
        psf=energy, centerIndex=len(energy) // 2, pixelSizeUm=pitch, cutoffLpMm=cutoff,
    ), axis)


class WaveGridTest(unittest.TestCase):
    def test_axis_sign_and_fft_origin_are_preserved(self):
        p = np.zeros((16, 16))
        p[8, 8] = 0.4
        p[10, 9] = 0.6  # +1 X, +2 Y from the even FFT's declared bin center.
        on_axis, quality = radial_wave_kernel(node_from(p, (0, 0)), 9, 1)
        self.assertAlmostEqual(on_axis[4, 4], 0.4)
        self.assertAlmostEqual(on_axis[2, 5], 0.6)
        self.assertAlmostEqual(quality["clippedEnergyFraction"], 0)
        positive_y, _ = radial_wave_kernel(node_from(p, (0, 4)), 9, 1)
        # Off-axis +Y chief gives radial=+Y, tangent=−X.
        self.assertAlmostEqual(positive_y[4 + 1, 4 + 2], 0.6)

    def test_general_rotation_matches_independent_area_integration(self):
        p = np.zeros((16, 16))
        p[8, 8] = 0.25
        p[10, 11] = 0.75
        node = node_from(p, (math.cos(0.57), math.sin(0.57)))
        result, diagnostics = radial_wave_kernel(node, 17, 0.8)
        samples = (np.arange(350) + 0.5) / 350 - 0.5
        yy, xx = np.meshgrid(samples, samples, indexing="ij")
        expected = np.zeros_like(result)
        for row, col in np.argwhere(p):
            x, y = xx + col - 8, yy + row - 8
            radial = node.radial_x*x + node.radial_y*y
            tangent = -node.radial_y*x + node.radial_x*y
            ix = np.floor(radial / 0.8 + 8.5).astype(int)
            iy = 16 - np.floor(tangent / 0.8 + 8.5).astype(int)
            np.add.at(expected, (iy, ix), p[row, col] / x.size)
        np.testing.assert_allclose(result, expected, atol=2e-5)
        self.assertAlmostEqual(diagnostics["retainedEnergyFraction"], 1.0, places=12)

    def test_known_cropping_is_reported_before_renormalizing(self):
        p = np.zeros((32, 32))
        p[16, 16], p[23, 19] = 0.994, 0.006
        node = node_from(p)
        size, pitch = common_wave_grid([node])
        kernel, meta = radial_wave_kernel(node, size, pitch)
        self.assertAlmostEqual(meta["clippedEnergyFraction"], 0.006)
        self.assertAlmostEqual(meta["retainedEnergyFraction"], 0.994)
        self.assertAlmostEqual(kernel.sum(), 1)
        p[16, 16], p[23, 19] = 0.98, 0.02
        with self.assertRaisesRegex(ValueError, "minimum 99%"):
            radial_wave_kernel(node_from(p), size, pitch)

    def test_native_boundary_and_optical_bandwidth_guards(self):
        p = np.zeros((32, 32))
        p[16, 16], p[0, 2] = 0.90, 0.10
        with self.assertRaisesRegex(WaveSupportSamplingError, "FFT boundary"):
            node_from(p)
        p[16, 16], p[0, 2] = 1, 0
        with self.assertRaisesRegex(ValueError, "cutoff"):
            node_from(p, pitch=1.0, cutoff=650)
        with self.assertRaisesRegex(ValueError, "undersamples"):
            radial_wave_kernel(node_from(p), 9, 3.1)

    def test_extended_coverage_preserves_the_optical_bandwidth(self):
        p = np.zeros((512, 512))
        p[256, 256], p[256, 420] = 0.975, 0.025
        node = node_from(p, cutoff=400)
        with self.assertRaisesRegex(ValueError, "extended diffraction sampling"):
            common_wave_grid([node])
        size, pitch = common_wave_grid([node], extended=True)
        self.assertEqual((size, pitch), (329, 1.0))
        kernel, meta = radial_wave_kernel(node, size, pitch, extended=True)
        self.assertEqual(kernel.shape, (329, 329))
        self.assertAlmostEqual(meta["retainedEnergyFraction"], 1.0)
        self.assertGreaterEqual(meta["commonNyquistLpMm"], node.cutoff_lpmm)

    def test_real_diffraction_multispectral_common_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RayOpticsStore(state_dir=Path(folder))
            model_id = store.open_model(store.package_root / "models" / "Sasian Triplet.roa").model.id
            model = store.sessions[model_id].opt_model
            nodes = [
                WaveNode.from_diffraction(
                    diffraction(model, DiffractionRequest(fieldIndex=fi, wavelengthIndex=wi, sampling=65), array_psf=True),
                    [0, fi],
                )
                for fi, wi in [(0, 0), (1, 1), (1, 2)]
            ]
            size, pitch = common_wave_grid(nodes)
            self.assertEqual(size % 2, 1)
            self.assertLessEqual(size, 257)
            profiles = []
            for node in nodes:
                result, meta = radial_wave_kernel(node, size, pitch)
                profiles.append(result)
                self.assertEqual(result.shape, (size, size))
                self.assertGreaterEqual(meta["retainedEnergyFraction"], 0.99)
                self.assertLessEqual(pitch * node.cutoff_lpmm, 500)
                self.assertAlmostEqual(result.sum(), 1.0)
            self.assertGreater(np.sum(abs(profiles[0] - profiles[1])), 0.1)
