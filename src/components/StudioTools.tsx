import { useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Box,
  Check,
  ChevronRight,
  Download,
  FileBox,
  FileInput,
  FileJson,
  FilePlus2,
  FolderOpen,
  History,
  LoaderCircle,
  Play,
  Save,
  Search,
  SlidersHorizontal,
  Sparkles,
  Target,
  Upload,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { ThermalSettingsEditor } from "./ThermalSettingsEditor";
import {
  format,
  postJson,
  responseError,
  studioRequest,
  type Project,
  type StudioState,
} from "../lib/studio";
import type { ModelResponse } from "../lib/types";

export function Library({
  studio: s,
  onOpen,
  onNew,
}: {
  studio: StudioState;
  onOpen: () => void;
  onNew: () => void;
}) {
  const [tab, setTab] = useState<"examples" | "projects">("examples"),
    [query, setQuery] = useState("");
  const [projects, setProjects] = useState<Project[]>([]),
    [loadError, setLoadError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    studioRequest<{ projects: Project[] }>("/api/studio/projects", {
      signal: ctrl.signal,
    })
      .then((v) => setProjects(v.projects))
      .catch((e) => {
        if (!ctrl.signal.aborted) setLoadError(e.message);
      });
    return () => ctrl.abort();
  }, []);
  const files =
    tab === "projects"
      ? projects.map((p) => ({
          name: p.name,
          path: p.path,
          detail: new Date(p.savedAt).toLocaleString("ko-KR"),
        }))
      : s.examples.map((p) => ({
          name: p.path
            .split("/")
            .pop()!
            .replace(/\.[^.]+$/, ""),
          path: p.path,
          detail: p.kind,
        }));
  const rows = files.filter((p) =>
    `${p.name} ${p.detail}`.toLowerCase().includes(query.toLowerCase()),
  );
  return (
    <section className="st-card">
      <div className="st-card-head">
        <div className="st-section-title">
          <BookOpen />
          <h2>Model library</h2>
        </div>
        <button className="st-btn" onClick={onNew}>
          <FilePlus2 />새 설계
        </button>
      </div>
      <div className="st-library-controls">
        <div className="st-switch">
          <button
            className={tab === "examples" ? "on" : ""}
            onClick={() => setTab("examples")}
          >
            RayOptics 예제
          </button>
          <button
            className={tab === "projects" ? "on" : ""}
            onClick={() => setTab("projects")}
          >
            저장한 버전
          </button>
        </div>
        <label className="st-search">
          <Search size={15} />
          <input
            aria-label="모델 검색"
            placeholder="모델 검색"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <button
          className="st-btn"
          title="신뢰하는 로컬 ROA, SEQ, ZMX 파일 열기"
          onClick={() => input.current?.click()}
          disabled={!!s.busy}
        >
          <Upload />
          파일 열기
        </button>
        <input
          ref={input}
          hidden
          type="file"
          accept=".roa,.seq,.zmx"
          onChange={async (e) => {
            const f = e.target.files?.[0];
            if (!f) return;
            e.target.value = "";
            const form = new FormData();
            form.append("file", f);
            if (
              await s.change(
                "렌즈 파일 읽는 중",
                () =>
                  studioRequest<ModelResponse>("/api/studio/import", {
                    method: "POST",
                    body: form,
                  }),
                f.name.replace(/\.[^.]+$/, ""),
              )
            )
              onOpen();
          }}
        />
      </div>
      {tab === "projects" && loadError && (
        <p role="alert" className="st-inline-error">
          {loadError}
        </p>
      )}
      <div className="st-files">
        {rows.map((p) => (
          <button
            key={p.path}
            disabled={!!s.busy}
            onClick={async () => {
              if (
                await s.change(
                  "렌즈 여는 중",
                  () => api.openModel(p.path),
                  p.name,
                )
              )
                onOpen();
            }}
          >
            <span className="st-file-icon">
              {tab === "projects" ? <History /> : <FileBox />}
            </span>
            <span>
              <strong>{p.name}</strong>
              <small>{p.detail}</small>
            </span>
            <ChevronRight size={15} />
          </button>
        ))}
      </div>
      {!rows.length && (
        <div className="st-empty">
          <FolderOpen />
          {query ? "검색 결과가 없습니다." : "저장된 설계 버전이 없습니다."}
        </div>
      )}
    </section>
  );
}

