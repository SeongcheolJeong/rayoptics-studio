import { useState, type ReactNode } from "react";
import {
  Activity,
  BookOpen,
  Download,
  ExternalLink,
  FileText,
  Layers3,
} from "lucide-react";
import { responseError } from "../lib/studio";
import "./studio-patent-results.css";

export type PatentAnalysisSummary = {
  records: number;
  publications: number;
  nativeConfigurations: number;
  paraxialComputed: number;
  geometricConfigurations: number;
  diffractionComputedFields: number;
  diffractionFields: number;
  sourceFiles: number;
  sourceConfigurations: number;
  sourceComputedConfigurations: number;
  sourceRaytracedConfigurations: number;
  documentCount: number;
  tabulatedPairs: number;
};
type Issue = { code: string; message: string; surfaceOrder?: number };
export type PatentParaxial = {
  status: "computed" | "matched" | "mismatch" | "blocked";
  eflMm: number | null;
  bflMm: number | null;
  declaredEflMm: number | null;
  eflErrorPct: number | null;
  imageGapMinusBflMm: number | null;
  issues: Issue[];
};
type WaveField = {
  fieldIndex: number;
  angleDeg: number;
  imageHeightMm?: number;
  status: string;
  reason?: string;
  sampling?: number;
  finiteOpdCount?: number;
  attemptedOpdCount?: number;
  opdRmsWaves?: number;
  nominalCutoffLpMm?: number;
  mtf50XlpMm?: number | null;
  mtf50YlpMm?: number | null;
  ee80RadiusUm?: number;
  mtfFrequencyStepLpMm?: number;
  borderEnergyFraction?: number;
};
export type PatentWave = { fields: WaveField[] };
type SourceConfig = {
  label: string;
  index: number;
  surfaceCount: number;
  status: string;
  sourceFocalLengthMm: number | null;
  sourceFNumber: number | null;
  eflMm?: number;
  bflMm?: number;
  issues: Issue[];
  method?: string;
  independentSourceCheck?: { sourceUrl: string; eflMm: number; bflMm: number };
  raytrace?: {
    status: string;
    reason?: string;
    sampling?: number;
    crossCheckSampling?: number;
    fields?: {
      angleDeg: number;
      attempted: number;
      admitted: number;
      traceFailed: number;
      apertureBlocked: number;
      rmsUm: number | null;
      rmsUmAt9?: number | null;
      samplingChangePct?: number | null;
      samplingQuality?: string;
      refinement33?: {
        sampling: number;
        attempted: number;
        admitted: number;
        apertureBlocked: number;
        traceFailed: number;
        rmsUm: number | null;
        changeVs17Pct: number | null;
        status:
          | "within_10_percent"
          | "difference_over_10_percent"
          | "unavailable"
          | "zero_reference";
      };
    }[];
  };
};
type RelatedModel = {
  fileName: string;
  configurations: SourceConfig[];
  issues?: Issue[];
};
type OfficialDocument = {
  publicationNumber: string;
  status: string;
  tableCount: number;
  rawTableCount?: number;
  specifications: {
    tableIndex: number;
    label: string;
    focalLengthMm: number;
    fNumber: number;
  }[];
};
export type SupplementalPublication = {
  publicationNumber: string;
  title: string;
  sourceUrl: string;
  originalLanguageUrl?: string;
  configurations: {
    example: number;
    state: string;
    reportedEflMm: number;
    fNumber: number;
    eflMm: number;
    bflMm: number;
  }[];
};

export type PatentSource = {
  sourceKind: string;
  sourceUrl?: string;
  viewerUrl?: string;
  title?: string;
  localSource: boolean;
  notes?: string;
  opticalAnalysis?: RelatedModel;
  documentAnalysis?: OfficialDocument;
};

const labels: Record<PatentParaxial["status"], string> = {
  matched: "공시 EFL과 1% 이내 일치",
  computed: "공시 EFL 대조값 없음",
  mismatch: "공시 EFL과 1% 초과 차이",
  blocked: "근축 계산 보류",
};
const n = (v: number | null | undefined, digits = 2) =>
  v == null || !Number.isFinite(v)
    ? "—"
    : v.toLocaleString("en-US", { maximumFractionDigits: digits });
