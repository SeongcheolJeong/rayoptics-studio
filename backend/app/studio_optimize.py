"""Bounded, read-only proposals using a local Gaussian process and RayOptics."""

from __future__ import annotations

import copy
import math
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from rayoptics.raytr.traceerror import TraceError
from scipy.linalg import cho_factor, cho_solve
from scipy.spatial.distance import cdist
from scipy.stats import qmc

from .service import ModelSession, RayOpticsStore
from .studio_analysis import pupil_grid, sample_field


class OptimizeRequest(BaseModel):
    objective: Literal["balanced", "spot", "distortion"] = "balanced"
    max_evaluations: int = Field(alias="maxEvaluations", default=12, ge=8, le=40)
    range_pct: float = Field(alias="rangePct", default=5, ge=0.5, le=12, allow_inf_nan=False)


def _trace_metrics(store, model):
    first_order = store._first_order_values(model)
    field_spec = model.optical_spec.field_of_view
    pupils = pupil_grid(7)
    wave = store._reference_wavelength_nm(model)
    spots, distortions, throughput = [], [], []
    for fi, field in enumerate(field_spec.fields):
        ideal = store._ideal_image_height(field_spec, field, first_order)
        trace = sample_field(model, fi, wave, pupils, ideal, include_mtf=False)
        if trace["rmsUm"] is None or trace["traced"] < len(pupils) / 2 or trace["craDeg"] is None:
            raise ValueError(
                "A chief ray and at least half the pupil rays must reach each design field."
            )
        spots.append(trace["rmsUm"])
        throughput.append(trace["traced"] / len(pupils))
        if ideal > 1e-12:
            if trace["distortionPct"] is None:
                raise ValueError("The off-axis image height is undefined.")
            distortions.append(abs(trace["distortionPct"]))
    efl = first_order.get("efl")
    if not spots or efl is None or abs(efl) < 1e-8:
        raise ValueError("A valid imaging focal length and at least one design field are required.")
    metrics = dict(
        spotRmsUm=max(spots),
        distortionPct=max(distortions, default=None),
        eflMm=efl,
        minThroughput=min(throughput),
    )
    if not all(math.isfinite(value) for value in metrics.values() if value is not None):
        raise ValueError("RayOptics returned a nonfinite optical metric.")
    return metrics


def _merit(metrics, baseline, objective):
    # Scale both terms to the initial design and regularize near-perfect baselines.
    spot = metrics["spotRmsUm"] / max(baseline["spotRmsUm"], 1e-3)
    distortion = metrics["distortionPct"]
    if objective == "spot" or distortion is None:
        return spot
    distortion /= max(baseline["distortionPct"], 0.5)
    if objective == "distortion":
        return distortion
    return 0.8 * spot + 0.2 * distortion


def _variables(store, session, baseline):
    model = session.opt_model
    sm = model.seq_model
    variables = store._optimization_variables(session)
    if not variables and not session.surface_variables:
        powered = [
            i
            for i in range(1, len(sm.ifcs) - 1)
            if hasattr(sm.ifcs[i], "profile") and abs(sm.ifcs[i].profile_cv) > 1e-8
        ]
        indices = [powered[0], *powered[-1:]] if powered else []
        variables = [dict(surface_index=i, token="R") for i in dict.fromkeys(indices)]
        if len(sm.gaps) >= 2 and sm.gaps[-1].thi > 0:
            variables.append(dict(surface_index=len(sm.gaps) - 1, token="T"))
    if not variables or len(variables) > 8:
        raise ValueError(
            "Choose between one and eight free surface parameters for this local search."
        )
    variables = [dict(v) for v in variables]
    for var in variables:
        value = store._read_optimization_variable(model, var)
        token = var["token"]
        if token in ("R", "K") and not hasattr(sm.ifcs[var["surface_index"]], "profile"):
            raise ValueError("An ideal thin lens has optical power instead of a surface profile.")
        if value is None or (token in ("SD", "T") and value <= 0):
            raise ValueError(
                "Search requires finite variables and positive thicknesses or apertures."
            )
        if token == "SD" and (sm.do_apertures or sm.ifcs[var["surface_index"]].clear_apertures):
            raise ValueError(
                "This semi-diameter is controlled by RayOptics. Select another variable."
            )
        name, unit = {
            "R": ("curvature", "mm⁻¹"),
            "T": ("thickness", "mm"),
            "K": ("conic", ""),
            "SD": ("semi-diameter", "mm"),
        }[token]
        var.update(before=value, label=f"S{var['surface_index']} {name}", unit=unit)
        var["scale"] = abs(value) or (1 / abs(baseline["eflMm"]) if token == "R" else 1.0)
    return variables


