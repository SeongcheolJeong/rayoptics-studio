import { useEffect, useMemo, useState } from "react";
import { LoaderCircle } from "lucide-react";
import {
  fieldUnit,
  format,
  postJson,
  responseError,
  type StudioState,
} from "../lib/studio";
import {
  heatmapGradient,
  heatmapImage,
  peakIntensity,
} from "../lib/opticalHeatmap";
import "./studio-diffraction.css";

type PupilSurface = {
  surfaceIndex: number | null;
  surfaceLabel: string | null;
};
type PupilAccounting = {
  status: "complete" | "partial";
  attempted: number;
  valid: number;
  apertureBlocked: number;
  traceFailed: number;
  incompleteRay: number;
  opdFailed: number;
  unresolved: number;
  blockedBySurface: (PupilSurface & { count: number })[];
  failures: (PupilSurface & {
    category: "trace" | "incomplete" | "opd";
    kind: string;
    message: string;
    count: number;
  })[];
};

type DiffractionResult = {
  fieldIndex: number;
  temperatureC?: number | null;
  thermalProvenance?: {
    referenceTemperatureC: number;
    mountCtePpmPerK: number;
    sensorMount: "barrel" | "fixed-gap";
    warnings: string[];
    materials: {
      key: string;
      method: string;
      source: string;
      refractiveIndices: { wavelengthNm: number; temperatureIndex: number }[];
    }[];
  };
  wavelengthNm: number;
  sampling: number;
  validSamples: number;
  attemptedSamples: number;
  pupilAccounting?: PupilAccounting;
  fftSize: number;
  pixelSizeUm: number;
  centerIndex: number;
  psf: number[][];
  mtf: { frequency: number; x: number; y: number }[];
  cutoffLpMm: number;
  opdRmsWaves: number;
  warnings: string[];
};

const compact = (value: number) => String(Number(value.toPrecision(3)));

const surfaceName = ({ surfaceIndex, surfaceLabel }: PupilSurface) => {
  if (surfaceIndex == null) return surfaceLabel || "차단면 미상";
  const id = `S${surfaceIndex}`;
  return surfaceLabel && surfaceLabel !== id ? `${id} · ${surfaceLabel}` : id;
};

