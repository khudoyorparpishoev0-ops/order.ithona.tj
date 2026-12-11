"use client";
import { useTranslations } from "next-intl";
import { useCallback, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { ServerForm } from "@/components/data/ServerForm";
import { Input } from "@/components/ui/Input";
import { useServerForm } from "@/lib/hooks/useServerForm";

export const MIN_PASSWORD_LENGTH = 12;

/** P-004: смена пароля. Требования проверяет сервер; клиент лишь подсказывает до отправки. */
export function ChangePasswordForm({ next }: { next?: string } = {}) {
  const t = useTranslations();
  const [current, setCurrent] = useState("");
  const [fresh, setFresh] = useState("");
  const [repeat, setRepeat] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const submit = useCallback(() => apiFetch<void>("/auth/change-password", { method: "POST", body: { current_password: current, new_password: fresh } }), [current, fresh]);
  const reset = useCallback(() => {
    setCurrent("");
    setFresh("");
    setRepeat("");
    // Смена временного пароля: дальше — второй фактор; страницу выбирает сервер по состоянию сессии.
    if (next) window.location.assign(next);
  }, [next]);
  const form = useServerForm(submit, reset);

  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!current) errors.current_password = t("auth.required");
    if (fresh.length < MIN_PASSWORD_LENGTH) errors.new_password = t("account.password.tooShort", { min: MIN_PASSWORD_LENGTH });
    if (repeat !== fresh) errors.repeat = t("account.password.mismatch");
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  // Backend: неверный текущий пароль — 401 invalid_credentials; слабый новый пароль — ошибка проверки без имени поля.
  const err = (name: string) => local[name] ?? form.fieldErrors[name];

  return (
    <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("account.password.submit")} successText={t("account.password.done")} testId="change-password-form">
      <Input label={t("account.password.current")} name="current_password" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} error={err("current_password")} />
      <Input label={t("account.password.new")} name="new_password" type="password" autoComplete="new-password" value={fresh} onChange={(e) => setFresh(e.target.value)} error={err("new_password")} hint={t("account.password.rules", { min: MIN_PASSWORD_LENGTH })} />
      <Input label={t("account.password.repeat")} name="repeat" type="password" autoComplete="new-password" value={repeat} onChange={(e) => setRepeat(e.target.value)} error={err("repeat")} />
    </ServerForm>
  );
}
