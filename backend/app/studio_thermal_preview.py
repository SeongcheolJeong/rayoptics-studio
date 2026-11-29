"""Apply one isothermal prescription per temperature and compare its geometric PSF."""
from __future__ import annotations

import math
from typing import Literal

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from rayoptics.parax.firstorder import compute_first_order
from rayoptics.raytr.traceerror import TraceError

from .service import RayOpticsStore
from .studio_analysis import mm_per_unit, pupil_grid, selection
from .studio_export import _kernel, _radial_points
from .studio_thermal import thermal_model
from .studio_thermal_settings import ThermalSweepSettings


class ThermalPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thermal: ThermalSweepSettings | None = None
    field_index: int = Field(default=0, ge=0, alias="fieldIndex")
    wavelength_index: int | None = Field(default=None, ge=0, alias="wavelengthIndex")
    sampling: Literal[9, 15, 17, 21, 25, 31, 33] = 17


def thermal_preview(model, settings, request):
    _, wavelength = selection(model, request.field_index, request.wavelength_index)
    pupil = pupil_grid(request.sampling)
    ray_sets, states, warnings = [], [], []
    reference_index = settings.temperatures_c.index(settings.reference_temperature_c)
    reference_provenance = None
    for temperature in settings.temperatures_c:
        try:
            trial, info = thermal_model(model, temperature, settings)
            factor = mm_per_unit(trial)
            seq = trial.seq_model
            specs = trial.optical_spec
            field = specs.field_of_view.fields[request.field_index]
            shift = float(specs.defocus.get_focus())
            _, points = _radial_points(trial, field, wavelength, pupil, shift)
            points = points * factor
            paraxial = compute_first_order(trial, seq.stop_surface, wavelength).fod
            efl = paraxial.efl * factor
            focus_offset = (paraxial.img_dist - seq.gaps[-1].thi - shift) * factor * 1000
            if not all(math.isfinite(v) for v in (efl, focus_offset)) or not efl:
                raise ValueError("A finite powered imaging system is required to report focus drift.")
        except (ValueError, TraceError, ArithmeticError, np.linalg.LinAlgError) as exc:
            raise ValueError(f"{temperature:g} °C · {exc}") from exc
        if temperature == settings.reference_temperature_c:
            reference_provenance = info
        warnings.extend(info.get("warnings", []))
        if len(points) < len(pupil):
            warnings.append(f"{temperature:g} °C · {len(points)}/{len(pupil)} pupil rays reached the sensor.")
        centroid = points.mean(axis=0)
        rms = np.sqrt(np.mean(np.sum((points - centroid) ** 2, axis=1)))
        ray_sets.append(points)
        states.append({
            "temperatureC": temperature, "eflMm": float(efl), "focusOffsetUm": float(focus_offset),
            "spotRmsUm": float(rms * 1000), "attempted": len(pupil), "traced": len(points),
        })

    # Place all temperatures on one physical grid and retain the chief-ray frame.
    # A radius based on the global maximum leaves one border pixel for deposition.
    size = 65
    extent = max(np.max(np.abs(points)) for points in ray_sets)
    spacing_mm = max(float(extent) / (size // 2 - 1), 1e-9)
    for state, points in zip(states, ray_sets, strict=True):
        state["psf"] = _kernel(points, size, spacing_mm).tolist()
    return {
        "fieldIndex": request.field_index, "wavelengthNm": wavelength, "sampling": request.sampling,
        "referenceTemperatureC": settings.reference_temperature_c, "referenceIndex": reference_index,
        "gridSize": size, "pixelSizeUm": spacing_mm * 1000, "states": states,
        "provenance": reference_provenance, "warnings": list(dict.fromkeys(warnings)),
    }


def thermal_preview_router(store: RayOpticsStore) -> APIRouter:
    router = APIRouter(prefix="/api/models/{model_id}")

    def active(model_id):
        if model_id not in store.sessions:
            raise HTTPException(404, "Model session has expired. Reopen the lens.")
        return store.sessions[model_id]

    @router.patch("/studio/thermal-settings")
    def save_settings(model_id: str, settings: ThermalSweepSettings):
        session = active(model_id)
        metadata = {**session.workbench_metadata, "thermal": settings.model_dump(by_alias=True)}
        # The draft writer atomically publishes the model and its new metadata.
        try:
            draft = store.autosave_draft(model_id, workbench=metadata)
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"thermal": metadata["thermal"], "draft": draft.model_dump(by_alias=True)}

    @router.post("/analysis/thermal")
    def analyze(model_id: str, request: ThermalPreviewRequest):
        session = active(model_id)
        try:
            settings = request.thermal or ThermalSweepSettings.from_session(session)
            return thermal_preview(session.opt_model, settings, request)
        except (ValueError, TraceError, ArithmeticError) as exc:
            raise HTTPException(422, str(exc)) from exc

    return router
