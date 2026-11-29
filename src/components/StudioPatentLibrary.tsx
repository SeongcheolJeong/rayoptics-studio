import { Fragment, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  ChevronRight,
  ExternalLink,
  Files,
  Focus,
  Search,
} from "lucide-react";
import {
  format,
  postJson,
  studioRequest,
  type StudioState,
} from "../lib/studio";
import type { ModelResponse } from "../lib/types";
import {
  NativePatentResults,
  PatentAnalysisOverview,
  RelatedPatentResults,
  SupplementalPatentResult,
  type SupplementalPublication,
  type PatentAnalysisSummary,
  type PatentParaxial,
  type PatentSource,
  type PatentWave,
} from "./StudioPatentResults";
import "./studio-patents.css";

type Entry = {
  id: string;
  publicationNumber: string;
  title: string;
  company: string;
  exampleLabel: string;
  tableIndex?: number;
  surfaceCount: number;
  asphereCount: number;
  configurationCount: number;
  validatedConfigurations: number;
  openableConfigurations: number;
  measuredConfigurations: number | null;
  focalLengthRangeMm: [number, number] | null;
  fNumberRange: [number, number] | null;
  sourceUrl: string | null;
  sourceKind: string;
};
type Catalog = {
  items: Entry[];
  total: number;
  summary: {
    publications: number;
    prescriptions: number;
    configurations: number;
    validatedConfigurations: number;
    openableConfigurations: number;
    measuredConfigurations: number | null;
    companies: number;
    sourceVersion: string;
  };
  companies: { name: string; count: number }[];
};
type ArchivedTrace = {
  wavelengthsNm: number[];
  fieldHeightMm: number[];
  imageHeightMm: number[][];
  chiefRayAngleDeg: number[][];
  admitted: number[][];
  attempted: number[][];
};
type Configuration = {
  paraxialAnalysis?: PatentParaxial | null;
  diffractionAnalysis?: PatentWave | null;
  id: string;
  label: string;
  canOpen: boolean;
  openBlocker?: string;
  status: string;
  focalLengthMm: number | null;
  fNumber: number | null;
  halfFieldDeg: number | null;
  imageHeightMm: number | null;
  focalLengthSource: string | null;
  fNumberSource: string | null;
  surfaceCount: number;
  asphereCount: number;
  validationIssues: {
    code: string;
    message: string;
    severity: string;
    surface_order?: number;
  }[];
  previousAnalysis?: {
    model: string;
    airyDiskUm550: number | null;
    cutoffLpMm550: number | null;
    psfAssets: {
      tier: string;
      status: string;
      contractValidated: boolean;
      shape?: number[];
      wavelengthsNm?: number[];
      archivedTrace?: ArchivedTrace;
    }[];
  } | null;
};
type CaseStudy = {
  simulationId: string;
  wavelengthNm: number;
  eflMm: number;
  fNumber: number;
  opticalAssumptions?: {
    stopSurface: number;
    operatingStopRadiusMm: number;
    entrancePupilDiameterMm: number;
    dispersionModel: string;
  };
  fields: {
    angleDeg: number;
    imageHeightMm?: number;
    rmsUm: number | null;
    admitted: number;
    attempted: number;
    craDeg: number | null;
    distortionPct: number | null;
  }[];
  note: string;
};
type Detail = Entry & {
  pdfUrl: string | null;
  notes: string | null;
  caption?: string;
  sourceCorrections?: string[];
  catalogExampleLabel?: string;
  unconfiguredSourceRows?: { order: number; label: string; text: string }[];
  sources: PatentSource[];
  configurations: Configuration[];
  caseStudies?: CaseStudy[];
};
const pageSize = 8;
const statuses = {
  all: "전체 기록",
  measured: "Studio 추적 있음",
  openable: "설계에서 열 수 있음",
  validated: "처방 구조 검증됨",
  mismatch: "근축 공보값 차이 > 1%",
  unresolved: "회절 표본 부족",
  blocked: "수치 해석 보류",
  reference: "참고 자료",
};

