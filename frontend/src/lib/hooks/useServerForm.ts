"use client";
import { useCallback, useRef, useState } from "react";
import { ApiError, newIdempotencyKey } from "@/lib/api/client";

export type FormErrorKind = "network" | "unavailable" | "rate_limited" | "forbidden" | "conflict" | "invalid" | "unknown";

export interface ServerFormState {
  busy: boolean;
  done: boolean;
  /** Ошибки полей, как их вернул сервер: имя поля → сообщение. */
  fieldErrors: Record<string, string>;
  /** Ошибка формы целиком: вид (для локализованного текста) и текст сервера, если он есть. */
  formError: { kind: FormErrorKind; message: string; requestId: string | null } | null;
}

export function formErrorKind(err: unknown): FormErrorKind {
  if (!(err instanceof ApiError)) return "unknown";
  switch (err.kind) {
    case "network": return "network";
    case "unavailable": return "unavailable";
    case "rate_limited": return "rate_limited";
    case "forbidden": case "step_up_required": return "forbidden";
    case "conflict": return "conflict";
    case "validation": case "business_rule": case "unauthenticated": case "invalid_code": case "invalid_credentials": return "invalid";
    default: return "unknown";
  }
}

/** Разбор ответа сервера в состояние формы. Чистая функция — покрыта unit-тестами. */
export function toFormState(err: unknown): Pick<ServerFormState, "fieldErrors" | "formError"> {
  const kind = formErrorKind(err);
  if (!(err instanceof ApiError)) return { fieldErrors: {}, formError: { kind, message: "", requestId: null } };
  const fieldErrors = err.fieldErrors();
  const general = err.details.filter((d) => !d.field).map((d) => d.message).join(" ");
  const hasFields = Object.keys(fieldErrors).length > 0;
  // Если сервер указал конкретные поля, общий текст не дублируется.
  const message = general || (hasFields ? "" : err.message);
  return { fieldErrors, formError: hasFields && !general ? null : { kind, message, requestId: err.requestId } };
}

/**
 * Общая логика формы: блокировка повторной отправки, один ключ идемпотентности на форму
 * (повтор после сбоя сети не создаёт вторую операцию), ошибки полей с сервера.
 */
export function useServerForm<T>(submit: (idempotencyKey: string) => Promise<T>, onSuccess?: (result: T) => void) {
  const key = useRef<string | null>(null);
  const [state, setState] = useState<ServerFormState>({ busy: false, done: false, fieldErrors: {}, formError: null });
  const run = useCallback(async () => {
    key.current ??= newIdempotencyKey();
    setState({ busy: true, done: false, fieldErrors: {}, formError: null });
    try {
      const result = await submit(key.current);
      key.current = null;
      setState({ busy: false, done: true, fieldErrors: {}, formError: null });
      onSuccess?.(result);
    } catch (err) {
      // После отказа сервера по существу (не сети) следующая попытка — новая операция.
      if (err instanceof ApiError && err.kind !== "network" && err.kind !== "unavailable") key.current = null;
      setState({ busy: false, done: false, ...toFormState(err) });
    }
  }, [submit, onSuccess]);
  const clearField = useCallback((name: string) => setState((s) => (name in s.fieldErrors ? { ...s, fieldErrors: Object.fromEntries(Object.entries(s.fieldErrors).filter(([k]) => k !== name)) } : s)), []);
  return { ...state, run, clearField };
}
