import { useEffect, useRef, useState } from "react";
import {
  Activity,
  Aperture,
  ArrowDownToLine,
  ArrowRight,
  Box,
  ChartNoAxesCombined,
  Check,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Crosshair,
  FilePlus2,
  Files,
  Focus,
  FolderClosed,
  Layers3,
  LibraryBig,
  LoaderCircle,
  Maximize,
  Menu,
  PanelLeftClose,
  PencilRuler,
  Radio,
  Redo2,
  RefreshCw,
  Ruler,
  Save,
  ScanLine,
  Sparkles,
  Undo2,
  Waves,
  Thermometer,
  X,
} from "lucide-react";
import { api } from "./lib/api";
import { fieldUnit, format, useStudio } from "./lib/studio";
import { Inspector, Prescription } from "./components/StudioEditor";
import { StudioLayout } from "./components/StudioPlots";
import { StudioPatentLibrary } from "./components/StudioPatentLibrary";
import { AnalysisLab, analysisFromHash, type AnalysisKind } from "./components/StudioAnalysisLab";
import {
  Library,
  Optimizer,
  StudioDialog,
  type DialogKind,
} from "./components/StudioTools";
import "./studio.css";

const navItems = [
  {
    id: "design",
    name: "설계 스튜디오",
    icon: PencilRuler,
    subtitle: "Lens design",
  },
  {
    id: "analysis",
    name: "광학 분석",
    icon: ChartNoAxesCombined,
    subtitle: "Optical analysis",
  },
  {
    id: "optimize",
    name: "AI 최적화",
    icon: Sparkles,
    subtitle: "Design optimization",
  },
  {
    id: "library",
    name: "모델 라이브러리",
    icon: LibraryBig,
    subtitle: "Model library",
  },
  {
    id: "patents",
    name: "특허 렌즈",
    icon: Files,
    subtitle: "Patent library",
  },
] as const;
type Page = (typeof navItems)[number]["id"];
function locationPage(): Page {
  const hash = window.location.hash.slice(1);
  if (hash.startsWith("patents?")) return "patents";
  if (hash === "thermal" || hash.startsWith("analysis/")) return "analysis";
  return navItems.find((n) => n.id === hash)?.id || "design";
}
function LensMark({ small = false }: { small?: boolean }) {
  return (
    <svg
      className={small ? "st-lensmark small" : "st-lensmark"}
      viewBox="0 0 46 46"
      fill="none"
      aria-hidden="true"
    >
      <g transform="rotate(34 23 23)" stroke="currentColor" strokeWidth="1.8">
        <ellipse cx="16" cy="23" rx="6.5" ry="18" />
        <ellipse cx="23" cy="23" rx="6.5" ry="18" />
        <ellipse cx="30" cy="23" rx="6.5" ry="18" />
      </g>
    </svg>
  );
}