function readLocation() {
  const p = new URLSearchParams(window.location.hash.split("?")[1]);
  const status = p.get("status") || "all";
  const page = Number(p.get("page"));
  return {
    q: p.get("q") || "",
    company: p.get("company") || "",
    status: Object.hasOwn(statuses, status) ? status : "all",
    page:
      Number.isSafeInteger(page) && page > 0 && (page - 1) * pageSize <= 100000
        ? page
        : 1,
    id: p.get("id") || "",
    cfg: p.get("cfg") || "",
  };
}
type Filters = ReturnType<typeof readLocation>;
function useResource<T>(url: string | null, delayMs = 0) {
  const [attempt, setAttempt] = useState(0);
  const key = [url, attempt].join("|");
  const [value, setValue] = useState<{
    key: string;
    data?: T;
    error?: string;
  }>();
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    const load = () =>
      studioRequest<T>(url, { signal: controller.signal })
        .then((data) => {
          if (!controller.signal.aborted) setValue({ key, data });
        })
        .catch((e: Error) => {
          if (!controller.signal.aborted) setValue({ key, error: e.message });
        });
    const timer = window.setTimeout(load, delayMs);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [key, url, delayMs]);
  return {
    ...(value?.key === key ? value : undefined),
    retry: () => setAttempt((n) => n + 1),
  };
}

function rangeText(range: [number, number] | null, unit: string) {
  if (!range || !range.every(Number.isFinite)) return "—";
  const [a, b] = range.map((n) => Number(n.toFixed(2)));
  return (a === b ? String(a) : `${a}–${b}`) + unit;
}
const numberText = (n: number | null | undefined, digits = 2) =>
  n == null || !Number.isFinite(n) ? "—" : String(Number(n.toFixed(digits)));
const sourceLink = (url: string | null | undefined) =>
  url && /^https?:\/\//i.test(url) ? url : undefined;

const sourceNames: Record<string, string> = {
  "uspto-document": "USPTO 문헌",
  "epo-document": "EPO 문헌",
  "p2p-index": "Optical Bench 색인",
  photons_to_photos: "Photons to Photos 모델",
  "lens-designs.com": "Lens-Designs",
  deeplens: "DeepLens",
  rayoptics_examples: "RayOptics 예제",
  "v9-prescription": "특허 원문",
};
const exampleName = (d: Entry) =>
  d.exampleLabel?.length > 60
    ? d.tableIndex
      ? `처방표 ${d.tableIndex}`
      : d.id
    : d.exampleLabel;

function validationGroups(issues: Configuration["validationIssues"]) {
  const groups = new Map<
    string,
    { message: string; label: string; surfaces: number[] }
  >();
  for (const issue of issues) {
    const key = [issue.code, issue.message, issue.severity].join("|");
    const group = groups.get(key) || {
      message: issue.message,
      label:
        issue.severity === "error"
          ? "오류"
          : issue.severity === "warning"
            ? "주의"
            : "참고",
      surfaces: [],
    };
    if (typeof issue.surface_order === "number")
      group.surfaces.push(issue.surface_order);
    groups.set(key, group);
  }
  return Array.from(groups.values());
}

type SurfaceRow = {
  order: number;
  label: string;
  kind: string;
  radiusMm: number | null;
  thicknessMm: number | null;
  nd: number | null;
  vd: number | null;
  material: string | null;
  effectiveDiameterMm: number | null;
  sourceEffectiveDiameterMm: number | null;
  conic: number | null;
  aspheric: boolean;
  coefficients: Record<string, number>;
  raw: { radius?: string; thickness?: string };
};

