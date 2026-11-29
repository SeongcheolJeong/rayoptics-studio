import { useEffect, useMemo, useState } from "react";
import { LoaderCircle } from "lucide-react";
import {
  fieldUnit,
  format,
  studioRequest,
  type StudioState,
} from "../lib/studio";
import {
  heatmapGradient,
  heatmapImage,
  peakIntensity,
} from "../lib/opticalHeatmap";
import { ThermalSettingsEditor } from "./ThermalSettingsEditor";
import "./studio-thermal.css";

interface TemperatureState {
  temperatureC: number;
  eflMm: number | null;
  focusOffsetUm: number | null;
  spotRmsUm: number | null;
  psf: number[][];
  traced: number;
  attempted: number;
}
interface MaterialEvidence {
  key: string;
  source: string;
  sourceUrl?: string;
  relativeDnDtPpmPerK?: number;
  method: string;
  ctePpmPerK: number;
  minTemperatureC: number;
  maxTemperatureC: number;
  referenceIndex: number | null;
}
interface ThermalResult {
  fieldIndex: number;
  wavelengthNm: number;
  sampling: number;
  referenceTemperatureC: number;
  pixelSizeUm: number;
  gridSize: number;
  referenceIndex: number;
  states: TemperatureState[];
  warnings: string[];
  provenance: {
    referenceWavelengthNm?: number;
    pressurePa?: number;
    materials?: MaterialEvidence[];
  };
}

const numeric = (v: number | null | undefined): v is number =>
  v != null && Number.isFinite(v);
const fmt = (v: number | null | undefined, precision = 5) =>
  numeric(v) ? String(Number(v.toPrecision(precision))) : "—";
const tempLabel = (v: number) => `${fmt(v)} °C`;

function PsfCard({
  state,
  reference,
  scale,
  peak,
  log,
}: {
  state: TemperatureState;
  reference: boolean;
  scale: number;
  peak: number;
  log: boolean;
}) {
  const img = useMemo(
    () => heatmapImage(state.psf, peak, log, "top"),
    [state.psf, peak, log],
  );
  const size = state.psf.length;
  const side = 138,
    left = 35,
    top = 7;
  const tick = Math.max(1, Math.floor((size - 1) / 3));
  const mark = [-tick, 0, tick];
  const position = (offset: number) => side / 2 + (side * offset) / size;
  return (
    <article className={"th-psf-card" + (reference ? " th-reference" : "")}>
      <header>
        <strong>{tempLabel(state.temperatureC)}</strong>
        {reference && <small>기준</small>}
      </header>
      {img ? (
        <svg
          viewBox="0 0 189 166"
          role="img"
          aria-label={`${tempLabel(state.temperatureC)} 기하 PSF`}
        >
          <image
            href={img}
            x={left}
            y={top}
            width={side}
            height={side}
            style={{ imageRendering: "pixelated" }}
          />
          <g className="th-plot-tick">
            {mark.map((offset) => (
              <g key={offset}>
                <text
                  x={left + position(offset)}
                  y={top + side + 13}
                  textAnchor="middle"
                >
                  {fmt(offset * scale, 3)}
                </text>
                <text
                  x={left - 4}
                  y={top + position(-offset) + 3}
                  textAnchor="end"
                >
                  {fmt(offset * scale, 3)}
                </text>
              </g>
            ))}
          </g>
        </svg>
      ) : (
        <p className="th-no-data">광선 교점이 없습니다.</p>
      )}
      <div className="th-psf-stats">
        <span>
          RMS 반경 <b>{fmt(state.spotRmsUm, 4)} µm</b>
        </span>
        <span>
          추적 광선{" "}
          <b>
            {state.traced} / {state.attempted}
          </b>
        </span>
      </div>
    </article>
  );
}

const metrics = [
  { key: "spotRmsUm", label: "RMS 스폿 반경", unit: "µm", color: "#6454bc" },
  { key: "eflMm", label: "유효 초점거리", unit: "mm", color: "#237c80" },
  {
    key: "focusOffsetUm",
    label: "근축 초점 편차",
    unit: "µm",
    color: "#a86834",
  },
] as const;

