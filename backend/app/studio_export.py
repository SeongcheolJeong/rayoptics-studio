"""Export physically sampled optical transfer data from a live RayOptics prescription."""

from __future__ import annotations

import math

import numpy as np
from rayoptics.raytr.trace import trace_base
from rayoptics.raytr.traceerror import TraceError

from .studio_analysis import pupil_grid

# JSON materializes each float as a Python object. Five million optical samples
# correspond to ~100 MB of compact JSON, plus the native array and encoder buffers.
MAX_WAVE_OUTPUT_CELLS = 5_000_000
MAX_NATIVE_FFT_CELLS = 12_000_000  # 96 MB of float64 native FFT energy.


def _validate_wave_output_size(size, node_count):
    count = size * size * node_count
    if count > MAX_WAVE_OUTPUT_CELLS:
        raise ValueError(
            f"A {size}×{size} grid over {node_count} nodes needs {count:,} diffraction samples "
            f"(interactive limit {MAX_WAVE_OUTPUT_CELLS:,}). Export fewer fields, wavelengths "
            "or temperatures, or export one nominal state."
        )


def _check_radial_model(model):
    if model.system_spec.dimensions != "mm":
        raise ValueError("The CameraE2E export currently accepts millimetre prescriptions.")
    for surface in model.seq_model.ifcs:
        if (
            getattr(surface, "decenter", None) is not None
            or surface.interact_mode not in ("transmit", "dummy", "phantom")
            or type(getattr(surface, "profile", None)).__name__
            not in ("Spherical", "Conic", "EvenPolynomial", "RadialPolynomial")
            or getattr(surface, "phase_element", None) is not None
        ):
            raise ValueError(
                "Export requires a centered, rotationally symmetric transmitting lens."
            )
        for aperture in surface.clear_apertures:
            if type(aperture).__name__ != "Circular" or aperture.x_offset or aperture.y_offset:
                raise ValueError("CameraE2E radial PSFs require centered circular clear apertures.")


def _image_point(model, field, wavelength, pupil, focus):
    rays, _, _ = trace_base(
        model, pupil, field, wavelength, check_apertures=True, apply_vignetting=False
    )
    point, direction = np.asarray(rays[-1][0]), np.asarray(rays[-1][1])
    if abs(direction[2]) < 1e-12:
        raise ValueError("A ray is parallel to the image plane.")
    position = point[:2] + direction[:2] * (focus / direction[2])
    if not np.all(np.isfinite(position)):
        raise ValueError("RayOptics returned a nonfinite image intersection.")
    return position


def _radial_points(model, field, wavelength, pupil, focus, *, chief=None):
    if chief is None:
        try:
            chief = _image_point(model, field, wavelength, (0.0, 0.0), focus)
        except TraceError as exc:
            raise ValueError(
                f"Chief ray failed at {wavelength:g} nm ({type(exc).__name__})."
            ) from exc
    admitted = []
    for sample in pupil:
        try:
            admitted.append(_image_point(model, field, wavelength, sample, focus) - chief)
        except TraceError:
            continue
    if len(admitted) < 12:
        raise ValueError(
            f"Insufficient pupil coverage ({len(admitted)}/{len(pupil)} rays) at {wavelength:g} nm."
        )
    radius = float(np.linalg.norm(chief))
    # Rotate the sampled PSF into CameraE2E's +x radial frame before binning.
    x, y = chief / radius if radius > 1e-12 else (1.0, 0.0)
    return radius, np.asarray(admitted) @ np.array([[x, -y], [y, x]])


def _kernel(points, size, spacing):
    # Bilinear mass deposition at pixel centers. The common span encloses every ray.
    px, py = (points / spacing).T
    columns, rows = px + size // 2, size // 2 - py
    left, top = np.floor(columns).astype(int), np.floor(rows).astype(int)
    dx, dy = columns - left, rows - top
    kernel = np.zeros((size, size))
    for row, wy in ((top, 1 - dy), (top + 1, dy)):
        for col, wx in ((left, 1 - dx), (left + 1, dx)):
            np.add.at(kernel, (row, col), wx * wy)
    return kernel / len(points)


