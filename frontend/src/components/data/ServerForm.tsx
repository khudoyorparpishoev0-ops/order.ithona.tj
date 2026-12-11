"use client";
import { useTranslations } from "next-intl";
import type { FormEvent, ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import type { ServerFormState } from "@/lib/hooks/useServerForm";

/** Общая форма: кнопка отправки с блокировкой, ошибка формы, сообщение об успехе. Поля передаются детьми. */
export function ServerForm({ state, onSubmit, submitLabel, successText, children, testId = "server-form" }: {
  state: ServerFormState;
  onSubmit: () => void;
  submitLabel: string;
  successText?: string;
  children: ReactNode;
  testId?: string;
}) {
  const t = useTranslations("form");
  function submit(e: FormEvent) {
    e.preventDefault();
    if (!state.busy) onSubmit();
  }
  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4" data-testid={testId}>
      {children}
      {state.formError ? (
        <div role="alert" data-testid="form-error" className="rounded-md border border-danger bg-danger-bg p-3 text-sm text-text">
          <p>{state.formError.message || t(`error.${state.formError.kind}`)}</p>
          {state.formError.requestId ? <p className="num mt-1 text-xs text-text-secondary">{state.formError.requestId}</p> : null}
        </div>
      ) : null}
      {state.done && successText ? <p role="status" data-testid="form-success" className="text-sm text-success">{successText}</p> : null}
      <div><Button type="submit" busy={state.busy}>{submitLabel}</Button></div>
    </form>
  );
}