function Trend({
  states,
  metric,
  reference,
}: {
  states: TemperatureState[];
  metric: (typeof metrics)[number];
  reference: number;
}) {
  const available = states
    .map((s) => ({ temp: s.temperatureC, value: s[metric.key] }))
    .filter((p): p is { temp: number; value: number } => numeric(p.value));
  if (!available.length)
    return (
      <section className="th-trend">
        <h4>{metric.label}</h4>
        <p className="th-no-data">계산값 없음</p>
      </section>
    );
  const temperatures = states.map((s) => s.temperatureC);
  const first = Math.min(...temperatures),
    last = Math.max(...temperatures);
  const min = Math.min(...available.map((p) => p.value)),
    max = Math.max(...available.map((p) => p.value));
  const padding =
    max === min ? Math.max(Math.abs(max) * 0.001, 0.001) : (max - min) * 0.14;
  const lo = min - padding,
    hi = max + padding;
  const left = 51,
    right = 216,
    top = 13,
    bottom = 82;
  const x = (t: number) =>
    left + ((t - first) / Math.max(last - first, 0.00001)) * (right - left);
  const y = (v: number) => bottom - ((v - lo) / (hi - lo)) * (bottom - top);
  const precision = Math.min(
    8,
    Math.max(
      3,
      Math.ceil(
        Math.log10(
          Math.max(Math.abs(max), Math.abs(min), 1) /
            Math.max(hi - lo, 0.00000001),
        ),
      ) + 3,
    ),
  );
  let path = "",
    open = false;
  for (const state of [...states].sort(
    (a, b) => a.temperatureC - b.temperatureC,
  )) {
    const v = state[metric.key];
    if (!numeric(v)) {
      open = false;
      continue;
    }
    path += `${open ? "L" : "M"}${x(state.temperatureC)} ${y(v)} `;
    open = true;
  }
  const referenceInterior =
    reference > first &&
    reference < last &&
    x(reference) - x(first) > 26 &&
    x(last) - x(reference) > 26;
  return (
    <section className="th-trend">
      <h4>
        {metric.label} <small>{metric.unit}</small>
      </h4>
      <svg
        role="img"
        aria-label={`온도에 따른 ${metric.label}`}
        viewBox="0 0 231 107"
      >
        <rect
          x={left}
          y={top}
          width={right - left}
          height={bottom - top}
          fill="#fafbfd"
        />
        <g className="th-plot-tick">
          {[hi, (hi + lo) / 2, lo].map((v) => (
            <g key={v}>
              <line x1={left} x2={right} y1={y(v)} y2={y(v)} stroke="#e2e6ee" />
              <text x={left - 4} y={y(v) + 3} textAnchor="end">
                {fmt(v, precision)}
              </text>
            </g>
          ))}
          {[first, ...(referenceInterior ? [reference] : []), last].map((t) => (
            <text key={t} x={x(t)} y={bottom + 14} textAnchor="middle">
              {fmt(t)}°
            </text>
          ))}
        </g>
        {reference >= first && reference <= last && (
          <line
            x1={x(reference)}
            x2={x(reference)}
            y1={top}
            y2={bottom}
            stroke="#a8a4ba"
            strokeDasharray="3 3"
          />
        )}
        <path d={path} fill="none" stroke={metric.color} strokeWidth="1.7" />
        {available.map((p) => (
          <circle
            key={p.temp}
            cx={x(p.temp)}
            cy={y(p.value)}
            r={p.temp === reference ? 4 : 3}
            fill={p.temp === reference ? "white" : metric.color}
            stroke={metric.color}
            strokeWidth="1.5"
          >
            <title>
              {tempLabel(p.temp)} · {fmt(p.value, 7)} {metric.unit}
            </title>
          </circle>
        ))}
      </svg>
    </section>
  );
}

