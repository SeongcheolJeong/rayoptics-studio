import { useId, useLayoutEffect, useRef, useState } from "react";
import type {
  CSSProperties,
  PointerEvent as ReactPointerEvent,
  ReactNode,
} from "react";
import { Aperture, Grid2X2, Maximize, Minus, Plus, Scan } from "lucide-react";
import type {
  LayoutPayload,
  LayoutRayPoint,
  LayoutSurface,
  OpticalModel,
} from "../lib/types";
import "./studio-plots.css";

type SpotPoint = { x: number; y: number };
type MtfPoint = { frequency: number; x: number; y: number };
interface StudioField {
  fieldIndex: number;
  fieldLabel: string;
  rmsUm: number | null;
  distortionPct: number | null;
  craDeg: number | null;
  attempted: number;
  traced: number;
  spots: SpotPoint[];
  mtf: MtfPoint[];
}
export interface StudioAnalysisData {
  wavelengthNm: number;
  sampling: number;
  fields: StudioField[];
  warnings: string[];
}
export type StudioAnalysisKind = "spot" | "mtf" | "distortion" | "cra";

type ProfileSurface = LayoutSurface & {
  profile?: LayoutRayPoint[];
  glass?: string;
};
type TracedLayout = LayoutPayload & {
  rayFields?: number[];
  surfaces: ProfileSurface[];
  units?: string;
};
type Point = { x: number; y: number };

const fieldColors = [
  "#5145bd",
  "#098577",
  "#b96522",
  "#ac4387",
  "#3973b4",
  "#647e32",
  "#aa414f",
];
const fieldColor = (index: number) =>
  fieldColors[
    ((index % fieldColors.length) + fieldColors.length) % fieldColors.length
  ];
const isNumber = (n: unknown): n is number =>
  typeof n === "number" && Number.isFinite(n);
const format = (n: number | null | undefined) =>
  isNumber(n)
    ? Math.abs(n) < 1e-10
      ? "0"
      : Number(n.toPrecision(4)).toString()
    : "—";

