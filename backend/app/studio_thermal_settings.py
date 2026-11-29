"""Temperature sweep shared by the Studio preview, project files and CameraE2E."""
import math

from pydantic import Field, model_validator

from .studio_thermal import ThermalSettings


class ThermalSweepSettings(ThermalSettings):
    temperatures_c: list[float] = Field(
        default_factory=lambda: [-20.0, 20.0, 60.0], alias="temperaturesC", min_length=2, max_length=9
    )

    @classmethod
    def from_session(cls, session):
        saved = session.workbench_metadata.get("thermal")
        if saved is not None:
            return cls.model_validate(saved)
        native = getattr(session.opt_model.system_spec, "temperature", None)
        reference = 20.0 if native is None else float(native)
        return cls(referenceTemperatureC=reference, temperaturesC=sorted({-20.0, reference, 60.0}))

    @model_validator(mode="after")
    def check_setpoints(self):
        values = self.temperatures_c
        if any(not math.isfinite(t) for t in values) or len(set(values)) != len(values):
            raise ValueError("Temperature setpoints must be distinct, finite values in °C.")
        if self.reference_temperature_c not in values:
            raise ValueError("Include the prescription reference temperature among the setpoints.")
        if min(values) <= -273.15:
            raise ValueError("Every setpoint must be above absolute zero.")
        self.temperatures_c = sorted(values)
        return self