function PupilReport({
  data,
  hasPsf,
}: {
  data: PupilAccounting;
  hasPsf: boolean;
}) {
  const percent = data.attempted
    ? (100 * data.apertureBlocked) / data.attempted
    : null;
  const fraction =
    percent == null
      ? "—"
      : percent > 0 && percent < 0.1
        ? "<0.1%"
        : `${format(percent, 1)}%`;
  return (
    <section className="sd-pupil" aria-label="동공 샘플 진단">
      <div className="sd-pupil-line">
        <span className="sd-pupil-count">
          개구 차단 <strong>{fraction}</strong>
        </span>
        <span>
          {data.attempted.toLocaleString()}개 중{" "}
          {data.apertureBlocked.toLocaleString()}개
        </span>
        {data.blockedBySurface.map((surface) => (
          <span
            key={surface.surfaceIndex ?? "unknown"}
            className="sd-pupil-surface"
          >
            {surfaceName(surface)} <b>{surface.count.toLocaleString()}개</b>
          </span>
        ))}
      </div>
      {!hasPsf && (
        <p>
          유효 OPD 샘플 {data.valid.toLocaleString()} /{" "}
          {data.attempted.toLocaleString()}
        </p>
      )}
      <div
        className={
          data.unresolved > 0 ? "sd-pupil-partial" : "sd-pupil-complete"
        }
      >
        {data.unresolved > 0 && (
          <strong>
            {hasPsf ? "부분 PSF" : "동공 계산 오류"} · 샘플{" "}
            {data.unresolved.toLocaleString()}개 제외
          </strong>
        )}
        <p>
          광선 추적 실패 {data.traceFailed}개 · 경로 미완료 {data.incompleteRay}
          개 · OPD 계산 실패 {data.opdFailed}개
        </p>
        {data.unresolved > 0 && (
          <p>이 샘플들의 실제 투과 여부는 확인할 수 없습니다.</p>
        )}
        {data.failures.length > 0 && (
          <details>
            <summary>오류 원인 보기</summary>
            <ul>
              {data.failures.map((failure, i) => (
                <li key={i}>
                  {failure.surfaceIndex != null || failure.surfaceLabel
                    ? surfaceName(failure)
                    : "오류면 미상"}
                  {" · "}
                  {failure.kind} ({failure.count}개)
                  {failure.message && ` — ${failure.message}`}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
      <p>
        차단 비율은 전체 동공 샘플을 기준으로 계산합니다.{" "}
        {hasPsf &&
          "차단 위치의 진폭을 0으로 놓고 PSF 총에너지를 1로 정규화합니다. "}
        절대 광량과 코팅 투과율은 별도입니다.
      </p>
    </section>
  );
}

function PsfPlot({
  result,
  logarithmic,
  setLogarithmic,
}: {
  result: DiffractionResult;
  logarithmic: boolean;
  setLogarithmic: (value: boolean) => void;
}) {
  const { psf, centerIndex, pixelSizeUm } = result;
  const image = useMemo(
    () => heatmapImage(psf, peakIntensity(psf), logarithmic, "bottom"),
    [psf, logarithmic],
  );
  const n = psf.length,
    side = 210,
    left = 49,
    top = 21;
  const x = (index: number) => left + ((index + 0.5) * side) / n;
  const y = (index: number) => top + side - ((index + 0.5) * side) / n;
  const extent = Math.max(
    1,
    Math.floor(Math.min(centerIndex, n - 1 - centerIndex) * 0.8),
  );
  const offset = compact(extent * pixelSizeUm);
  const positions = [
    [centerIndex - extent, `−${offset}`],
    [centerIndex, "0"],
    [centerIndex + extent, offset],
  ] as const;
  return (
    <div className="sd-plot-card">
      <header>
        <h3>Point spread function</h3>
        <div className="sd-switch" aria-label="PSF intensity scale">
          <button
            type="button"
            aria-pressed={logarithmic}
            onClick={() => setLogarithmic(true)}
          >
            dB
          </button>
          <button
            type="button"
            aria-pressed={!logarithmic}
            onClick={() => setLogarithmic(false)}
          >
            Linear
          </button>
        </div>
      </header>
      <svg
        className="sd-heat"
        viewBox="0 0 275 273"
        role="img"
        aria-label="Diffraction PSF intensity on the image plane, referenced to the chief ray"
      >
        <g className="sd-tick">
          <text x={left} y={top - 6}>
            Y (µm)
          </text>
          {positions.map(([index, label]) => (
            <g key={index}>
              <text x={x(index)} y={top + side + 16} textAnchor="middle">
                {label}
              </text>
              <text x={left - 6} y={y(index) + 4} textAnchor="end">
                {label}
              </text>
            </g>
          ))}
          <text x={left + side / 2} y={top + side + 35} textAnchor="middle">
            Image X (µm)
          </text>
        </g>
        <image
          className="sd-field-image"
          href={image}
          x={left}
          y={top}
          width={side}
          height={side}
        />
      </svg>
      <div className="sd-color-key">
        <span>Peak-relative intensity</span>
        <i style={{ backgroundImage: heatmapGradient }} />
        <div>
          <b>{logarithmic ? "−40 dB" : "0"}</b>
          <b>{logarithmic ? "−20 dB" : "0.5"}</b>
          <b>{logarithmic ? "0 dB" : "1"}</b>
        </div>
      </div>
    </div>
  );
}

function MtfPlot({ result }: { result: DiffractionResult }) {
  const samples = result.mtf;
  const max = result.cutoffLpMm;
  const left = 39,
    right = 344,
    top = 25,
    bottom = 194;
  const x = (f: number) => left + (f / max) * (right - left);
  const y = (m: number) => bottom - m * (bottom - top);
  const fractions = [0, 0.25, 0.5, 0.75, 1];
  return (
    <div className="sd-plot-card">
      <header>
        <h3>Diffraction MTF</h3>
      </header>
      <svg
        className="sd-mtf"
        viewBox="0 0 358 239"
        role="img"
        aria-label="Monochromatic diffraction MTF along the image X and Y axes"
      >
        <rect
          x={left}
          y={top}
          width={right - left}
          height={bottom - top}
          fill="#f8f9fc"
        />
        {fractions.map((v) => (
          <g key={v} className="sd-grid">
            <line x1={left} x2={right} y1={y(v)} y2={y(v)} />
            <line x1={x(v * max)} x2={x(v * max)} y1={top} y2={bottom} />
          </g>
        ))}
        <g className="sd-tick">
          {fractions.map((v) => (
            <g key={v}>
              <text x={left - 5} y={y(v) + 4} textAnchor="end">
                {v}
              </text>
              <text x={x(v * max)} y={bottom + 15} textAnchor="middle">
                {compact(v * max)}
              </text>
            </g>
          ))}
          <text x={left} y={top - 10}>
            Modulation
          </text>
          <text x={(left + right) / 2} y={bottom + 36} textAnchor="middle">
            Spatial frequency (lp/mm)
          </text>
        </g>
        {(["x", "y"] as const).map((axis) => (
          <polyline
            key={axis}
            fill="none"
            stroke={axis === "x" ? "#564ab6" : "#098577"}
            strokeWidth={1.8}
            strokeDasharray={axis === "y" ? "5 3" : undefined}
            points={samples
              .map((p) => `${x(p.frequency)},${y(p[axis])}`)
              .join(" ")}
          >
            <title>Image {axis.toUpperCase()}</title>
          </polyline>
        ))}
      </svg>
      <div className="sd-mtf-key">
        <span>
          <i />
          Image X
        </span>
        <span>
          <i />
          Image Y
        </span>
      </div>
    </div>
  );
}

export function StudioDiffraction({ studio: s }: { studio: StudioState }) {
  const model = s.model!;
  const wavelengths = model.system.wavelengths;
  const [field, setField] = useState(0);
  const [temperature, setTemperature] = useState<number | null>(null);
  const [wave, setWave] = useState(wavelengths.reference);
  const [sampling, setSampling] = useState<number | "auto">("auto");
  const [logarithmic, setLogarithmic] = useState(true);
  const [response, setResponse] = useState<{
    key: string;
    result?: DiffractionResult;
    error?: string;
    pupilAccounting?: PupilAccounting;
  }>();
  const fieldIndex = field < model.system.field.fields.length ? field : 0;
  const wavelengthIndex =
    wave < wavelengths.values.length ? wave : wavelengths.reference;
  const temperatureC =
    temperature !== null && s.thermal.temperaturesC.includes(temperature)
      ? temperature
      : null;
  const thermalRevision =
    temperatureC === null ? "" : JSON.stringify(s.thermal);
  const key = [
    model.id,
    s.revision,
    fieldIndex,
    wavelengthIndex,
    sampling,
    temperatureC,
    thermalRevision,
  ].join("|");
  const current = response?.key === key ? response : undefined;
  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/models/${model.id}/analysis/diffraction`, {
      ...postJson({
        fieldIndex,
        wavelengthIndex,
        ...(sampling === "auto" ? { autoSampling: true } : { sampling }),
        ...(temperatureC === null ? {} : { temperatureC }),
      }),
      signal: controller.signal,
    })
      .then(async (res) => {
        if (!res.ok) {
          const body = await res
            .clone()
            .json()
            .catch(() => null);
          const error =
            typeof body?.detail === "string"
              ? body.detail
              : await responseError(res);
          if (!controller.signal.aborted) {
            setResponse({ key, error, pupilAccounting: body?.pupilAccounting });
          }
          return;
        }
        const result: DiffractionResult = await res.json();
        if (controller.signal.aborted) return;
        if (temperatureC !== null && result.temperatureC !== temperatureC) {
          throw new Error(
            "엔진이 선택한 온도의 회절 결과를 반환하지 않았습니다.",
          );
        }
        setResponse({ key, result });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setResponse({ key, error: error.message });
      });
    return () => controller.abort();
  }, [key, model.id, fieldIndex, wavelengthIndex, sampling, temperatureC]);
  const d = current?.result;
  const thermal = d?.thermalProvenance;
  // Surface counts and omitted samples have their own localized diagnostics.
  const warnings =
    d?.warnings.filter(
      (warning) =>
        !d.pupilAccounting ||
        !/^\d+\/\d+ pupil samples were (blocked by apertures\.|unresolved \(trace:)/.test(
          warning,
        ),
    ) || [];
  return (
    <div className="sd-view">
      <div className="st-analysis-controls">
        <label>
          온도 처방
          <select
            aria-label="회절 온도 처방"
            value={temperatureC ?? "native"}
            onChange={(e) =>
              setTemperature(
                e.target.value === "native" ? null : Number(e.target.value),
              )
            }
          >
            <option value="native">현재 처방</option>
            {s.thermal.temperaturesC.map((t) => (
              <option key={t} value={t}>
                {t} °C
                {t === s.thermal.referenceTemperatureC ? " · 기준 온도" : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          시야
          <select
            aria-label="회절 시야"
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
            aria-label="회절 파장"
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
            aria-label="회절 동공 샘플링"
            value={sampling}
            onChange={(e) =>
              setSampling(
                e.target.value === "auto" ? "auto" : Number(e.target.value),
              )
            }
          >
            <option value="auto">자동 · 최대 257 × 257</option>
            {[17, 33, 65, 129, 257].map((n) => (
              <option key={n} value={n}>
                {n} × {n}
              </option>
            ))}
          </select>
        </label>
      </div>
      {current?.error ? (
        <>
          <div className="st-inline-error" role="alert">
            회절 계산을 완료할 수 없습니다. {current.error}
          </div>
          {current.pupilAccounting && (
            <PupilReport data={current.pupilAccounting} hasPsf={false} />
          )}
        </>
      ) : !d ? (
        <div className="st-empty" role="status">
          <LoaderCircle className="spin" />
          동공 파면과 회절 PSF를 계산하고 있습니다.
        </div>
      ) : (
        <>
          <div className="sd-grid-pair">
            <PsfPlot
              result={d}
              logarithmic={logarithmic}
              setLogarithmic={setLogarithmic}
            />
            <MtfPlot result={d} />
          </div>
          <dl className="sd-stats">
            <div>
              <dt title="평균 위상(piston)만 제거한 파면 RMS">OPD RMS</dt>
              <dd>
                {compact(d.opdRmsWaves)} <small>waves</small>
              </dd>
            </div>
            <div>
              <dt>Nominal cutoff</dt>
              <dd>
                {compact(d.cutoffLpMm)} <small>lp/mm</small>
              </dd>
            </div>
            <div>
              <dt>PSF sampling</dt>
              <dd>
                {compact(d.pixelSizeUm)} <small>µm/px</small>
              </dd>
            </div>
            <div>
              <dt title="동공 원판에서 시도한 샘플 중 유한한 OPD까지 계산된 수">
                Valid pupil rays
              </dt>
              <dd>
                {d.validSamples} <small>/ {d.attemptedSamples}</small>
              </dd>
            </div>
          </dl>
          {d.pupilAccounting && <PupilReport data={d.pupilAccounting} hasPsf />}
          <p className="sd-method">
            동공 {d.sampling} × {d.sampling} ·{" "}
            {d.temperatureC != null
              ? `${d.temperatureC} °C 균일 열환경 처방 · `
              : ""}
            RayOptics 단색 파면 · 스칼라 FFT {d.fftSize} × {d.fftSize} · 주광선
            기준 영상 좌표 · 균일 동공 진폭 · 근축 영상 축척
          </p>
          {thermal && (
            <details className="sd-thermal-evidence">
              <summary>온도 처방 계산 근거</summary>
              <p>
                기준 {thermal.referenceTemperatureC} °C · 경통 CTE{" "}
                {thermal.mountCtePpmPerK} ppm/K ·{" "}
                {thermal.sensorMount === "barrel"
                  ? "센서가 경통과 함께 팽창"
                  : "최후면–센서 간격 고정"}
              </p>
              <ul>
                {thermal.materials.map((m) => {
                  const index = m.refractiveIndices.find(
                    (w) => w.wavelengthNm === d.wavelengthNm,
                  );
                  return (
                    <li key={m.key}>
                      <b>{m.key}</b>
                      {index
                        ? ` · n = ${Number(index.temperatureIndex.toPrecision(8))}`
                        : ""}{" "}
                      · {m.method} · {m.source}
                    </li>
                  );
                })}
              </ul>
              {thermal.warnings.map((w, i) => (
                <p key={i}>{w}</p>
              ))}
            </details>
          )}
          {warnings.length > 0 && (
            <div className="sd-warnings" role="status">
              {warnings.map((warning, i) => (
                <p key={i}>{warning}</p>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