def _choose_next(samples, losses, pool):
    """Select a new point by the lower confidence bound of an RBF Gaussian process."""
    observations = np.asarray(samples)
    length_squared = max(0.5, observations.shape[1] / 2)
    gram = np.exp(-0.5 * cdist(observations, observations, "sqeuclidean") / length_squared)
    gram.flat[:: len(gram) + 1] += 1e-6
    factor = cho_factor(gram)
    cross = np.exp(-0.5 * cdist(observations, pool, "sqeuclidean") / length_squared)
    y = np.asarray(losses)
    mean = y.mean() + cross.T @ cho_solve(factor, y - y.mean())
    variance = np.maximum(0, 1 - np.sum(cross * cho_solve(factor, cross), axis=0))
    acquisition = mean - 0.45 * max(y.std(), 0.025) * np.sqrt(variance)
    return int(np.argmin(acquisition))


def optimize(store: RayOpticsStore, session: ModelSession, request: OptimizeRequest):
    base = session.opt_model
    if base.system_spec.dimensions != "mm":
        raise ValueError("The local optimizer currently accepts millimetre prescriptions.")
    before = _trace_metrics(store, base)
    if request.objective == "distortion" and before["distortionPct"] is None:
        raise ValueError("Add an off-axis design field to optimize distortion.")
    variables = _variables(store, session, before)
    dim = len(variables)
    baseline_loss = _merit(before, before, request.objective)
    rng = np.random.default_rng(247)
    pool = qmc.LatinHypercube(dim, seed=247).random(300) * 2 - 1
    pool = np.vstack([np.eye(dim), -np.eye(dim), pool, pool * 0.15, pool * 0.025])
    # A space-filling pilot gives the surrogate measured starting observations.
    pilot = (
        qmc.LatinHypercube(dim, seed=371).random(min(request.max_evaluations // 2, 2 * dim + 1)) * 2
        - 1
    )
    # Corrected lenses often need sub-percent adjustment; initialize several length scales.
    pilot *= np.geomspace(0.025, 1, len(pilot))[:, None]
    samples, losses = [np.zeros(dim)], [np.log1p(baseline_loss)]
    history = [dict(evaluation=1, merit=baseline_loss)]
    best_loss, after, best_model, best_values = baseline_loss, before, None, None
    for index in range(request.max_evaluations - 1):
        if index < len(pilot):
            point = pilot[index]
        else:
            # Include local refinements around the current best observed feasible design.
            local = np.clip(
                samples[int(np.argmin(losses))] + rng.normal(0, 0.22, size=(40, dim)), -1, 1
            )
            candidates = np.vstack([pool, local])
            candidates = candidates[cdist(candidates, samples).min(axis=1) > 1e-5]
            point = candidates[_choose_next(samples, losses, candidates)]
        values = [
            v["before"] + p * v["scale"] * request.range_pct / 100
            for v, p in zip(variables, point, strict=True)
        ]
        merit = None
        trial = copy.deepcopy(base)
        try:
            if not all(
                store._write_optimization_variable(trial, var, val)
                for var, val in zip(variables, values, strict=True)
            ):
                raise ValueError("Parameter outside supported range.")
            trial.update_model()
            measured = _trace_metrics(store, trial)
            efl_change = abs(measured["eflMm"] / before["eflMm"] - 1)
            if efl_change <= 0.03 and measured["minThroughput"] >= before["minThroughput"] - 1e-9:
                merit = _merit(measured, before, request.objective)
                if merit < best_loss - 1e-7:
                    best_loss, after, best_model, best_values = merit, measured, trial, values
        except (TraceError, ValueError, ArithmeticError, RuntimeError, np.linalg.LinAlgError):
            pass  # Invalid optical designs are infeasible observations of the constrained search.
        samples.append(point)
        losses.append(
            np.log1p(merit)
            if merit is not None
            else max(max(losses), np.log1p(baseline_loss * 8 + 1))
        )
        history.append(dict(evaluation=index + 2, merit=merit))
    moves = (
        []
        if best_values is None
        else [
            dict(label=v["label"], before=v["before"], after=value, unit=v["unit"])
            for v, value in zip(variables, best_values, strict=True)
            if abs(v["before"] - value) > 1e-12
        ]
    )
    result = dict(
        objective=request.objective,
        method="Gaussian process · lower confidence bound",
        status="improved" if best_model is not None else "no-change",
        before=before,
        after=after,
        moves=moves,
        history=history,
        evaluations=len(history),
        improvementPct=100 * (baseline_loss - best_loss) / max(baseline_loss, 1e-12),
        message=(
            "Worst field at the reference wavelength. EFL within 3%. "
            "Minimum pupil throughput preserved."
        ),
    )
    return result, best_model
