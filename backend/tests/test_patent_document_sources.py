import importlib.util
import unittest
from pathlib import Path

tool = Path(__file__).resolve().parents[2] / "tools/analyze_patent_documents.py"
spec = importlib.util.spec_from_file_location("analyze_patent_documents", tool)
documents = importlib.util.module_from_spec(spec)
spec.loader.exec_module(documents)


class DocumentSourceTests(unittest.TestCase):
    def test_shifted_ep_columns_are_ambiguous(self):
        def table(rows):
            return {"table_index": 3, "rows": [[{"text": value} for value in r] for r in rows]}

        focal = ["Focal length", "287.00", "545.98", ""]
        aligned = ["F-number", "5.77", "5.77", ""]
        self.assertEqual(len(documents.ep_specs(table([focal, aligned]))), 2)
        shifted = ["F-number", "", "5.77", "5.77", ""]
        self.assertEqual(documents.ep_specs(table([focal, shifted])), [])

    def test_absolute_mm_required_for_flattened_source(self):
        normalized = "Wide Middle Tele f 1.00 3.0 5.0 FNo 2.8 3.5 4.0"
        self.assertEqual(documents.raw_us_specs([(1, normalized)], normalized), [])
        physical = "1st Embodiment f = 6.36 mm, Fno = 2.25, HFOV = 17.5 deg."
        specs = documents.raw_us_specs([(1, physical)], physical)
        self.assertEqual(len(specs), 1)
        self.assertAlmostEqual(specs[0]["equivalentEntrancePupilMm"], 6.36 / 2.25)
