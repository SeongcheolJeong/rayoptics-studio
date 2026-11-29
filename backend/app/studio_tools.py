"""Opt-in local optimization and portable optical inputs for the studio."""

from __future__ import annotations

import copy
import json
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from rayoptics.raytr.traceerror import TraceError

from .schemas import ModelResponse
from .service import RayOpticsStore
from .studio_diffraction import pupil_error_payload
from .studio_export import optical_export
from .studio_optimize import OptimizeRequest, optimize
from .studio_thermal_settings import ThermalSweepSettings


class ApplyRequest(BaseModel):
    proposal_id: str = Field(alias="proposalId")


class ExportRequest(BaseModel):
    accept_approximate_radiometry: bool = Field(default=False, alias="acceptApproximateRadiometry")
    temperature_mode: Literal["all", "nominal"] | None = Field(
        default=None, alias="temperatureMode"
    )
    thermal: ThermalSweepSettings | None = None
    diffraction_sampling: Literal["standard", "extended"] = Field(
        default="standard", alias="diffractionSampling"
    )
    psf_kind: Literal["geometric", "diffraction"] = Field(default="geometric", alias="psfKind")


def studio_tools_router(store: RayOpticsStore) -> APIRouter:
    router = APIRouter(prefix="/api/models/{model_id}/studio")
    proposals = {}

    def active(model_id):
        if model_id not in store.sessions:
            raise HTTPException(404, "The model session has expired. Reopen the prescription.")
        return store.sessions[model_id]

    def snapshot(model_id):
        with store.rayoptics_lock:
            original = active(model_id)
            # Solver scratch data and ray caches belong to this request; skip undo history.
            session = copy.copy(original)
            session.surface_variables = copy.deepcopy(original.surface_variables)
            session.workbench_metadata = copy.deepcopy(original.workbench_metadata)
            session.opt_model = copy.deepcopy(original.opt_model)
            return session

    @router.post("/optimize")
    def propose(model_id: str, payload: OptimizeRequest):
        session = snapshot(model_id)
        try:
            result, candidate = optimize(store, session, payload)
        except (ValueError, TraceError) as exc:
            raise HTTPException(422, str(exc)) from exc
        proposal_id = None
        with store.rayoptics_lock:
            if active(model_id).last_updated_at != session.last_updated_at:
                raise HTTPException(
                    409, "The design changed during optimization. Run a fresh search."
                )
            proposals.pop(model_id, None)
            if candidate is not None:
                proposal_id = uuid4().hex
                proposals[model_id] = (proposal_id, session.last_updated_at, candidate)
        return {**result, "proposalId": proposal_id}

    @router.post("/apply", response_model=ModelResponse)
    def apply(model_id: str, payload: ApplyRequest):
        with store.rayoptics_lock:
            session = active(model_id)
            proposal = proposals.get(model_id)
            if (
                not proposal
                or proposal[0] != payload.proposal_id
                or proposal[1] != session.last_updated_at
            ):
                raise HTTPException(
                    409, "This proposal is out of date. Run a fresh search before applying."
                )
            previous = session.opt_model
            session.opt_model = proposal[2]
            response = store._commit(session, previous, dirty=True)
            proposals.pop(model_id, None)
            if response.errors:
                raise HTTPException(422, " ".join(response.errors))
            return response

    @router.post("/export")
    def export(model_id: str, payload: ExportRequest):
        if not payload.accept_approximate_radiometry:
            raise HTTPException(422, "Accept unity radiometry to export this optical preview.")
        session = snapshot(model_id)
        try:
            # Existing single-state clients can send the original request unchanged.
            # The Studio UI requests all saved setpoints explicitly.
            include_all = payload.temperature_mode == "all" or (
                payload.temperature_mode is None and payload.thermal is not None
            )
            settings = None
            if include_all or payload.temperature_mode == "nominal" or payload.thermal is not None:
                settings = payload.thermal or ThermalSweepSettings.from_session(session)
            data = optical_export(
                store,
                session,
                thermal_settings=settings,
                include_all=include_all,
                psf_kind=payload.psf_kind,
                diffraction_sampling=payload.diffraction_sampling,
            )
            content = json.dumps(data, allow_nan=False, separators=(",", ":"))
        except (ValueError, TraceError) as exc:
            return JSONResponse(status_code=422, content=pupil_error_payload(exc))
        stem = re.sub(r"[^A-Za-z0-9._-]+", "-", data["name"]).strip("-.")[:80] or "lens"
        del data
        return Response(
            content,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}.optics.json"',
                "Cache-Control": "no-store",
            },
        )

    return router
