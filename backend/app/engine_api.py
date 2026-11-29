from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from .schemas import (
    AnalysisRequest,
    AnalysisSummaryResponse,
    DraftAutosaveRequest,
    DraftAutosaveResponse,
    DraftRestoreRequest,
    ExampleCheckRequest,
    ExampleCheckResponse,
    ModelOpenRequest,
    ModelResponse,
    ModelSaveRequest,
    ModelSettingsPatchRequest,
    NewModelRequest,
    PatentOpenRequest,
    QuickOptimizeRequest,
    QuickOptimizeResponse,
    SensorPatchRequest,
    SurfaceCreateRequest,
    SurfacePatchRequest,
    SystemPatchRequest,
    ToleranceSweepRequest,
    ToleranceSweepResponse,
)
from .service import RayOpticsStore
from .studio_diffraction import DiffractionRequest, diffraction, pupil_error_payload
from .studio_thermal import thermal_model
from .studio_thermal_settings import ThermalSweepSettings


class DiffractionAnalysisRequest(DiffractionRequest):
    temperature_c: float | None = Field(default=None, alias="temperatureC", gt=-273.15, allow_inf_nan=False)


def engine_router(store: RayOpticsStore, *, studio_only: bool = False) -> APIRouter:
    router = APIRouter()

    @router.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "rayoptics": store.rayoptics_version}


    @router.get("/api/examples")
    def examples() -> dict[str, list[dict[str, str]]]:
        return {"examples": store.list_examples()}


    @router.get("/api/patents/status")
    def patent_status() -> dict:
        return store.patent_db_status()


    @router.get("/api/patents/companies")
    def patent_companies() -> dict[str, list[dict]]:
        return {"companies": store.list_patent_companies()}


    @router.get("/api/patents/search")
    def patent_search(
        company: str | None = None,
        query: str | None = None,
        status: str = "camerae2e_ready",
        limit: int = 80,
    ) -> dict[str, list[dict]]:
        return {"results": store.search_lens_patents(company=company, query=query, status=status, limit=limit)}


    @router.post("/api/patents/open", response_model=ModelResponse)
    def patent_open(payload: PatentOpenRequest) -> ModelResponse:
        try:
            return store.open_lens_patent(payload.simulation_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/examples/check", response_model=ExampleCheckResponse)
    def check_examples(payload: ExampleCheckRequest | None = None) -> ExampleCheckResponse:
        try:
            return store.check_examples(payload or ExampleCheckRequest())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/new", response_model=ModelResponse)
    def new_model(payload: NewModelRequest) -> ModelResponse:
        try:
            return store.new_model(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/open", response_model=ModelResponse)
    def open_model(payload: ModelOpenRequest) -> ModelResponse:
        try:
            return store.open_model(Path(payload.path).expanduser())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/save", response_model=ModelResponse)
    def save_model(payload: ModelSaveRequest) -> ModelResponse:
        try:
            return store.save_model(
                payload.model_id,
                Path(payload.path).expanduser() if payload.path else None,
                overwrite=payload.overwrite,
                workbench=payload.workbench,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/{model_id}/draft", response_model=DraftAutosaveResponse)
    def autosave_draft(model_id: str, payload: DraftAutosaveRequest | None = None) -> DraftAutosaveResponse:
        try:
            return store.autosave_draft(model_id, workbench=payload.workbench if payload else None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/drafts/restore", response_model=ModelResponse)
    def restore_draft(payload: DraftRestoreRequest) -> ModelResponse:
        try:
            return store.restore_draft(Path(payload.path).expanduser())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.get("/api/models/{model_id}", response_model=ModelResponse)
    def get_model(model_id: str) -> ModelResponse:
        try:
            return store.response(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc


    @router.patch("/api/models/{model_id}/settings", response_model=ModelResponse)
    def patch_model_settings(model_id: str, payload: ModelSettingsPatchRequest) -> ModelResponse:
        try:
            return store.patch_settings(model_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.patch("/api/models/{model_id}/surfaces/{surface_index}", response_model=ModelResponse)
    def patch_surface(model_id: str, surface_index: int, payload: SurfacePatchRequest) -> ModelResponse:
        try:
            return store.patch_surface(model_id, surface_index, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.patch("/api/models/{model_id}/system", response_model=ModelResponse)
    def patch_system(model_id: str, payload: SystemPatchRequest) -> ModelResponse:
        try:
            return store.patch_system(model_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.patch("/api/models/{model_id}/sensor", response_model=AnalysisSummaryResponse)
    def patch_sensor(model_id: str, payload: SensorPatchRequest) -> AnalysisSummaryResponse:
        try:
            return store.patch_sensor(model_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/{model_id}/surfaces", response_model=ModelResponse)
    def create_surface(model_id: str, payload: SurfaceCreateRequest) -> ModelResponse:
        try:
            return store.create_surface(model_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.delete("/api/models/{model_id}/surfaces/{surface_index}", response_model=ModelResponse)
    def delete_surface(model_id: str, surface_index: int) -> ModelResponse:
        try:
            return store.delete_surface(model_id, surface_index)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/{model_id}/update", response_model=ModelResponse)
    def update_model(model_id: str) -> ModelResponse:
        try:
            return store.update_model(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc


    @router.post("/api/models/{model_id}/optimize/quick", response_model=QuickOptimizeResponse)
    def quick_optimize(model_id: str, payload: QuickOptimizeRequest | None = None) -> QuickOptimizeResponse:
        try:
            return store.quick_optimize(model_id, payload or QuickOptimizeRequest())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/{model_id}/analysis/tolerance-sweep", response_model=ToleranceSweepResponse)
    def tolerance_sweep(model_id: str, payload: ToleranceSweepRequest | None = None) -> ToleranceSweepResponse:
        try:
            return store.tolerance_sweep(model_id, payload or ToleranceSweepRequest())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/{model_id}/undo", response_model=ModelResponse)
    def undo_model(model_id: str) -> ModelResponse:
        try:
            return store.undo(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc


    @router.post("/api/models/{model_id}/redo", response_model=ModelResponse)
    def redo_model(model_id: str) -> ModelResponse:
        try:
            return store.redo(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc


    @router.get("/api/models/{model_id}/layout")
    def layout(model_id: str, fieldIndex: int | None = None, wavelengthIndex: int | None = None) -> dict:
        try:
            return store.layout(model_id, fieldIndex, wavelengthIndex)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


    @router.post("/api/models/{model_id}/analysis/samples")
    def analysis_samples(model_id: str, payload: AnalysisRequest) -> dict:
        try:
            return store.analysis_samples(model_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/models/{model_id}/analysis/diffraction")
    def diffraction_analysis(model_id: str, payload: DiffractionAnalysisRequest) -> dict:
        session = store.sessions.get(model_id)
        if session is None:
            raise HTTPException(status_code=404, detail="model not found")
        try:
            if payload.temperature_c is None:
                return diffraction(session.opt_model, payload)
            settings = ThermalSweepSettings.from_session(session)
            if payload.temperature_c not in settings.temperatures_c:
                raise ValueError("Apply this temperature in the thermal settings before calculating its diffraction PSF.")
            trial, provenance = thermal_model(session.opt_model, payload.temperature_c, settings)
            return {
                **diffraction(trial, payload),
                "temperatureC": payload.temperature_c,
                "thermalProvenance": provenance,
            }
        except ValueError as exc:
            return JSONResponse(status_code=422, content=pupil_error_payload(exc))


    @router.get("/api/models/{model_id}/analysis/first-order")
    def first_order(model_id: str) -> dict:
        try:
            return store.first_order(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc


    @router.get("/api/models/{model_id}/analysis/summary", response_model=AnalysisSummaryResponse)
    def analysis_summary(model_id: str) -> AnalysisSummaryResponse:
        try:
            return store.analysis_summary(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc


    @router.post("/api/models/{model_id}/analysis/ray-fan")
    def ray_fan(model_id: str, payload: AnalysisRequest) -> Response:
        return _analysis_svg(model_id, "ray-fan", payload)


    @router.post("/api/models/{model_id}/analysis/opd-fan")
    def opd_fan(model_id: str, payload: AnalysisRequest) -> Response:
        return _analysis_svg(model_id, "opd-fan", payload)


    @router.post("/api/models/{model_id}/analysis/spot")
    def spot(model_id: str, payload: AnalysisRequest) -> Response:
        return _analysis_svg(model_id, "spot", payload)


    @router.post("/api/models/{model_id}/analysis/wavefront")
    def wavefront(model_id: str, payload: AnalysisRequest) -> Response:
        return _analysis_svg(model_id, "wavefront", payload)


    @router.post("/api/models/{model_id}/analysis/field-curves")
    def field_curves(model_id: str, payload: AnalysisRequest) -> Response:
        return _analysis_svg(model_id, "field-curves", payload)


    def _analysis_svg(model_id: str, kind: str, payload: AnalysisRequest) -> Response:
        try:
            svg = store.analysis_svg(model_id, kind, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="model not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(content=svg, media_type="image/svg+xml")

    if studio_only:
        # The standalone product exposes its own project, optimizer and export
        # routes. Sensor estimates, patent adapters and legacy file writes are
        # specific to the older workbench.
        workbench_names = {
            "patent_status", "patent_companies", "patent_search", "patent_open",
            "check_examples", "save_model", "patch_sensor", "analysis_summary",
            "quick_optimize", "patch_model_settings",
        }
        router.routes[:] = [route for route in router.routes if route.name not in workbench_names]
    return router
