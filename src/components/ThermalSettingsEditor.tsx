import { useEffect, useMemo, useState } from "react";
import { Check, LoaderCircle, Plus, Thermometer, Trash2 } from "lucide-react";
import type { StudioState } from "../lib/studio";
import type { ThermalMaterial, ThermalSettings } from "../lib/thermal";
import "./studio-thermal.css";

type Props = { studio: StudioState; onDirtyChange?: (dirty: boolean) => void };
type MaterialDraft = { [K in keyof ThermalMaterial]: string };
type Draft = {
  temps: string;
  reference: string;
  cte: string;
  sensor: ThermalSettings["sensorMount"];
  materials: Record<string, MaterialDraft>;
};
const blankMaterial = (): MaterialDraft => ({
  ctePpmPerK: "",
  relativeDnDtPpmPerK: "",
  minTemperatureC: "",
  maxTemperatureC: "",
  source: "",
});

function draftOf(settings: ThermalSettings): Draft {
  return {
    temps: settings.temperaturesC.join(", "),
    reference: String(settings.referenceTemperatureC),
    cte: String(settings.mountCtePpmPerK),
    sensor: settings.sensorMount,
    materials: Object.fromEntries(
      Object.entries(settings.materials).map(([key, m]) => [
        key,
        {
          ctePpmPerK: String(m.ctePpmPerK),
          relativeDnDtPpmPerK: String(m.relativeDnDtPpmPerK),
          minTemperatureC: String(m.minTemperatureC),
          maxTemperatureC: String(m.maxTemperatureC),
          source: m.source,
        },
      ]),
    ),
  };
}

function parseDraft(draft: Draft): {
  settings?: ThermalSettings;
  message?: string;
} {
  const numbers = draft.temps.split(/[,;\n]/).map((t) => t.trim());
  const temperaturesC = numbers.map(Number);
  if (
    numbers.some((t) => !t) ||
    temperaturesC.some((n) => !Number.isFinite(n)) ||
    numbers.length < 2 ||
    numbers.length > 9
  )
    return { message: "온도를 쉼표로 구분해 2개 이상, 9개 이하로 입력하세요." };
  if (temperaturesC.some((t) => t <= -273.15))
    return { message: "절대 영도(−273.15 °C)보다 높은 온도를 입력하세요." };
  if (new Set(temperaturesC).size !== numbers.length)
    return { message: "중복된 온도를 제거하세요." };
  if (
    !draft.reference.trim() ||
    !temperaturesC.includes(Number(draft.reference))
  )
    return { message: "기준 온도를 비교 온도 목록에 포함하세요." };
  if (!draft.cte.trim() || !Number.isFinite(Number(draft.cte)))
    return { message: "경통의 선팽창계수를 입력하세요." };
  const materials: Record<string, ThermalMaterial> = {};
  for (const [key, m] of Object.entries(draft.materials)) {
    const { source, ...values } = m;
    if (
      !source.trim() ||
      Object.values(values).some(
        (v) => !v.trim() || !Number.isFinite(Number(v)),
      )
    )
      return {
        message: `${key}의 열 계수, 유효 온도 범위와 출처를 입력하세요.`,
      };
    if (
      Number(m.minTemperatureC) <= -273.15 ||
      Number(m.minTemperatureC) >= Number(m.maxTemperatureC) ||
      temperaturesC.some(
        (t) => t < Number(m.minTemperatureC) || t > Number(m.maxTemperatureC),
      )
    )
      return {
        message: `${key}의 유효 온도 범위 안에서 비교 온도를 선택하세요.`,
      };
    materials[key] = {
      ctePpmPerK: Number(m.ctePpmPerK),
      relativeDnDtPpmPerK: Number(m.relativeDnDtPpmPerK),
      minTemperatureC: Number(m.minTemperatureC),
      maxTemperatureC: Number(m.maxTemperatureC),
      source: source.trim(),
    };
  }
  return {
    settings: {
      temperaturesC: temperaturesC.sort((a, b) => a - b),
      referenceTemperatureC: Number(draft.reference),
      mountCtePpmPerK: Number(draft.cte),
      sensorMount: draft.sensor,
      materials,
    },
  };
}

export function ThermalSettingsEditor(props: Props) {
  return (
    <Editor
      key={JSON.stringify([props.studio.model?.id, props.studio.thermal])}
      {...props}
    />
  );
}

