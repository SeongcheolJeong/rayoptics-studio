import { useEffect, useId, useRef, useState } from "react";
import { BookOpen, Check, Search, X } from "lucide-react";
import { studioRequest } from "../lib/studio";
import "./glass-picker.css";

type CatalogGlass = {
  glass: string;
  catalog: string;
  nd: number | null;
  vd: number | null;
};
type GlassSearch = {
  catalogs: string[];
  results: CatalogGlass[];
  total: number;
};
type Props = { glass: string; catalog: string; onChange: () => void };

export function GlassPicker({ glass, catalog, onChange }: Props) {
  const [material, setMaterial] = useState(glass);
  const [source, setSource] = useState(catalog);
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="st-glass-editor">
      <div className="st-glass-line">
        <label htmlFor={`${id}-material`}>매질</label>
        <button type="button" onClick={() => setOpen(true)}>
          <BookOpen size={13} /> 카탈로그 찾기
        </button>
      </div>
      <input
        id={`${id}-material`}
        name="glass"
        value={material}
        onChange={(e) => {
          setMaterial(e.target.value);
          onChange();
        }}
        required
      />
      <label className="st-glass-source">
        <span>유리 카탈로그</span>
        <input
          name="catalog"
          value={source}
          placeholder="카탈로그명"
          onChange={(e) => {
            setSource(e.target.value);
            onChange();
          }}
        />
      </label>
      {open && (
        <CatalogDialog
          currentGlass={material}
          currentCatalog={source}
          close={() => setOpen(false)}
          choose={(item) => {
            setMaterial(item.glass);
            setSource(item.catalog);
            onChange();
            setOpen(false);
          }}
        />
      )}
    </div>
  );
}

function CatalogDialog({
  currentGlass,
  currentCatalog,
  close,
  choose,
}: {
  currentGlass: string;
  currentCatalog: string;
  close: () => void;
  choose: (item: CatalogGlass) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const title = useId();
  const [catalog, setCatalog] = useState("Schott");
  const [catalogs, setCatalogs] = useState(["Schott"]);
  const [query, setQuery] = useState("");
  const [data, setData] = useState<GlassSearch | null>(null);
  const [issue, setIssue] = useState("");
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setIssue("");
    const timer = window.setTimeout(
      async () => {
        try {
          const params = new URLSearchParams({
            catalog,
            q: query,
            limit: "24",
          });
          const response = await studioRequest<GlassSearch>(
            `/api/studio/glass?${params}`,
            { signal: controller.signal },
          );
          if (!controller.signal.aborted) {
            setData(response);
            setCatalogs(response.catalogs);
          }
        } catch (error) {
          if (!controller.signal.aborted)
            setIssue(
              error instanceof Error
                ? error.message
                : "카탈로그를 열 수 없습니다.",
            );
        }
      },
      query ? 120 : 0,
    );
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [catalog, query]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={title}
      className="st-glass-picker"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      onChange={(e) => e.stopPropagation()}
    >
      <header>
        <h2 id={title}>유리 카탈로그</h2>
        <button type="button" aria-label="카탈로그 닫기" onClick={close}>
          <X size={17} />
        </button>
      </header>
      <div className="st-glass-filters">
        <select
          aria-label="제조사"
          value={catalog}
          onChange={(e) => setCatalog(e.target.value)}
        >
          {catalogs.map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
        <label>
          <Search size={15} />
          <input
            autoFocus
            aria-label="유리 이름 검색"
            placeholder="유리 이름 검색"
            value={query}
            maxLength={64}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.preventDefault();
            }}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
      </div>
      <div className="st-glass-results" aria-busy={!data && !issue}>
        <div className="st-glass-cols" aria-hidden="true">
          <span>유리</span>
          <span>
            n<sub>d</sub>
          </span>
          <span>
            V<sub>d</sub>
          </span>
        </div>
        <div className="st-glass-list">
          {data?.results.map((item) => (
            <button
              type="button"
              key={item.glass}
              onClick={() => choose(item)}
              aria-label={`${item.catalog} ${item.glass} 선택`}
            >
              <strong>
                {item.glass}
                {item.glass.toLowerCase() === currentGlass.toLowerCase() &&
                  item.catalog.toLowerCase() ===
                    currentCatalog.toLowerCase() && <Check size={13} />}
              </strong>
              <span>{item.nd?.toFixed(5) ?? "—"}</span>
              <span>{item.vd?.toFixed(2) ?? "—"}</span>
            </button>
          ))}
          {(!data || !data.results.length) && (
            <p role="status">
              {issue ||
                (data ? "일치하는 유리가 없습니다." : "카탈로그를 읽는 중…")}
            </p>
          )}
        </div>
      </div>
      <footer>
        {data
          ? `${data.total.toLocaleString()}개 중 ${data.results.length}개 표시`
          : ""}
        <span>opticalglass</span>
      </footer>
    </dialog>
  );
}
