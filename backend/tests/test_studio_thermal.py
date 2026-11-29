import tempfile
import unittest
from pathlib import Path

import numpy as np
from app.service import RayOpticsStore
from app.studio_diffraction import DiffractionRequest, diffraction
from app.studio_thermal import ThermalSettings, material_key, thermal_model
from opticalglass.opticalmedium import ConstantIndex
from rayoptics.elem.profiles import EvenPolynomial


class ThermalModelTest(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.store = RayOpticsStore(state_dir=Path(self.scratch.name))
        native = self.store.open_model(self.store.package_root / "models" / "Sasian Triplet.roa")
        self.model = self.store.sessions[native.model.id].opt_model
        self.settings = ThermalSettings()

    def test_schott_nlak9_manufacturer_table_matches_two_wavelengths(self):
        # N-LAK9 data sheet, "temperature coefficients", +20/+40 C, e and g:
        # https://media.schott.com/api/public/content/fb1376093895403db641ac67fb1145b4?v=0ad66f1f
        hot, info = thermal_model(self.model, 40, self.settings)
        glass20, glass40 = self.model.seq_model.gaps[1].medium, hot.seq_model.gaps[1].medium
        for wavelength, expected in [(546.074, 3.7), (435.835, 4.4)]:
            mean_dn_dt_ppm = 1e6 * (glass40.rindex(wavelength) - glass20.rindex(wavelength)) / 20
            self.assertAlmostEqual(mean_dn_dt_ppm, expected, delta=0.051)
        row = info["materials"][0]
        self.assertEqual(row["key"], "SCHOTT:N-LAK9")
        self.assertEqual(row["method"], "schott-tie19")
        self.assertAlmostEqual(row["ctePpmPerK"], 6.3)
        self.assertEqual(row["coefficients"]["lambdaTkUm"], 0.146)

    def test_reference_reproduces_native_geometry_spectrum_and_diffraction(self):
        original = diffraction(self.model, DiffractionRequest())
        ref, _ = thermal_model(self.model, 20, self.settings)
        for parent, derived in zip(self.model.seq_model.gaps, ref.seq_model.gaps):
            self.assertEqual(parent.thi, derived.thi)
            self.assertIsNot(parent, derived)
            for wl in self.model.optical_spec.spectral_region.wavelengths:
                self.assertEqual(parent.medium.rindex(wl), derived.medium.rindex(wl))
        np.testing.assert_array_equal(original["psf"], diffraction(ref, DiffractionRequest())["psf"])
        hot, _ = thermal_model(self.model, 60, self.settings)
        thermal = diffraction(hot, DiffractionRequest())
        self.assertGreater(abs(original["opdRmsWaves"] - thermal["opdRmsWaves"]), 0.1)
        self.assertGreater(abs(np.max(original["psf"]) - np.max(thermal["psf"])), 1e-4)
        self.assertEqual(self.model.system_spec.temperature, 20)
        self.assertEqual(hot.optical_spec.spectral_region.wavelengths, self.model.optical_spec.spectral_region.wavelengths)

    def test_free_glass_expansion_mount_and_sensor_geometry(self):
        native = self.model.seq_model
        hot, _ = thermal_model(self.model, 60, self.settings)
        sm = hot.seq_model
        glass_scale = 1 + 40 * 6.3e-6
        mount_scale = 1 + 40 * 23e-6
        self.assertAlmostEqual(sm.gaps[1].thi, native.gaps[1].thi * glass_scale)
        self.assertAlmostEqual(sm.gaps[2].thi, native.gaps[2].thi * mount_scale)
        self.assertAlmostEqual(sm.ifcs[1].profile_cv, native.ifcs[1].profile_cv / glass_scale)
        self.assertAlmostEqual(sm.ifcs[1].surface_od(), native.ifcs[1].surface_od() * glass_scale)
        self.assertAlmostEqual(sm.gaps[-1].thi, native.gaps[-1].thi * mount_scale)
        fixed, _ = thermal_model(self.model, 60, ThermalSettings(sensorMount="fixed-gap"))
        self.assertEqual(fixed.seq_model.gaps[-1].thi, native.gaps[-1].thi)
        self.assertEqual(sm.gaps[0].thi, native.gaps[0].thi)

    def test_material_and_wavelength_bounds_and_custom_provenance(self):
        with self.assertRaisesRegex(ValueError, "within -30 to 70"):
            thermal_model(self.model, 100, self.settings)
        self.model.seq_model.gaps[1].medium = ConstantIndex(1.55, "LAB-A", "LAB")
        native = self.model.seq_model.gaps[1].medium
        key = material_key(native)
        with self.assertRaisesRegex(ValueError, "supply thermal CTE"):
            thermal_model(self.model, 40, self.settings)
        override = dict(ctePpmPerK=15, relativeDnDtPpmPerK=-8, minTemperatureC=-40,
                        maxTemperatureC=90, source="Measured linear fit, laboratory example")
        custom, info = thermal_model(self.model, 40, ThermalSettings(materials={key: override}))
        self.assertAlmostEqual(custom.seq_model.gaps[1].medium.rindex(550.0), 1.55 - 20 * 8e-6)
        row = next(x for x in info["materials"] if x["key"] == key)
        self.assertEqual(row["source"], override["source"])
        self.assertEqual(row["method"], "user-linear")
        self.model.optical_spec.spectral_region.wavelengths[0] = 1040
        with self.assertRaisesRegex(ValueError, "365–1014 nm"):
            thermal_model(self.model, 40, ThermalSettings(materials={key: override}))

    def test_cemented_dissimilar_glasses_fail_without_a_strain_model(self):
        self.model.seq_model.gaps[2].medium = self.model.seq_model.gaps[3].medium
        with self.assertRaisesRegex(ValueError, "cemented interface"):
            thermal_model(self.model, 30, self.settings)

    def test_aspheric_sag_and_semidiameter_follow_isotropic_expansion(self):
        surface = self.model.seq_model.ifcs[1]
        surface.profile = EvenPolynomial(c=surface.profile_cv, cc=-0.5, coefs=[0, 2e-7])
        self.model.update_model()
        hot, meta = thermal_model(self.model, 60, self.settings)
        scale = meta["materials"][0]["scale"]
        profile = hot.seq_model.ifcs[1].profile
        self.assertAlmostEqual(profile.sag(0, 4 * scale), scale * surface.profile.sag(0, 4))
        self.assertAlmostEqual(profile.coefs[1], surface.profile.coefs[1] / scale**3)

    def test_explicit_nonstandard_reference_is_anchored_to_native_indices(self):
        settings = ThermalSettings(referenceTemperatureC=30)
        before = self.model.seq_model.gaps[1].medium.rindex(530)
        ref, _ = thermal_model(self.model, 30, settings)
        self.assertEqual(ref.seq_model.gaps[1].medium.rindex(530), before)
        cold, _ = thermal_model(self.model, 29.999, settings)
        self.assertAlmostEqual(cold.seq_model.gaps[1].medium.rindex(530), before, delta=5e-9)
