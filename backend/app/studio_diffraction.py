"""Monochromatic scalar pupil propagation for finite-conjugate imaging optics."""

from __future__ import annotations

import copy
import math
from collections import Counter
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from rayoptics.raytr import trace, waveabr
from rayoptics.raytr.traceerror import TraceError, TraceRayBlockedError

from .studio_analysis import mm_per_unit, selection
from .studio_wave_grid import WaveNode, WaveSupportSamplingError


class DiffractionRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    sampling: Literal[17, 33, 65, 129, 257] = 33
    auto_sampling: bool = Field(default=False, alias="autoSampling")
    field_index: int = Field(default=0, alias="fieldIndex", ge=0)
    wavelength_index: int | None = Field(default=None, alias="wavelengthIndex", ge=0)


class PupilDiagnosticError(ValueError):
    def __init__(self, message, accounting):
        super().__init__(message)
        self.accounting = accounting


class PupilSamplingError(PupilDiagnosticError):
    """The adjacent OPD exceeds the spatial Nyquist limit of this pupil grid."""


def pupil_error_payload(error):
    """Retain a human-readable detail even when the export adds node/temperature context."""
    payload = {"detail": str(error)}
    cause = error
    while cause is not None:
        if isinstance(cause, PupilDiagnosticError):
            payload["pupilAccounting"] = cause.accounting
            break
        cause = cause.__cause__
    return payload


class _PupilAccounting:
    def __init__(self, surfaces):
        self.surfaces = surfaces
        self.blocked = Counter()
        self.failures = {}

    def surface_index(self, error):
        index = getattr(error, "surf", None)
        if isinstance(index, (int, np.integer)) and 0 <= index < len(self.surfaces):
            return int(index)
        interface = getattr(error, "ifc", None)
        return next((i for i, ifc in enumerate(self.surfaces) if ifc is interface), None)

    def surface_label(self, index):
        return (getattr(self.surfaces[index], "label", None) or None) if index is not None else None

    def failure(self, category, kind, message, index=None):
        key = (category, kind, index)
        if key not in self.failures:
            self.failures[key] = dict(
                category=category, kind=kind, message=message, surfaceIndex=index,
                surfaceLabel=self.surface_label(index), count=0
            )
        self.failures[key]["count"] += 1

    def trace_error(self, error):
        index = self.surface_index(error)
        if isinstance(error, TraceRayBlockedError):
            self.blocked[index] += 1
            return
        kind = type(error).__name__
        known_messages = {
            "TraceMissedSurfaceError": "The ray missed the next surface.",
            "TraceTIRError": "Total internal reflection prevented transmission.",
            "TraceEvanescentRayError": "The diffracted order was evanescent.",
        }
        message = known_messages.get(kind)
        if message is None:
            message = str(error)[:240] or "RayOptics did not complete the ray trace."
        self.failure("trace", kind, message, index)

    def result(self, attempted, valid):
        counts = Counter()
        for item in self.failures.values():
            counts[item["category"]] += item["count"]
        unresolved = sum(counts.values())
        blocked_surfaces = sorted(self.blocked, key=lambda i: (i is None, i))
        return dict(
            attempted=attempted, valid=valid, apertureBlocked=sum(self.blocked.values()),
            traceFailed=counts["trace"], incompleteRay=counts["incomplete"],
            opdFailed=counts["opd"], unresolved=unresolved,
            status="partial" if unresolved else "complete",
            blockedBySurface=[
                dict(surfaceIndex=i, surfaceLabel=self.surface_label(i), count=self.blocked[i])
                for i in blocked_surfaces
            ],
            failures=list(self.failures.values()),
        )


def _pupil_messages(accounting):
    attempted = accounting["attempted"]
    messages = []
    if accounting["apertureBlocked"]:
        messages.append(
            f"{accounting['apertureBlocked']}/{attempted} pupil samples were blocked by apertures."
        )
    if accounting["unresolved"]:
        messages.append(
            f"{accounting['unresolved']}/{attempted} pupil samples were unresolved "
            f"(trace: {accounting['traceFailed']}, incomplete ray: {accounting['incompleteRay']}, "
            f"OPD: {accounting['opdFailed']}). The FFT omits these samples; "
            "their physical transmission is unknown."
        )
    return messages