function ThermalOutput({ data }: { data: ThermalResult }) {
  const [log, setLog] = useState(true);
  const peak = useMemo(
    () => Math.max(0, ...data.states.map((s) => peakIntensity(s.psf))),
    [data],
  );
  const ref = data.referenceTemperatureC,
    materials = data.provenance.materials || [];
  return (
    <>
      <div className="th-result-heading">
        <div>
          <h3>온도별 기하 PSF</h3>
          <p>
            시야 F{data.fieldIndex + 1} · {fmt(data.wavelengthNm, 6)} nm ·{" "}
            {data.gridSize} × {data.gridSize} · {fmt(data.pixelSizeUm, 4)} µm/px
          </p>
        </div>
        <div className="th-brightness" aria-label="공통 강도 척도">
          {(["선형", "dB"] as const).map((name, i) => (
            <button
              type="button"
              key={name}
              aria-pressed={log === !!i}
              onClick={() => setLog(!!i)}
            >
              {name}
            </button>
          ))}
        </div>
      </div>
      <div className="th-psfs">
        {data.states.map((state, i) => (
          <PsfCard
            key={state.temperatureC}
            state={state}
            reference={i === data.referenceIndex}
            scale={data.pixelSizeUm}
            peak={peak}
            log={log}
          />
        ))}
      </div>
      <div className="th-legend">
        <span>주광선 기준 · 가로 반경 / 세로 접선 (µm)</span>
        <div>
          <span>공통 피크 강도</span>
          <b>{log ? "−40 dB" : "0"}</b>
          <i style={{ backgroundImage: heatmapGradient }} />
          <b>{log ? "0 dB" : "1"}</b>
        </div>
      </div>
      <div className="th-trends">
        {metrics.map((metric) => (
          <Trend
            key={metric.key}
            states={data.states}
            metric={metric}
            reference={ref}
          />
        ))}
      </div>
      <p className="th-method">
        RMS 반경은 광선 분포의 중심점에서 계산합니다. 양의 초점 편차는 장착
        센서면 뒤에 맺히는 근축 초점을 뜻합니다. PSF는 각 온도의 광선 에너지를
        1로 정규화했습니다.
      </p>
      <details className="th-results-table">
        <summary>온도별 수치</summary>
        <div className="th-scroll">
          <table>
            <thead>
              <tr>
                <th>온도 (°C)</th>
                {metrics.map((m) => (
                  <th key={m.key}>
                    {m.label} ({m.unit})
                  </th>
                ))}
                <th>추적 광선</th>
              </tr>
            </thead>
            <tbody>
              {data.states.map((s) => (
                <tr key={s.temperatureC}>
                  <td>
                    {fmt(s.temperatureC)}
                    {s.temperatureC === ref ? " · 기준" : ""}
                  </td>
                  {metrics.map((m) => (
                    <td key={m.key}>{fmt(s[m.key], 7)}</td>
                  ))}
                  <td>
                    {s.traced} / {s.attempted}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      <details className="th-results-table">
        <summary>
          재질 계수와 계산 근거
          {materials.length ? ` · ${materials.length}개 재질` : ""}
        </summary>
        <p className="th-method">
          균일한 렌즈 온도에서 계산한 모델 예측값입니다. 재질 지표의 기준 온도는{" "}
          {tempLabel(ref)}입니다.
          {numeric(data.provenance.referenceWavelengthNm)
            ? ` 굴절률 기준 파장 ${fmt(data.provenance.referenceWavelengthNm, 6)} nm.`
            : ""}
          {numeric(data.provenance.pressurePa)
            ? ` 대기압 ${fmt(data.provenance.pressurePa, 7)} Pa.`
            : ""}
        </p>
        {materials.length > 0 && (
          <div className="th-scroll">
            <table>
              <thead>
                <tr>
                  <th>재질 / 출처</th>
                  <th>계산 방식</th>
                  <th>CTE (ppm/K)</th>
                  <th>유효 범위 (°C)</th>
                  <th>기준 굴절률</th>
                </tr>
              </thead>
              <tbody>
                {materials.map((m) => (
                  <tr key={m.key}>
                    <td>
                      <b>{m.key}</b>
                      <small>
                        {m.source}
                        {m.sourceUrl?.startsWith("https://") && (
                          <>
                            {" "}
                            ·{" "}
                            <a
                              href={m.sourceUrl}
                              target="_blank"
                              rel="noreferrer"
                            >
                              계산식 출처
                            </a>
                          </>
                        )}
                      </small>
                    </td>
                    <td>
                      {m.method}
                      {numeric(m.relativeDnDtPpmPerK) && (
                        <small>
                          상대 dn/dT {fmt(m.relativeDnDtPpmPerK)} × 10⁻⁶/K
                        </small>
                      )}
                    </td>
                    <td>{fmt(m.ctePpmPerK)}</td>
                    <td>
                      {fmt(m.minTemperatureC)} ~ {fmt(m.maxTemperatureC)}
                    </td>
                    <td>{fmt(m.referenceIndex, 7)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </details>
      {data.warnings.length > 0 && (
        <div className="th-warnings" role="status">
          {data.warnings.map((w, i) => (
            <p key={i}>{w}</p>
          ))}
        </div>
      )}
    </>
  );
}

export function StudioThermal({ studio }: { studio: StudioState }) {
  const model = studio.model!,
    wavelengths = model.system.wavelengths;
  const [field, setField] = useState(0),
    [wave, setWave] = useState(wavelengths.reference),
    [sampling, setSampling] = useState(17),
    [dirty, setDirty] = useState(false);
  const fieldIndex = field < model.system.field.fields.length ? field : 0;
  const wavelengthIndex =
    wave < wavelengths.values.length ? wave : wavelengths.reference;
  const body = JSON.stringify({
    thermal: studio.thermal,
    fieldIndex,
    wavelengthIndex,
    sampling,
  });
  const key = `${model.id}/${studio.revision}/${body}`;
  const [output, setOutput] = useState<{
    key: string;
    result?: ThermalResult;
    error?: string;
  }>();
  const current = output?.key === key ? output : null;
  useEffect(() => {
    const controller = new AbortController();
    void studioRequest<ThermalResult>(
      `/api/models/${model.id}/analysis/thermal`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body,
        signal: controller.signal,
      },
    )
      .then((result) => {
        if (!controller.signal.aborted) setOutput({ key, result });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setOutput({
            key,
            error: error instanceof Error ? error.message : String(error),
          });
      });
    return () => controller.abort();
  }, [model.id, key, body]);
  return (
    <div className="th-view">
      <ThermalSettingsEditor studio={studio} onDirtyChange={setDirty} />
      <div className="st-analysis-controls th-sample-controls">
        <label>
          시야
          <select
            aria-label="열분석 시야"
            value={fieldIndex}
            onChange={(e) => setField(Number(e.target.value))}
          >
            {model.system.field.fields.map((f, i) => (
              <option key={i} value={i}>
                F{i + 1} · ({format(f.x, 1)}, {format(f.y, 1)}){" "}
                {model.system.field.isRelative
                  ? "rel."
                  : fieldUnit(model.system.field.key, model.lengthUnit || "mm")}
              </option>
            ))}
          </select>
        </label>
        <label>
          파장
          <select
            aria-label="열분석 파장"
            value={wavelengthIndex}
            onChange={(e) => setWave(Number(e.target.value))}
          >
            {wavelengths.values.map((w, i) => (
              <option key={i} value={i}>
                {i === wavelengths.reference ? "기준 · " : ""}
                {format(w, 2)} nm
              </option>
            ))}
          </select>
        </label>
        <label>
          동공 샘플링
          <select
            aria-label="열분석 동공 샘플링"
            value={sampling}
            onChange={(e) => setSampling(Number(e.target.value))}
          >
            {[9, 17, 33].map((n) => (
              <option key={n} value={n}>
                {n} × {n}
              </option>
            ))}
          </select>
        </label>
      </div>
      {dirty && (
        <p role="status" className="th-stale">
          현재 결과는 마지막으로 적용한 온도 조건입니다.
        </p>
      )}
      {current?.error ? (
        <div className="st-inline-error" role="alert">
          {current.error}
        </div>
      ) : current?.result ? (
        <ThermalOutput data={current.result} />
      ) : (
        <div className="st-empty" role="status">
          <LoaderCircle className="spin" />
          온도별 렌즈 모델에서 광선을 추적하고 있습니다.
        </div>
      )}
    </div>
  );
}
