import { useEffect, useState } from "react";
import {
  Aperture,
  ArrowDownUp,
  Check,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Crosshair,
  Layers3,
  Plus,
  Settings2,
  SlidersHorizontal,
  Table2,
  Trash2,
} from "lucide-react";
import { api } from "../lib/api";
import { GlassPicker } from "./GlassPicker";
import { fieldUnit, format, type StudioState } from "../lib/studio";
import type { SurfaceRow } from "../lib/types";

export function surfaceName(row: SurfaceRow, total: number) {
  if (row.index === 0) return "Object";
  if (row.index === total - 1) return "Image";
  return row.label || `Surface ${String(row.index).padStart(2, "0")}`;
}
export function surfaceId(row: SurfaceRow, total: number) {
  return row.index === 0
    ? "OBJ"
    : row.index === total - 1
      ? "IMG"
      : `S${String(row.index).padStart(2, "0")}`;
}

export function Prescription({
  studio: s,
  selected,
  select,
}: {
  studio: StudioState;
  selected: number;
  select: (i: number) => void;
}) {
  const m = s.model!;
  const unit = m.lengthUnit || "mm";
  const [endpoints, setEndpoints] = useState(false);
  const rows = endpoints ? m.surfaces : m.surfaces.slice(1, -1);
  return (
    <section className="st-card st-prescription">
      <div className="st-card-head">
        <div className="st-section-title">
          <Table2 />
          <h2>Lens prescription</h2>
          <span className="st-count">{rows.length}</span>
        </div>
        <div className="st-button-group">
          <button
            className="st-btn small"
            disabled={!!s.busy}
            onClick={async () => {
              const at = Math.min(selected, m.surfaces.length - 2);
              if (await s.edit("면 추가 중", () => api.insertSurface(m.id, at)))
                select(at + 1);
            }}
          >
            <Plus />면 추가
          </button>
        </div>
      </div>
      <div className="st-table-scroll">
        <table className="st-table">
          <thead>
            <tr>
              <th>면</th>
              <th>프로파일</th>
              <th>
                곡률 반경 <small>{unit}</small>
              </th>
              <th>
                두께 <small>{unit}</small>
              </th>
              <th>매질</th>
              <th>
                반구경 <small>{unit}</small>
              </th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={row.index}
                className={selected === row.index ? "selected" : ""}
                onClick={() => select(row.index)}
              >
                <td>
                  <button
                    className="st-row-id"
                    aria-label={`${surfaceName(row, m.surfaces.length)} 선택`}
                    onClick={() => select(row.index)}
                  >
                    {surfaceId(row, m.surfaces.length)}
                  </button>
                  {row.isStop && <span className="st-stop">STOP</span>}
                </td>
                <td>{row.type}</td>
                <td>
                  {row.type === "ThinLens"
                    ? "—"
                    : row.radius === null
                      ? "∞"
                      : format(row.radius, 3)}
                </td>
                <td>
                  {row.index === 0 && (row.thickness || 0) >= 1e9
                    ? "∞"
                    : format(row.thickness, 3)}
                </td>
                <td>
                  <span
                    className={
                      row.glass && row.glass.toLowerCase() !== "air"
                        ? "st-glass"
                        : ""
                    }
                  >
                    {row.glass || "—"}
                  </span>
                </td>
                <td>{format(row.semiDiameter, 3)}</td>
                <td>
                  <ChevronRight size={14} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <button
        className="st-text-btn st-table-foot"
        onClick={() => setEndpoints(!endpoints)}
      >
        <ChevronDown size={14} />
        {endpoints ? "물체면·상면 숨기기" : "물체면·상면 표시"}
      </button>
    </section>
  );
}

function editNumber(value: number | null | undefined) {
  return value == null ? 0 : Number(value.toPrecision(9));
}

function Numeric({
  title,
  name,
  value,
  unit,
  min,
  disabled,
}: {
  title: string;
  name: string;
  value: number | null;
  unit?: string;
  min?: number;
  disabled?: boolean;
}) {
  return (
    <label className="st-field">
      <span>{title}</span>
      <div className="st-input-unit">
        <input
          name={name}
          type="number"
          step="any"
          min={min}
          defaultValue={editNumber(value)}
          disabled={disabled}
          required
          aria-label={title}
        />
        <small>{unit}</small>
      </div>
    </label>
  );
}