function SourceSurfaces({
  item,
  configuration,
}: {
  item: string;
  configuration: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const [active, setActive] = useState<number | null>(null);
  const url = `/api/studio/patents/${encodeURIComponent(item)}/configurations/${encodeURIComponent(configuration)}/surfaces`;
  const scan = useResource<{ surfaces: SurfaceRow[] }>(expanded ? url : null);
  return (
    <details
      className="pt-evidence"
      onToggle={(e) => setExpanded(e.currentTarget.open)}
    >
      <summary>구성별 처방면 표</summary>
      {expanded &&
        (scan.error ? (
          <p role="alert">
            {scan.error}{" "}
            <button className="st-btn" onClick={scan.retry}>
              다시 시도
            </button>
          </p>
        ) : !scan.data ? (
          <p role="status">처방면을 읽는 중…</p>
        ) : (
          <div
            className="pt-surface-scroll"
            tabIndex={0}
            aria-label="처방면 표 스크롤 영역"
          >
            <table className="pt-surface-table">
              <caption>
                반경·두께·유효 지름은 mm입니다. 면 번호를 선택하면 재질과 비구면
                계수를 볼 수 있습니다.
              </caption>
              <thead>
                <tr>
                  <th>면</th>
                  <th>반경</th>
                  <th>다음 면까지</th>
                  <th>유효 지름</th>
                  <th>nd</th>
                  <th>Vd</th>
                </tr>
              </thead>
              <tbody>
                {scan.data.surfaces.map((row) => (
                  <Fragment key={row.order}>
                    <tr>
                      <th>
                        <button
                          aria-expanded={active === row.order}
                          onClick={() =>
                            setActive(active === row.order ? null : row.order)
                          }
                        >
                          S{row.order}
                          {row.aspheric ? "*" : ""}
                        </button>
                      </th>
                      <td>{row.radiusMm ?? row.raw?.radius ?? "—"}</td>
                      <td>{row.thicknessMm ?? row.raw?.thickness ?? "—"}</td>
                      <td>{row.effectiveDiameterMm ?? "—"}</td>
                      <td>{row.nd ?? "—"}</td>
                      <td>{row.vd ?? "—"}</td>
                    </tr>
                    {active === row.order && (
                      <tr>
                        <td colSpan={6} className="pt-row-info">
                          {row.kind} · {row.label} · 재질{" "}
                          {row.material || "기록 없음"} · 원추상수{" "}
                          {row.conic ?? "—"}
                          {row.sourceEffectiveDiameterMm != null &&
                            ` · 초기 DB 지름 열 ${row.sourceEffectiveDiameterMm} mm`}
                          {!!Object.keys(row.coefficients || {}).length && (
                            <p>
                              {Object.entries(row.coefficients)
                                .map(([k, v]) => `${k} = ${v}`)
                                .join(" · ")}
                            </p>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </details>
  );
}

function CaseResults({ study }: { study: CaseStudy }) {
  return (
    <section className="pt-case" aria-label="Studio 추적 결과">
      <div className="pt-section-title">
        <h3>
          <Focus size={15} /> Studio 추적 결과
        </h3>
        <span>{numberText(study.wavelengthNm)} nm</span>
      </div>
      <p>
        기하 광선 추적 · EFL {numberText(study.eflMm)} mm · F/
        {numberText(study.fNumber)}
      </p>
      <div className="pt-table-scroll">
        <table>
          <caption>
            처방 영상면에서 광선 교점의 무게중심 기준으로 계산한 RMS 반경
          </caption>
          <thead>
            <tr>
              <th>
                {study.fields.some((f) => f.imageHeightMm != null)
                  ? "상고 (mm)"
                  : "시야 (°)"}
              </th>
              <th>RMS (µm)</th>
              <th>도달 / 시도</th>
              <th>CRA (°)</th>
              <th>왜곡 (%)</th>
            </tr>
          </thead>
          <tbody>
            {study.fields.map((f, i) => (
              <tr key={i}>
                <td>{numberText(f.imageHeightMm ?? f.angleDeg)}</td>
                <td>{numberText(f.rmsUm)}</td>
                <td>
                  {f.admitted} / {f.attempted}
                </td>
                <td>{numberText(f.craDeg)}</td>
                <td>{numberText(f.distortionPct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {study.note && <p className="pt-note">{study.note}</p>}
      {study.opticalAssumptions && (
        <details className="pt-method">
          <summary>추적 조건</summary>
          <p>
            특허 처방의 영상면 고정 · 균일 원형 입사동공 · 입사동공 지름{" "}
            {numberText(study.opticalAssumptions.entrancePupilDiameterMm)} mm ·
            조리개 S{study.opticalAssumptions.stopSurface} 반경{" "}
            {numberText(study.opticalAssumptions.operatingStopRadiusMm)} mm
          </p>
          <p>
            유리 분산 모델 · {study.opticalAssumptions.dispersionModel}. 도달
            비율은 센서에 도달한 광선 수를 기준으로 합니다.
          </p>
        </details>
      )}
    </section>
  );
}

function ArchivedResults({ data }: { data: ArchivedTrace }) {
  const initial = data.wavelengthsNm.indexOf(550);
  const [wave, setWave] = useState(initial < 0 ? 0 : initial);
  return (
    <details className="pt-archive">
      <summary>보관된 기하 추적 데이터</summary>
      <label>
        기존 추적 파장{" "}
        <select
          aria-label="기존 추적 파장"
          value={wave}
          onChange={(e) => setWave(Number(e.target.value))}
        >
          {data.wavelengthsNm.map((nm, i) => (
            <option key={i} value={i}>
              {nm} nm
            </option>
          ))}
        </select>
      </label>
      <div className="pt-table-scroll">
        <table className="pt-surface-table">
          <thead>
            <tr>
              <th>입력 상고 (mm)</th>
              <th>영상 높이 (mm)</th>
              <th>CRA (°)</th>
              <th>도달 / 시도</th>
            </tr>
          </thead>
          <tbody>
            {data.fieldHeightMm.map((h, i) => (
              <tr key={i}>
                <td>{numberText(h)}</td>
                <td>{numberText(data.imageHeightMm[i][wave])}</td>
                <td>{numberText(data.chiefRayAngleDeg[i][wave])}</td>
                <td>
                  {data.admitted[i][wave]} / {data.attempted[i][wave]}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function PatentDetail({
  detail,
  chosen,
  recordFilter,
  setConfiguration,
  studio,
  onOpen,
}: {
  detail: Detail;
  chosen: string;
  recordFilter: string;
  setConfiguration: (c: string) => void;
  studio: StudioState;
  onOpen: () => void;
}) {
  const studies = detail.caseStudies || [];
  const c =
    detail.configurations.find((item) => item.id === chosen) ||
    detail.configurations.find(
      (item) =>
        (recordFilter === "mismatch" &&
          item.paraxialAnalysis?.status === "mismatch") ||
        (recordFilter === "unresolved" &&
          item.diffractionAnalysis?.fields.some(
            (field) => field.status === "unresolved",
          )),
    ) ||
    detail.configurations.find((item) =>
      studies.some((s) => s.simulationId === item.id),
    ) ||
    detail.configurations.find((item) => item.canOpen) ||
    detail.configurations[0];
  const study = c && studies.find((s) => s.simulationId === c.id);
  const analysis = c?.previousAnalysis;
  const source = sourceLink(detail.sourceUrl),
    pdf = sourceLink(detail.pdfUrl);
  async function open() {
    if (!c?.canOpen) return;
    const changed = await studio.change(
      "특허 처방 불러오는 중",
      () =>
        studioRequest<ModelResponse>(
          `/api/studio/patents/${encodeURIComponent(detail.id)}/open`,
          postJson({ configurationId: c.id }),
        ),
      `${detail.company} ${detail.publicationNumber} · ${detail.id} · ${c.label}`,
    );
    if (changed) onOpen();
  }
  return (
    <>
      <header className="pt-detail-head">
        <div className="pt-pub">
          {detail.company} <span>· {detail.publicationNumber}</span>
        </div>
        <h2>{detail.title || detail.publicationNumber}</h2>
        <div className="pt-links">
          {exampleName(detail) && <span>{exampleName(detail)}</span>}
          {source && (
            <a href={source} target="_blank" rel="noreferrer">
              {sourceNames[detail.sourceKind] || "기록 출처"}{" "}
              <ExternalLink size={12} />
            </a>
          )}
          {pdf && pdf !== source && (
            <a href={pdf} target="_blank" rel="noreferrer">
              PDF <ExternalLink size={12} />
            </a>
          )}
        </div>
        {!!detail.sourceCorrections?.length && (
          <details className="pt-method">
            <summary>
              원문 대조로 보정한 처방
              {detail.catalogExampleLabel !== detail.exampleLabel
                ? ` · ${detail.catalogExampleLabel} → ${exampleName(detail)}`
                : ""}
            </summary>
            {detail.sourceCorrections.map((note, i) => (
              <p key={i}>{note}</p>
            ))}
          </details>
        )}
      </header>
      {c ? (
        <>
          <section className="pt-config">
            <div className="pt-config-controls">
              <label>
                설계 구성
                <select
                  aria-label="특허 설계 구성"
                  value={c.id}
                  onChange={(e) => setConfiguration(e.target.value)}
                >
                  {detail.configurations.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.label || x.id}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="st-primary"
                disabled={!c.canOpen || !!studio.busy}
                onClick={() => void open()}
              >
                설계에서 열기 <ArrowUpRight />
              </button>
            </div>
            <div className="pt-config-meta">
              <code>{c.id}</code>
              <span>
                {c.status === "validated" ? "처방 구조 검증됨" : "참고용 처방"}
              </span>
            </div>
            {!c.canOpen && (
              <p className="pt-unavailable">
                {c.openBlocker ||
                  "이 구성에는 설계로 여는 데 필요한 처방 데이터가 부족합니다."}
              </p>
            )}
            <dl className="pt-values" aria-label="구성 사양과 출처">
              {[
                c.paraxialAnalysis?.declaredEflMm != null
                  ? [
                      "공시 초점거리",
                      numberText(c.paraxialAnalysis.declaredEflMm),
                      "mm",
                    ]
                  : ["DB 초점거리", numberText(c.focalLengthMm), "mm"],
                [
                  "DB 조리개 수",
                  c.fNumber == null ? "—" : "F/" + numberText(c.fNumber),
                  "",
                ],
                ["DB 반시야각", numberText(c.halfFieldDeg), "°"],
                ["DB 상고", numberText(c.imageHeightMm), "mm"],
              ].map(([label, value, unit]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>
                    {value}
                    {value !== "—" && <small>{unit}</small>}
                  </dd>
                </div>
              ))}
            </dl>
            <p className="pt-dim">
              처방 표에 수록된 광학면 {c.surfaceCount}개 · 비구면{" "}
              {c.asphereCount}개
            </p>
          </section>
          <NativePatentResults
            key={c.id + recordFilter}
            initialMode={
              recordFilter === "mismatch"
                ? "paraxial"
                : recordFilter === "unresolved"
                  ? "wave"
                  : undefined
            }
            geometric={study && <CaseResults study={study} />}
            paraxial={c.paraxialAnalysis}
            wave={c.diffractionAnalysis}
          />
          <SourceSurfaces
            key={c.id + "-surfaces"}
            item={detail.id}
            configuration={c.id}
          />
          {c.validationIssues.length > 0 && (
            <details className="pt-evidence">
              <summary>처방 검증 기록 ({c.validationIssues.length})</summary>
              <ul>
                {validationGroups(c.validationIssues).map((issue, i) => (
                  <li key={i}>
                    <b>{issue.label}</b> · {issue.message}{" "}
                    {issue.surfaces.map((n) => `S${n}`).join(", ")}
                  </li>
                ))}
              </ul>
            </details>
          )}
          <details className="pt-evidence" key={c.id}>
            <summary>수록값 출처와 기존 분석</summary>
            <dl className="pt-source-list">
              <dt>초기 DB 초점거리</dt>
              <dd>
                {numberText(c.focalLengthMm)} {c.focalLengthMm != null && "mm"}
              </dd>
              <dt>초기 DB 초점거리 출처</dt>
              <dd>{c.focalLengthSource || "기록 없음"}</dd>
              <dt>초기 DB F/# 출처</dt>
              <dd>{c.fNumberSource || "기록 없음"}</dd>
              {analysis && (
                <>
                  <dt>기존 분석 모델</dt>
                  <dd>{analysis.model || "기록 없음"}</dd>
                  <dt>550 nm Airy 원반</dt>
                  <dd>
                    {numberText(analysis.airyDiskUm550)}
                    {analysis.airyDiskUm550 != null && " µm"}
                  </dd>
                  <dt>550 nm 차단 주파수</dt>
                  <dd>
                    {numberText(analysis.cutoffLpMm550)}
                    {analysis.cutoffLpMm550 != null && " lp/mm"}
                  </dd>
                </>
              )}
            </dl>
            {!!analysis?.psfAssets?.length && (
              <ul>
                {analysis.psfAssets.map((asset, i) => (
                  <li key={i}>
                    {asset.tier} · {asset.status}
                    {asset.shape && ` · ${asset.shape[0]} × ${asset.shape[1]}`}
                    {!!asset.wavelengthsNm?.length &&
                      ` · ${asset.wavelengthsNm.join("/")} nm`}
                    {asset.contractValidated
                      ? " · 기하 PSF 파일 규격 검증됨"
                      : ""}
                    {asset.archivedTrace && (
                      <ArchivedResults data={asset.archivedTrace} />
                    )}
                  </li>
                ))}
              </ul>
            )}
            {analysis?.psfAssets?.some((asset) => asset.contractValidated) && (
              <p>
                기하 PSF 규격 검증의 범위는 배열과 처방 출처입니다. 방사측정
                보정 및 영상 품질 검증 기록은 없습니다.
              </p>
            )}
          </details>
        </>
      ) : (
        <>
          <p className="pt-reference">
            {detail.sourceKind === "v9-prescription"
              ? "원문 처방표에 대응하는 설계 구성이 수록되지 않았습니다."
              : "이 공개번호에 연결된 자료를 아래에서 확인할 수 있습니다. Studio 처방 구성은 수록되지 않았습니다."}
          </p>
          {!!detail.unconfiguredSourceRows?.length && (
            <details className="pt-evidence">
              <summary>
                구성 미확정 원문 면 데이터 (
                {detail.unconfiguredSourceRows.length})
              </summary>
              <div
                className="pt-surface-scroll"
                tabIndex={0}
                aria-label="원문 면 데이터 스크롤 영역"
              >
                <table className="pt-surface-table">
                  <thead>
                    <tr>
                      <th>면</th>
                      <th>원문 텍스트</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.unconfiguredSourceRows.map((row) => (
                      <tr key={row.order}>
                        <th>{row.label || row.order}</th>
                        <td className="pt-original-text">{row.text}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </>
      )}
      <RelatedPatentResults sources={detail.sources || []} />
      {(detail.notes || detail.caption || detail.sources?.length > 0) && (
        <details className="pt-evidence">
          <summary>원천 자료와 문헌 기록</summary>
          {detail.caption && <p>{detail.caption}</p>}
          {detail.notes && <p>초기 수집 메모 · {detail.notes}</p>}
          {detail.sources?.length > 0 && (
            <ul>
              {detail.sources.map((s, i) => {
                const href = sourceLink(s.sourceUrl),
                  viewer = sourceLink(s.viewerUrl);
                const name = sourceNames[s.sourceKind] || s.sourceKind;
                return (
                  <li key={i}>
                    {href ? (
                      <a href={href} target="_blank" rel="noreferrer">
                        {name}
                      </a>
                    ) : (
                      <b>{name}</b>
                    )}
                    {s.title && ` · ${s.title}`}
                    {s.localSource && " · 로컬 자료 보관"}
                    {viewer && (
                      <a
                        className="pt-viewer"
                        href={viewer}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Optical Bench 보기
                      </a>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </details>
      )}
    </>
  );
}

export function StudioPatentLibrary({
  studio,
  onOpen,
}: {
  studio: StudioState;
  onOpen: () => void;
}) {
  const [f, setFilters] = useState(readLocation);
  const lastHash = useRef(window.location.hash);
  const detailRef = useRef<HTMLElement>(null),
    listRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const sync = () => {
      if (
        window.location.hash === lastHash.current ||
        !window.location.hash.startsWith("#patents")
      )
        return;
      lastHash.current = window.location.hash;
      setFilters(readLocation());
    };
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);
  useEffect(() => {
    const params = new URLSearchParams();
    if (f.q) params.set("q", f.q);
    if (f.company) params.set("company", f.company);
    if (f.status !== "all") params.set("status", f.status);
    if (f.page !== 1) params.set("page", String(f.page));
    if (f.id) params.set("id", f.id);
    if (f.cfg) params.set("cfg", f.cfg);
    const hash = "#patents" + (params.size ? "?" + params : "");
    if (!window.location.hash.startsWith("#patents")) return;
    lastHash.current = hash;
    if (window.location.hash !== hash)
      window.history.replaceState(null, "", hash);
  }, [f]);
  const query = new URLSearchParams({
    q: f.q.trim(),
    company: f.company,
    status: f.status,
    limit: String(pageSize),
    offset: String((f.page - 1) * pageSize),
  });
  const summary = useResource<PatentAnalysisSummary>(
    "/api/studio/patents/analysis/summary",
  );
  const catalog = useResource<Catalog>("/api/studio/patents?" + query, 130);
  const rows = catalog.data;
  const normalizeId = (value: string) =>
    value.toUpperCase().replace(/[\s._-]/g, "");
  const archiveQuery = normalizeId(f.q);
  const resultsUnavailable = Boolean(summary.error);
  const searchArchive =
    archiveQuery.length >= 4 &&
    /\d{3}/.test(archiveQuery) &&
    !f.company &&
    (f.status === "all" || f.status === "reference");
  const archives = useResource<{
    supplementalPublications?: SupplementalPublication[];
  }>(
    searchArchive && summary.data
      ? "/api/studio/patents/analysis/archives"
      : null,
    130,
  );
  const supplemental =
    archives.data?.supplementalPublications?.filter((publication) =>
      normalizeId(publication.publicationNumber).includes(archiveQuery),
    ) ?? [];
  const [inventory, setInventory] =
    useState<Pick<Catalog, "companies" | "summary">>();
  useEffect(() => {
    if (rows)
      setInventory({ companies: rows.companies, summary: rows.summary });
    if (rows && f.page > 1 && (f.page - 1) * pageSize >= rows.total)
      setFilters((prev) => ({ ...prev, page: 1, id: "", cfg: "" }));
  }, [rows, f.page]);
  const selected = f.id || rows?.items[0]?.id;
  const detail = useResource<Detail>(
    selected ? "/api/studio/patents/" + encodeURIComponent(selected) : null,
  );
  function filter(changes: Partial<Filters>) {
    setFilters((prev) => ({ ...prev, id: "", cfg: "", page: 1, ...changes }));
  }
  function pick(row: Entry) {
    setFilters((prev) => ({ ...prev, id: row.id, cfg: "" }));
    if (window.matchMedia("(max-width: 1040px)").matches) {
      detailRef.current?.focus({ preventScroll: true });
      detailRef.current?.scrollIntoView({ block: "start" });
    }
  }
  const reset = () => {
    filter({ q: "", company: "", status: "all" });
  };
  return (
    <div className="pt-library">
      {summary.data ? (
        <PatentAnalysisOverview data={summary.data} />
      ) : (
        summary.error && (
          <div className="st-card pt-overview-error" role="alert">
            <span>{summary.error}</span>{" "}
            <button
              className="st-btn"
              onClick={() => {
                summary.retry();
                catalog.retry();
                detail.retry();
              }}
            >
              다시 시도
            </button>
          </div>
        )
      )}
      <section className="st-card pt-toolbar" aria-label="특허 카탈로그 검색">
        <div className="pt-search-row">
          <label className="pt-search">
            <Search size={17} />
            <input
              type="search"
              aria-label="특허 검색"
              maxLength={160}
              placeholder="특허번호, 제목, 회사, 처방 ID 검색"
              value={f.q}
              onChange={(e) => filter({ q: e.target.value })}
            />
          </label>
          <label>
            회사
            <select
              aria-label="특허 회사"
              value={f.company}
              onChange={(e) => filter({ company: e.target.value })}
            >
              <option value="">전체 회사</option>
              {inventory?.companies.map((company) => (
                <option key={company.name} value={company.name}>
                  {company.name} ({company.count})
                </option>
              ))}
            </select>
          </label>
          <label>
            기록 유형
            <select
              aria-label="특허 기록 유형"
              value={f.status}
              onChange={(e) => filter({ status: e.target.value })}
            >
              {Object.entries(statuses).map(([key, title]) => (
                <option
                  key={key}
                  value={key}
                  disabled={
                    resultsUnavailable &&
                    ["measured", "mismatch", "unresolved", "blocked"].includes(
                      key,
                    )
                  }
                >
                  {title}
                </option>
              ))}
            </select>
          </label>
        </div>
        {inventory && (
          <div className="pt-inventory">
            <button
              onClick={() => {
                filter({ status: "openable", company: "", q: "" });
              }}
              aria-pressed={f.status === "openable"}
            >
              설계 열기 가능{" "}
              <b>{format(inventory.summary.openableConfigurations, 0)}</b>
              <ChevronRight size={12} />
            </button>
            {inventory.summary.measuredConfigurations != null && (
              <button
                onClick={() => {
                  filter({ status: "measured", company: "", q: "" });
                }}
                aria-pressed={f.status === "measured"}
              >
                Studio 추적{" "}
                <b>{format(inventory.summary.measuredConfigurations, 0)}</b>
                <ChevronRight size={12} />
              </button>
            )}
            <small>{inventory.summary.sourceVersion}</small>
          </div>
        )}
      </section>
      {supplemental.map((publication) => (
        <SupplementalPatentResult
          key={publication.publicationNumber}
          publication={publication}
        />
      ))}
      {archives.error && (
        <div className="st-card pt-overview-error" role="alert">
          이전 수집 문헌을 검색하지 못했습니다.{" "}
          <button className="st-btn" onClick={archives.retry}>
            다시 시도
          </button>
        </div>
      )}
      {!(summary.error && summary.error === catalog.error) &&
        !(supplemental.length > 0 && rows?.total === 0 && !selected) && (
          <div className="pt-columns">
            <section
              className="st-card pt-results"
              ref={listRef}
              tabIndex={-1}
              aria-label="특허 검색 결과"
            >
              <div className="st-card-head">
                <div className="st-section-title">
                  <Files />
                  <h2>검색 결과</h2>
                </div>
                {rows && (
                  <span className="pt-total">{format(rows.total, 0)}건</span>
                )}
              </div>
              {catalog.error ? (
                <div className="pt-message" role="alert">
                  {catalog.error}
                  <button className="st-btn" onClick={catalog.retry}>
                    다시 시도
                  </button>
                </div>
              ) : !rows ? (
                <p className="pt-message" role="status">
                  카탈로그를 읽는 중…
                </p>
              ) : !rows.total ? (
                <div className="pt-message">
                  일치하는 기록이 없습니다.
                  <button className="st-btn" onClick={reset}>
                    필터 초기화
                  </button>
                </div>
              ) : (
                <>
                  <div className="pt-results-list">
                    {rows.items.map((row) => (
                      <button
                        key={row.id}
                        aria-pressed={row.id === selected}
                        onClick={() => pick(row)}
                      >
                        <div className="pt-row-top">
                          <span>{row.company}</span>
                          <code>{row.publicationNumber}</code>
                        </div>
                        <strong>{row.title || row.publicationNumber}</strong>
                        <div className="pt-row-meta">
                          {exampleName(row) && <span>{exampleName(row)}</span>}
                          {row.configurationCount > 0 ? (
                            <span>구성 {row.configurationCount}개</span>
                          ) : (
                            <span>문헌 기록</span>
                          )}
                          {row.focalLengthRangeMm && (
                            <span title="초기 DB의 초점거리 범위">
                              DB {rangeText(row.focalLengthRangeMm, " mm")}
                            </span>
                          )}
                          {(row.measuredConfigurations ?? 0) > 0 && (
                            <em>Studio 추적</em>
                          )}
                        </div>
                      </button>
                    ))}
                  </div>
                  <nav className="pt-pages" aria-label="특허 검색 페이지">
                    <button
                      className="st-icon-btn"
                      aria-label="이전 페이지"
                      disabled={f.page <= 1}
                      onClick={() => filter({ page: f.page - 1 })}
                    >
                      <ArrowLeft />
                    </button>
                    <span>
                      {f.page} / {Math.ceil(rows.total / pageSize)}
                    </span>
                    <button
                      className="st-icon-btn"
                      aria-label="다음 페이지"
                      disabled={f.page * pageSize >= rows.total}
                      onClick={() => filter({ page: f.page + 1 })}
                    >
                      <ArrowRight />
                    </button>
                  </nav>
                </>
              )}
            </section>
            <section
              className="st-card pt-detail"
              ref={detailRef}
              tabIndex={-1}
              aria-label="특허 처방 상세"
            >
              <div className="pt-mobile-back">
                <button
                  onClick={() => {
                    listRef.current?.focus({ preventScroll: true });
                    listRef.current?.scrollIntoView({ block: "start" });
                  }}
                >
                  <ArrowLeft size={14} /> 검색 결과로
                </button>
              </div>
              {detail.data ? (
                <PatentDetail
                  key={detail.data.id}
                  detail={detail.data}
                  chosen={f.cfg}
                  recordFilter={f.status}
                  setConfiguration={(cfg) =>
                    setFilters((prev) => ({ ...prev, id: selected || "", cfg }))
                  }
                  studio={studio}
                  onOpen={onOpen}
                />
              ) : detail.error ? (
                <div className="pt-message" role="alert">
                  {detail.error}
                  <button className="st-btn" onClick={detail.retry}>
                    다시 시도
                  </button>
                </div>
              ) : (
                <div className="pt-message" role="status">
                  <BookOpen size={20} />
                  {selected
                    ? "처방 자료를 읽는 중…"
                    : "검색 결과에서 확인할 처방을 선택하세요."}
                </div>
              )}
            </section>
          </div>
        )}
    </div>
  );
}