export function Studio() {
  const s = useStudio(),
    m = s.model;
  const [page, setPage] = useState<Page>(locationPage),
    [selected, setSelected] = useState(1),
    [dialog, setDialog] = useState<DialogKind | null>(null);
  const [mobile, setMobile] = useState(false),
    [notice, setNotice] = useState(""),
    [analysisStart, setAnalysisStart] = useState<AnalysisKind>(() => analysisFromHash(window.location.hash));
  const [expanded, setExpanded] = useState(false);
  const big = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const go = () => {
      setPage(locationPage());
      setAnalysisStart(analysisFromHash(window.location.hash));
      setMobile(false);
    };
    window.addEventListener("hashchange", go);
    return () => window.removeEventListener("hashchange", go);
  }, []);
  useEffect(() => {
    setSelected(1);
  }, [m?.id]);
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(""), 3800);
    return () => clearTimeout(t);
  }, [notice]);
  useEffect(() => {
    if (expanded) big.current?.showModal();
  }, [expanded]);
  function navigate(p: Page) {
    window.location.hash = p;
    setPage(p);
    setMobile(false);
    window.scrollTo(0, 0);
  }
  function open(kind: DialogKind) {
    s.setError("");
    setDialog(kind);
    setMobile(false);
  }
  const chosen = navItems.find((n) => n.id === page)!;
  const select = (i: number) => {
    setSelected(i);
    if (!expanded && window.matchMedia("(max-width: 730px)").matches)
      document
        .querySelector(".st-inspector")
        ?.scrollIntoView({ block: "start" });
  };
  const unit = m?.lengthUnit || "mm",
    wl = m?.system.wavelengths,
    ref = wl?.values[wl.reference];
  const stats = m
    ? [
        {
          label: "유효 초점거리",
          abbr: "EFL",
          value: format(s.first.efl),
          unit,
          icon: Ruler,
          color: "purple",
        },
        {
          label: "조리개 수",
          abbr: "F/#",
          value: format(s.first.fno),
          unit: "",
          icon: Aperture,
          color: "teal",
        },
        {
          label: "최대 시야",
          abbr: "FIELD",
          value: format(m.system.field.value, 1),
          unit: fieldUnit(m.system.field.key, unit),
          icon: ScanLine,
          color: "orange",
        },
        {
          label: "후측 초점거리",
          abbr: "BFL",
          value: format(s.first.bfl),
          unit,
          icon: Focus,
          color: "blue",
        },
      ]
    : [];
  const modelSource = s.doc?.dirty
    ? "EDITED DESIGN"
    : s.examples.some((file) => file.path === m?.filename)
      ? "RAYOPTICS EXAMPLE"
      : m?.filename
        ? "SAVED MODEL"
        : "LOCAL DESIGN";
  const sectionSource = {
    design: modelSource,
    analysis: "RAY TRACE",
    optimize: "GAUSSIAN PROCESS",
    library: "LOCAL FILES",
    patents: "OPTICAL PRESCRIPTIONS",
  };
  const sectionHeading = page === "design" ? s.name : chosen.subtitle;
  const viewAnalysis = (kind: AnalysisKind) => {
    const hash = kind === "thermal" ? "thermal" : "analysis/" + kind;
    window.location.hash = hash;
    setAnalysisStart(kind);
    setPage("analysis");
    setMobile(false);
  };
  return (
    <div className="st-shell">
      {mobile && (
        <button
          className="st-backdrop"
          aria-label="메뉴 닫기"
          onClick={() => setMobile(false)}
        />
      )}
      <aside className={`st-sidebar ${mobile ? "mobile-open" : ""}`}>
        <div className="st-brand">
          <LensMark />
          <div>
            <strong>RayOptics</strong>
            <span>STUDIO</span>
          </div>
          <button
            className="st-mobile-close"
            aria-label="메뉴 닫기"
            onClick={() => setMobile(false)}
          >
            <PanelLeftClose />
          </button>
        </div>
        <div className="st-rail-group">
          <div className="st-rail-label">WORKSPACE</div>
          {navItems.slice(0, 3).map((n) => (
            <button
              key={n.id}
              aria-current={page === n.id ? "page" : undefined}
              className={page === n.id ? "active" : ""}
              onClick={() => navigate(n.id)}
            >
              <n.icon />
              {n.name}
              {page === n.id && <span className="st-active-dot" />}
            </button>
          ))}
        </div>
        <div className="st-rail-group files">
          <div className="st-rail-label">PROJECT</div>
          <button
            aria-current={page === "library" ? "page" : undefined}
            className={page === "library" ? "active" : ""}
            onClick={() => navigate("library")}
          >
            <LibraryBig />
            모델 라이브러리
          </button>
          <button
            aria-current={page === "patents" ? "page" : undefined}
            className={page === "patents" ? "active" : ""}
            onClick={() => navigate("patents")}
          >
            <Files />특허 렌즈
          </button>
          <button disabled={!m || !!s.busy} onClick={() => open("new")}>
            <FilePlus2 />새 설계
          </button>
        </div>
        <div className="st-rail-bottom">
          <div className="st-engine">
            <div className="st-engine-mark">
              <Radio size={18} />
            </div>
            <div>
              <b>RayOptics Engine</b>
              <small>
                <i className={s.version ? "live" : ""} />
                {s.version ? `v${s.version} · Local` : "연결 중"}
              </small>
            </div>
          </div>
        </div>
      </aside>
      <div className="st-work">
        <header className="st-header">
          <div className="st-crumb">
            <button
              className="st-mobile-menu st-icon-btn"
              aria-label="메뉴 열기"
              onClick={() => setMobile(true)}
            >
              <Menu />
            </button>
            <Box size={16} />
            <span>Workspace</span>
            <ChevronRight size={13} />
            <b>{chosen.subtitle}</b>
          </div>
          <div className="st-header-actions">
            <span
              className="st-save-state"
              role="status"
              title={s.busy || (s.draftSaved ? "초안 저장됨" : "저장 대기")}
            >
              {s.busy ? (
                <LoaderCircle className="spin" />
              ) : s.draftSaved ? (
                <CircleCheck />
              ) : (
                <CircleAlert />
              )}
              {s.busy || (s.draftSaved ? "초안 저장됨" : "저장 대기")}
            </span>
            <button
              className="st-btn"
              disabled={!m || !!s.busy}
              onClick={() => open("save")}
            >
              <Save />
              버전 저장
            </button>
            <button
              className="st-primary"
              disabled={!m || !!s.busy}
              onClick={() => open("export")}
            >
              <ArrowDownToLine />
              내보내기
            </button>
          </div>
        </header>
        <main className="st-main" aria-busy={!!s.busy}>
          <div className="st-page-title">
            <div>
              <div className="st-eyebrow">
                <span />
                {sectionSource[page]}
              </div>
              <h1>{sectionHeading || "RayOptics Studio"}</h1>
              <div className="st-context">
                {m && page === "design" ? (
                  <>
                    <span>
                      <Layers3 />
                      {Math.max(0, m.surfaces.length - 2)}개 광학면
                    </span>
                    <i />
                    <span>
                      <Crosshair />
                      {m.system.field.fields.length}개 시야
                    </span>
                    <i />
                    <span>
                      <Waves />
                      {wl?.values.length}개 파장
                    </span>
                  </>
                ) : page === "patents" ? (
                  <span>공개 특허의 광학 처방과 구성별 분석 기록</span>
                ) : m && page !== "library" ? (
                  <span>
                    <FolderClosed />
                    {s.name}
                  </span>
                ) : (
                  <span>RayOptics 네이티브 모델과 저장한 설계</span>
                )}
              </div>
            </div>
            {page === "design" && (
              <div className="st-title-tools">
                <div className="st-history">
                  <button
                    aria-label="실행 취소"
                    title="실행 취소"
                    disabled={!s.doc?.canUndo || !!s.busy}
                    onClick={() =>
                      m &&
                      void s.edit("실행 취소 중", () => api.undoModel(m.id))
                    }
                  >
                    <Undo2 />
                  </button>
                  <button
                    aria-label="다시 실행"
                    title="다시 실행"
                    disabled={!s.doc?.canRedo || !!s.busy}
                    onClick={() =>
                      m &&
                      void s.edit("다시 실행 중", () => api.redoModel(m.id))
                    }
                  >
                    <Redo2 />
                  </button>
                </div>
                <button
                  className="st-btn"
                  disabled={!m || !!s.busy}
                  onClick={() =>
                    m &&
                    void s.edit("광선 추적 중", () => api.refreshModel(m.id))
                  }
                >
                  <RefreshCw />
                  재계산
                </button>
              </div>
            )}
          </div>
          {s.error && !dialog && (
            <div className="st-notice error" role="alert">
              <CircleAlert size={17} />
              <span>{s.error}</span>
              <button aria-label="메시지 닫기" onClick={() => s.setError("")}>
                <X size={15} />
              </button>
            </div>
          )}
          {page === "patents" ? (
            <StudioPatentLibrary studio={s} onOpen={() => navigate("design")} />
          ) : !m ? (
            <div className="st-card st-empty">
              {s.busy ? (
                <>
                  <LoaderCircle className="spin" />
                  {s.busy}
                </>
              ) : (
                <>
                  <Radio />
                  <p>로컬 RayOptics 엔진에 연결할 수 없습니다.</p>
                  <button className="st-btn" onClick={() => void s.connect()}>
                    다시 연결
                  </button>
                </>
              )}
            </div>
          ) : page === "design" ? (
            <>
              <section className="st-metrics" aria-label="광학계 요약">
                {stats.map((q) => (
                  <div className={`st-metric ${q.color}`} key={q.abbr}>
                    <div className="st-metric-top">
                      <span className="st-metric-icon">
                        <q.icon />
                      </span>
                      <span>{q.label}</span>
                      <small>{q.abbr}</small>
                    </div>
                    <strong>
                      {q.value}
                      <em>{q.unit}</em>
                    </strong>
                  </div>
                ))}
              </section>
              <div className="st-design-grid">
                <div className="st-design-column">
                  <section className="st-card st-layout-card">
                    <div className="st-card-head">
                      <div className="st-section-title">
                        <ScanLine />
                        <h2>Optical layout</h2>
                      </div>
                      <div className="st-plot-meta">
                        <span>Meridional · Y–Z</span>
                        <button
                          className="st-icon-btn"
                          aria-label="레이아웃 확대"
                          onClick={() => setExpanded(true)}
                        >
                          <Maximize />
                        </button>
                      </div>
                    </div>
                    <StudioLayout
                      layout={s.layout}
                      model={m}
                      selectedSurface={selected}
                      onSelectSurface={select}
                    />
                  </section>
                  <Prescription
                    studio={s}
                    selected={selected}
                    select={select}
                  />
                </div>
                <div className="st-design-side">
                  <Inspector
                    key={m.id}
                    studio={s}
                    selected={selected}
                    select={select}
                  />
                  <section className="st-card st-quick">
                    <div className="st-card-head">
                      <div className="st-section-title">
                        <Activity />
                        <h2>Quick analysis</h2>
                      </div>
                    </div>
                    <button onClick={() => viewAnalysis("spot")}>
                      <Crosshair />
                      Spot diagram <ArrowRight />
                    </button>
                    <button onClick={() => viewAnalysis("thermal")}>
                      <Thermometer />
                      온도별 PSF <ArrowRight />
                    </button>
                    <button onClick={() => viewAnalysis("mtf")}>
                      <ChartNoAxesCombined />
                      Geometric MTF <ArrowRight />
                    </button>
                  </section>
                </div>
              </div>
            </>
          ) : page === "analysis" ? (
            <AnalysisLab key={m.id} studio={s} kind={analysisStart} onKindChange={viewAnalysis} />
          ) : page === "optimize" ? null : (
            <Library
              studio={s}
              onOpen={() => navigate("design")}
              onNew={() => open("new")}
            />
          )}
          {m && (
            <div hidden={page !== "optimize"}>
              <Optimizer key={m.id} studio={s} />
            </div>
          )}
          {m && page === "design" && (
            <div className="st-footnote">
              <span>
                <Radio size={13} />
                RayOptics {s.version}
              </span>
              <span>기준 파장 {format(ref, 2)} nm</span>
            </div>
          )}
          {page !== "patents" && s.doc?.warnings.length ? (
            <details className="st-diagnostics">
              <summary>모델 메시지 ({s.doc.warnings.length})</summary>
              {s.doc.warnings.map((w, i) => (
                <p key={i}>{w}</p>
              ))}
            </details>
          ) : null}
        </main>
      </div>
      {dialog && m && (
        <StudioDialog
          studio={s}
          kind={dialog}
          close={() => setDialog(null)}
          done={(msg) => {
            setNotice(msg);
            if (dialog === "new") navigate("design");
          }}
        />
      )}
      {expanded && m && (
        <dialog
          ref={big}
          className="st-expanded"
          onCancel={() => setExpanded(false)}
        >
          <div className="st-card-head">
            <div className="st-section-title">
              <ScanLine />
              <h2>{s.name} · Optical layout</h2>
            </div>
            <button
              className="st-icon-btn"
              aria-label="확대 닫기"
              onClick={() => setExpanded(false)}
            >
              <X />
            </button>
          </div>
          <StudioLayout
            layout={s.layout}
            model={m}
            selectedSurface={selected}
            onSelectSurface={select}
          />
        </dialog>
      )}
      {notice && (
        <div role="status" className="st-toast">
          <Check size={15} />
          {notice}
        </div>
      )}
    </div>
  );
}