def propagate_pupil(waves, pupil_step, exit_radius_mm, reference_distance_mm, wavelength_in_medium_mm, *, array_psf=False):
    """FFT a pupil indexed [y, x]; NaNs denote zero transmitted amplitude."""
    good = np.isfinite(waves)
    if np.count_nonzero(good) < 12:
        raise ValueError("Too few transmitted rays with finite OPD to sample a pupil.")
    centered_opd = waves[good] - waves[good].mean()
    pupil = np.zeros(waves.shape, dtype=complex)
    # RayOptics' OPD contains chief OPL minus ray OPL. The negative phase
    # below preserves image-coordinate handedness with NumPy's forward FFT.
    pupil[good] = np.exp(-2j * np.pi * centered_opd)

    # At least 2× padding prevents circular overlap in the OTF autocorrelation.
    size = 1 << math.ceil(math.log2(2 * waves.shape[0]))
    impulse = np.fft.fftshift(np.fft.fft2(pupil, s=(size, size), axes=(0, 1)))
    psf = np.abs(impulse)**2
    psf /= psf.sum()
    otf = np.abs(np.fft.fft2(np.fft.ifftshift(psf)))
    otf /= otf[0, 0]

    # Scalar Fraunhofer scaling with RayOptics' reference sphere and paraxial
    # exit-pupil radius. The normalized pupil runs from -1 to +1 in each axis.
    pitch = wavelength_in_medium_mm * reference_distance_mm / (size * exit_radius_mm * pupil_step)
    cutoff = 2 * exit_radius_mm / (wavelength_in_medium_mm * reference_distance_mm)
    frequency_step = 1 / (size * pitch)
    last = min(size // 2, round(cutoff / frequency_step))
    mtf = [{"frequency": i * frequency_step, "x": float(otf[0, i]), "y": float(otf[i, 0])}
           for i in range(last + 1)]
    return {
        "psf": psf if array_psf else psf.tolist(), "fftSize": size, "centerIndex": size // 2,
        "pixelSizeUm": pitch * 1000, "cutoffLpMm": cutoff, "mtf": mtf,
        "opdRmsWaves": float(np.sqrt(np.mean(centered_opd**2))),
    }


def diffraction(model, request, *, array_psf=False):
    if not request.auto_sampling:
        return _diffraction_once(model, request, array_psf=array_psf)
    data, _ = adaptive_diffraction(model, request, chief_xy=(0, 0), extended=True)
    if not array_psf:
        data["psf"] = data["psf"].tolist()
    return data


def adaptive_diffraction(model, request, *, chief_xy, extended):
    """Refine only for unresolved OPD or insufficient native FFT support."""
    retries = []
    levels = (33, 65, 129, 257) if extended else (33, 65)
    for sampling in levels:
        trial = request.model_copy(update={"sampling": sampling})
        data = None
        try:
            data = _diffraction_once(model, trial, array_psf=True)
            node = WaveNode.from_diffraction(data, chief_xy)
            data["samplingRetries"] = retries
            return data, node
        except (PupilSamplingError, WaveSupportSamplingError) as exc:
            accounting = (
                exc.accounting if isinstance(exc, PupilSamplingError) else data["pupilAccounting"]
            )
            if sampling == levels[-1]:
                message = f"Maximum pupil sampling ({sampling} × {sampling}): {exc}"
                if not extended:
                    message += " Extended diffraction sampling supports up to 257 × 257."
                raise PupilDiagnosticError(message, accounting) from exc
            retries.append(dict(sampling=sampling, reason=str(exc), pupilAccounting=accounting))
        except ValueError as exc:
            if data is not None:
                raise PupilDiagnosticError(str(exc), data["pupilAccounting"]) from exc
            raise


def _diffraction_once(model, request, *, array_psf):
    # Chief-ray aiming is wavelength-dependent and updates RayOptics field
    # caches. A field copy retains the parent optical spec without modifying
    # the live design or the aim used by other plots.
    _, wavelength = selection(model, request.field_index, request.wavelength_index)
    spec = model.optical_spec
    field, _, focus = spec.lookup_fld_wvl_focus(request.field_index)
    field = copy.copy(field)
    field.chief_ray = None
    field.ref_sphere = None
    seq = model.seq_model
    if spec.conjugate_type("image") != "finite":
        raise ValueError("A finite image plane is required for a PSF in micrometers.")
    if any(ifc.decenter is not None for ifc in seq.ifcs) or seq.ifcs[-1].profile_cv != 0:
        raise ValueError("Physical PSF axes require a centered prescription and a planar image surface.")
    if any(getattr(ifc, "phase_element", None) is not None for ifc in seq.ifcs):
        raise ValueError("Phase elements require their own pupil transmission model for diffraction analysis.")
    fod = model["analysis_results"]["parax_data"].fod
    try:
        reference, chief = trace.setup_pupil_coords(model, field, wavelength, focus)
    except (TraceError, ValueError, ArithmeticError, TypeError, IndexError) as exc:
        raise ValueError("The selected field could not establish a reference sphere.") from exc
    if len(chief[0].ray) != len(seq.ifcs):
        raise ValueError("The selected field's chief ray did not reach the image surface.")
    mm = mm_per_unit(model)
    exit_radius = abs(float(fod.exp_radius)) * mm
    distance = abs(float(reference[2])) * mm
    n_image = seq.gaps[-1].medium.rindex(wavelength)
    if not all(math.isfinite(v) and v > 0 for v in (exit_radius, distance, n_image)):
        raise ValueError("A finite exit pupil and image-space refractive index are required.")
    if exit_radius / distance > 0.5:
        raise ValueError("The exit pupil subtends too large an angle for this paraxial scalar PSF scale.")

    n = request.sampling
    nodes = np.linspace(-1.0, 1.0, n)
    disk = nodes[:, None]**2 + nodes[None, :]**2 <= 1.0 + 1e-12
    waves = np.full((n, n), np.nan)
    wavelength_native = model.nm_to_sys_units(wavelength)
    records = _PupilAccounting(seq.ifcs)
    for iy, ix in np.argwhere(disk):
        try:
            result = trace.trace_ray(
                model, [nodes[ix], nodes[iy]], field, wavelength,
                apply_vignetting=False, check_apertures=True, rayerr_filter="summary",
            )
        except (TraceError, ValueError, ArithmeticError) as exc:
            records.trace_error(exc)
            continue
        if result.err is not None:
            records.trace_error(result.err)
            continue
        if result.pkg is None or result.pkg.ray is None:
            records.failure("incomplete", "MissingRay", "RayOptics returned no ray path.")
            continue
        if len(result.pkg.ray) != len(seq.ifcs):
            records.failure(
                "incomplete", "IncompleteRay", "The ray path did not reach every interface."
            )
            continue
        try:
            opd = waveabr.wave_abr_full_calc(
                fod, field, wavelength, focus, result.pkg, chief, reference
            ) / wavelength_native
        except (TraceError, ValueError, ArithmeticError, TypeError) as exc:
            records.failure("opd", type(exc).__name__, str(exc)[:240] or "OPD calculation failed.")
            continue
        if np.isfinite(opd):
            waves[iy, ix] = opd
        else:
            records.failure("opd", "NonfiniteOPD", "The calculated OPD was not finite.")

    valid = np.isfinite(waves)
    attempted, transmitted = int(disk.sum()), int(valid.sum())
    accounting = records.result(attempted, transmitted)
    warnings = _pupil_messages(accounting)
    if transmitted < 12:
        message = f"Only {transmitted}/{attempted} pupil rays returned finite OPD."
        raise PupilDiagnosticError(" ".join([message, *warnings]), accounting)
    differences = np.concatenate([np.diff(waves, axis=axis).ravel() for axis in (0, 1)])
    adjacent = np.abs(differences[np.isfinite(differences)])
    if not len(adjacent):
        raise PupilDiagnosticError("The traced pupil has no contiguous samples.", accounting)
    largest = float(adjacent.max())
    if largest >= 0.5:
        raise PupilSamplingError(
            f"Pupil OPD changes by {largest:.2f} waves per sample at {n} × {n}. "
            + ("Increase the pupil sampling." if n < 257 else
               "The wavefront exceeds the supported sampling at this field and focus."),
            accounting,
        )
    if largest > 0.35:
        warnings.append(f"Maximum adjacent OPD step is {largest:.2f} waves. Check convergence at higher sampling.")
    return {
        "fieldIndex": request.field_index, "wavelengthNm": wavelength, "sampling": n,
        "maxAdjacentOpdWaves": largest,
        "pupilAccounting": accounting,
        "validSamples": transmitted, "attemptedSamples": attempted, "warnings": warnings,
        **propagate_pupil(waves, 2 / (n - 1), exit_radius, distance, wavelength * 1e-6 / n_image, array_psf=array_psf),
    }