function Editor({ studio, onDirtyChange }: Props) {
  const initial = useMemo(() => draftOf(studio.thermal), [studio.thermal]);
  const [draft, setDraft] = useState(initial),
    [saving, setSaving] = useState(false),
    [failed, setFailed] = useState(false);
  const [choice, setChoice] = useState("");
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);
  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [onDirtyChange, dirty]);
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange]);
  const parsed = parseDraft(draft);
  const set = (patch: Partial<Draft>) => {
    setFailed(false);
    setDraft((d) => ({ ...d, ...patch }));
  };
  const glasses = [
    ...new Set(
      (studio.model?.surfaces ?? [])
        .filter((s) => s.glass && !/^(air|vacuum)$/i.test(s.glass))
        .map(
          (s) =>
            `${(s.catalog?.trim() || "CUSTOM").toUpperCase()}:${s.glass.trim().toUpperCase()}`,
        ),
    ),
  ].filter((k) => !(k in draft.materials));
  const glass = glasses.includes(choice) ? choice : glasses[0];
  async function apply() {
    if (!dirty || saving || !parsed.settings) return;
    setSaving(true);
    try {
      setFailed(!(await studio.saveThermal(parsed.settings)));
    } finally {
      setSaving(false);
    }
  }
  function material(key: string, property: keyof MaterialDraft, value: string) {
    set({
      materials: {
        ...draft.materials,
        [key]: { ...draft.materials[key], [property]: value },
      },
    });
  }
  return (
    <section
      className="th-settings"
      aria-label="열환경 설정"
      onKeyDown={(e) => {
        if (e.key === "Enter" && e.target instanceof HTMLInputElement) {
          e.preventDefault();
          void apply();
        }
      }}
    >
      <div className="th-settings-head">
        <span>
          <Thermometer size={15} />
          열환경 설정
        </span>
        {dirty && <small>변경 사항 있음</small>}
      </div>
      <fieldset disabled={saving} className="th-setting-fields">
        <label className="th-templist">
          비교 온도 (°C)
          <input
            aria-label="비교 온도 (°C)"
            value={draft.temps}
            placeholder="-20, 20, 60"
            onChange={(e) => set({ temps: e.target.value })}
          />
        </label>
        <label>
          기준 온도 (°C)
          <input
            aria-label="기준 온도 (°C)"
            type="number"
            step="any"
            value={draft.reference}
            onChange={(e) => set({ reference: e.target.value })}
          />
        </label>
        <label>
          경통 CTE (ppm/K)
          <input
            aria-label="경통 CTE (ppm/K)"
            type="number"
            step="any"
            value={draft.cte}
            onChange={(e) => set({ cte: e.target.value })}
          />
        </label>
        <label>
          센서 장착
          <select
            aria-label="센서 장착"
            value={draft.sensor}
            onChange={(e) => set({ sensor: e.target.value as Draft["sensor"] })}
          >
            <option value="barrel">경통과 함께 팽창</option>
            <option value="fixed-gap">최후면–센서 간격 고정</option>
          </select>
        </label>
      </fieldset>
      <details className="th-materials-edit">
        <summary>
          재질별 열 계수 직접 지정
          {Object.keys(draft.materials).length
            ? ` (${Object.keys(draft.materials).length})`
            : ""}
        </summary>
        <p>
          제조사 데이터나 측정 자료에 기재된 선팽창계수와 대기 기준 굴절률
          온도계수를 입력하세요.
        </p>
        {Object.entries(draft.materials).map(([key, m]) => (
          <fieldset key={key} disabled={saving} className="th-override">
            <legend>{key}</legend>
            <button
              type="button"
              className="th-remove"
              aria-label={`${key} 계수 제거`}
              onClick={() => {
                const copy = { ...draft.materials };
                delete copy[key];
                set({ materials: copy });
              }}
            >
              <Trash2 size={14} />
            </button>
            <div className="th-material-fields">
              {(
                [
                  ["ctePpmPerK", "유리 CTE (ppm/K)"],
                  ["relativeDnDtPpmPerK", "상대 dn/dT (10⁻⁶/K)"],
                  ["minTemperatureC", "유효 최저 온도 (°C)"],
                  ["maxTemperatureC", "유효 최고 온도 (°C)"],
                ] as const
              ).map(([property, label]) => (
                <label key={property}>
                  {label}
                  <input
                    type="number"
                    step="any"
                    aria-label={`${key} ${label}`}
                    value={m[property]}
                    onChange={(e) => material(key, property, e.target.value)}
                  />
                </label>
              ))}
              <label className="th-source">
                데이터 출처
                <input
                  maxLength={500}
                  aria-label={`${key} 데이터 출처`}
                  placeholder="자료명 · 버전 또는 측정 식별자"
                  value={m.source}
                  onChange={(e) => material(key, "source", e.target.value)}
                />
              </label>
            </div>
          </fieldset>
        ))}
        {glasses.length > 0 && (
          <div className="th-add-material">
            <select
              value={glass}
              onChange={(e) => setChoice(e.target.value)}
              aria-label="계수를 지정할 재질"
            >
              {glasses.map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="st-btn"
              disabled={saving}
              onClick={() =>
                set({
                  materials: { ...draft.materials, [glass]: blankMaterial() },
                })
              }
            >
              <Plus size={14} />
              계수 지정
            </button>
          </div>
        )}
      </details>
      {dirty && parsed.message && (
        <p className="th-input-error" role="status">
          {parsed.message}
        </p>
      )}
      {failed && (
        <p className="th-input-error" role="alert">
          {studio.error || "열환경 조건을 저장하지 못했습니다."}
        </p>
      )}
      {dirty && (
        <div className="th-apply">
          <button
            type="button"
            className="st-btn"
            disabled={saving}
            onClick={() => {
              setDraft(initial);
              setFailed(false);
            }}
          >
            변경 취소
          </button>
          <button
            type="button"
            className="st-primary"
            disabled={!parsed.settings || saving}
            onClick={() => void apply()}
          >
            {saving ? (
              <LoaderCircle size={14} className="spin" />
            ) : (
              <Check size={14} />
            )}
            조건 적용
          </button>
        </div>
      )}
    </section>
  );
}
