"""Uniform-temperature perturbations of centered RayOptics camera prescriptions."""

from __future__ import annotations

import copy
import math
from importlib.metadata import version
from typing import Literal

import numpy as np
from opticalglass.opticalmedium import Air, OpticalMedium
from opticalglass.schott import SchottGlass
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from rayoptics.elem import profiles
from rayoptics.elem.surface import Surface


TIE19 = "https://media.schott.com/api/public/content/0dcd87a2d36942a3946d033f0a9065e6?v=30bde1df"
SCHOTT_CATALOG = "SCHOTT optical glass catalog distributed with opticalglass"


class ThermalOverride(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid", allow_inf_nan=False)
    cte_ppm_per_k: float = Field(alias="ctePpmPerK")
    relative_dn_dt_ppm_per_k: float = Field(alias="relativeDnDtPpmPerK")
    min_temperature_c: float = Field(alias="minTemperatureC", gt=-273.15)
    max_temperature_c: float = Field(alias="maxTemperatureC", gt=-273.15)
    source: str = Field(min_length=1, max_length=500)

    @field_validator("source")
    @classmethod
    def require_source(cls, value):
        if not value.strip():
            raise ValueError("A source is required for the supplied thermal coefficients.")
        return value.strip()

    @model_validator(mode="after")
    def interval(self):
        if self.min_temperature_c >= self.max_temperature_c:
            raise ValueError("Material minimum must be below its maximum temperature.")
        return self


class ThermalSettings(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid", allow_inf_nan=False)
    reference_temperature_c: float = Field(default=20, alias="referenceTemperatureC", gt=-273.15)
    mount_cte_ppm_per_k: float = Field(default=23, alias="mountCtePpmPerK")
    sensor_mount: Literal["barrel", "fixed-gap"] = Field(default="barrel", alias="sensorMount")
    materials: dict[str, ThermalOverride] = Field(default_factory=dict)

    @field_validator("materials")
    @classmethod
    def normalize_keys(cls, value):
        normalized = {}
        for key, override in value.items():
            clean = key.strip().upper()
            if not clean or clean in normalized:
                raise ValueError(f"Missing or duplicate thermal material key: {key}.")
            normalized[clean] = override
        return normalized


def _air_index(wavelength_um, temperature_c):
    # SCHOTT TIE-19 equations 8 and 9, dry air at normal pressure.
    inverse_square = 1.0 / wavelength_um**2
    refractivity = 1e-8 * (6432.8 + 2949810 / (146 - inverse_square) + 25540 / (41 - inverse_square))
    return 1 + refractivity / (1 + 0.0034785 * (temperature_c - 15))


def _absolute_delta(n20, wl_um, t, coefficients):
    # TIE-19 equation 3. D and E coefficients are referenced to 20 °C.
    d0, d1, d2, e0, e1, lambda_tk = coefficients
    dt = t - 20.0
    return (n20**2 - 1) / (2 * n20) * (
        dt * (d0 + dt * (d1 + dt * d2)) +
        dt * (e0 + dt * e1) / (wl_um**2 - lambda_tk**2)
    )


class ThermalMedium(OpticalMedium):
    """Ambient-relative dispersion for an ephemeral derived model."""

    def __init__(self, native, reference_c, temperature_c, *, coefficients=None, relative_slope=None):
        self.native = native
        self.reference_c = reference_c
        self.temperature_c = temperature_c
        self.coefficients = coefficients
        self.relative_slope = relative_slope

    def name(self):
        return self.native.name()

    def catalog_name(self):
        return self.native.catalog_name()

    def meas_rindex(self, wvl):
        return self.rindex(wvl)

    def transmission_data(self, thi):
        raise NotImplementedError("This thermal model supplies refractive index. Temperature-dependent transmission data is unavailable.")

    def calc_rindex(self, wv_nm):
        wavelength = np.asarray(wv_nm, dtype=float)
        # Some user-defined opticalglass media implement only scalar rindex().
        if wavelength.ndim:
            return np.vectorize(self.calc_rindex, otypes=[float])(wavelength)
        wavelength = float(wavelength)
        if not math.isfinite(wavelength) or wavelength <= 0:
            raise ValueError("Thermal refractive index requires a positive wavelength.")
        n_ref = float(self.native.rindex(wavelength))
        if self.relative_slope is not None:
            result = n_ref + self.relative_slope * 1e-6 * (self.temperature_c - self.reference_c)
        else:
            if not 365 <= wavelength <= 1014:
                raise ValueError(f"{self.name()}: {wavelength:g} nm lies outside the 365–1014 nm SCHOTT thermal range.")
            wl_um = wavelength * 1e-3
            # Input prescription indices anchor the requested reference state.
            # At a 20 °C reference this is exactly TIE-19 equations 3–5.
            native_absolute = n_ref * _air_index(wl_um, self.reference_c)
            change = _absolute_delta(n_ref, wl_um, self.temperature_c, self.coefficients)
            change -= _absolute_delta(n_ref, wl_um, self.reference_c, self.coefficients)
            result = (native_absolute + change) / _air_index(wl_um, self.temperature_c)
        if not math.isfinite(result) or result <= 0:
            raise ValueError(f"{self.name()}: invalid refractive index at {self.temperature_c:g} °C.")
        return result


def material_key(medium):
    return f"{(medium.catalog_name() or 'CUSTOM').strip().upper()}:{medium.name().strip().upper()}"


def _catalog_coefficients(native):
    data = native.glass_data()
    # opticalglass keeps the original worksheet's merged-header continuation
    # columns under a blank category; verify the header labels before reading.
    names = [item for _, item in data.index]
    start = names.index("D0")
    if names[start:start + 6] != ["D0", "D1", "D2", "E0", "E1", "lambda"]:
        raise ValueError("Unrecognized SCHOTT thermal coefficient columns.")
    coefficients = [float(number) for number in data.iloc[start:start + 6]]
    cte = float(data.loc[("thermal properties", "alpha -30/70")])
    if not all(math.isfinite(value) for value in [*coefficients, cte]):
        raise ValueError("SCHOTT thermal properties are incomplete.")
    record_date = data.iloc[names.index("Date")]
    return coefficients, cte, (record_date.date().isoformat() if hasattr(record_date, "date") else str(record_date))


def _material(native, temperature_c, settings, wavelengths, ref_wavelength):
    key = material_key(native)
    ref = settings.reference_temperature_c
    custom = settings.materials.get(key)
    if custom is not None:
        cte = custom.cte_ppm_per_k
        t_min, t_max = custom.min_temperature_c, custom.max_temperature_c
        source, method = custom.source, "user-linear"
        medium = ThermalMedium(native, ref, temperature_c, relative_slope=custom.relative_dn_dt_ppm_per_k)
        detail = {"relativeDnDtPpmPerK": custom.relative_dn_dt_ppm_per_k}
    elif isinstance(native, SchottGlass):
        try:
            coeffs, cte, record_date = _catalog_coefficients(native)
        except (TypeError, ValueError, KeyError) as error:
            raise ValueError(f"{key}: supply CTE, relative dn/dT and provenance. {error}") from error
        method, source = "schott-tie19", SCHOTT_CATALOG
        t_min, t_max = -30.0, 70.0
        medium = ThermalMedium(native, ref, temperature_c, coefficients=coeffs)
        detail = {
            "coefficients": dict(zip(("D0", "D1", "D2", "E0", "E1", "lambdaTkUm"), coeffs)),
            "sourceUrl": TIE19, "cteColumn": "alpha -30/70",
            "catalogDistribution": f"opticalglass {version('opticalglass')}", "catalogRecordDate": record_date,
            "minWavelengthNm": 365.0, "maxWavelengthNm": 1014.0,
        }
    else:
        raise ValueError(f"{key}: supply thermal CTE, relative dn/dT, valid temperature range and source.")
    if not t_min <= temperature_c <= t_max or not t_min <= ref <= t_max:
        raise ValueError(f"{key}: reference and setpoint must both be within {t_min:g} to {t_max:g} °C.")
    scale = 1 + cte * 1e-6 * (temperature_c - ref)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"{key}: thermal expansion gives a non-positive or non-finite scale.")
    return medium, {
        "key": key, "name": native.name(), "catalog": native.catalog_name(), "source": source, "method": method,
        "ctePpmPerK": cte, "minTemperatureC": t_min, "maxTemperatureC": t_max,
        "scale": scale, "referenceIndex": float(native.rindex(ref_wavelength)),
        "temperatureIndex": medium.rindex(ref_wavelength), **detail,
        "refractiveIndices": [
            {"wavelengthNm": float(w), "referenceIndex": float(native.rindex(float(w))),
             "temperatureIndex": medium.rindex(float(w))} for w in wavelengths
        ],
    }


def thermal_model(model, temperature_c: float, settings: ThermalSettings):
    """Copy and perturb a centered lens at a single uniform material temperature."""
    if not math.isfinite(temperature_c) or temperature_c <= -273.15:
        raise ValueError("Thermal setpoint must be a finite temperature above absolute zero.")
    if not math.isclose(float(model.system_spec.pressure), 760.0, abs_tol=0.01):
        raise ValueError("The current air-index model requires normal ambient pressure (760 mmHg).")
    seq = model.seq_model
    if not isinstance(seq.gaps[0].medium, Air) or not isinstance(seq.gaps[-1].medium, Air):
        raise ValueError("Thermal camera propagation requires air on the object and image sides.")
    for ifc in seq.ifcs:
        if (not isinstance(ifc, Surface) or ifc.interact_mode not in {"transmit", "dummy"} or
                ifc.decenter is not None or getattr(ifc, "phase_element", None) is not None):
            raise ValueError("Thermal analysis supports centered refractive interfaces without phase elements.")
        if not isinstance(ifc.profile, (profiles.Spherical, profiles.Conic, profiles.EvenPolynomial, profiles.RadialPolynomial)):
            raise ValueError(f"Thermal expansion of {type(ifc.profile).__name__} profiles is unsupported.")
    for idx, gap in enumerate(seq.gaps[1:], 1):
        if not math.isfinite(gap.thi) or gap.thi < 0:
            raise ValueError(f"Thermal camera propagation requires finite, nonnegative spacings (gap {idx}).")
    if model.optical_spec.conjugate_type("image") != "finite":
        raise ValueError("Thermal sensor position requires a finite image plane.")

    result = copy.deepcopy(model)
    seq = result.seq_model
    waves = result.optical_spec.spectral_region
    ref_wave = float(waves.central_wvl)
    reference_c = settings.reference_temperature_c
    mount_scale = 1 + settings.mount_cte_ppm_per_k * 1e-6 * (temperature_c - reference_c)
    if not math.isfinite(mount_scale) or mount_scale <= 0:
        raise ValueError("The specified mount expansion gives a non-positive or non-finite scale.")
    coefficient_rows = {}
    material_scales = []
    for idx, gap in enumerate(seq.gaps):
        if isinstance(gap.medium, Air):
            material_scales.append(None)
            if idx and (idx != len(seq.gaps) - 1 or settings.sensor_mount == "barrel"):
                gap.thi *= mount_scale
            continue
        adjusted, row = _material(gap.medium, temperature_c, settings, waves.wavelengths, ref_wave)
        key = row["key"]
        if key in coefficient_rows and row["refractiveIndices"] != coefficient_rows[key]["refractiveIndices"]:
            raise ValueError(f"{key}: multiple distinct native glasses share the same material identifier.")
        coefficient_rows[key] = row
        material_scales.append((key, row["ctePpmPerK"], row["scale"]))
        if temperature_c != reference_c:
            gap.medium = adjusted
            gap.thi *= row["scale"]

    unused = set(settings.materials) - coefficient_rows.keys()
    if unused:
        raise ValueError(f"Thermal override does not match the lens: {', '.join(sorted(unused))}.")
    for i in range(1, len(seq.ifcs) - 1):
        before, after = material_scales[i-1:i+1]
        if before and after and not math.isclose(before[1], after[1], abs_tol=1e-8):
            raise ValueError(f"S{i}: a cemented interface with unequal glass CTEs needs a bonded thermoelastic model.")
        adjacent = before or after
        scale = adjacent[2] if adjacent else mount_scale
        if temperature_c != reference_c:
            seq.ifcs[i].apply_scale_factor(scale)

    result.system_spec.temperature = temperature_c
    if temperature_c != reference_c:
        # Preserve mechanically defined aperture sizes through native updates.
        seq.do_apertures = False
        result.update_model()
    warnings = ["Interior air gaps follow the supplied axial mount CTE. The aperture specification, object distance and focus shift are held fixed."]
    return result, {
        "temperatureC": temperature_c, "referenceTemperatureC": reference_c,
        "mountCtePpmPerK": settings.mount_cte_ppm_per_k, "sensorMount": settings.sensor_mount,
        "pressurePa": 101325.0, "referenceWavelengthNm": ref_wave,
        "materials": list(coefficient_rows.values()), "warnings": warnings,
        "geometryModel": "Uniform, stress-free scaling around the first optical vertex.",
        "indexConvention": "Native refractive indices anchor the reference temperature. Thermal changes are relative to normal-pressure air.",
    }
