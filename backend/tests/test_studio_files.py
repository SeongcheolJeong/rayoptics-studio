"""Regression coverage for native saves, portable projects and file import."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.studio_platform import create_platform
from fastapi.testclient import TestClient


class StudioFileTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.app = create_platform(self.home)
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        self.store = self.app.state.store
        created = self.client.post("/api/models/new", json={})
        self.assertEqual(created.status_code, 200, created.text)
        self.model_id = created.json()["model"]["id"]
        self.base = f"/api/models/{self.model_id}"
        self.session = self.store.sessions[self.model_id]

    def test_native_and_project_round_trip(self):
        edit = self.client.patch(self.base + "/surfaces/1", json={"radius": 55.0, "variable": "R"})
        self.assertEqual(edit.status_code, 200)
        self.assertFalse(edit.json()["errors"])
        original = self.store.response(self.model_id)
        self.session.opt_model.ro_version = "0.8.9"
        native = self.client.get(self.base + "/studio/native")
        self.assertEqual(native.status_code, 200, native.text[:100])
        self.assertEqual(
            json.loads(native.content)["optical_model"]["attributes"]["ro_version"],
            self.store.rayoptics_version,
        )
        self.assertEqual(self.session.opt_model.ro_version, "0.8.9")
        self.assertEqual(self.store.response(self.model_id), original)
        self.assertFalse(hasattr(self.session.opt_model, "profile_dict"))
        save = self.client.post(self.base + "/studio/project", json={"name": "표준 50 mm.v2"})
        self.assertEqual(save.status_code, 200, save.text[:100])
        result = save.json()
        self.assertTrue(result["canUndo"])
        self.assertFalse(result["dirty"])
        self.assertEqual(self.session.opt_model.ro_version, "0.8.9")
        file = Path(result["model"]["filename"])
        sidecar = json.loads(file.with_suffix(".workbench.json").read_text())
        self.assertEqual(sidecar["modelPath"], str(file))
        self.assertEqual(sidecar["surfaceVariables"], {"1": "R"})
        library = self.client.get("/api/studio/projects").json()["projects"]
        self.assertEqual(library[0]["name"], "표준 50 mm.v2")
        with TestClient(create_platform(self.home)) as fresh:
            opened = fresh.post("/api/models/open", json={"path": library[0]["path"]})
            self.assertEqual(opened.status_code, 200, opened.text[:100])
            self.assertEqual(opened.json()["model"]["surfaces"], result["model"]["surfaces"])
            imported = fresh.post(
                "/api/studio/import", files={"file": ("표준.ROA", native.content)}
            )
            self.assertEqual(imported.status_code, 200, imported.text[:100])
            self.assertEqual(imported.json()["model"]["surfaces"], result["model"]["surfaces"])

    def test_invalid_and_exchange_formats(self):
        examples = self.store.package_root
        for folder, filename, upload_name in [
            ("codev/tests", "ag_dblgauss.seq", "레이아웃 (test).SEQ"),
            ("zemax/tests", "US00583336-2-scaled.zmx", "fixture.ZMX"),
        ]:
            with self.subTest(format=folder):
                path = examples / folder / filename
                result = self.client.post(
                    "/api/studio/import", files={"file": (upload_name, path.read_bytes())}
                )
                self.assertEqual(result.status_code, 200, result.text[:150])
                self.assertGreater(len(result.json()["model"]["surfaces"]), 3)
        session_count = len(self.store.sessions)
        for ext in (".ROA", ".SEQ", ".ZMX", ".txt"):
            with self.subTest(invalid=ext):
                invalid = self.client.post(
                    "/api/studio/import", files={"file": ("broken" + ext, b"not a lens")}
                )
                self.assertEqual(invalid.status_code, 422)
        self.assertEqual(len(self.store.sessions), session_count)

    def test_draft_is_single_file_and_failed_writes_preserve_state(self):
        response = self.store.autosave_draft(self.model_id, {"selectedStage": "first"})
        saved = Path(response.path)
        original = saved.read_bytes()
        self.assertEqual(self.store.restore_draft(saved).workbench["selectedStage"], "first")
        with patch.object(self.store, "write_native_snapshot", side_effect=OSError("read only")):
            with self.assertRaisesRegex(ValueError, "read only"):
                self.store.autosave_draft(self.model_id, {"selectedStage": "second"})
        self.assertEqual(original, saved.read_bytes())
        self.assertEqual(self.session.workbench_metadata["selectedStage"], "first")
        self.assertEqual(list(self.store.draft_dir.glob("*.tmp.roa")), [])
        with patch.object(
            self.store, "_write_workbench_metadata", side_effect=OSError("read only")
        ):
            failed = self.client.post(
                self.base + "/studio/project", json={"name": "broken revision"}
            )
            self.assertGreaterEqual(failed.status_code, 400)
        self.assertEqual(self.client.get("/api/studio/projects").json()["projects"], [])
        self.assertIsNone(self.session.filename)

    def test_open_older_native_file_is_read_only(self):
        native = self.client.get(self.base + "/studio/native")
        self.assertEqual(native.status_code, 200, native.text[:100])
        doc = native.json()
        doc["optical_model"]["attributes"]["ro_version"] = "0.8.4"
        path = self.home / "old.roa"
        path.write_text(json.dumps(doc))
        content = path.read_bytes()
        result = self.client.post("/api/models/open", json={"path": str(path)})
        self.assertEqual(result.status_code, 200, result.text[:150])
        self.assertEqual(path.read_bytes(), content)
        self.assertEqual(list(self.home.glob("old_v*.roa")), [])