export type DialogKind = "new" | "save" | "export";
export function StudioDialog({
  studio: s,
  kind,
  close,
  done,
}: {
  studio: StudioState;
  kind: DialogKind;
  close: () => void;
  done: (message: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [temperatureMode, setTemperatureMode] = useState<"all" | "nominal">("all");
  const [psfKind, setPsfKind] = useState<"geometric" | "diffraction">("geometric");
  const [waveSampling, setWaveSampling] = useState<"standard" | "extended">("extended");
  const [thermalDirty, setThermalDirty] = useState(false);
  const [type, setType] = useState("roa"),
    [agree, setAgree] = useState(false),
    [issue, setIssue] = useState("");
  const m = s.model!;
  const exportBlocked = kind === "export" && type === "camera" &&
    (!agree || (temperatureMode === "all" && thermalDirty));
  useEffect(() => {
    const d = dialog.current!;
    d.showModal();
    return () => d.close();
  }, []);
  const title =
    kind === "save"
      ? "설계 버전 저장"
      : kind === "new"
        ? "새 렌즈 설계"
        : "설계 내보내기";
  return (
    <dialog
      className="st-dialog"
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault();
        if (!s.busy) close();
      }}
    >
      <header>
        <span className="st-dialog-icon">
          {kind === "new" ? (
            <FilePlus2 />
          ) : kind === "save" ? (
            <Save />
          ) : (
            <FileInput />
          )}
        </span>
        <button
          className="st-icon-btn"
          aria-label="닫기"
          disabled={!!s.busy}
          onClick={close}
        >
          <X />
        </button>
      </header>
      <h2>{title}</h2>
      <p>
        {kind === "new"
          ? "설계 조건으로 N-BK7 단렌즈를 생성합니다."
          : kind === "save"
            ? "현재 처방을 독립된 버전으로 프로젝트 라이브러리에 저장합니다."
            : s.name}
      </p>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (s.busy || exportBlocked) return;
          setIssue("");
          const form = new FormData(e.currentTarget);
          let ok = false;
          if (kind === "new")
            ok = await s.change(
              "단렌즈 생성 중",
              () =>
                api.newModel({
                  efl: Number(form.get("efl")),
                  epd: Number(form.get("epd")),
                  fov: Number(form.get("fov")),
                }),
              String(form.get("name")).trim() || "Untitled lens",
            );
          if (kind === "save")
            ok = await s.change("버전 저장 중", () =>
              studioRequest<ModelResponse>(
                `/api/models/${m.id}/studio/project`,
                postJson({ name: String(form.get("name")) }),
              ),
            );
          if (kind === "export")
            ok = await s.run("출력 파일 생성 중", async () => {
              const res = await fetch(
                `/api/models/${m.id}/studio/${type === "roa" ? "native" : "export"}`,
                type === "roa"
                  ? {}
                  : postJson({
                      acceptApproximateRadiometry: agree, temperatureMode, thermal: s.thermal, psfKind,
                      ...(psfKind === "diffraction" ? { diffractionSampling: waveSampling } : {}),
                    }),
              );
              if (!res.ok) throw new Error(await responseError(res));
              const link = document.createElement("a"),
                url = URL.createObjectURL(await res.blob());
              link.href = url;
              link.download =
                (s.name || "lens").replace(/[/\\]/g, "-") +
                (type === "roa" ? ".roa" : `.${psfKind}.optics.json`);
              document.body.append(link);
              link.click();
              link.remove();
              window.setTimeout(() => URL.revokeObjectURL(url), 1000);
            });
          if (ok) {
            done(
              kind === "new"
                ? "새 렌즈를 열었습니다."
                : kind === "save"
                  ? "설계 버전을 저장했습니다."
                  : "출력 파일을 생성했습니다.",
            );
            close();
          } else setIssue("작업을 완료하지 못했습니다.");
        }}
      >
        <fieldset disabled={!!s.busy}>
          {kind !== "export" && (
            <label className="st-field">
              <span>설계 이름</span>
              <input
                name="name"
                maxLength={100}
                required
                pattern=".*\S.*"
                defaultValue={kind === "save" ? s.name : "Untitled singlet"}
                autoFocus
              />
            </label>
          )}
          {kind === "new" && (
            <div className="st-new-grid">
              {[
                ["efl", "초점거리 (mm)", 50],
                ["epd", "입사동 직경 (mm)", 12.5],
                ["fov", "반시야각 (°)", 20],
              ].map(([name, label, v]) => (
                <label className="st-field" key={name}>
                  <span>{label}</span>
                  <input
                    name={String(name)}
                    type="number"
                    step="any"
                    min={name === "fov" ? 0 : 0.001}
                    max={name === "fov" ? 89.99 : undefined}
                    defaultValue={v}
                    required
                  />
                </label>
              ))}
            </div>
          )}
          {kind === "export" && (
            <>
              <div className="st-export-options">
                {[
                  {
                    id: "roa",
                    icon: Box,
                    name: "RayOptics model",
                    detail: "편집 가능한 네이티브 설계 · .roa",
                  },
                  {
                    id: "camera",
                    icon: FileJson,
                    name: "CameraE2E optics",
                    detail: "온도·시야·파장별 PSF · .optics.json",
                  },
                ].map((o) => (
                  <label className={o.id === type ? "chosen" : ""} key={o.id}>
                    <o.icon />
                    <span>
                      <b>{o.name}</b>
                      <small>{o.detail}</small>
                    </span>
                    <input
                      type="radio"
                      value={o.id}
                      checked={type === o.id}
                      onChange={() => setType(o.id)}
                      name="format"
                    />
                  </label>
                ))}
              </div>
              {type === "camera" && (
                <div className="st-export-detail">
                  <label className="st-field"><span>PSF 계산 방식</span>
                    <select aria-label="PSF 계산 방식" value={psfKind}
                      onChange={e => setPsfKind(e.target.value === "diffraction" ? "diffraction" : "geometric")}>
                      <option value="geometric">기하 PSF · 광선 교점</option>
                      <option value="diffraction">회절 PSF · 동공 파면 FFT</option>
                    </select>
                  </label>
                  {psfKind === "diffraction" && <label className="st-field">
                    <span>동공 샘플링 범위</span>
                    <select aria-label="동공 샘플링 범위" value={waveSampling}
                      onChange={e => setWaveSampling(e.target.value === "extended" ? "extended" : "standard")}>
                      <option value="extended">자동 확장 · 최대 257 × 257</option>
                      <option value="standard">표준 · 최대 65 × 65</option>
                    </select>
                  </label>}
                  <label className="st-field"><span>출력 온도</span>
                    <select aria-label="출력 온도" value={temperatureMode}
                      onChange={e => {setTemperatureMode(e.target.value === "all" ? "all" : "nominal"); setThermalDirty(false);}}>
                      <option value="all">모든 온도의 PSF 포함</option>
                      <option value="nominal">기준 처방만 출력</option>
                    </select>
                  </label>
                  <p className="st-export-temperatures">{temperatureMode === "all" ?
                    `${s.thermal.temperaturesC.join(" / ")} °C · ${s.thermal.temperaturesC.length}개 온도` :
                    `기준 온도 ${s.thermal.referenceTemperatureC} °C`}</p>
                  {temperatureMode === "all" && <details className="st-export-thermal-editor">
                    <summary>온도·경통 조건 편집</summary>
                    <ThermalSettingsEditor studio={s} onDirtyChange={setThermalDirty}/>
                  </details>}
                  <p>
                    {psfKind === "geometric"
                      ? "광선이 센서면에 도달한 위치로 기하 PSF를 계산합니다."
                      : "각 시야와 파장에서 동공 파면을 추적합니다. 회절 PSF 출력에는 시간이 더 걸리며, 파면 샘플링이 충분한 처방에서 사용할 수 있습니다."}
                    {" "}상대조도와 분광 투과율은 1로 가정합니다.
                  </p>
                  <label className="st-check">
                    <input
                      type="checkbox"
                      checked={agree}
                      onChange={(e) => setAgree(e.target.checked)}
                    />
                    이 방사 측정 가정으로 내보내기
                  </label>
                  <code>{temperatureMode === "all" ?
                    `oi_create("raytrace", path, temperature_c=${s.thermal.temperaturesC[0]})` :
                    'oi_create("raytrace", path)'}</code>
                  {temperatureMode === "all" && <p>저장한 온도를 정확히 지정할 수 있습니다. 생략하면 기준 온도를 사용합니다.</p>}
                </div>
              )}
            </>
          )}
          {(s.error || issue) && (
            <p role="alert" className="st-inline-error">
              {s.error || issue}
            </p>
          )}
          <footer>
            <button type="button" className="st-btn" onClick={close}>
              취소
            </button>
            <button
              className="st-primary"
              disabled={exportBlocked}
            >
              {s.busy ? (
                <LoaderCircle className="spin" />
              ) : kind === "export" ? (
                <Download />
              ) : kind === "save" ? (
                <Save />
              ) : (
                <FilePlus2 />
              )}
              {s.busy ||
                (kind === "new"
                  ? "렌즈 생성"
                  : kind === "save"
                    ? "버전 저장"
                    : "파일 다운로드")}
            </button>
          </footer>
        </fieldset>
      </form>
    </dialog>
  );
}

