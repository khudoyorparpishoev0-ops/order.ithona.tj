"use client";
import { useTranslations } from "next-intl";
import { useCallback, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { ServerForm } from "@/components/data/ServerForm";
import { Input } from "@/components/ui/Input";
import { useServerForm } from "@/lib/hooks/useServerForm";

export const MIN_PASSWORD_LENGTH = 12;

/** P-004: смена пароля. Требования проверяет сервер; клиент лишь подсказывает до отправки. */
export function ChangePasswordForm() {
  const t = useTranslations();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const submit = useCallback(() => apiFetch<void>("/auth/password/change", { method: "POST", body: { current_password: current, new_password: next } }), [current, next]);
  const reset = useCallback(() => {
    setCurrent("");
    setNext("");
    setRepeat("");
  }, []);
  const form = useServerForm(submit, reset);

  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!current) errors.current_password = t("auth.required");
    if (next.length < MIN_PASSWORD_LENGTH) errors.new_password = t("account.password.tooShort", { min: MIN_PASSWORD_LENGTH });
    if (repeat !== next) errors.repeat = t("account.password.mismatch");
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  const err = (name: string) => local[name] ?? form.fieldErrors[name];

  return (
    <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("account.password.submit")} successText={t("account.password.done")} testId="change-password-form">
      <Input label={t("account.password.current")} name="current_password" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} error={err("current_password")} />
      <Input label={t("account.password.new")} name="new_password" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} error={err("new_password")} hint={t("account.password.rules", { min: MIN_PASSWORD_LENGTH })} />
      <Input label={t("account.password.repeat")} name="repeat" type="password" autoComplete="new-password" value={repeat} onChange={(e) => setRepeat(e.target.value)} error={err("repeat")} />
    </ServerForm>
  );
}
