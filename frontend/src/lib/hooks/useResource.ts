"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";

export type Resource<T> = { phase: "loading" } | { phase: "error"; error: ApiError | null } | { phase: "ready"; data: T };

/** Чтение одного ресурса с состояниями «загрузка / ошибка / готово» и перечитыванием по требованию. */
export function useResource<T>(path: string | null) {
  const [state, setState] = useState<Resource<T>>({ phase: "loading" });
  const [tick, setTick] = useState(0);
  // refreshing: показанные данные устарели, идёт перечитывание (данные остаются на экране, но действовать по ним нельзя).
  const [refreshing, setRefreshing] = useState(false);
  useEffect(() => {
    if (!path) return;
    const ctrl = new AbortController();
    setState((s) => (s.phase === "ready" ? s : { phase: "loading" }));
    setRefreshing(true);
    apiFetch<T>(path, { signal: ctrl.signal }).then(
      (data) => { setState({ phase: "ready", data }); setRefreshing(false); },
      (err) => {
        if (!ctrl.signal.aborted) { setState({ phase: "error", error: err instanceof ApiError ? err : null }); setRefreshing(false); }
      },
    );
    return () => ctrl.abort();
  }, [path, tick]);
  const reload = useCallback(() => setTick((n) => n + 1), []);
  return { state, reload, refreshing };
}

/**
 * Команда над объектом (кнопка в строке или карточке): блокировка повторного нажатия, один ключ идемпотентности
 * на попытку, текст отказа сервера. Свежий второй фактор запрашивает сам API-клиент.
 */
export function useCommand(onDone?: () => void) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; kind: string } | null>(null);
  // Синхронная защита от второго нажатия: состояние busy применяется только при следующей отрисовке.
  const inFlight = useRef(false);
  const run = useCallback(
    async (name: string, path: string, body?: unknown): Promise<boolean> => {
      if (inFlight.current) return false;
      inFlight.current = true;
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
        inFlight.current = false;
        setBusy(null);
      }
    },
    [onDone],
  );
  return { busy, error, run };
}
