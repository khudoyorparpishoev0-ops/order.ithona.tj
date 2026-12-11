"use client";
import { useTranslations } from "next-intl";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { ApiError } from "@/lib/api/client";
import { ServerForm } from "@/components/data/ServerForm";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { parseAmountInput, toCents } from "@/lib/money";

export interface Field {
  name: string;
  label: string;
  type?: "text" | "amount" | "date" | "checkbox" | "select" | "file";
  /** Для суммы: ноль допустим (например, фактический остаток); по умолчанию сумма должна быть больше нуля. */
  allowZero?: boolean;
  options?: readonly { value: string; label: string }[];
  required?: boolean;
  initial?: string | boolean;
  hint?: string;
}
export type Values = Record<string, string | boolean>;

function initialOf(fields: readonly Field[]): Values {
  return Object.fromEntries(fields.map((f) => [f.name, f.initial ?? (f.type === "checkbox" ? false : "")]));
}

/**
 * Форма команды над объектом: поля описаны данными, суммы проверяются и нормализуются в строку Decimal до отправки,
 * один ключ идемпотентности на форму, ошибки полей и формы — от сервера. Отказ сервера передаётся в onError
 * (например, чтобы показать предупреждение о бюджете и запросить явное разрешение).
 */
export function CommandForm({ title, testId, submitLabel, successText, fields, submit, onDone, onError, onChange, children }: {
  title?: string;
  testId: string;
  submitLabel: string;
  successText?: string;
  fields: readonly Field[];
  submit: (values: Values, idempotencyKey: string, file: File | null) => Promise<unknown>;
  onDone?: (result: unknown) => void;
  onError?: (err: ApiError) => void;
  /** Изменение поля (например, чтобы подгрузить зависимый список). */
  onChange?: (name: string, value: string | boolean) => void;
  children?: ReactNode;
}) {
  const t = useTranslations();
  const [values, setValues] = useState<Values>(() => initialOf(fields));
  const [local, setLocal] = useState<Record<string, string>>({});
  const file = useRef<File | null>(null);
  const send = useCallback(
    async (key: string) => {
      const out: Values = {};
      for (const f of fields) {
        const v = values[f.name] ?? (f.type === "checkbox" ? false : "");
        out[f.name] = f.type === "amount" && typeof v === "string" && v.trim() ? parseAmountInput(v) ?? "" : typeof v === "string" ? v.trim() : v;
      }
      try {
        return await submit(out, key, file.current);
      } catch (err) {
        if (err instanceof ApiError) onError?.(err);
        throw err;
      }
    },
    [fields, values, submit, onError],
  );
  const done = useCallback(
    (result: unknown) => {
      setValues(initialOf(fields));
      file.current = null;
      onDone?.(result);
    },
    [fields, onDone],
  );
  const form = useServerForm(send, done);
  function onSubmit() {
    const errors: Record<string, string> = {};
    for (const f of fields) {
      const v = values[f.name];
      if (f.type === "file") {
        if (f.required && !file.current) errors[f.name] = t("auth.required");
      } else if (f.type === "amount") {
        const raw = typeof v === "string" ? v.trim() : "";
        const parsed = raw ? parseAmountInput(raw) : null;
        if (raw ? parsed === null || (f.allowZero ? toCents(parsed) < 0n : toCents(parsed) <= 0n) : f.required) errors[f.name] = t("form.amountInvalid");
      } else if (f.required && f.type !== "checkbox" && !(typeof v === "string" && v.trim())) errors[f.name] = t("auth.required");
    }
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  const set = (name: string, v: string | boolean) => {
    setValues((s) => ({ ...s, [name]: v }));
    onChange?.(name, v);
  };
  const body = (
    <ServerForm state={form} onSubmit={onSubmit} submitLabel={submitLabel} successText={successText} testId={testId}>
      {fields.map((f) => {
        const error = local[f.name] ?? form.fieldErrors[f.name];
        if (f.type === "checkbox")
          return (
            <label key={f.name} className="flex items-start gap-2 text-sm text-text">
              <input type="checkbox" name={f.name} className="mt-1" checked={values[f.name] === true} onChange={(e) => set(f.name, e.target.checked)} />
              <span>{f.label}</span>
            </label>
          );
        if (f.type === "select")
          return (
            <div key={f.name}>
              <Select label={f.label} name={f.name} value={String(values[f.name] ?? "")} options={f.options ?? []} onChange={(e) => set(f.name, e.target.value)} />
              {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
            </div>
          );
        if (f.type === "file")
          return <Input key={f.name} label={f.label} name={f.name} type="file" accept=".pdf,.jpg,.jpeg,.png,.xlsx,.docx" hint={f.hint} error={error} onChange={(e) => { file.current = e.target.files?.[0] ?? null; }} />;
        return <Input key={f.name} label={f.label} name={f.name} type={f.type === "date" ? "date" : "text"} inputMode={f.type === "amount" ? "decimal" : undefined} numeric={f.type === "amount"} hint={f.hint} value={String(values[f.name] ?? "")} error={error} onChange={(e) => set(f.name, e.target.value)} />;
      })}
      {children}
    </ServerForm>
  );
  return title ? <Card title={title}>{body}</Card> : body;
}