def _wave_sample(model, field_index, wavelength_index, chief, extended):
    from .studio_diffraction import DiffractionRequest, adaptive_diffraction

    request = DiffractionRequest(fieldIndex=field_index, wavelengthIndex=wavelength_index)
    data, node = adaptive_diffraction(model, request, chief_xy=chief, extended=extended)
    retry_reasons = data["samplingRetries"]
    return node, {
        "designFieldIndex": field_index,
        "wavelengthNm": data["wavelengthNm"],
        "pupilSampling": data["sampling"],
        "samplingRetryReason": retry_reasons[-1]["reason"] if retry_reasons else None,
        "samplingRetries": retry_reasons,
        "finiteOpdCount": data["validSamples"],
        "attemptedOpdCount": data["attemptedSamples"],
        "pupilAccounting": data["pupilAccounting"],
        "opdRmsWaves": data["opdRmsWaves"],
        "maxAdjacentOpdWaves": data["maxAdjacentOpdWaves"],
        "warnings": data["warnings"],
    }


def _trace_grid(store, model, name, psf_kind, temperature_count, remaining_native_cells, extended):
    _check_radial_model(model)
    osp = model.optical_spec
    fov = osp.field_of_view
    if fov.key not in (("object", "angle"), ("image", "height"), ("object", "height")):
        raise ValueError("Choose an object angle, object height or paraxial image height field.")
    if fov.key == ("object", "angle") and osp.conjugate_type("object") != "infinite":
        raise ValueError("Finite-conjugate export requires paraxial object or image heights.")
    first_order = store._first_order_values(model)
    efl, fno = first_order.get("efl"), first_order.get("fno")
    if not efl or efl <= 0 or not fno:
        raise ValueError("A positive imaging focal length and finite f-number are required.")
    fields = sorted(
        (
            (store._ideal_image_height(fov, field, first_order), i, field)
            for i, field in enumerate(fov.fields)
        ),
        key=lambda pair: pair[0],
    )
    # Every field at the same radius is equivalent for the centered models accepted above.
    radial_fields = []
    for height, index, field in fields:
        if not radial_fields or not math.isclose(radial_fields[-1][0], height, abs_tol=1e-12):
            radial_fields.append((height, index, field))
    if len(radial_fields) < 2 or radial_fields[0][0] > 1e-12:
        raise ValueError(
            "Define an on-axis field and an off-axis field for CameraE2E interpolation."
        )
    waves = sorted(set(float(w) for w in osp.spectral_region.wavelengths))
    if not waves or not all(math.isfinite(w) and w > 0 for w in waves):
        raise ValueError("Define at least one positive finite wavelength.")
    if len(radial_fields) * len(waves) > 128:
        raise ValueError("The interactive export supports up to 128 field/wavelength pairs.")
    heights = [field[0] for field in radial_fields]
    pupil = pupil_grid(17)
    shape = (len(radial_fields), len(waves))
    geometry = np.zeros(shape)
    counts = np.zeros(shape, dtype=int)
    samples = {}
    diagnostics = []
    native_cells = 0
    shift = float(osp.defocus.get_focus())
    for fi, (_, original_index, field) in enumerate(radial_fields):
        for wi, wavelength in enumerate(waves):
            try:
                chief = _image_point(model, field, wavelength, (0.0, 0.0), shift)
                radius, points = _radial_points(model, field, wavelength, pupil, shift, chief=chief)
                geometry[fi, wi], counts[fi, wi] = radius, len(points)
                if psf_kind == "diffraction":
                    native_wi = list(osp.spectral_region.wavelengths).index(wavelength)
                    samples[fi, wi], details = _wave_sample(
                        model, original_index, native_wi, chief, extended
                    )
                    native_cells += samples[fi, wi].energy.size
                    if native_cells > remaining_native_cells:
                        raise ValueError(
                            "Native diffraction arrays exceed the interactive memory limit. "
                            "Export fewer temperatures, fields or wavelengths."
                        )
                    if fi == 0 and wi == 0:
                        from .studio_wave_grid import common_wave_grid

                        # Additional nodes can only extend the support or tighten the cutoff.
                        # Reject an already oversized output before tracing the remaining nodes.
                        first_size, _ = common_wave_grid([samples[fi, wi]], extended=extended)
                        _validate_wave_output_size(
                            first_size, shape[0] * shape[1] * temperature_count
                        )
                    diagnostics.append({**details, "fieldIndex": fi, "wavelengthIndex": wi})
                else:
                    samples[fi, wi] = points
            except (ValueError, TraceError, ArithmeticError) as exc:
                raise ValueError(f"F{original_index + 1} at {wavelength:g} nm: {exc}") from exc
    if np.any(np.abs(geometry[0]) > 1e-12) or np.any(np.diff(geometry, axis=0) <= 0):
        raise ValueError(
            "The sampled geometry must map the optical axis to zero and increase with field radius."
        )
    axes = dict(
        field_coordinate="ideal_image_height",
        interpolation="linear",
        field_height_mm=heights,
        wavelength_nm=waves,
    )
    distance = (
        "Infinity"
        if osp.conjugate_type("object") == "infinite"
        else model.seq_model.gaps[0].thi / 1000.0
    )
    if distance != "Infinity" and (not math.isfinite(distance) or distance <= 0):
        raise ValueError("CameraE2E requires a real object in front of the lens.")
    optics = dict(
        format="camerae2e.rayoptics.v1",
        type="optics",
        model="raytrace",
        name=name,
        f_number=abs(fno),
        focal_length_m=efl / 1000.0,
        compute_method="opticspsf",
        offaxis_method="skip",
        transmittance=dict(wave=waves, scale=[1.0] * len(waves), status="assumed_unity"),
        raytrace=dict(
            contract_version=2,
            physics_policy="strict",
            program="RayOptics",
            version=store.rayoptics_version,
            psf_kind=psf_kind,
            diffraction_included=psf_kind == "diffraction",
            object_distance_m=distance,
            effective_focal_length_m=efl / 1000.0,
            effective_f_number=abs(fno),
            f_number=abs(fno),
            magnification=first_order["m"],
            reference_wavelength_nm=store._reference_wavelength_nm(model),
            focus_shift_mm=shift,
            coordinate_convention="pixel_centers",
            psf_reference_axis="+x",
            row_axis="y_up",
            radiometry_status="unknown",
            radiometry_assumption_accepted=True,
            radiometry_assumptions=[
                "Unity relative illumination and spectral transmission for optical preview."
            ],
            geometry={**axes, "function": geometry.tolist()},
            relative_illumination={
                **axes,
                "function": np.ones(shape).tolist(),
                "status": "assumed_unity",
            },
            psf={
                **axes,
                "coordinate_convention": "pixel_centers",
                "row_axis": "y_up",
                "psf_reference_axis": "+x",
            },
            requested_pupil_rays=len(pupil),
            aperture_checked=True,
            admitted_pupil_rays=counts.tolist(),
            pupil_throughput_fraction=(counts / len(pupil)).tolist(),
            sampling_convergence_validated=False,
        ),
    )
    if diagnostics:
        optics["raytrace"].update(
            wave_nodes=diagnostics,
            diffraction_sampling="extended" if extended else "standard",
            diffraction_model="Monochromatic scalar pupil FFT with traced RayOptics OPD",
            pupil_amplitude="uniform over aperture-checked samples with finite OPD",
            pupil_accounting_status=(
                "partial" if any(n["pupilAccounting"]["unresolved"] for n in diagnostics)
                else "complete"
            ),
        )
    return optics, samples