type OptMetrics = {
  spotRmsUm: number;
  distortionPct: number | null;
  eflMm: number;
  minThroughput: number;
};
type Proposal = {
  proposalId: string | null;
  status: string;
  method: string;
  objective: string;
  evaluations: number;
  improvementPct: number;
  before: OptMetrics;
  after: OptMetrics;
  moves: { label: string; unit: string; before: number; after: number }[];
  history: { evaluation: number; merit: number | null }[];
};
function SearchHistory({ proposal }: { proposal: Proposal }) {
  const history = proposal.history;
  const baseline = history[0]?.merit;
  if (baseline == null) return null;
  let best = baseline;
  const values = history.map((point) => {
    if (point.merit != null) best = Math.min(best, point.merit);
    return best;
  });
  const low = Math.min(...values);
  const spread = Math.max(baseline - low, baseline * 0.015, 1e-8);
  const x = (i: number) => 12 + (356 * i) / Math.max(1, values.length - 1);
  const y = (v: number) => 12 + (52 * (baseline - v)) / spread;
  const path = values
    .map((value, i) =>
      i === 0 ? `M ${x(i)} ${y(value)}` : `H ${x(i)} V ${y(value)}`,
    )
    .join(" ");
  const traced = history.filter((h) => h.merit != null).length;
  return (
    <figure className="st-search-history">
      <figcaption>
        <b>최저 목적함수</b>
        <span>
          제약을 만족한 평가 {traced} / {history.length}
        </span>
      </figcaption>
      <svg
        viewBox="0 0 380 79"
        role="img"
        aria-label={`평가별 최저 목적함수 ${format(baseline, 4)}에서 ${format(best, 4)}`}
      >
        {[12, 38, 64].map((value) => (
          <line
            key={value}
            x1={12}
            x2={368}
            y1={value}
            y2={value}
            stroke="#e4e2ef"
            strokeDasharray="3 4"
          />
        ))}
        <path d={path} fill="none" stroke="#7769c5" strokeWidth={2} />
        <circle cx={x(values.length - 1)} cy={y(best)} r={3} fill="#5b4dab" />
      </svg>
      <div>
        <span>1회 · {format(baseline, 4)}</span>
        <span>
          {history.length}회 · {format(best, 4)}
        </span>
      </div>
    </figure>
  );
}

