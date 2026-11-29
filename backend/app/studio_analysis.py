"""Numerical plot data for the workbench, in explicit display units."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from rayoptics.raytr import trace
from rayoptics.raytr.traceerror import TraceError
from rayoptics.oprops.thinlens import ThinLens


def mm_per_unit(model: Any) -> float:
    factors = {
        "mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8,
        "meters": 1000.0, "inches": 25.4, "feet": 304.8,
    }
    unit = model.system_spec.dimensions.lower()
    if unit not in factors:
        raise ValueError(f"Unsupported model length unit: {unit}.")
    return factors[unit]


def selection(model: Any, field_index: int | None, wavelength_index: int | None):
    spec = model.optical_spec
    wavelengths = spec.spectral_region
    wi = wavelengths.reference_wvl if wavelength_index is None else wavelength_index
    if not 0 <= wi < len(wavelengths.wavelengths):
        raise ValueError("Analysis wavelength index is out of range.")
    field_count = len(spec.field_of_view.fields)
    if field_index is not None and not 0 <= field_index < field_count:
        raise ValueError("Analysis field index is out of range.")
    indices = range(field_count) if field_index is None else [field_index]
    return indices, float(wavelengths.wavelengths[wi])


def _trace_ray(model, field, wavelength, pupil):
    try:
        result = trace.trace_ray(
            model, pupil, field, wavelength, check_apertures=True,
            apply_vignetting=False, rayerr_filter="summary",
        )
    except (ValueError, ArithmeticError, np.linalg.LinAlgError):
        return None
    if result.err is None and result.pkg and len(result.pkg.ray) == len(model.seq_model.ifcs):
        return result.pkg.ray
    return None


def _project(point, factor):
    return {"z": float(point[2]) * factor, "y": float(point[1]) * factor}


def optical_layout(model, field_index=None, wavelength_index=None):
    indices, wavelength = selection(model, field_index, wavelength_index)
    factor = mm_per_unit(model)
    seq = model.seq_model
    transforms = seq.gbl_tfrms
    surfaces, rays, ray_fields, warnings = [], [], [], []
    for idx, ifc in enumerate(seq.ifcs[1:], 1):
        rotation, origin = transforms[idx]
        aperture = float(ifc.surface_od())
        lower, upper = ifc.get_y_aperture_extent()
        profile = []
        skipped = 0
        with np.errstate(invalid="ignore"):
            for y in np.linspace(lower, upper, 81):
                try:
                    sag = 0.0 if isinstance(ifc, ThinLens) else ifc.profile.sag(0.0, y)
                except (ValueError, TraceError, ArithmeticError):
                    skipped += 1
                    continue
                point = rotation @ [0.0, y, sag] + origin
                if np.isfinite(point).all():
                    profile.append(_project(point, factor))
                else:
                    skipped += 1
        if skipped:
            warnings.append(f"S{idx}: {skipped} profile samples outside the defined surface.")
        cv = 0.0 if isinstance(ifc, ThinLens) else ifc.profile_cv
        gap = seq.gaps[idx] if idx < len(seq.gaps) else None
        surfaces.append({
            "index": idx, "label": ifc.label or ("IMG" if gap is None else str(idx)),
            "z": float(origin[2]) * factor, "semiDiameter": aperture * factor,
            "radius": factor / cv if cv and np.isfinite(cv) else None,
            "mode": ifc.interact_mode, "isStop": idx == seq.stop_surface,
            "glass": gap.medium.name() if gap else "", "profile": profile,
        })

    # Preserve true incoming angles for infinite-conjugate models while drawing
    # only a short segment upstream of the first optical surface.
    z_vertices = [origin[2] for _, origin in transforms[1:]]
    span = max(np.ptp(z_vertices), max(s["semiDiameter"] / factor for s in surfaces))
    for fi in indices:
        field = model.optical_spec.field_of_view.fields[fi]
        missed = 0
        for height in np.linspace(-0.96, 0.96, 7):
            ray = _trace_ray(model, field, wavelength, [0.0, float(height)])
            if ray is None:
                missed += 1
                continue
            hits = [rotation @ seg.p + origin for seg, (rotation, origin) in zip(ray, transforms)]
            incoming = transforms[0][0] @ ray[0].d
            length = min(float(np.linalg.norm(hits[1] - hits[0])), 0.22 * span)
            hits[0] = hits[1] - incoming * length
            if not np.isfinite(hits).all():
                missed += 1
                continue
            rays.append([_project(point, factor) for point in hits])
            ray_fields.append(fi)
        if missed:
            warnings.append(f"F{fi + 1}: {missed} of 7 layout rays clipped or untraceable.")
    return {
        "surfaces": surfaces, "rays": rays, "rayFields": ray_fields,
        "warnings": warnings, "wavelengthNm": wavelength, "units": "mm",
    }


def pupil_grid(sampling):
    coordinates = np.linspace(-1.0, 1.0, sampling)
    return [[float(x), float(y)] for x in coordinates for y in coordinates if x*x + y*y <= 1.0 + 1e-12]


def _image_hit(ray, focus):
    if not ray:
        return None
    last = ray[-1]
    if abs(last.d[2]) < 1e-12:
        return None
    # RayOptics focus_shift is an axial shift from the nominal image surface.
    hit = last.p + last.d * (focus / last.d[2])
    return hit if np.isfinite(hit).all() else None


def _mtf_samples(centered_mm):
    # OTF of equal-weight point impulses at ray intercepts. Both slices share
    # DC normalization. This is the sampled geometric PSF, with no wave optics.
    frequencies = np.linspace(0.0, 100.0, 101)
    mtf = np.abs(np.exp(-2j * np.pi * frequencies[:, None, None] * centered_mm[None, :, :]).mean(axis=1))
    return [
        {"frequency": float(frequency), "x": float(x), "y": float(y)}
        for frequency, (x, y) in zip(frequencies, mtf)
    ]


def sample_field(model, field_index, wavelength, pupils, ideal_image_height, *, include_mtf=True):
    spec = model.optical_spec
    field, _, focus = spec.lookup_fld_wvl_focus(field_index)
    points = []
    chief = None
    for pupil in pupils:
        ray = _trace_ray(model, field, wavelength, pupil)
        hit = _image_hit(ray, focus)
        if hit is not None:
            points.append(hit[:2])
        if pupil == [0.0, 0.0]:
            chief = ray
    # Even grids have no central pupil sample.
    if not any(pupil == [0.0, 0.0] for pupil in pupils):
        chief = _trace_ray(model, field, wavelength, [0.0, 0.0])
    distortion = cra = None
    chief_hit = _image_hit(chief, focus)
    if chief_hit is not None:
        if ideal_image_height > 1e-12:
            distortion = 100.0 * (float(np.linalg.norm(chief_hit[:2])) / ideal_image_height - 1.0)
        d = chief[-1].d
        cra = math.degrees(math.atan2(math.hypot(d[0], d[1]), abs(d[2])))

    radius = math.hypot(field.x, field.y)
    if spec.field_of_view.is_relative:
        radius *= abs(spec.field_of_view.value)
    unit = "°" if spec.field_of_view.key[-1] == "angle" else f" {model.system_spec.dimensions}"
    field_label = f"F{field_index + 1} · {radius:.4g}{unit}"
    result = {
        "fieldIndex": field_index, "fieldLabel": field_label, "attempted": len(pupils),
        "traced": len(points), "rmsUm": None, "distortionPct": distortion,
        "craDeg": cra, "spots": [], "mtf": [],
    }
    if not points:
        return result
    points = np.asarray(points)
    centered = (points - points.mean(axis=0)) * mm_per_unit(model)
    result["spots"] = [{"x": float(x), "y": float(y)} for x, y in centered * 1000.0]
    if len(points) >= 6:
        result["rmsUm"] = 1000.0 * math.sqrt(float(np.mean(np.sum(centered**2, axis=1))))
        if include_mtf:
            result["mtf"] = _mtf_samples(centered)
    return result
