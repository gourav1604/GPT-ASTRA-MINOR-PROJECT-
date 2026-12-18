import { useCallback, useEffect, useState } from "react";
import { apiResponse } from "./client";

interface Result<T> {
  path: string;
  data: T;
  count: number;
}

// A new filter or source must never render rows from the preceding request.
// Delay each poll until the last one has finished and pause in background tabs.
export function useResource<T>(path: string | null, pollMs = 0) {
  const [result, setResult] = useState<Result<T>>();
  const [failure, setFailure] = useState({ path: "", detail: "" });
  const [generation, setGeneration] = useState(0);
  const reload = useCallback(() => setGeneration(value => value + 1), []);

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let timer: number;
    let pending = false;
    const load = async () => {
      if (pending) return;
      pending = true;
      setFailure({ path: "", detail: "" });
      try {
        const response = await apiResponse(path, { signal: controller.signal });
        const data: T = await response.json();
        const count = Number(response.headers.get("X-Total-Count") ?? (Array.isArray(data) ? data.length : 0));
        if (!controller.signal.aborted) setResult({ path, data, count });
      } catch (err) {
        if (!controller.signal.aborted) setFailure({ path, detail: err instanceof Error ? err.message : "Could not refresh." });
      } finally {
        pending = false;
        if (!controller.signal.aborted && pollMs && !document.hidden) timer = window.setTimeout(load, pollMs);
      }
    };
    const resumed = () => {
      window.clearTimeout(timer);
      if (!document.hidden) void load();
    };
    if (pollMs) document.addEventListener("visibilitychange", resumed);
    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", resumed);
    };
  }, [path, pollMs, generation]);

  const current = result?.path === path ? result : undefined;
  return {
    data: current?.data,
    count: current?.count ?? 0,
    error: failure.path === path ? failure.detail : "",
    reload,
  };
}
