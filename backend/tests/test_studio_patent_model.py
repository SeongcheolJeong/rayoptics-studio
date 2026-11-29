"""Regression checks against published patent surfaces and independently audited pupils."""

import copy
import json
import sqlite3
import tempfile
import unittest

from patent_assets import DATA, HAS_DB, DB_REASON
import zlib
from contextlib import closing
from pathlib import Path

import numpy as np
from opticalglass.modelglass import ModelGlass

from app.service import RayOpticsStore
from app.studio_analysis import pupil_grid, sample_field
from app.studio_patent_model import (
    REFERENCE_NM, build_patent_model, open_patent_model, patent_open_blocker, patent_surface_diameter,
)


def configured_rows(simulation_id):
    path = DATA / "patents.sqlite3"
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        blobs = db.execute(
            "SELECT record,surfaces FROM configurations WHERE id=?", (simulation_id,)
        ).fetchone()
    return tuple(json.loads(zlib.decompress(item)) for item in blobs)


@unittest.skipUnless(HAS_DB, DB_REASON)
class PatentModelTest(unittest.TestCase):
    def test_p0248_reproduces_published_condition_and_independent_audit(self):
        record, rows = configured_rows("p0248:wide-angle")
        untouched = copy.deepcopy(rows)
        model, assumptions = build_patent_model(record, rows)
        self.assertEqual(rows, untouched)
        self.assertAlmostEqual(assumptions["sourceStopRadiusMm"], 9.98)
        self.assertAlmostEqual(assumptions["effectiveFocalLengthMm"], 24.720263850, places=6)
        self.assertAlmostEqual(assumptions["sourceStopFNumber"], 2.747683405, places=6)
        self.assertAlmostEqual(assumptions["operatingStopRadiusMm"], 6.65579621, places=6)
        self.assertAlmostEqual(assumptions["effectiveFNumber"], 4.12, places=6)
        self.assertAlmostEqual(model.seq_model.ifcs[15].max_aperture, 6.65579621, places=6)
        self.assertAlmostEqual(model.seq_model.gaps[-1].thi, 13.5)
        self.assertTrue(any(isinstance(gap.medium, ModelGlass) for gap in model.seq_model.gaps))
        self.assertFalse(model.seq_model.do_apertures)
        self.assertEqual(model.optical_spec.spectral_region.central_wvl, REFERENCE_NM)

    def test_configured_zoom_conserves_terminal_exit_and_physical_gaps(self):
        before = configured_rows("p0014:wide-angle")
        after = configured_rows("p0014:telephoto")
        wide, w = build_patent_model(*before)
        tele, t = build_patent_model(*after)
        self.assertAlmostEqual(w["effectiveFocalLengthMm"], 16.2691, places=3)
        self.assertAlmostEqual(t["effectiveFocalLengthMm"], 76.7721, places=3)
        self.assertEqual(wide.seq_model.get_num_surfaces(), 30)
        self.assertEqual(tele.seq_model.ifcs[-2].label, "28")
        self.assertEqual(wide.seq_model.gaps[-1].thi, 0.5)
        self.assertTrue(any(a.thi != b.thi for a,b in zip(wide.seq_model.gaps, tele.seq_model.gaps)))
        for model in (wide,tele):
            result = sample_field(model, 2, REFERENCE_NM, pupil_grid(9), 0, include_mtf=False)
            self.assertGreaterEqual(result["traced"], 20)
            self.assertGreater(result["rmsUm"], 0)

    def test_exact_reviewed_diameter_column_and_published_example_label(self):
        record, rows = configured_rows("p0192:intermediate")
        model, assumptions = build_patent_model(record, rows)
        self.assertIn("Numerical Embodiment 2", model.system_spec.title)
        self.assertTrue(assumptions["sourceCorrections"])
        self.assertEqual(rows[0]["effective_aperture_mm"], 0.5373)
        self.assertEqual(patent_surface_diameter(record, rows[0]), 130.169)
        self.assertAlmostEqual(model.seq_model.ifcs[1].max_aperture, 65.0845)
        self.assertEqual(model.seq_model.stop_surface, 34)
        self.assertAlmostEqual(assumptions["effectiveFocalLengthMm"], 239.94212, places=4)
        updated = json.loads(rows[0]["raw_json"])
        updated["raw_surface"] += " changed"
        rows[0]["raw_json"] = json.dumps(updated)
        self.assertIn("differ", patent_open_blocker(record, rows))

    def test_unresolved_optical_conditions_block_open(self):
        record, rows = configured_rows("p0014:intermediate")
        for field, value in [
            ("effective_aperture_mm", None), ("nd", 0.2), ("vd", None),
            ("thickness_mm", None), ("configuration", "wrong"), ("coefficients_json", '{"a99":1}'),
        ]:
            with self.subTest(field=field):
                modified = copy.deepcopy(rows)
                modified[0][field] = value
                self.assertIsNotNone(patent_open_blocker(record, modified))
        self.assertIn("finite object", patent_open_blocker({**record, "configuration":"1m"}, rows))
        self.assertIn("F-number", patent_open_blocker({**record,"f_number_source":"proxy:test"}, rows))
        self.assertIn("outside", patent_open_blocker({**record, "title":"Projection apparatus"}, rows))
        with self.assertRaisesRegex(ValueError, "exceed"):
            build_patent_model({**record, "f_number": 1.1}, rows)

    def test_downloaded_native_reopens_with_optics_and_provenance(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RayOpticsStore(state_dir=Path(folder))
            result = open_patent_model(store, *configured_rows("p0248:wide-angle"))
            original = store.sessions[result.model.id]
            path = Path(folder) / "optical-model.roa"
            store.write_native_snapshot(path, original)
            reopened = store.open_model(path)
            self.assertEqual(reopened.workbench["lensPatent"], result.workbench["lensPatent"])
            self.assertEqual(reopened.workbench["opticalAssumptions"], result.workbench["opticalAssumptions"])
            restored = store.sessions[reopened.model.id].opt_model
            for eq, before in zip(restored.seq_model.gaps, original.opt_model.seq_model.gaps):
                self.assertEqual(eq.thi, before.thi)
                np.testing.assert_allclose([eq.medium.rindex(w) for w in (486,587.6,656)],
                                           [before.medium.rindex(w) for w in (486,587.6,656)], rtol=1e-13)
            self.assertEqual(restored.seq_model.ifcs[15].max_aperture,
                             original.opt_model.seq_model.ifcs[15].max_aperture)