export function Inspector({
  studio: s,
  selected,
  select,
}: {
  studio: StudioState;
  selected: number;
  select: (i: number) => void;
}) {
  const [tab, setTab] = useState<"surface" | "system">("surface");
  const [changed, setChanged] = useState(false);
  const m = s.model!,
    row = m.surfaces[selected] || m.surfaces[1];
  const total = m.surfaces.length,
    physical = row.index > 0 && row.index < total - 1,
    u = m.lengthUnit || "mm";
  const sys = m.system;
  useEffect(() => setChanged(false), [row.index, s.revision, tab]);
  return (
    <aside className="st-card st-inspector">
      <div className="st-card-head">
        <div className="st-section-title">
          <SlidersHorizontal />
          <h2>Inspector</h2>
        </div>
        <Settings2 size={16} className="st-muted" />
      </div>
      <div className="st-inside">
        <div className="st-switch">
          <button
            className={tab === "surface" ? "on" : ""}
            onClick={() => {
              setTab("surface");
              setChanged(false);
            }}
          >
            렌즈 면
          </button>
          <button
            className={tab === "system" ? "on" : ""}
            onClick={() => {
              setTab("system");
              setChanged(false);
            }}
          >
            광학계
          </button>
        </div>
        {tab === "surface" ? (
          <>
            <div className="st-surface-pick">
              <span className="st-surface-icon">
                <Layers3 size={21} />
              </span>
              <div>
                <small>SELECTED SURFACE</small>
                <select
                  aria-label="선택한 면"
                  value={row.index}
                  onChange={(e) => {
                    select(+e.target.value);
                    setChanged(false);
                  }}
                >
                  {m.surfaces.map((r) => (
                    <option key={r.index} value={r.index}>
                      {surfaceName(r, total)}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="st-profile-line">
              <span>
                <CircleDot size={13} />
                {row.type}
              </span>
              <span>{row.mode}</span>
            </div>
            {physical ? (
              <form
                key={`${s.revision}-${row.index}`}
                onChange={() => setChanged(true)}
                onSubmit={async (e) => {
                  e.preventDefault();
                  const data = new FormData(e.currentTarget);
                  const patch: Record<string, unknown> = {};
                  for (const key of [
                    "radius",
                    "opticalPower",
                    "thickness",
                    "semiDiameter",
                    "conic",
                  ] as const) {
                    if (
                      data.has(key) &&
                      Number(data.get(key)) !== editNumber(row[key])
                    )
                      patch[key] = Number(data.get(key));
                  }
                  for (const key of ["glass", "catalog"] as const)
                    if (data.has(key) && data.get(key) !== row[key])
                      patch[key] = data.get(key);
                  const variable = data.getAll("variable").join(",");
                  if (variable !== row.variable) patch.variable = variable;
                  const stop = data.has("stop");
                  if (stop !== row.isStop) patch.stop = stop;
                  if (Object.keys(patch).length)
                    await s.edit("렌즈 면 계산 중", () =>
                      api.patchSurface(m.id, row.index, patch),
                    );
                  setChanged(false);
                }}
              >
                <fieldset disabled={!!s.busy}>
                  {row.type === "ThinLens" ? (
                    <Numeric
                      title="광학 파워"
                      name="opticalPower"
                      value={row.opticalPower ?? 0}
                      unit={`1/${u}`}
                    />
                  ) : (
                    <Numeric
                      title="곡률 반경"
                      name="radius"
                      value={row.radius}
                      unit={u}
                    />
                  )}
                  <Numeric
                    title="다음 면까지 두께"
                    name="thickness"
                    value={row.thickness}
                    unit={u}
                  />
                  <Numeric
                    title="반구경"
                    name="semiDiameter"
                    value={row.semiDiameter}
                    min={0.000001}
                    unit={u}
                  />
                  <GlassPicker
                    glass={row.glass}
                    catalog={row.catalog}
                    onChange={() => setChanged(true)}
                  />
                  <details className="st-more">
                    <summary>
                      추가 면 설정 <ChevronDown size={13} />
                    </summary>

                    {row.conic != null && (
                      <Numeric
                        title="코닉 상수"
                        name="conic"
                        value={row.conic}
                      />
                    )}
                    <div className="st-field">
                      <span>AI 최적화 변수</span>
                      <div className="st-vars">
                        {["R", "T", "SD", "K"].map((token) => (
                          <label key={token}>
                            <input
                              type="checkbox"
                              name="variable"
                              value={token}
                              defaultChecked={row.variable
                                .split(",")
                                .includes(token)}
                              disabled={token === "K" && row.conic == null}
                            />
                            {token}
                          </label>
                        ))}
                      </div>
                    </div>
                    <label className="st-check">
                      <input
                        type="checkbox"
                        name="stop"
                        defaultChecked={row.isStop}
                      />
                      조리개 면 (STOP)
                    </label>
                    <button
                      className="st-text-btn danger"
                      type="button"
                      onClick={async () => {
                        if (
                          window.confirm(
                            `${surfaceName(row, total)}을 삭제할까요?`,
                          ) &&
                          (await s.edit("면 삭제 중", () =>
                            api.deleteSurface(m.id, row.index),
                          ))
                        )
                          select(Math.max(1, row.index - 1));
                      }}
                    >
                      <Trash2 size={13} />이 면 삭제
                    </button>
                  </details>
                  <button
                    type="submit"
                    className="st-btn st-apply"
                    disabled={!changed}
                  >
                    <Check />
                    변경 적용
                  </button>
                </fieldset>
              </form>
            ) : (
              <p className="st-secondary">
                물체면과 상면은 광학계의 경계입니다. 렌즈 면을 선택하면 처방을
                편집할 수 있습니다.
              </p>
            )}
          </>
        ) : (
          <form
            key={s.revision}
            onSubmit={async (e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const list = (v: string) =>
                String(f.get(v))
                  .split(",")
                  .map((x) => (x.trim() === "" ? NaN : Number(x)));
              const wave = list("wavelengths"),
                ys = list("fieldY"),
                xs = list("fieldX");
              if (
                wave.some((x) => !Number.isFinite(x) || x <= 0) ||
                [...xs, ...ys].some((x) => !Number.isFinite(x)) ||
                xs.length !== ys.length
              ) {
                s.setError(
                  "양수 파장과 같은 개수의 유한한 X·Y 시야 좌표를 입력하세요.",
                );
                return;
              }
              const ref = Number(f.get("reference")) - 1;
              if (ref < 0 || ref >= wave.length) {
                s.setError("기준 파장 번호가 파장 목록 범위를 벗어났습니다.");
                return;
              }
              const readNumber = (name: string, original: number | null) =>
                Number(f.get(name)) === editNumber(original) && original != null
                  ? original
                  : Number(f.get(name));
              const patch = {
                apertureValue: readNumber("aperture", sys.aperture.value),
                focusShift: readNumber("focus", sys.focus.focusShift),
                fieldValue: readNumber("field", sys.field.value),
                fieldXValues: xs,
                fieldYValues: ys,
                fieldWeights: ys.map(
                  (_, i) => sys.field.fields[i]?.weight ?? 1,
                ),
                wavelengthValues: wave,
                wavelengthWeights: wave.map(
                  (_, i) => sys.wavelengths.weights[i] ?? 1,
                ),
                wavelengthReferenceIndex: ref,
              };
              await s.edit("광학계 계산 중", () =>
                api.patchSystem(m.id, patch),
              );
              setChanged(false);
            }}
            onChange={() => setChanged(true)}
          >
            <fieldset disabled={!!s.busy}>
              <div className="st-subtitle">
                <Aperture size={15} /> System definition
              </div>
              <Numeric
                title={`조리개 · ${sys.aperture.key.join(" / ")}`}
                name="aperture"
                min={0.000001}
                value={sys.aperture.value}
                unit={sys.aperture.key[1] === "epd" ? u : ""}
              />
              <Numeric
                title="최대 시야"
                name="field"
                value={sys.field.value}
                unit={fieldUnit(sys.field.key, u)}
              />
              <Numeric
                title="초점 이동"
                name="focus"
                value={sys.focus.focusShift}
                unit={u}
              />
              {(["x", "y"] as const).map((axis) => (
                <label className="st-field" key={axis}>
                  <span>
                    시야 {axis.toUpperCase()} ·{" "}
                    {sys.field.isRelative
                      ? "상대값"
                      : fieldUnit(sys.field.key, u)}
                  </span>
                  <input
                    required
                    name={axis === "x" ? "fieldX" : "fieldY"}
                    defaultValue={sys.field.fields
                      .map((f) => f[axis] ?? 0)
                      .join(", ")}
                  />
                </label>
              ))}
              <label className="st-field">
                <span>파장 목록 (nm)</span>
                <input
                  required
                  name="wavelengths"
                  defaultValue={sys.wavelengths.values.join(", ")}
                />
              </label>
              <Numeric
                name="reference"
                title="기준 파장 번호"
                value={sys.wavelengths.reference + 1}
                min={1}
              />
              <button
                type="submit"
                className="st-btn st-apply"
                disabled={!changed}
              >
                <Check />
                변경 적용
              </button>
            </fieldset>
          </form>
        )}
      </div>
      <div className="st-inspector-end">
        <Crosshair size={14} />
        <span>
          단위 <b>{u}</b>
        </span>
        <ArrowDownUp size={13} />
        <span>순차 광선 추적</span>
      </div>
    </aside>
  );
}