export function Optimizer({ studio: s }: { studio: StudioState }) {
  const [objective, setObjective] = useState("balanced"),
    [budget, setBudget] = useState(16),
    [range, setRange] = useState(4);
  const [result, setResult] = useState<{
    proposal: Proposal;
    revision: number;
  } | null>(null);
  const m = s.model!;
  const p = result?.proposal,
    current = result?.revision === s.revision;
  const vars = m.surfaces.filter((x) => x.variable);
  return (
    <div className="st-opt-grid">
      <section className="st-card">
        <div className="st-card-head">
          <div className="st-section-title">
            <SlidersHorizontal />
            <h2>Search settings</h2>
          </div>
        </div>
        <form
          className="st-inside"
          onSubmit={async (e) => {
            e.preventDefault();
            setResult(null);
            await s.run("후보 설계 추적 중", async () => {
              const proposal = await studioRequest<Proposal>(
                `/api/models/${m.id}/studio/optimize`,
                postJson({
                  objective,
                  maxEvaluations: budget,
                  rangePct: range,
                }),
              );
              setResult({ proposal, revision: s.revision });
            });
          }}
        >
          <fieldset disabled={!!s.busy}>
            <label className="st-field">
              <span>설계 목표</span>
              <select
                value={objective}
                onChange={(e) => setObjective(e.target.value)}
              >
                <option value="balanced">스폿 크기와 왜곡 균형</option>
                <option value="spot">최악 시야 RMS 스폿 최소화</option>
                <option value="distortion">최대 절대 왜곡 최소화</option>
              </select>
            </label>
            <label className="st-field">
              <span>최대 평가 횟수</span>
              <input
                type="number"
                min="8"
                max="40"
                required
                value={budget}
                onChange={(e) => setBudget(+e.target.value)}
              />
            </label>
            <label className="st-field">
              <span>변수 탐색 범위 (±%)</span>
              <input
                type="number"
                min=".5"
                max="12"
                step=".5"
                required
                value={range}
                onChange={(e) => setRange(+e.target.value)}
              />
            </label>
            <div className="st-opt-note">
              <Target size={17} />
              <p>
                초점거리 변화는 3% 이내로 제한하고, 기준 파장에서 최악 시야의
                동공 광선 도달률을 유지합니다.
              </p>
            </div>
            <h3>탐색 변수</h3>
            <p className="st-secondary">
              {vars.length
                ? vars.map((v) => `S${v.index} · ${v.variable}`).join(" / ")
                : "자동 선택 · 첫 번째와 마지막 유효 굴절면의 곡률, 마지막 상면 간격"}
            </p>
            <button className="st-primary st-full" disabled={!!s.busy}>
              {s.busy ? <LoaderCircle className="spin" /> : <Play />}
              {s.busy || "최적화 실행"}
            </button>
          </fieldset>
        </form>
      </section>
      <section className="st-card">
        <div className="st-card-head">
          <div className="st-section-title">
            <Activity />
            <h2>Design comparison</h2>
          </div>
          {p && <span className="st-tag">{p.evaluations}회 평가</span>}
        </div>
        {p ? (
          <div className="st-inside">
            <div className="st-result-heading">
              <span className="st-spark">
                <Sparkles />
              </span>
              <div>
                <h2>
                  {p.status === "improved"
                    ? `목적함수 ${format(p.improvementPct, 2)}% 개선`
                    : "현재 설계 유지"}
                </h2>
                <p>
                  {
                    { balanced: "균형", spot: "RMS 스폿", distortion: "왜곡" }[
                      p.objective
                    ]
                  }{" "}
                  · {p.method}
                </p>
              </div>
            </div>
            <SearchHistory proposal={p} />
            <table className="st-table">
              <thead>
                <tr>
                  <th>기준 파장 · 최악 시야</th>
                  <th>기준 설계</th>
                  <th>후보</th>
                </tr>
              </thead>
              <tbody>
                {(
                  [
                    ["spotRmsUm", "RMS 스폿 반경 (µm)"],
                    ["distortionPct", "절대 왜곡 (%)"],
                    ["eflMm", "유효 초점거리 (mm)"],
                    ["minThroughput", "최소 광선 도달률"],
                  ] as const
                ).map(([k, l]) => (
                  <tr key={k}>
                    <td>{l}</td>
                    <td>{format(p.before[k], 4)}</td>
                    <td>{format(p.after[k], 4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {p.moves.map((v, i) => (
              <div key={i} className="st-move">
                <b>{v.label}</b>
                <span>
                  {format(v.before, 4)} <ArrowRight size={12} />{" "}
                  {format(v.after, 4)} {v.unit}
                </span>
              </div>
            ))}
            {p.proposalId && (
              <button
                disabled={!current || !!s.busy}
                className="st-primary"
                onClick={() =>
                  void s.edit("후보 적용 중", () =>
                    studioRequest<ModelResponse>(
                      `/api/models/${m.id}/studio/apply`,
                      postJson({ proposalId: p.proposalId }),
                    ),
                  )
                }
              >
                <Check />
                {current ? "후보 적용" : "현재 처방이 변경되었습니다"}
              </button>
            )}
          </div>
        ) : (
          <div className="st-empty opt">
            <Sparkles size={32} />
            <h3>후보 설계 비교</h3>
            <p>
              로컬 가우시안 프로세스가 다음 후보를 선택하고
              <br />
              RayOptics가 각 후보를 추적합니다.
            </p>
          </div>
        )}
      </section>
    </div>
  );
}