function usePlotFrame() {
  const [element, ref] = useState<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ width: 780, height: 270 });
  useLayoutEffect(() => {
    if (!element) return;
    const resize = () => {
      const { width, height } = element.getBoundingClientRect();
      if (width > 0 && height > 0) setSize({ width, height });
    };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  return { ref, ...size };
}

function ticks(min: number, max: number, count: number) {
  if (!isNumber(min) || !isNumber(max) || max <= min) return [];
  const step = (max - min) / Math.max(1, count);
  const magnitude = 10 ** Math.floor(Math.log10(step));
  const fraction = step / magnitude;
  const unit =
    fraction < 1.5 ? 1 : fraction < 3.5 ? 2 : fraction < 7.5 ? 5 : 10;
  const stride = unit * magnitude;
  const first = Math.ceil(min / stride) * stride;
  const result = [];
  for (let i = 0; i < 100 && first + i * stride <= max + stride * 1e-8; i++) {
    result.push(first + i * stride);
  }
  return result;
}

function PlotEmpty({ children }: { children: ReactNode }) {
  return (
    <div className="sp-empty">
      <Aperture size={25} strokeWidth={1.3} />
      <span>{children}</span>
    </div>
  );
}

function PlotNotes({ warnings }: { warnings: string[] }) {
  if (!warnings.length) return null;
  return (
    <details className="sp-notes">
      <summary>
        {warnings.length === 1
          ? "Trace note"
          : `Trace notes (${warnings.length})`}
      </summary>
      <ul>
        {warnings.map((warning, index) => (
          <li key={index}>{warning}</li>
        ))}
      </ul>
    </details>
  );
}

function fieldName(model: OpticalModel | null, index: number) {
  if (index < 0) return "Ray bundle";
  const field = model?.system.field;
  const point = field?.fields[index];
  if (!field || !point || !isNumber(point.x) || !isNumber(point.y))
    return `Field ${index + 1}`;
  const unit = field.isRelative
    ? " rel."
    : field.key.includes("angle")
      ? "°"
      : field.key.includes("height")
        ? ` ${model?.lengthUnit ?? "mm"}`
        : "";
  const coordinates =
    point.x === 0
      ? format(point.y)
      : `(${format(point.x)}, ${format(point.y)})`;
  return `F${index + 1} · ${coordinates}${unit}`;
}

function FieldSwitch({
  index,
  label,
  active,
  toggle,
}: {
  index: number;
  label: string;
  active: boolean;
  toggle: () => void;
}) {
  return (
    <button
      type="button"
      className="sp-field"
      style={{ "--sp-color": fieldColor(index) } as CSSProperties}
      aria-label={`Show ${label}`}
      aria-pressed={active}
      onClick={toggle}
    >
      <i />
      {label}
    </button>
  );
}

interface LayoutProps {
  layout: LayoutPayload | null;
  model: OpticalModel | null;
  selectedSurface?: number | null;
  onSelectSurface?: (index: number) => void;
}

export function StudioLayout(props: LayoutProps) {
  if (!props.layout?.surfaces.length)
    return <PlotEmpty>Surface geometry is unavailable.</PlotEmpty>;
  return (
    <LayoutCanvas
      key={props.model?.id}
      {...props}
      data={props.layout as TracedLayout}
    />
  );
}

function LayoutCanvas({
  data,
  model,
  selectedSurface,
  onSelectSurface,
}: LayoutProps & { data: TracedLayout }) {
  const { ref, width, height } = usePlotFrame();
  const unique = useId().replaceAll(":", "");
  const [grid, setGrid] = useState(true);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<Point>({ x: 0, y: 0 });
  const [hidden, setHidden] = useState<number[]>([]);
  const drag = useRef<{ start: Point; pan: Point; moved: boolean } | null>(
    null,
  );
  const suppressClick = useRef(false);
  const plot = { left: 40, right: width - 18, top: 22, bottom: height - 29 };
  const surfaces = data.surfaces as ProfileSurface[];
  const surfaceProfile = (s: ProfileSurface) =>
    s.profile?.filter((p) => isNumber(p.z) && isNumber(p.y)) ?? [];
  const allPositions = surfaces
    .flatMap((s) => {
      const points = surfaceProfile(s);
      return points.length
        ? points
        : [
            { z: s.z, y: s.semiDiameter },
            { z: s.z, y: -s.semiDiameter },
          ];
    })
    .concat(data.rays.flat())
    .filter((p) => isNumber(p.z) && isNumber(p.y));
  const zValues = allPositions.map((p) => p.z);
  const yValues = allPositions.map((p) => p.y);
  const minZ = Math.min(...zValues),
    maxZ = Math.max(...zValues);
  const minY = Math.min(...yValues),
    maxY = Math.max(...yValues);
  const spanZ = Math.max(maxZ - minZ, 0.001),
    spanY = Math.max(maxY - minY, 0.001);
  const units = data.units || "mm";
  const fitScale = Math.min(
    (plot.right - plot.left) / (spanZ * 1.12),
    (plot.bottom - plot.top) / (spanY * 1.15),
  );
  const scale = fitScale * zoom;
  const cx = (plot.right + plot.left) / 2 + pan.x,
    cy = (plot.top + plot.bottom) / 2 + pan.y;
  const originZ = (minZ + maxZ) / 2,
    originY = (minY + maxY) / 2;
  const x = (z: number) => cx + (z - originZ) * scale;
  const y = (v: number) => cy - (v - originY) * scale;
  const pixels = (points: LayoutRayPoint[]) =>
    points.map((p) => `${x(p.z).toFixed(2)},${y(p.y).toFixed(2)}`).join(" ");
  const xTicks = ticks(
    originZ + (plot.left - cx) / scale,
    originZ + (plot.right - cx) / scale,
    width / 86,
  );
  const yTicks = ticks(
    originY - (plot.bottom - cy) / scale,
    originY - (plot.top - cy) / scale,
    height / 52,
  );
  const rayFields = data.rays.map((_, i) => data.rayFields?.[i] ?? -1);
  const fieldIndices = [...new Set(rayFields)].sort((a, b) => a - b);
  const imageIndex = model?.surfaces.at(-1)?.index ?? surfaces.at(-1)?.index;
  const changeZoom = (delta: number) => {
    const next = Math.min(4, Math.max(1, zoom * delta));
    setPan(
      next === 1
        ? { x: 0, y: 0 }
        : { x: (pan.x * next) / zoom, y: (pan.y * next) / zoom },
    );
    setZoom(next);
  };
  const fit = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };
  const profiles = surfaces.map(surfaceProfile);
  const groupPoints = surfaces.flatMap((s, i) =>
    s.index === imageIndex ? [] : profiles[i],
  );
  const fitLensGroup = () => {
    if (!groupPoints.length) return;
    const zs = groupPoints.map((p) => p.z),
      ys = groupPoints.map((p) => p.y);
    const left = Math.min(...zs),
      right = Math.max(...zs),
      bottom = Math.min(...ys),
      top = Math.max(...ys);
    const fitGroup = Math.min(
      (plot.right - plot.left) / Math.max(0.001, (right - left) * 1.2),
      (plot.bottom - plot.top) / Math.max(0.001, (top - bottom) * 1.25),
    );
    const next = Math.max(1, Math.min(4, fitGroup / fitScale));
    setZoom(next);
    setPan({
      x: (originZ - (left + right) / 2) * fitScale * next,
      y: ((top + bottom) / 2 - originY) * fitScale * next,
    });
  };
  const startDrag = (e: ReactPointerEvent<SVGSVGElement>) => {
    suppressClick.current = false;
    if (zoom <= 1 || e.button !== 0) return;
    drag.current = { start: { x: e.clientX, y: e.clientY }, pan, moved: false };
  };
  const moveDrag = (e: ReactPointerEvent<SVGSVGElement>) => {
    const state = drag.current;
    if (!state || !e.buttons) return;
    const dx = e.clientX - state.start.x,
      dy = e.clientY - state.start.y;
    if (Math.hypot(dx, dy) > 3 && !state.moved) {
      e.currentTarget.setPointerCapture(e.pointerId);
      state.moved = true;
      suppressClick.current = true;
    }
    if (state.moved) setPan({ x: state.pan.x + dx, y: state.pan.y + dy });
  };
  return (
    <div className="sp-layout">
      <div className="sp-layout-paper" ref={ref}>
        <svg
          className={zoom > 1 ? "sp-pannable" : ""}
          viewBox={`0 0 ${width} ${height}`}
          aria-label="Meridional optical layout with traced rays, in millimetres"
          onPointerDown={startDrag}
          onPointerMove={moveDrag}
          onPointerUp={() => {
            drag.current = null;
          }}
          onPointerCancel={() => {
            drag.current = null;
          }}
        >
          <defs>
            <clipPath id={`${unique}-clip`}>
              <rect
                x={plot.left}
                y={plot.top}
                width={Math.max(1, plot.right - plot.left)}
                height={Math.max(1, plot.bottom - plot.top)}
              />
            </clipPath>
            <linearGradient
              id={`${unique}-glass`}
              x1="0"
              y1=".15"
              x2="1"
              y2=".85"
              gradientUnits="objectBoundingBox"
            >
              <stop stopColor="#4fa9b9" stopOpacity=".70" />
              <stop offset=".28" stopColor="#b5eadf" stopOpacity=".8" />
              <stop offset=".58" stopColor="#e1f4ee" stopOpacity=".86" />
              <stop offset="1" stopColor="#5e9fbd" stopOpacity=".8" />
            </linearGradient>
            <pattern
              id={`${unique}-sensor`}
              width="4"
              height="4"
              patternUnits="userSpaceOnUse"
            >
              <path
                d="M-1 1 L1 -1 M0 4 L4 0 M3 5 L5 3"
                stroke="#7c8995"
                strokeWidth=".85"
              />
            </pattern>
          </defs>
          {grid && (
            <g className="sp-grid">
              {xTicks.map((v) => (
                <line
                  key={v}
                  x1={x(v)}
                  x2={x(v)}
                  y1={plot.top}
                  y2={plot.bottom}
                />
              ))}
              {yTicks.map((v) => (
                <line
                  key={v}
                  x1={plot.left}
                  x2={plot.right}
                  y1={y(v)}
                  y2={y(v)}
                />
              ))}
            </g>
          )}
          <g className="sp-tick">
            {xTicks.map((v) => (
              <text key={v} x={x(v)} y={height - 12} textAnchor="middle">
                {format(v)}
              </text>
            ))}
            {yTicks.map((v) => (
              <text key={v} textAnchor="end" x={plot.left - 8} y={y(v) + 3}>
                {format(v)}
              </text>
            ))}
            <text x={7} y={13}>
              Y ({units})
            </text>
            <text x={width - 5} y={height - 1} textAnchor="end">
              Z ({units})
            </text>
          </g>
          <g clipPath={`url(#${unique}-clip)`}>
            <line
              className="sp-optical-axis"
              x1={plot.left}
              x2={plot.right}
              y1={y(0)}
              y2={y(0)}
            />
            {surfaces.map((s, i) => {
              const glass = (
                s.glass ??
                model?.surfaces.find((row) => row.index === s.index)?.glass ??
                ""
              ).trim();
              if (
                !glass ||
                /^(air|vacuum)$/i.test(glass) ||
                !profiles[i].length ||
                !profiles[i + 1]?.length
              )
                return null;
              const polygon = profiles[i].concat(
                [...profiles[i + 1]].reverse(),
              );
              return (
                <polygon
                  key={s.index}
                  points={pixels(polygon)}
                  fill={`url(#${unique}-glass)`}
                  className="sp-glass"
                >
                  <title>{glass}</title>
                </polygon>
              );
            })}
            {data.rays.map((ray, i) =>
              hidden.includes(rayFields[i]) ? null : (
                <polyline
                  key={i}
                  className="sp-ray"
                  points={pixels(ray)}
                  stroke={fieldColor(rayFields[i])}
                >
                  <title>{fieldName(model, rayFields[i])}</title>
                </polyline>
              ),
            )}
            {surfaces.map((s, i) => {
              const isImage = s.index === imageIndex;
              const selected = selectedSurface === s.index;
              const p = profiles[i],
                curve = p.length
                  ? p
                  : [
                      { z: s.z, y: -s.semiDiameter },
                      { z: s.z, y: s.semiDiameter },
                    ];
              const highRim = curve.reduce((a, b) => (b.y > a.y ? b : a));
              const lowRim = curve.reduce((a, b) => (b.y < a.y ? b : a));
              const highX = x(highRim.z),
                lowX = x(lowRim.z),
                top = y(highRim.y),
                bottom = y(lowRim.y);
              const line = pixels(curve);
              const text = isImage
                ? "Image plane"
                : `S${s.index}${s.label && s.label !== String(s.index) ? ` · ${s.label}` : ""}`;
              const select = () => {
                if (!suppressClick.current) onSelectSurface?.(s.index);
              };
              return (
                <g
                  key={s.index}
                  className={`sp-interface${selected ? " is-selected" : ""}`}
                  aria-label={text}
                  role={onSelectSurface ? "button" : undefined}
                  tabIndex={onSelectSurface ? 0 : undefined}
                  onClick={select}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectSurface?.(s.index);
                    }
                  }}
                >
                  <title>
                    {text}
                    {s.isStop ? " · Aperture stop" : ""}
                  </title>
                  {isImage && (
                    <polygon
                      points={`${line} ${[...curve]
                        .reverse()
                        .map((point) => `${x(point.z) + 6},${y(point.y)}`)
                        .join(" ")}`}
                      fill={`url(#${unique}-sensor)`}
                    />
                  )}
                  <polyline
                    className={`sp-profile${isImage ? " sp-image-plane" : ""}${p.length ? "" : " sp-vertex-only"}`}
                    points={line}
                  />
                  <polyline className="sp-hit" points={line} />
                  {s.isStop && (
                    <path
                      className="sp-stop"
                      d={`M${highX - 4} ${top - 9}h4v9h4 M${lowX - 4} ${bottom + 9}h4v-9h4`}
                    />
                  )}
                  {selected && !isImage && bottom + 18 < plot.bottom && (
                    <g pointerEvents="none">
                      <path
                        d={`M${lowX} ${bottom + 3}v7`}
                        stroke="#867cab"
                        strokeWidth=".8"
                      />
                      <text
                        className="sp-annotation sp-selected-label"
                        x={lowX}
                        y={bottom + 19}
                        textAnchor="middle"
                      >{`S${s.index}`}</text>
                    </g>
                  )}
                  {isImage && (
                    <text
                      x={highX - 3}
                      y={Math.max(plot.top + 10, top - 6)}
                      className="sp-annotation"
                      textAnchor="end"
                    >
                      Image
                    </text>
                  )}
                </g>
              );
            })}
          </g>
        </svg>
      </div>
      <div className="sp-layout-toolbar">
        <div className="sp-field-list">
          {fieldIndices.map((index) => (
            <FieldSwitch
              key={index}
              index={index}
              label={fieldName(model, index)}
              active={!hidden.includes(index)}
              toggle={() =>
                setHidden((prev) =>
                  prev.includes(index)
                    ? prev.filter((f) => f !== index)
                    : [...prev, index],
                )
              }
            />
          ))}
          {!fieldIndices.length && (
            <span className="sp-status">No traced rays</span>
          )}
        </div>
        <div className="sp-view-controls">
          <button
            type="button"
            title="Show coordinate grid"
            aria-label="Show coordinate grid"
            aria-pressed={grid}
            onClick={() => setGrid(!grid)}
          >
            <Grid2X2 size={14} />
          </button>
          <button
            type="button"
            title="Fit lens group"
            aria-label="Fit lens group"
            disabled={!groupPoints.length}
            onClick={fitLensGroup}
          >
            <Scan size={14} />
            <span className="sp-group-label">Lens group</span>
          </button>
          <span className="sp-control-separator" />
          <button
            type="button"
            title="Zoom out"
            aria-label="Zoom out"
            disabled={zoom <= 1}
            onClick={() => changeZoom(1 / 1.5)}
          >
            <Minus size={15} />
          </button>
          <button
            type="button"
            className="sp-fit"
            title="Fit all surfaces and rays"
            aria-label="Fit all surfaces and rays"
            onClick={fit}
          >
            <Maximize size={13} />
            {zoom === 1 ? "Fit" : `${Math.round(zoom * 100)}%`}
          </button>
          <button
            type="button"
            title="Zoom in"
            aria-label="Zoom in"
            disabled={zoom >= 4}
            onClick={() => changeZoom(1.5)}
          >
            <Plus size={15} />
          </button>
        </div>
      </div>
      <PlotNotes warnings={data.warnings} />
    </div>
  );
}

