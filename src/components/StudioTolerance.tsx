import { useEffect, useRef, useState } from "react";
import { LoaderCircle, Play, SlidersHorizontal } from "lucide-react";
import {
  format,
  postJson,
  studioRequest,
  type StudioState,
} from "../lib/studio";
import type {
  ToleranceSweepCase,
  ToleranceSweepResponse,
  ToleranceSweepResult,
} from "../lib/types";
import "./StudioTolerance.css";

function signed(value: number, digits = 2) {
  return (value > 0 ? "+" : "") + format(value, digits);
}

function complete(row: ToleranceSweepCase) {
  return row.spotRmsUm != null && row.traceFailures.length === 0;
}

export function StudioTolerance({ studio }: { studio: StudioState }) {
  const model = studio.model!;
  const [percent, setPercent] = useState(0.5);
  const [limit, setLimit] = useState(6);
  const candidates = model.surfaces.filter(
    (row) =>
      row.index > 0 &&
      row.index < model.surfaces.length - 1 &&
      row.type !== "ThinLens" &&
      Math.abs(row.curvature) > 1e-8,
  ).length;
  const count = Math.min(candidates, limit, 20);
  const key = [model.id, studio.revision, percent, count].join("/");
  const [run, setRun] = useState<{
    key: string;
    result?: ToleranceSweepResult;
    error?: string;
  }>();
  const request = useRef<AbortController | null>(null);
  useEffect(() => {
    setRun(undefined);
    return () => request.current?.abort();
  }, [key]);
  const current = run?.key === key ? run : null;
  const result = current?.result;
  const loading = !!current && !result && !current.error;
  const baseline = result?.baselineTraceFailures?.length
    ? null
    : result?.baselineSpotRmsUm;
  const rows = [...(result?.cases ?? [])].sort(
    (a, b) =>
      a.surfaceIndex - b.surfaceIndex || a.perturbationPct - b.perturbationPct,
  );
  const valid = rows.filter(complete);
  const worst = valid.length
    ? valid.reduce((max, row) => (row.spotRmsUm! > max.spotRmsUm! ? row : max))
    : null;
  const reference =
    model.system.wavelengths.values[model.system.wavelengths.reference];

  async function measure() {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setRun({ key });
    try {
      const response = await studioRequest<ToleranceSweepResponse>(
        `/api/models/${model.id}/analysis/tolerance-sweep`,
        {
          ...postJson({
            scope: "powered",
            perturbationPct: percent,
            maxSurfaces: count,
          }),
          signal: controller.signal,
        },
      );
      if (!controller.signal.aborted) setRun({ key, result: response.result });
    } catch (error) {
      if (!controller.signal.aborted)
        setRun({
          key,
          error: error instanceof Error ? error.message : String(error),
        });
    }
  }

  return (
    <div className="st-tolerance">
      <form
        className="st-analysis-controls"
        onSubmit={(event) => {
          event.preventDefault();
          void measure();
        }}
      >
        <label>
          곡률 변화
          <select
            aria-label="곡률 변화"
            value={percent}
            onChange={(event) => setPercent(Number(event.target.value))}
          >
            {[0.05, 0.1, 0.25, 0.5, 1, 2, 5].map((value) => (
              <option key={value} value={value}>
                ±{value}%
              </option>
            ))}
          </select>
        </label>
        <label>
          분석할 면 수
          <select
            aria-label="분석할 면 수"
            value={count}
            disabled={!candidates}
            onChange={(event) => setLimit(Number(event.target.value))}
          >
            {!candidates && <option value={0}>0</option>}
            {Array.from({ length: Math.min(20, candidates) }, (_, i) => (
              <option key={i} value={i + 1}>
                {i + 1}개
              </option>
            ))}
          </select>
        </label>
        <button
          className="st-primary"
          disabled={!count || !!studio.busy || loading}
        >
          {loading ? (
            <LoaderCircle size={14} className="spin" />
          ) : (
            <Play size={14} />
          )}
          {loading ? "공차 추적 중" : "공차 분석 실행"}
        </button>
      </form>
      <p className="st-tol-method">
        곡률 절댓값이 큰 면부터 한 면씩 양·음 방향으로 변경합니다. 기준 파장{" "}
        {format(reference, 1)} nm에서
        {model.system.field.fields.length}개 시야와 시야당 최대 29개 동공 광선을
        추적해 최대 RMS 스폿 반경을 비교합니다.
      </p>
      {current?.error && (
        <div role="alert" className="st-inline-error">
          {current.error}
        </div>
      )}
      {!current && (
        <div className="st-empty">
          <SlidersHorizontal size={27} />
          <h3>{count ? "곡률 민감도 비교" : "분석 가능한 곡면이 없습니다"}</h3>
          <p>
            {count
              ? `${count}개 면의 개별 변화 ${2 * count}개를 현재 처방과 비교합니다.`
              : "유한한 곡률 반경을 가진 면이 필요합니다."}
          </p>
        </div>
      )}
      {loading && (
        <div className="st-empty" role="status">
          <LoaderCircle className="spin" />
          처방별 광선을 추적하고 있습니다.
        </div>
      )}
      {result && (
        <>
          <div className="st-tol-metrics">
            <div>
              <span>기준 RMS</span>
              <strong>
                {format(baseline)} <small>µm</small>
              </strong>
            </div>
            <div>
              <span>
                분석 최대 RMS{worst ? ` · S${worst.surfaceIndex}` : ""}
              </span>
              <strong>
                {format(worst?.spotRmsUm)} <small>µm</small>
              </strong>
            </div>
            <div>
              <span>전체 시야 유효 케이스</span>
              <strong>
                {valid.length} <small>/ {rows.length}</small>
              </strong>
            </div>
          </div>
          {!rows.length && (
            <p className="st-inline-error" role="status">
              {result.warnings.join(" ") ||
                "광선을 추적할 수 있는 공차 케이스가 없습니다."}
            </p>
          )}
          {!!result.baselineTraceFailures?.length && (
            <p className="st-inline-error">
              기준 처방의 일부 시야에서 추적에 실패했습니다.{" "}
              {result.baselineTraceFailures.join(" · ")}
            </p>
          )}
          {!!rows.length && (
            <div className="st-table-scroll">
              <table className="st-table st-tol-table">
                <thead>
                  <tr>
                    <th>면</th>
                    <th>곡률 변화</th>
                    <th>
                      변경 곡률 <small>1/{model.lengthUnit || "mm"}</small>
                    </th>
                    <th>
                      RMS <small>µm</small>
                    </th>
                    <th>
                      기준 대비 <small>µm</small>
                    </th>
                    <th>최소 광선 도달률</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => {
                    const valid = complete(row);
                    const delta =
                      valid && baseline != null
                        ? row.spotRmsUm! - baseline
                        : null;
                    return (
                      <tr key={row.label}>
                        <td>S{String(row.surfaceIndex).padStart(2, "0")}</td>
                        <td>{signed(row.perturbationPct)}%</td>
                        <td>{format(row.after, 6)}</td>
                        <td>{valid ? format(row.spotRmsUm) : "—"}</td>
                        <td>
                          <span
                            className={
                              delta == null
                                ? ""
                                : delta > 0
                                  ? "tol-higher"
                                  : "tol-lower"
                            }
                          >
                            {delta == null ? "—" : signed(delta)}
                          </span>
                        </td>
                        <td>
                          {row.throughput == null
                            ? "—"
                            : `${format(100 * row.throughput, 1)}%`}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {rows.some((row) => row.traceFailures.length > 0) && (
            <details className="st-tol-failures">
              <summary>시야별 추적 오류</summary>
              {rows
                .filter((row) => row.traceFailures.length)
                .map((row) => (
                  <p key={row.label}>
                    <strong>{row.label}</strong> ·{" "}
                    {row.traceFailures.join(" · ")}
                  </p>
                ))}
            </details>
          )}
          <p className="st-tol-method">
            공차별 단일 변수 민감도입니다. 제조 수율을 추정하려면 변수 분포와
            상관관계가 필요합니다.
          </p>
        </>
      )}
    </div>
  );
}