def optical_export(
    store, session, *, thermal_settings=None, include_all=False,
    psf_kind="geometric", diffraction_sampling="standard",
):
    """Trace each state before binning so every temperature shares one physical PSF grid."""
    if include_all:
        from .studio_thermal import thermal_model

    name = store._model_dto(session).name or "Untitled lens"
    reference = thermal_settings.reference_temperature_c if thermal_settings is not None else None
    temperatures = thermal_settings.temperatures_c if include_all else [reference]
    extended = diffraction_sampling == "extended"
    grids = {}
    remaining_native_cells = MAX_NATIVE_FFT_CELLS
    for temperature in temperatures:
        model = session.opt_model
        provenance = None
        try:
            if include_all:
                model, provenance = thermal_model(session.opt_model, temperature, thermal_settings)
            optics, samples = _trace_grid(
                store, model, name, psf_kind, len(temperatures), remaining_native_cells, extended
            )
            if psf_kind == "diffraction":
                remaining_native_cells -= sum(node.energy.size for node in samples.values())
        except (ValueError, TraceError) as exc:
            if include_all:
                raise ValueError(
                    f"{psf_kind.title()} PSF export at {temperature:g} °C: {exc}"
                ) from exc
            raise
        if temperature is not None:
            optics["raytrace"]["temperature_c"] = temperature
        if provenance is not None:
            optics["raytrace"]["thermal_provenance"] = provenance
        grids[temperature] = (optics, samples)

    all_samples = [sample for _, samples in grids.values() for sample in samples.values()]
    if psf_kind == "diffraction":
        from .studio_wave_grid import common_wave_grid, radial_wave_kernel

        size, pitch_um = common_wave_grid(all_samples, extended=extended)
        spacing = pitch_um / 1000.0
        _validate_wave_output_size(size, len(all_samples))
    else:
        size = 65
        extent = max(float(np.max(np.abs(points))) for points in all_samples)
        spacing = max(extent / (size // 2 - 1), 1e-9)
    del all_samples
    for temperature, (optics, samples) in grids.items():
        trace = optics["raytrace"]
        psf = trace["psf"]
        waves = psf["wavelength_nm"]
        kernels = np.empty((size, size, len(psf["field_height_mm"]), len(waves)))
        for (fi, wi), sample in samples.items():
            if psf_kind == "diffraction":
                details = trace["wave_nodes"][fi * len(waves) + wi]
                try:
                    kernel, resampling = radial_wave_kernel(
                        sample, size, pitch_um, extended=extended
                    )
                except ValueError as exc:
                    state = f" at {temperature:g} °C" if temperature is not None else ""
                    raise ValueError(
                        f"F{details['designFieldIndex'] + 1}, {waves[wi]:g} nm{state}: {exc}"
                    ) from exc
                details.update(resampling)
                kernels[:, :, fi, wi] = kernel
            else:
                kernels[:, :, fi, wi] = _kernel(sample, size, spacing)
        samples.clear()
        psf.update(function=kernels.tolist(), sample_spacing_mm=[spacing, spacing])
        trace["computation"] = {"psf_spacing_m": spacing / 1000.0}
    nominal = grids[reference][0]
    if include_all:
        nominal["thermal"] = {
            "format": "camerae2e.rayoptics.thermal.v1",
            "selection": "exact",
            "temperature_unit": "degC",
            "temperatures_c": list(temperatures),
            "reference_temperature_c": reference,
            "settings": thermal_settings.model_dump(by_alias=True, mode="json"),
            "psf_pitch_policy": "shared across all fields, wavelengths and temperatures",
            "states": [
                {"temperature_c": temperature, "optics": grids[temperature][0]}
                for temperature in temperatures
                if temperature != reference
            ],
        }
    return nominal


def geometric_export(store, session, *, thermal_settings=None, include_all=False):
    """Preserve the original Python entry point for geometric-only export callers."""
    return optical_export(
        store, session, thermal_settings=thermal_settings, include_all=include_all
    )
