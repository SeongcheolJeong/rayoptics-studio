import { useEffect, useState } from "react";
import {
  Activity,
  Aperture,
  BarChart3,
  CircleDot,
  Crosshair,
  Focus,
  Grid2x2,
  LoaderCircle,
  Microscope,
  ScanLine,
  Waves,
  Thermometer,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { StudioThermal } from "./StudioThermal";
import { StudioDiffraction } from "./StudioDiffraction";
import { StudioTolerance } from "./StudioTolerance";
import {
  StudioAnalysis,
  type StudioAnalysisData,
  type StudioAnalysisKind,
} from "./StudioPlots";
import {
  fieldUnit,
  format,
  postJson,
  responseError,
  type StudioState,
} from "../lib/studio";

export type AnalysisKind =
  | StudioAnalysisKind
  | "ray-fan"
  | "opd-fan"
  | "wavefront"
  | "field-curves"
  | "first-order"
  | "diffraction"
  | "tolerance"
  | "thermal";
const views: { id: AnalysisKind; name: string; icon: LucideIcon }[] = [
  { id: "spot", name: "Spot diagram", icon: Crosshair },
  { id: "thermal", name: "온도별 PSF", icon: Thermometer },
  { id: "diffraction", name: "Diffraction PSF / MTF", icon: Aperture },
  { id: "mtf", name: "Geometric MTF", icon: BarChart3 },
  { id: "distortion", name: "Distortion", icon: Grid2x2 },
  { id: "cra", name: "Chief ray angle", icon: ScanLine },
  { id: "ray-fan", name: "Ray fan", icon: Activity },
  { id: "opd-fan", name: "OPD fan", icon: Waves },
  { id: "wavefront", name: "Wavefront", icon: CircleDot },
  { id: "field-curves", name: "Field curvature", icon: Focus },
  { id: "first-order", name: "First order", icon: Microscope },
  { id: "tolerance", name: "Tolerance sweep", icon: Activity },
];
const coefficients: Record<string, [string, string]> = {
  efl: ["유효 초점거리", "length"],
  ffl: ["전측 초점거리", "length"],
  bfl: ["후측 초점거리", "length"],
  fno: ["F-number", ""],
  m: ["횡배율", "×"],
  obj_dist: ["물체 거리", "length"],
  obj_ang: ["물체측 각도", "°"],
  enp_dist: ["입사동 위치", "length"],
  enp_radius: ["입사동 반경", "length"],
  img_dist: ["상 거리", "length"],
  img_ht: ["상 높이", "length"],
  exp_dist: ["출사동 위치", "length"],
  exp_radius: ["출사동 반경", "length"],
  opt_inv: ["광학 불변량", "length"],
};

export function analysisFromHash(hash: string): AnalysisKind {
  if (hash === "#thermal") return "thermal";
  return views.find(v => hash === "#analysis/" + v.id)?.id ?? "spot";
}

export function AnalysisLab({
  studio: s,
  kind,
  onKindChange,
}: {
  studio: StudioState;
  kind: AnalysisKind;
  onKindChange: (kind: AnalysisKind) => void;
}) {
  const [field, setField] = useState("all"),
    [wave, setWave] = useState("ref"),
    [sampling, setSampling] = useState(15);
  const [data, setData] = useState<{
    key: string;
    samples?: StudioAnalysisData;
    img?: string;
    error?: string;
  }>();
  const m = s.model!;
  const isSamples = ["spot", "mtf", "distortion", "cra"].includes(kind);
  const endpoint = isSamples ? "samples" : kind;
  const key = [m.id, s.revision, endpoint, field, wave, sampling].join("|");
  const current = data?.key === key ? data : null;
  useEffect(() => {
    if (
      kind === "first-order" ||
      kind === "tolerance" ||
      kind === "diffraction" ||
      kind === "thermal"
    )
      return;
    const ctrl = new AbortController();
    let objectUrl = "";
    const waveIndex =
      wave === "ref" ? m.system.wavelengths.reference : Number(wave);
    void (async () => {
      const res = await fetch(`/api/models/${m.id}/analysis/${endpoint}`, {
        ...postJson({
          sampling,
          fieldIndex: field === "all" ? null : Number(field),
          wavelengthIndex: waveIndex,
        }),
        signal: ctrl.signal,
      });
      if (!res.ok) throw new Error(await responseError(res));
      if (isSamples) {
        const samples = await res.json();
        if (!ctrl.signal.aborted) setData({ key, samples });
      } else {
        const blob = await res.blob();
        if (ctrl.signal.aborted) return;
        objectUrl = URL.createObjectURL(blob);
        setData({ key, img: objectUrl });
      }
    })().catch((e) => {
      if (!ctrl.signal.aborted) setData({ key, error: e.message });
    });
    return () => {
      ctrl.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [key, m.id, m.system.wavelengths.reference, endpoint, isSamples]); // A physical edit changes the revision.
  const selected = views.find((v) => v.id === kind)!;
  return (
    <section className="st-card st-analysis">
      <div className="st-card-head">
        <div className="st-section-title">
          <selected.icon />
          <h2>{selected.name}</h2>
        </div>
      </div>
      <div className="st-analysis-grid">
        <nav aria-label="분석 선택">
          {views.map((v) => (
            <button
              className={v.id === kind ? "on" : ""}
              onClick={() => onKindChange(v.id)}
              key={v.id}
            >
              <v.icon size={16} />
              {v.name}
            </button>
          ))}
        </nav>
        <div className="st-analysis-detail">
          {kind === "thermal" ? (
            <StudioThermal studio={s} />
          ) : kind === "diffraction" ? (
            <StudioDiffraction studio={s} />
          ) : kind === "tolerance" ? (
            <StudioTolerance studio={s} />
          ) : kind === "first-order" ? (
            <div className="st-first-order">
              {Object.entries(coefficients).map(([k, [label, u]]) => (
                <div key={k}>
                  <small>{k.toUpperCase()}</small>
                  <span>{label}</span>
                  <strong>
                    {format(s.first[k], 4)}{" "}
                    <small>{u === "length" ? m.lengthUnit || "mm" : u}</small>
                  </strong>
                </div>
              ))}
            </div>
          ) : (
            <>
              <div className="st-analysis-controls">
                <label>
                  시야
                  <select
                    aria-label="시야"
                    value={field}
                    onChange={(e) => setField(e.target.value)}
                  >
                    <option value="all">전체 시야</option>
                    {m.system.field.fields.map((f, i) => (
                      <option key={i} value={i}>
                        F{i + 1} · ({format(f.x, 1)}, {format(f.y, 1)}){" "}
                        {m.system.field.isRelative
                          ? "rel."
                          : fieldUnit(m.system.field.key, m.lengthUnit || "mm")}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  파장
                  <select
                    aria-label="파장"
                    value={wave}
                    onChange={(e) => setWave(e.target.value)}
                  >
                    <option value="ref">
                      기준 ·{" "}
                      {format(
                        m.system.wavelengths.values[
                          m.system.wavelengths.reference
                        ],
                        1,
                      )}{" "}
                      nm
                    </option>
                    {m.system.wavelengths.values.map((w, i) => (
                      <option key={i} value={i}>
                        {format(w, 2)} nm
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  동공 샘플링
                  <select
                    aria-label="동공 샘플링"
                    value={sampling}
                    onChange={(e) => setSampling(+e.target.value)}
                  >
                    {[9, 15, 21, 31].map((n) => (
                      <option key={n} value={n}>
                        {n} × {n}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {current?.error ? (
                <div className="st-inline-error" role="alert">
                  {current.error}
                </div>
              ) : current?.samples ? (
                <StudioAnalysis
                  data={current.samples}
                  kind={kind as StudioAnalysisKind}
                />
              ) : current?.img ? (
                <img
                  className="st-analysis-img"
                  src={current.img}
                  alt={selected.name}
                />
              ) : (
                <div className="st-empty">
                  <LoaderCircle className="spin" />
                  광선을 추적하고 있습니다.
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
