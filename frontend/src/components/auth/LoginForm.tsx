"use client";
import { mustChangePassword } from "@/lib/api/me";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useState, type FormEvent } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";

export function LoginForm() {
  const t = useTranslations();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setTouched(true);
    if (!email || !password) return;
    setBusy(true);
    setError(null);
    try {
      // CSRF-токен клиент получает сам (GET /auth/csrf) перед отправкой.
      const res = await apiFetch<{ user?: unknown; mfa_required?: boolean; mfa_enrolled?: boolean }>("/auth/login", { method: "POST", body: { email: email.trim().toLowerCase(), password } });
      // Порядок шагов задаёт backend: временный пароль меняется первым, затем привязка или проверка второго фактора.
      // Адрес здесь — только удобство: каждую страницу сервер проверяет заново по GET /auth/me.
      router.replace(mustChangePassword(res?.user) ? "/login/change-password" : res?.mfa_required === false ? "/dashboard" : res?.mfa_enrolled === false ? "/setup-2fa" : "/login/2fa");
      router.refresh();
    } catch (err) {
      const kind = err instanceof ApiError ? err.kind : "unknown";
      // Причина отказа не уточняется: нельзя подсказывать, существует ли логин.
      setError(kind === "rate_limited" ? t("auth.login.locked") : kind === "network" ? t("states.error.network") : kind === "unavailable" ? t("states.error.unavailable") : t("auth.login.invalid"));
      setPassword("");
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <Input label={t("auth.login.email")} name="email" type="email" autoComplete="username" autoCapitalize="none" value={email} onChange={(e) => setEmail(e.target.value)} error={touched && !email ? t("auth.required") : undefined} />
      <Input label={t("auth.login.password")} name="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} error={touched && !password ? t("auth.required") : undefined} />
      {error ? <p role="alert" data-testid="form-error" className="text-sm text-danger">{error}</p> : null}
      <Button type="submit" busy={busy} block>{t("auth.login.submit")}</Button>
    </form>
  );
}
