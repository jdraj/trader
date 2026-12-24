import { useCallback, useEffect, useRef, useState } from "react";

export async function api<T = any>(path: string, method = "GET", body?: unknown, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api/${path}`, {
      method, signal,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new Error("Trader isn't running. Start it again, then reload this page.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(data?.error ?? `Something went wrong (${res.status}).`);
  return data;
}

/** Runs `load` now, whenever `key` changes, and every `every` ms while the tab is visible. */
export function usePolled<T>(load: (signal: AbortSignal) => Promise<T>, key: string, every = 0) {
  const [state, set] = useState<{ key: string; data?: T; error?: string }>({ key });
  const fn = useRef(load);
  fn.current = load;
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    const stop = new AbortController();
    let timer: number | undefined;
    const run = async () => {
      if (!document.hidden) {
        try {
          const data = await fn.current(stop.signal);
          if (!stop.signal.aborted) set({ key, data });
        } catch (e) {
          if (!stop.signal.aborted) set((s) => ({ key, data: s.key === key ? s.data : undefined, error: (e as Error).message }));
        }
      }
      if (every && !stop.signal.aborted) timer = window.setTimeout(run, every);
    };
    run();
    return () => { stop.abort(); clearTimeout(timer); };
  }, [key, every, turn]);
  const reload = useCallback(() => setTurn((t) => t + 1), []);
  const fresh = state.key === key;
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, reload };
}
