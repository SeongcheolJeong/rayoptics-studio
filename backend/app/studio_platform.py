"""Single-user RayOptics Studio server with a portable, native project library."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .engine_api import engine_router
from .service import RayOpticsStore
from .studio_glass import glass_catalog_router
from .studio_patents import studio_patents_router
from .studio_thermal_preview import thermal_preview_router
from .studio_tools import studio_tools_router


class ProjectSave(BaseModel):
    name: str = Field(min_length=1, max_length=100)


def create_platform(
    home: Path | None = None, web_root: Path | None = None, *, data_dir: Path | None = None,
) -> FastAPI:
    home = (
        (home or Path(os.environ.get("RAYOPTICS_STUDIO_HOME", "~/.rayoptics-studio")))
        .expanduser()
        .resolve()
    )
    projects = home / "projects"
    projects.mkdir(parents=True, exist_ok=True)
    store = RayOpticsStore(state_dir=home)
    app = FastAPI(title="RayOptics Studio", version="1.3.1")
    app.state.store = store
    engine_lock = asyncio.Lock()

    @app.middleware("http")
    async def serialize_engine_calls(request: Request, call_next):
        # RayOptics imports temporarily change cwd. Keep a complete local operation
        # together, including geometry snapshots used by the assistant and exporter.
        if request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin and request.method not in {"GET", "HEAD", "OPTIONS"}:
                from urllib.parse import urlsplit

                # The production UI and the local development proxy both use loopback.
                if urlsplit(origin).hostname not in {"127.0.0.1", "localhost", "::1"}:
                    return Response("Local Studio requests only", status_code=403)
            async with engine_lock:
                return await call_next(request)
        return await call_next(request)

    app.include_router(engine_router(store, studio_only=True))
    app.include_router(studio_tools_router(store))
    app.include_router(glass_catalog_router())
    data_dir = Path(data_dir or os.environ.get("RAYOPTICS_STUDIO_DATA_DIR") or home / "data")
    app.include_router(studio_patents_router(store, data_dir.expanduser().resolve() / "patents.sqlite3"))
    app.include_router(thermal_preview_router(store))

    @app.get("/api/studio/projects")
    def library():
        files = sorted(projects.glob("*/*.roa"), key=lambda p: p.stat().st_mtime, reverse=True)
        return {
            "projects": [
                {
                    "name": p.stem,
                    "path": str(p),
                    "savedAt": datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat(),
                }
                for p in files
                if not p.parent.name.startswith(".")
            ]
        }

    @app.post("/api/models/{model_id}/studio/project")
    def save_revision(model_id: str, data: ProjectSave):
        if model_id not in store.sessions:
            raise HTTPException(404, "Model not found")
        name = data.name.strip()
        if not name or name in {".", ".."} or re.search(r"[/\\:\x00-\x1f]", name):
            raise HTTPException(422, "Choose a project name without path separators.")
        key = uuid.uuid4().hex
        final = projects / key / (name + ".roa")
        # Publish the native model and the surface-variable sidecar as one revision.
        session = store.sessions[model_id]
        try:
            with tempfile.TemporaryDirectory(dir=home) as temp:
                stage = Path(temp) / "revision"
                stage.mkdir()
                store.write_native_snapshot(stage / final.name, session)
                store._write_workbench_metadata(stage / final.name, session, published_path=final)
                stage.rename(final.parent)
        except OSError as exc:
            raise HTTPException(
                503, f"Could not write the project revision: {exc.strerror or exc}"
            ) from exc
        session.filename = str(final)
        session.dirty = False
        return store.response(model_id)

    @app.post("/api/studio/import")
    def import_file(file: UploadFile):
        filename = Path((file.filename or "").replace("\\", "/")).name
        if Path(filename).suffix.lower() not in {".roa", ".seq", ".zmx"}:
            raise HTTPException(422, "Choose a .roa, .seq or .zmx lens file.")
        with tempfile.TemporaryDirectory(dir=home) as folder:
            path = Path(folder) / ("upload" + Path(filename).suffix.lower())
            with path.open("wb") as target:
                shutil.copyfileobj(file.file, target)
            try:
                result = store.open_model(path)
            except Exception as exc:
                raise HTTPException(
                    422, f"RayOptics could not read {filename} ({type(exc).__name__})."
                ) from exc
            session = store.sessions[result.model.id]
            session.filename = None
            if not session.opt_model.name():
                session.opt_model.system_spec.title = Path(filename).stem
            return store.response(result.model.id)

    @app.get("/api/models/{model_id}/studio/native")
    def native_model(model_id: str):
        if model_id not in store.sessions:
            raise HTTPException(404, "Model not found")
        session = store.sessions[model_id]
        name = Path(session.filename).stem if session.filename else session.opt_model.name()
        with tempfile.TemporaryDirectory(dir=home) as folder:
            path = Path(folder) / "model.roa"
            store.write_native_snapshot(path, session)
            return Response(
                path.read_bytes(),
                media_type="application/json",
                headers={
                    "Content-Disposition": "attachment; filename*=UTF-8''"
                    + quote((name or "model") + ".roa", safe="")
                },
            )

    web_root = web_root or Path(__file__).resolve().parents[2] / "dist"
    if web_root.is_dir():
        app.mount("/", StaticFiles(directory=web_root, html=True), name="studio")
    return app
