"""An optional release bundle can be installed or replaced while Studio stays open."""
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.studio_patent_results import DATASETS, RESULT_FILES
from app.studio_platform import create_platform
from patent_assets import DATA, HAS_DB, DB_REASON


def write_json(path, content):
    path.write_text(json.dumps(content), encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_db(folder):
    folder.mkdir(parents=True)
    path = folder / "patents.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE items (id,publication,company,data,search_text,config_count,valid_count);
            CREATE TABLE configurations (id,item,label,details);
            CREATE TABLE refs (publication,data);
            CREATE TABLE meta (key,value);
            INSERT INTO meta VALUES ('sourceVersion','test');
        """)
        item = {"id": "demo", "publicationNumber": "EP01", "sourceKind": "epo-document",
                "company": "Example", "title": "Test", "surfaceCount": 0, "openableConfigurations": 0}
        db.execute("INSERT INTO items VALUES (?,?,?,?,?,?,?)", ("demo","EP01","Example",json.dumps(item),"demo",0,0))
    return path


def manifest(folder, kind, original_sha):
    filenames = ["patents.sqlite3"] if kind == "db" else RESULT_FILES
    spec = {"kind": kind, "schemaVersion": 1, "version": "test",
            "catalogSha256": digest(folder / "patents.sqlite3"), "sourceCatalogSha256": original_sha,
            "files": [{"path": name, "bytes": (folder / name).stat().st_size, "sha256": digest(folder / name)}
                      for name in filenames]}
    write_json(folder / f"{kind}-manifest.json", spec)


def make_results(folder, source_hash):
    for filename, collection, _ in DATASETS.values():
        write_json(folder / filename, {"schemaVersion": 1, "sourceCatalogSha256": source_hash, collection: []})
    write_json(folder / "patent_legacy_audit.json", {"schemaVersion": 1, "sourceCatalogSha256": source_hash,
                                                   "supplementalPublications": [], "databases": []})
    (folder / "patent_report.html").write_text("<html>Verified report</html>", encoding="utf-8")


class OptionalPatentDataTests(unittest.TestCase):
    base = "/api/studio/patents"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "studio" / "data"
        with patch.dict(os.environ, {"RAYOPTICS_STUDIO_DATA_DIR": ""}):
            self.client = TestClient(create_platform(self.root / "studio"))

    def test_new_install_and_live_addition(self):
        self.assertTrue(self.client.get("/api/health").is_success)
        for endpoint in ("", "/analysis/summary", "/analysis/archives", "/analysis/report", "/analysis/download", "/demo"):
            with self.subTest(endpoint=endpoint):
                response = self.client.get(self.base + endpoint)
                self.assertEqual(response.status_code, 503)
                self.assertIn("GitHub Release", response.json()["detail"])
                self.assertIn(str(self.data), response.json()["detail"])
        db = make_db(self.data)
        listing = self.client.get(self.base).json()
        self.assertEqual(listing["total"], 1)
        self.assertIsNone(listing["summary"]["measuredConfigurations"])
        self.assertEqual(self.client.get(self.base + "/demo").json()["caseStudies"], [])
        for endpoint in ("?status=blocked", "/analysis/summary", "/analysis/archives", "/analysis/report", "/analysis/download"):
            response = self.client.get(self.base + endpoint)
            self.assertEqual(response.status_code, 503)
            self.assertIn("Results ZIP", response.json()["detail"])
        make_results(self.data, digest(db))
        summary = self.client.get(self.base + "/analysis/summary").json()
        self.assertEqual(summary["records"], 1)
        self.assertEqual(self.client.get(self.base + "/analysis/report").status_code, 200)
        with zipfile.ZipFile(io.BytesIO(self.client.get(self.base + "/analysis/download").content)) as archive:
            self.assertEqual(json.loads(archive.read("summary.json")), summary)
        (self.data / "patent_diffraction.json").unlink()
        self.assertEqual(self.client.get(self.base + "/analysis/summary").status_code, 503)

    def test_attested_original_and_distributed_hashes_and_repairs(self):
        db = make_db(self.data)
        original = digest(db)
        with sqlite3.connect(db) as con:
            con.execute("INSERT INTO meta VALUES ('sanitized','true')")
        distributed = digest(db)
        self.assertNotEqual(distributed, original)
        make_results(self.data, original)
        for manifest_kind in ("db", "results"):
            manifest(self.data, manifest_kind, original)
        summary = self.client.get(self.base + "/analysis/summary")
        self.assertEqual(summary.status_code, 200, summary.text)
        self.assertEqual(summary.json()["catalogSha256"], distributed)
        manifest(self.data, "results", "0"*64)
        self.assertEqual(self.client.get(self.base + "/analysis/report").status_code, 503)
        self.assertEqual(self.client.get(self.base + "/demo").status_code, 200)
        manifest(self.data, "results", original)
        self.assertEqual(self.client.get(self.base + "/analysis/summary").status_code, 200)
        (self.data / "patent_report.html").write_text("<html>Changed</html>")
        error = self.client.get(self.base + "/analysis/report")
        self.assertEqual(error.status_code, 503)
        self.assertIn("patent_report.html", error.json()["detail"])
        (self.data / "results-manifest.json").unlink()
        self.assertEqual(self.client.get(self.base + "/analysis/summary").status_code, 503)
        make_results(self.data, distributed)
        self.assertEqual(self.client.get(self.base + "/analysis/summary").status_code, 200)
        write_json(self.data/"patent_paraxial.json", {"schemaVersion": 1,"sourceCatalogSha256":"0"*64,"results":[]})
        self.assertIn("sourceCatalogSha256", self.client.get(self.base+"/analysis/summary").json()["detail"])
        db.write_bytes(b"broken")
        self.assertEqual(self.client.get(self.base).status_code, 503)

    def test_explicit_directory_overrides_environment(self):
        env_data = self.root / "environment"
        make_db(env_data)
        explicit = self.root / "selected"
        with patch.dict(os.environ, {"RAYOPTICS_STUDIO_DATA_DIR": str(env_data)}):
            self.assertEqual(TestClient(create_platform(self.root)).get(self.base).json()["total"], 1)
            result = TestClient(create_platform(self.root, data_dir=explicit)).get(self.base)
            self.assertEqual(result.status_code, 503)
            self.assertIn(str(explicit), result.json()["detail"])

    @unittest.skipUnless(HAS_DB, DB_REASON)
    def test_db_only_opens_a_real_editable_lens(self):
        self.data.mkdir(parents=True)
        shutil.copy2(DATA / "patents.sqlite3", self.data)
        response = self.client.post(self.base + "/p0248/open", json={"configurationId": "p0248:wide-angle"})
        self.assertEqual(response.status_code, 200, response.text[:220])
        self.assertEqual(response.json()["workbench"]["lensPatent"]["simulationId"], "p0248:wide-angle")