interface AnalysisProps {
  data: StudioAnalysisData | null;
  kind: StudioAnalysisKind;
}

const niceExtent = (value: number) => {
  if (!(value > 0)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  return (Math.ceil((value / power) * 2) * power) / 2;
};

function SpotPlot({ field, extent }: { field: StudioField; extent: number }) {
  const side = 200,
    left = 40,
    right = 182,
    top = 18,
    bottom = top + right - left;
  const centerX = (left + right) / 2,
    centerY = (top + bottom) / 2;
  const px = (right - left) / (extent * 2);
  const intervals = [-extent, 0, extent];
  return (
    <div className="sp-spot">
      <div className="sp-spot-title">
        <i style={{ background: fieldColor(field.fieldIndex) }} />
        {field.fieldLabel}
      </div>
      {field.spots.length > 0 ? (
        <svg
          role="img"
          viewBox={`0 0 ${side} 190`}
          aria-label={`Centroid-referenced spot diagram, ${field.fieldLabel}`}
        >
          <rect
            className="sp-plot-box"
            x={left}
            y={top}
            width={right - left}
            height={bottom - top}
          />
          <line
            className="sp-center-line"
            x1={left}
            x2={right}
            y1={centerY}
            y2={centerY}
          />
          <line
            className="sp-center-line"
            x1={centerX}
            x2={centerX}
            y1={top}
            y2={bottom}
          />
          {field.rmsUm != null && (
            <circle
              className="sp-rms-ring"
              cx={centerX}
              cy={centerY}
              r={field.rmsUm * px}
            />
          )}
          <g fill={fieldColor(field.fieldIndex)}>
            {field.spots.map((p, i) => (
              <circle
                key={i}
                cx={centerX + p.x * px}
                cy={centerY - p.y * px}
                r={field.spots.length > 600 ? 1.1 : 1.7}
                opacity=".70"
              />
            ))}
          </g>
          <g className="sp-tick">
            {intervals.map((v) => (
              <g key={v}>
                <text textAnchor="middle" x={centerX + v * px} y={bottom + 15}>
                  {format(v)}
                </text>
                <text textAnchor="end" x={left - 5} y={centerY - v * px + 3}>
                  {format(v)}
                </text>
              </g>
            ))}
          </g>
        </svg>
      ) : (
        <PlotEmpty>No ray intercepts</PlotEmpty>
      )}
      <div className="sp-spot-stats">
        <span>RMS radius</span>
        <strong>{format(field.rmsUm)} µm</strong>
      </div>
      <div className="sp-spot-stats">
        <span>Traced rays</span>
        <b>
          {field.traced} / {field.attempted}
        </b>
      </div>
    </div>
  );
}

function SpotCollection({ fields }: { fields: StudioField[] }) {
  const extents = fields.map((f) =>
    f.spots.reduce(
      (a, p) => Math.max(a, Math.abs(p.x), Math.abs(p.y)),
      f.rmsUm ?? 0,
    ),
  );
  const extent = niceExtent(Math.max(...extents) * 1.08);
  return (
    <>
      <div className="sp-spots">
        {fields.map((field) => (
          <SpotPlot key={field.fieldIndex} field={field} extent={extent} />
        ))}
      </div>
      <div className="sp-analysis-caption">
        <span>Image X × Y (µm) · Centroid reference · Common scale</span>
        <span className="sp-line-key">
          <i className="sp-ring-key" />
          RMS radius
        </span>
      </div>
    </>
  );
}

function MtfChart({ fields }: { fields: StudioField[] }) {
  const { ref, width, height } = usePlotFrame();
  const [hidden, setHidden] = useState<number[]>([]);
  const [pointerFrequency, setPointerFrequency] = useState<number | null>(null);
  const left = 44,
    right = width - 17,
    top = 25,
    bottom = height - 42;
  const supported = fields.filter((field) => field.mtf.length > 0);
  const maxFreq = Math.max(
    1,
    ...supported.map((f) => f.mtf.at(-1)?.frequency ?? 0),
  );
  const x = (frequency: number) =>
    left + (frequency / maxFreq) * (right - left);
  const y = (response: number) => bottom - (bottom - top) * response;
  const active = supported.filter((f) => !hidden.includes(f.fieldIndex));
  const axes = ["x", "y"] as const;
  if (!supported.length)
    return (
      <PlotEmpty>Geometric MTF is unavailable for these fields.</PlotEmpty>
    );
  return (
    <>
      <div className="sp-chart-paper" ref={ref}>
        <svg
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label="Geometric modulation transfer against spatial frequency"
          onPointerMove={(e) => {
            const localX =
              e.clientX - e.currentTarget.getBoundingClientRect().left;
            setPointerFrequency(
              localX >= left && localX <= right
                ? ((localX - left) / (right - left)) * maxFreq
                : null,
            );
          }}
          onPointerLeave={() => setPointerFrequency(null)}
        >
          <rect
            className="sp-plot-box"
            x={left}
            width={Math.max(1, right - left)}
            y={top}
            height={Math.max(1, bottom - top)}
          />
          <g className="sp-grid">
            {[0, 0.25, 0.5, 0.75, 1].map((v) => (
              <line key={v} x1={left} x2={right} y1={y(v)} y2={y(v)} />
            ))}
            {ticks(0, maxFreq, Math.max(3, width / 85)).map((v) => (
              <line key={v} y1={top} y2={bottom} x1={x(v)} x2={x(v)} />
            ))}
          </g>
          <g className="sp-tick">
            {[0, 0.25, 0.5, 0.75, 1].map((v) => (
              <text key={v} textAnchor="end" x={left - 9} y={y(v) + 4}>
                {format(v)}
              </text>
            ))}
            {ticks(0, maxFreq, Math.max(3, width / 85)).map((v) => (
              <text key={v} textAnchor="middle" x={x(v)} y={bottom + 15}>
                {format(v)}
              </text>
            ))}
            <text x={left} y={top - 8}>
              Modulation
            </text>
            <text x={(left + right) / 2} y={height - 5} textAnchor="middle">
              Spatial frequency (lp/mm)
            </text>
          </g>
          {active.map((f) =>
            axes.map((axis) => (
              <polyline
                key={`${f.fieldIndex}-${axis}`}
                fill="none"
                stroke={fieldColor(f.fieldIndex)}
                strokeWidth="1.75"
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeDasharray={axis === "y" ? "5 3" : undefined}
                points={f.mtf
                  .map((p) => `${x(p.frequency)},${y(p[axis])}`)
                  .join(" ")}
              >
                <title>
                  {f.fieldLabel} · Image {axis.toUpperCase()}
                </title>
              </polyline>
            )),
          )}
          {pointerFrequency !== null && (
            <line
              className="sp-cursor"
              x1={x(pointerFrequency)}
              x2={x(pointerFrequency)}
              y1={top}
              y2={bottom}
            />
          )}
        </svg>
      </div>
      <div className="sp-mtf-keys">
        <div className="sp-field-list">
          {supported.map((f) => (
            <FieldSwitch
              key={f.fieldIndex}
              index={f.fieldIndex}
              label={f.fieldLabel}
              active={!hidden.includes(f.fieldIndex)}
              toggle={() =>
                setHidden((prev) =>
                  prev.includes(f.fieldIndex)
                    ? prev.filter((i) => i !== f.fieldIndex)
                    : [...prev, f.fieldIndex],
                )
              }
            />
          ))}
        </div>
        <div className="sp-key-pair">
          <span className="sp-line-key">
            <i />
            Image X
          </span>
          <span className="sp-line-key">
            <i className="sp-dashed" />
            Image Y
          </span>
        </div>
      </div>
      {pointerFrequency !== null && active.length > 0 ? (
        <div className="sp-analysis-caption sp-mtf-readout">
          {active.map((f) => {
            const sample = f.mtf.reduce((closest, current) =>
              Math.abs(current.frequency - pointerFrequency) <
              Math.abs(closest.frequency - pointerFrequency)
                ? current
                : closest,
            );
            return (
              <span key={f.fieldIndex}>
                <b>
                  {f.fieldLabel} · {format(sample.frequency)} lp/mm
                </b>{" "}
                X {format(sample.x)} / Y {format(sample.y)}
              </span>
            );
          })}
        </div>
      ) : (
        <div className="sp-analysis-caption">
          Geometric response from traced image intercepts · Diffraction excluded
        </div>
      )}
    </>
  );
}

function FieldMetricChart({
  fields,
  kind,
}: {
  fields: StudioField[];
  kind: "distortion" | "cra";
}) {
  const { ref, width, height } = usePlotFrame();
  const isDistortion = kind === "distortion";
  const valueOf = (f: StudioField) =>
    isDistortion ? f.distortionPct : f.craDeg;
  const vals = fields.map(valueOf).filter(isNumber);
  const max = niceExtent(
    Math.max(0, ...vals) * 1.22 || (Math.min(...vals) === 0 ? 0.01 : 0),
  );
  const min =
    Math.min(...vals) < 0 ? -niceExtent(-Math.min(...vals) * 1.22) : 0;
  const upper = Math.max(...vals) < 0 ? 0 : max;
  const title = isDistortion ? "Signed distortion (%)" : "Chief ray angle (°)";
  const left = 48,
    right = width - 18,
    top = 26,
    bottom = height - 37;
  const step = (right - left) / Math.max(1, fields.length);
  const y = (v: number) =>
    bottom - ((bottom - top) * (v - min)) / (upper - min);
  const barWidth = Math.min(42, step * 0.4);
  if (!vals.length)
    return (
      <PlotEmpty>
        {isDistortion ? "Distortion" : "Chief ray angle"} is unavailable for
        these fields.
      </PlotEmpty>
    );
  return (
    <>
      <div className="sp-chart-paper" ref={ref}>
        <svg
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`${title} by field`}
        >
          <text x={left} y={14} className="sp-tick">
            {title}
          </text>
          {ticks(min, upper, 4).map((v) => (
            <g key={v}>
              <line
                className="sp-chart-grid"
                x1={left}
                x2={right}
                y1={y(v)}
                y2={y(v)}
              />
              <text
                x={left - 9}
                y={y(v) + 3}
                className="sp-tick"
                textAnchor="end"
              >
                {format(v)}
              </text>
            </g>
          ))}
          <line
            className="sp-center-line"
            x1={left}
            x2={right}
            y1={y(0)}
            y2={y(0)}
          />
          {fields.map((f, i) => {
            const value = valueOf(f),
              mid = left + step * (i + 0.5);
            return (
              <g key={f.fieldIndex}>
                {value != null ? (
                  <>
                    <rect
                      x={mid - barWidth / 2}
                      y={Math.min(y(value), y(0))}
                      width={barWidth}
                      height={Math.max(1.5, Math.abs(y(0) - y(value)))}
                      fill={fieldColor(f.fieldIndex)}
                      opacity=".74"
                    />
                    <text
                      x={mid}
                      y={
                        value < 0
                          ? Math.min(bottom + 1, y(value) + 13)
                          : Math.max(top + 1, y(value) - 7)
                      }
                      textAnchor="middle"
                      className="sp-bar-value"
                    >
                      {format(value)}
                    </text>
                  </>
                ) : (
                  <text
                    className="sp-tick"
                    textAnchor="middle"
                    x={mid}
                    y={y(0) - 6}
                  >
                    n/a
                  </text>
                )}
                <text
                  className="sp-tick"
                  x={mid}
                  y={bottom + 19}
                  textAnchor="middle"
                >
                  {step < 85 ? `F${f.fieldIndex + 1}` : f.fieldLabel}
                </text>
                <title>
                  {f.fieldLabel} · {format(value)} {isDistortion ? "%" : "°"}
                </title>
              </g>
            );
          })}
        </svg>
      </div>
      <div className="sp-analysis-caption">
        {isDistortion
          ? "Chief ray image height relative to ideal image height"
          : "Chief ray angle relative to the local image-space optical axis"}
      </div>
    </>
  );
}

export function StudioAnalysis({ data, kind }: AnalysisProps) {
  if (!data?.fields.length)
    return <PlotEmpty>Analysis samples are unavailable.</PlotEmpty>;
  return (
    <div className="sp-analysis">
      {kind === "spot" ? (
        <SpotCollection fields={data.fields} />
      ) : kind === "mtf" ? (
        <MtfChart fields={data.fields} />
      ) : (
        <FieldMetricChart fields={data.fields} kind={kind} />
      )}
      <PlotNotes warnings={data.warnings} />
    </div>
  );
}