const signed = (v: number) => (v > 0 ? "+" : "") + n(v, 3);
const grid = (v?: number) => (v == null ? "—" : `${v} × ${v}`);
const waveLocation = (f: WaveField) =>
  f.fieldIndex === 0
    ? "축상"
    : f.imageHeightMm == null
      ? `외곽 ${n(f.angleDeg)}°`
      : `외곽 ${n(f.imageHeightMm)} mm`;

export function PatentAnalysisOverview({
  data,
}: {
  data: PatentAnalysisSummary;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function download() {
    setBusy(true);
    setError("");
    try {
      const res = await fetch("/api/studio/patents/analysis/download");
      if (!res.ok) throw new Error(await responseError(res));
      if (!res.headers.get("content-type")?.includes("application/zip")) {
        throw new Error("서버 응답의 ZIP 형식을 확인할 수 없습니다.");
      }
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "Patent-Lens-Full-Analysis.zip";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="st-card pt-overview" aria-label="특허 전체 분석 현황">
      <div className="pt-overview-heading">
        <div>
          <h2>전체 분석</h2>
          <p>
            공개 문헌 {n(data.publications)}건 · 검색 기록 {n(data.records)}건
          </p>
        </div>
        <button
          className="pt-download"
          disabled={busy}
          onClick={() => void download()}
        >
          <Download size={14} /> {busy ? "ZIP 준비 중…" : "전체 결과 ZIP"}
        </button>
      </div>
      <dl className="pt-coverage">
        <div>
          <dt>처방 구성</dt>
          <dd>{n(data.nativeConfigurations)}</dd>
          <small>근축 계산 {n(data.paraxialComputed)}개</small>
        </div>
        <div>
          <dt>기하 광선 추적</dt>
          <dd>
            {n(data.geometricConfigurations)}
            <i>구성</i>
          </dd>
          <small>
            회절 계산 {n(data.diffractionComputedFields)} /{" "}
            {n(data.diffractionFields)}시야
          </small>
        </div>
        <div>
          <dt>연결된 모델 파일</dt>
          <dd>
            {n(data.sourceFiles)}
            <i>개</i>
          </dd>
          <small>
            근축 {n(data.sourceComputedConfigurations)} · RMS{" "}
            {n(data.sourceRaytracedConfigurations)}구성
          </small>
        </div>
        <div>
          <dt>공식 문헌 사양표</dt>
          <dd>
            {n(data.tabulatedPairs)}
            <i>쌍</i>
          </dd>
          <small>조사한 공보 {n(data.documentCount)}건</small>
        </div>
      </dl>
      <div className="pt-archive-link">
        <a
          href="/api/studio/patents/analysis/report"
          target="_blank"
          rel="noreferrer"
        >
          해석 보고서 <ExternalLink size={11} />
        </a>
        <a
          href="/api/studio/patents/analysis/archives"
          target="_blank"
          rel="noreferrer"
        >
          이전 수집 DB 대조 · 추가 공보 <ExternalLink size={11} />
        </a>
      </div>
      {error && (
        <p role="alert" className="pt-attention">
          결과 ZIP을 내려받지 못했습니다. {error}
        </p>
      )}
    </section>
  );
}

function Issues({ issues }: { issues: Issue[] }) {
  if (!issues.length) return null;
  return (
    <ul className="pt-analysis-issues">
      {issues.map((issue, i) => (
        <li key={i}>
          {issue.surfaceOrder != null && (
            <strong>S{issue.surfaceOrder} · </strong>
          )}
          {issue.message}
        </li>
      ))}
    </ul>
  );
}

function Values({ values }: { values: [string, string][] }) {
  return (
    <dl className="pt-anal-values">
      {values.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function ParaxialPanel({ result }: { result: PatentParaxial }) {
  const computed = result.eflMm != null;
  return (
    <div
      className="pt-anal-panel"
      role="region"
      aria-label="선택 구성 근축 결과"
    >
      <div className="pt-section-title">
        <h3>근축 초점</h3>
        <span>d선 · 587.5618 nm</span>
      </div>
      <p
        className={
          result.status === "mismatch" || !computed ? "pt-attention" : ""
        }
      >
        {labels[result.status]}
      </p>
      {computed && (
        <Values
          values={[
            ["계산 EFL (mm)", n(result.eflMm, 3)],
            ["후초점거리 BFL (mm)", n(result.bflMm, 3)],
            ["공시 EFL (mm)", n(result.declaredEflMm, 3)],
            [
              "EFL 차이 (%)",
              result.eflErrorPct == null ? "—" : signed(result.eflErrorPct),
            ],
          ]}
        />
      )}
      {result.imageGapMinusBflMm != null && (
        <p>영상면 간격 − 후초점거리 {signed(result.imageGapMinusBflMm)} mm</p>
      )}
      <Issues issues={result.issues} />
      {computed && (
        <p className="pt-analysis-note">
          처방의 면 곡률·굴절률·면간 거리를 사용했습니다. BFL은 평행 입사광에
          대해 마지막 면의 정점에서 잰 거리입니다.
        </p>
      )}
    </div>
  );
}

function WavePanel({ result }: { result: PatentWave }) {
  return (
    <div
      className="pt-anal-panel"
      role="region"
      aria-label="선택 구성 회절 결과"
    >
      <div className="pt-section-title">
        <h3>회절 PSF · MTF</h3>
        <span>587.6 nm</span>
      </div>
      <p className="pt-analysis-note">
        처방 영상면의 동공 파면으로 계산했습니다. EE80은 주광선 기준점 주위에
        PSF 에너지 80%가 들어가는 반경입니다.
      </p>
      <div className="pt-analysis-scroll">
        <table className="pt-analysis-table">
          <thead>
            <tr>
              <th>시야</th>
              <th>
                MTF50 X<br />
                (lp/mm)
              </th>
              <th>
                MTF50 Y<br />
                (lp/mm)
              </th>
              <th>
                EE80
                <br />
                (µm)
              </th>
              <th>
                OPD RMS
                <br />
                (waves)
              </th>
            </tr>
          </thead>
          <tbody>
            {result.fields.map((f) => (
              <tr key={f.fieldIndex}>
                <th>{waveLocation(f)}</th>
                {f.status === "computed" ? (
                  <>
                    <td>{n(f.mtf50XlpMm)}</td>
                    <td>{n(f.mtf50YlpMm)}</td>
                    <td>{n(f.ee80RadiusUm)}</td>
                    <td>{n(f.opdRmsWaves, 3)}</td>
                  </>
                ) : (
                  <td className="pt-unresolved" colSpan={4}>
                    미확정 · 수치 검증 기준 미충족
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {result.fields
        .filter((f) => f.status !== "computed")
        .map((f) => (
          <p className="pt-attention" key={f.fieldIndex}>
            <strong>{waveLocation(f)} · </strong>
            {f.reason}
          </p>
        ))}
      <details className="pt-method">
        <summary>표본과 주파수 해상도</summary>
        {result.fields.map((f) => (
          <p key={f.fieldIndex}>
            <strong>{waveLocation(f)}</strong> · 동공 격자 {grid(f.sampling)} ·
            유효 OPD {n(f.finiteOpdCount)} / {n(f.attemptedOpdCount)}
            {f.status === "computed" && (
              <>
                {" "}
                · MTF 간격 {n(f.mtfFrequencyStepLpMm)} lp/mm · 공칭 차단 주파수{" "}
                {n(f.nominalCutoffLpMm)} lp/mm · FFT 테두리 에너지{" "}
                {n(
                  f.borderEnergyFraction == null
                    ? null
                    : f.borderEnergyFraction * 100,
                  3,
                )}
                %
              </>
            )}
          </p>
        ))}
        <p>
          MTF50은 영상면 X·Y축의 MTF가 처음 0.5로 하강하는 주파수입니다. 해당
          교차점이 표본 범위에 없으면 ‘—’로 표시합니다.
        </p>
      </details>
    </div>
  );
}

export function NativePatentResults({
  initialMode,
  geometric,
  paraxial,
  wave,
}: {
  initialMode?: "paraxial" | "wave";
  geometric?: ReactNode;
  paraxial?: PatentParaxial | null;
  wave?: PatentWave | null;
}) {
  const modes = [
    ...(geometric
      ? [{ id: "geometric", label: "기하 광선", content: geometric }]
      : []),
    ...(wave
      ? [{ id: "wave", label: "회절", content: <WavePanel result={wave} /> }]
      : []),
    ...(paraxial
      ? [
          {
            id: "paraxial",
            label: "근축",
            content: <ParaxialPanel result={paraxial} />,
          },
        ]
      : []),
  ];
  const [selected, setSelected] = useState<string>(initialMode || "");
  const active = modes.find((m) => m.id === selected) || modes[0];
  if (!active) return null;
  return (
    <section className="pt-native-results" aria-label="선택 구성 광학 분석">
      <div className="pt-native-head">
        <h3>
          <Activity size={15} /> 구성별 분석
        </h3>
        {modes.length > 1 && (
          <div
            className="pt-mode-switch"
            role="group"
            aria-label="구성별 분석 종류"
          >
            {modes.map((m) => (
              <button
                key={m.id}
                type="button"
                aria-pressed={m.id === active.id}
                onClick={() => setSelected(m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>
        )}
      </div>
      {active.content}
    </section>
  );
}

function SourceModel({ file }: { file: RelatedModel }) {
  const configs = file.configurations;
  const [index, setIndex] = useState(0);
  const c = configs[index];
  if (!c)
    return (
      <>
        <p>이 파일에 계산된 구성이 없습니다.</p>
        <Issues issues={file.issues || []} />
      </>
    );
  const rays = c.raytrace;
  const refined =
    rays?.fields?.flatMap((field) =>
      field.refinement33
        ? [{ angleDeg: field.angleDeg, ...field.refinement33 }]
        : [],
    ) ?? [];
  return (
    <>
      <div className="pt-model-controls">
        <label>
          파일 구성{" "}
          <select
            aria-label="연결 파일 구성"
            value={index}
            onChange={(e) => setIndex(Number(e.target.value))}
          >
            {configs.map((v, i) => (
              <option key={v.index} value={i}>
                {v.label}
              </option>
            ))}
          </select>
        </label>
        <span>광학면 {n(c.surfaceCount)}개</span>
      </div>
      <Values
        values={[
          ["파일 기재 EFL (mm)", n(c.sourceFocalLengthMm, 3)],
          ["파일 기재 F/#", n(c.sourceFNumber, 3)],
          ["계산 EFL (mm)", n(c.eflMm, 3)],
          ["계산 BFL (mm)", n(c.bflMm, 3)],
        ]}
      />
      {c.method === "single_config_zmx_base_table_native_crosscheck" && (
        <p className="pt-analysis-note">
          ZMX 기본 면표로 계산한 근축값을 RayOptics와 대조했습니다. 원본의 전체
          제어 명령은 해석이 완료되지 않았습니다.
        </p>
      )}
      {c.independentSourceCheck &&
        /^https?:\/\//i.test(c.independentSourceCheck.sourceUrl) && (
          <p className="pt-analysis-note">
            별도 자료의 EFL {n(c.independentSourceCheck.eflMm, 3)} mm · BFL{" "}
            {n(c.independentSourceCheck.bflMm, 3)} mm{" "}
            <a
              href={c.independentSourceCheck.sourceUrl}
              target="_blank"
              rel="noreferrer"
            >
              대조 파일
            </a>
          </p>
        )}
      <Issues issues={c.issues} />
      {!!rays?.fields?.length && (
        <>
          <div className="pt-analysis-scroll">
            <table className="pt-analysis-table">
              <caption>
                {grid(rays.sampling)} 기본 동공 격자 · 원천 파일 영상면의 기하
                RMS 반경 · 587.5618 nm
              </caption>
              <thead>
                <tr>
                  <th>시야 (°)</th>
                  <th>RMS (µm)</th>
                  <th>도달 / 시도</th>
                  <th>개구 차단</th>
                  <th>추적 실패</th>
                </tr>
              </thead>
              <tbody>
                {rays.fields.map((f, i) => (
                  <tr key={i}>
                    <th>{n(f.angleDeg)}</th>
                    <td>{n(f.rmsUm, 3)}</td>
                    <td>
                      {n(f.admitted)} / {n(f.attempted)}
                    </td>
                    <td>{n(f.apertureBlocked)}</td>
                    <td>{n(f.traceFailed)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {refined.length > 0 && (
            <div className="pt-analysis-scroll">
              <table className="pt-analysis-table">
                <caption>
                  {grid(refined[0].sampling)} 재계산 · 17 × 17과 9 × 9의 RMS
                  차이가 10%를 초과한 시야
                </caption>
                <thead>
                  <tr>
                    <th>시야 (°)</th>
                    <th>RMS (µm)</th>
                    <th>17 × 17과 차이</th>
                    <th>도달 / 시도</th>
                  </tr>
                </thead>
                <tbody>
                  {refined.map((f, i) => (
                    <tr key={i}>
                      <th>{n(f.angleDeg)}</th>
                      <td>{n(f.rmsUm, 3)}</td>
                      <td
                        className={
                          f.status === "difference_over_10_percent"
                            ? "pt-attention"
                            : undefined
                        }
                      >
                        {f.changeVs17Pct != null
                          ? n(f.changeVs17Pct, 2) + "%"
                          : f.status === "zero_reference"
                            ? "기준 RMS 0"
                            : "계산 보류"}
                      </td>
                      <td>
                        {n(f.admitted)} / {n(f.attempted)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="pt-analysis-note">
                변화율은 두 RMS 반경의 절대 차이를 33 × 33 재계산값으로 나눈
                백분율입니다.
              </p>
            </div>
          )}
          {rays.crossCheckSampling != null && (
            <details className="pt-method">
              <summary>
                기본 격자와 {grid(rays.crossCheckSampling)} RMS 대조
              </summary>
              {rays.fields.map((f, i) => (
                <p key={i}>
                  {n(f.angleDeg)}° · {grid(rays.crossCheckSampling)} RMS{" "}
                  {n(f.rmsUmAt9, 3)} µm · {grid(rays.sampling)} 기준 차이{" "}
                  {n(f.samplingChangePct, 2)}%
                  {f.samplingQuality === "difference_over_10_percent" && (
                    <strong className="pt-attention"> · 10% 초과</strong>
                  )}
                </p>
              ))}
            </details>
          )}
          {rays.status === "partial" && (
            <p className="pt-attention">
              일부 광선에서 추적이 실패했습니다. RMS는 영상면에 도달한 광선으로
              계산했습니다.
            </p>
          )}
        </>
      )}
      {rays?.reason && (
        <p className="pt-attention">광선 추적 · {rays.reason}</p>
      )}
    </>
  );
}

function DocumentTables({ doc }: { doc: OfficialDocument }) {
  return (
    <>
      <p>
        {doc.rawTableCount != null
          ? `원문 표 표시 ${n(doc.rawTableCount)}개 · 정리된 표 ${n(doc.tableCount)}개`
          : `보관된 원문 표 ${n(doc.tableCount)}개`}{" "}
        · 함께 기재된 초점거리와 조리개 수 {n(doc.specifications.length)}쌍
      </p>
      {doc.specifications.length ? (
        <div
          className="pt-doc-scroll"
          tabIndex={0}
          aria-label="공보 사양표 스크롤 영역"
        >
          <table className="pt-analysis-table">
            <thead>
              <tr>
                <th>원문 표</th>
                <th>실시예 / 열</th>
                <th>초점거리 (mm)</th>
                <th>F/#</th>
              </tr>
            </thead>
            <tbody>
              {doc.specifications.map((v, i) => (
                <tr key={i}>
                  <th>{v.tableIndex}</th>
                  <td>{v.label || "—"}</td>
                  <td>{n(v.focalLengthMm, 4)}</td>
                  <td>{n(v.fNumber, 4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="pt-analysis-note">
          {doc.status === "no_archived_tables" && !doc.rawTableCount
            ? "보관된 자료에서 수치표를 확보하지 못했습니다."
            : "같은 표에서 대응이 확인된 초점거리·F/# 쌍이 없습니다."}
        </p>
      )}
    </>
  );
}

export function RelatedPatentResults({ sources }: { sources: PatentSource[] }) {
  const items = sources.filter((r) => r.opticalAnalysis || r.documentAnalysis);
  const [selection, setSelection] = useState(0);
  const ref = items[selection];
  if (!ref) return null;
  const fileLabel = (r: PatentSource) =>
    r.opticalAnalysis?.fileName ||
    `${r.documentAnalysis?.publicationNumber} · ${r.sourceKind === "epo-document" ? "EPO" : "USPTO"} 원문 표`;
  const href =
    ref.sourceUrl && /^https?:\/\//i.test(ref.sourceUrl)
      ? ref.sourceUrl
      : undefined;
  return (
    <section className="pt-related" aria-label="공개번호로 연결된 자료 분석">
      <div className="pt-section-title">
        <h3>
          <Layers3 size={15} /> 공개번호로 연결된 자료
        </h3>
        <span>{n(items.length)}개</span>
      </div>
      <p className="pt-analysis-note">
        동일 공개번호의 자료입니다. 파일별 실시예와 줌 위치는 각 원천에 기재된
        구성을 따릅니다.
      </p>
      <label className="pt-related-selector">
        자료 선택
        <select
          aria-label="연결 자료 선택"
          value={selection}
          onChange={(e) => setSelection(Number(e.target.value))}
        >
          {items.map((r, i) => (
            <option key={r.sourceUrl || i} value={i}>
              {fileLabel(r)}
            </option>
          ))}
        </select>
      </label>
      <div className="pt-source-result" key={ref.sourceUrl || selection}>
        <div className="pt-source-result-head">
          <h4>
            <FileText size={14} />
            {fileLabel(ref)}
          </h4>
          {href && (
            <a href={href} target="_blank" rel="noreferrer">
              출처 <ExternalLink size={12} />
            </a>
          )}
        </div>
        {ref.opticalAnalysis && <SourceModel file={ref.opticalAnalysis} />}
        {ref.documentAnalysis && <DocumentTables doc={ref.documentAnalysis} />}
      </div>
    </section>
  );
}

export function SupplementalPatentResult({
  publication,
}: {
  publication: SupplementalPublication;
}) {
  const source = publication.originalLanguageUrl || publication.sourceUrl;
  return (
    <section className="st-card pt-supplemental" aria-label="이전 수집 문헌">
      <div className="pt-section-title">
        <h3>
          <BookOpen size={15} /> 이전 수집 문헌
        </h3>
        <span>{publication.publicationNumber}</span>
      </div>
      <div className="pt-source-result-head">
        <h4>{publication.title}</h4>
        {/^https?:\/\//i.test(source) && (
          <a href={source} target="_blank" rel="noreferrer">
            공보 원문 <ExternalLink size={12} />
          </a>
        )}
      </div>
      <p className="pt-analysis-note">
        현재 카탈로그 외에 이전 수집 DB에서 확인한 추가 공보입니다.
      </p>
      <details className="pt-method">
        <summary>
          실시예별 근축 결과 · {n(publication.configurations.length)}개 구성
        </summary>
        <div
          className="pt-doc-scroll"
          tabIndex={0}
          aria-label="이전 공보 근축 결과 스크롤 영역"
        >
          <table className="pt-analysis-table">
            <thead>
              <tr>
                <th>실시예</th>
                <th>줌 위치</th>
                <th>공시 EFL (mm)</th>
                <th>F/#</th>
                <th>계산 EFL (mm)</th>
                <th>BFL (mm)</th>
              </tr>
            </thead>
            <tbody>
              {publication.configurations.map((c) => (
                <tr key={c.example + "-" + c.state}>
                  <th>{c.example}</th>
                  <td>
                    {c.state === "telephoto"
                      ? "망원"
                      : c.state === "wide-angle"
                        ? "광각"
                        : c.state}
                  </td>
                  <td>{n(c.reportedEflMm, 3)}</td>
                  <td>{n(c.fNumber, 3)}</td>
                  <td>{n(c.eflMm, 3)}</td>
                  <td>{n(c.bflMm, 3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="pt-analysis-note">
          BFL은 줌 렌즈의 마지막 면을 기준으로 계산했습니다. 공보에서 센서까지의
          물리적 간격은 확인되지 않았습니다.
        </p>
      </details>
    </section>
  );
}
