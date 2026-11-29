import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { DEFAULT_THERMAL_SETTINGS, readThermalSettings, type ThermalSettings } from "./thermal";
import type { ExampleFile, LayoutPayload, ModelResponse } from "./types";

export async function studioRequest<T>(
  url: string,
  init?: RequestInit,
): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) throw new Error(await responseError(res));
  return res.json() as Promise<T>;
}
export async function responseError(res: Response) {
  const body = await res.text();
  try {
    const detail = JSON.parse(body).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((item) => item.msg).join(", ");
  } catch {
    /* Handle unavailable or starting servers. */
  }
  return body.slice(0, 220) || `HTTP ${res.status}`;
}
export const postJson = (data: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});
export const format = (value: number | null | undefined, digits = 2) =>
  value == null || !Number.isFinite(value)
    ? "—"
    : value.toLocaleString("en-US", {
        maximumFractionDigits: digits,
        minimumFractionDigits: digits,
      });
export const fieldUnit = (key: string[], length: string) =>
  key[1] === "angle" ? "°" : key[1] === "height" ? length : "";
export type Project = { name: string; path: string; savedAt: string };
export type Task = (
  label: string,
  work: () => Promise<void>,
) => Promise<boolean>;
type Bookmark = { id: string; draft?: string; name: string };
const bookmarkKey = "rayoptics.studio.last-model.v1";

function readBookmark(storage: Storage): Bookmark | null {
  try {
    const value = JSON.parse(storage.getItem(bookmarkKey) || "null");
    return typeof value?.id === "string" && typeof value?.name === "string"
      ? value
      : null;
  } catch {
    return null;
  }
}

export function useStudio() {
  const [doc, setDoc] = useState<ModelResponse | null>(null);
  const [name, setName] = useState("");
  const [thermal, setThermal] = useState<ThermalSettings>(DEFAULT_THERMAL_SETTINGS);
  const [examples, setExamples] = useState<ExampleFile[]>([]);
  const [version, setVersion] = useState("");
  const [layout, setLayout] = useState<LayoutPayload | null>(null);
  const [first, setFirst] = useState<Record<string, number | null>>({});
  const [busy, setBusy] = useState("엔진 연결 중");
  const [error, setError] = useState("");
  const [draftSaved, setDraftSaved] = useState(false);
  const [revision, setRevision] = useState(0);
  const lock = useRef(false);
  const run: Task = useCallback(async (label, work) => {
    if (lock.current) return false;
    lock.current = true;
    setError("");
    setBusy(label);
    try {
      await work();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      lock.current = false;
      setBusy("");
    }
  }, []);
  const accept = useCallback(
    async (response: ModelResponse, alias?: string) => {
      const title = alias || response.model.name || "Untitled lens";
      const id = response.model.id;
      setDoc(response);
      const savedThermal = readThermalSettings(response.workbench?.thermal, response.model.system.temperatureC);
      setThermal(savedThermal);
      setName(title);
      setLayout(null);
      setFirst({});
      setDraftSaved(false);
      setRevision((n) => n + 1);
      const previous = readBookmark(sessionStorage);
      const bookmark: Bookmark = {
        id,
        name: title,
        draft: previous?.id === id ? previous.draft : undefined,
      };
      const saved = await Promise.allSettled([
        api.layout(id),
        api.firstOrder(id),
        api.autosaveDraft(id, { ...response.workbench, studioName: title, thermal: savedThermal }),
      ]);
      const [geometry, paraxial, draft] = saved;
      if (geometry.status === "fulfilled") setLayout(geometry.value);
      if (paraxial.status === "fulfilled") setFirst(paraxial.value.values);
      if (draft.status === "fulfilled") {
        bookmark.draft = draft.value.path;
        setDraftSaved(true);
      }
      sessionStorage.setItem(bookmarkKey, JSON.stringify(bookmark));
      if (draft.status === "fulfilled")
        localStorage.setItem(bookmarkKey, JSON.stringify(bookmark));
      const messages = [
        ...response.errors,
        ...saved.flatMap((x) =>
          x.status === "rejected" ? [String(x.reason)] : [],
        ),
      ];
      if (messages.length) throw new Error(messages.join(" · "));
    },
    [],
  );
  const connect = useCallback(
    () =>
      run("엔진 연결 중", async () => {
        const [health, files] = await Promise.all([
          api.health(),
          api.examples(),
        ]);
        setVersion(health.rayoptics);
        setExamples(files.examples);
        const tab = readBookmark(sessionStorage);
        const last = tab || readBookmark(localStorage);
        let restored: ModelResponse | null = null;
        if (tab) {
          try {
            restored = await api.getModel(tab.id);
          } catch {
            /* A server restart expires in-memory sessions. */
          }
        }
        if (!restored && last?.draft) {
          try {
            restored = await api.restoreDraft(last.draft);
          } catch {
            /* The draft may have expired from the local archive. */
          }
        }
        if (restored) {
          const savedName = restored.workbench?.studioName;
          return accept(restored, typeof savedName === "string" && savedName.trim() ? savedName : last?.name);
        }
        const triplet = files.examples.find((item) =>
          item.path.endsWith("/Sasian Triplet.roa"),
        );
        await accept(
          triplet ? await api.openModel(triplet.path) : await api.newModel(),
        );
      }),
    [run, accept],
  );
  useEffect(() => {
    void connect();
  }, [connect]);
  const change = (
    label: string,
    work: () => Promise<ModelResponse>,
    alias?: string,
  ) => run(label, async () => accept(await work(), alias));
  const edit = (label: string, work: () => Promise<ModelResponse>) =>
    change(label, work, name);
  const saveThermal = (next: ThermalSettings) => run("온도 조건 저장 중", async () => {
    if (!doc) throw new Error("열린 렌즈가 없습니다.");
    const result = await studioRequest<{thermal: ThermalSettings; draft: {path: string}}>(
      `/api/models/${doc.model.id}/studio/thermal-settings`,
      { ...postJson(next), method: "PATCH" },
    );
    setThermal(result.thermal);
    setDoc(current => current && ({ ...current, workbench: { ...current.workbench, thermal: result.thermal } }));
    setDraftSaved(true);
    const bookmark: Bookmark = {id: doc.model.id, name, draft: result.draft.path};
    sessionStorage.setItem(bookmarkKey, JSON.stringify(bookmark));
    localStorage.setItem(bookmarkKey, JSON.stringify(bookmark));
  });
  return {
    thermal,
    saveThermal,
    doc,
    model: doc?.model,
    layout,
    first,
    name,
    examples,
    version,
    busy,
    error,
    setError,
    draftSaved,
    revision,
    connect,
    run,
    change,
    edit,
    accept,
  };
}
export type StudioState = ReturnType<typeof useStudio>;
