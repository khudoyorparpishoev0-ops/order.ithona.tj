"use client";
import { useCallback, useEffect, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";

export type Resource<T> = { phase: "loading" } | { phase: "error"; error: ApiError | null } | { phase: "ready"; data: T };

/** Чтение одного ресурса с состояниями «загрузка / ошибка / готово» и перечитыванием по требованию. */
export function useResource<T>(path: string | null) {
  const [state, setState] = useState<Resource<T>>({ phase: "loading" });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!path) return;
    const ctrl = new AbortController();
    setState((s) => (s.phase === "ready" ? s : { phase: "loading" }));
    apiFetch<T>(path, { signal: ctrl.signal }).then(
      (data) => setState({ phase: "ready", data }),
      (err) => {
        if (!ctrl.signal.aborted) setState({ phase: "error", error: err instanceof ApiError ? err : null });
      },
    );
    return () => ctrl.abort();
  }, [path, tick]);
  const reload = useCallback(() => setTick((n) => n + 1), []);
  return { state, reload };
}

/**
 * Команда над объектом (кнопка в строке или карточке): блокировка повторного нажатия, один ключ идемпотентности
 * на попытку, текст отказа сервера. Свежий второй фактор запрашивает сам API-клиент.
 */
export function useCommand(onDone?: () => void) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; kind: string } | null>(null);
  const run = useCallback(
    async (name: string, path: string, body?: unknown): Promise<boolean> => {
      setBusy(name);
      setError(null);
      try {
        await apiFetch(path, { method: "POST", body: body ?? {}, idempotencyKey: crypto.randomUUID() });
        onDone?.();
        return true;
      } catch (err) {
        setError(err instanceof ApiError ? { message: err.message, kind: err.kind } : { message: "", kind: "unknown" });
        return false;
      } finally {
        setBusy(null);
      }
    },
    [onDone],
  );
  return { busy, error, run };
}
