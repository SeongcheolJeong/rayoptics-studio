export interface ThermalMaterial {
  ctePpmPerK: number;
  relativeDnDtPpmPerK: number;
  minTemperatureC: number;
  maxTemperatureC: number;
  source: string;
}

export interface ThermalSettings {
  temperaturesC: number[];
  referenceTemperatureC: number;
  mountCtePpmPerK: number;
  sensorMount: "barrel" | "fixed-gap";
  materials: Record<string, ThermalMaterial>;
}

export const DEFAULT_THERMAL_SETTINGS: ThermalSettings = {
  temperaturesC: [-20, 20, 60],
  referenceTemperatureC: 20,
  mountCtePpmPerK: 23,
  sensorMount: "barrel",
  materials: {},
};

const objectValue = (value: unknown): Record<string, unknown> =>
  value != null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};

const finite = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

export function readThermalSettings(value: unknown, prescriptionTemperature?: number | null): ThermalSettings {
  const saved = objectValue(value);
  const nativeReference = finite(prescriptionTemperature) ? prescriptionTemperature : DEFAULT_THERMAL_SETTINGS.referenceTemperatureC;
  const referenceTemperatureC = finite(saved.referenceTemperatureC)
    ? saved.referenceTemperatureC
    : nativeReference;
  const savedTemperatures =
    Array.isArray(saved.temperaturesC) && saved.temperaturesC.every(finite)
      ? [...new Set(saved.temperaturesC)]
      : [];
  const defaultTemperatures = [...new Set([-20, referenceTemperatureC, 60])];
  const temperaturesC = (
    savedTemperatures.length >= 2 &&
    savedTemperatures.length <= 9 &&
    savedTemperatures.includes(referenceTemperatureC)
      ? savedTemperatures
      : defaultTemperatures
  ).sort((a, b) => a - b);
  const materials: Record<string, ThermalMaterial> = {};
  for (const [key, raw] of Object.entries(objectValue(saved.materials))) {
    const m = objectValue(raw);
    if (
      finite(m.ctePpmPerK) &&
      finite(m.relativeDnDtPpmPerK) &&
      finite(m.minTemperatureC) &&
      finite(m.maxTemperatureC) &&
      typeof m.source === "string" &&
      m.source.trim()
    ) {
      materials[key] = {
        ctePpmPerK: m.ctePpmPerK,
        relativeDnDtPpmPerK: m.relativeDnDtPpmPerK,
        minTemperatureC: m.minTemperatureC,
        maxTemperatureC: m.maxTemperatureC,
        source: m.source,
      };
    }
  }
  return {
    temperaturesC,
    referenceTemperatureC,
    materials,
    mountCtePpmPerK: finite(saved.mountCtePpmPerK)
      ? saved.mountCtePpmPerK
      : DEFAULT_THERMAL_SETTINGS.mountCtePpmPerK,
    sensorMount: saved.sensorMount === "fixed-gap" ? "fixed-gap" : "barrel",
  };
}
