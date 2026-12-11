"use client";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";

export function LoginForm() {
  const t = useTranslations();
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);

  // Первый запрос нужен, чтобы backend выдал cookie csrftoken до отправки формы.
  useEffect(() => {
    apiFetch("/auth/me").catch(() => undefined);
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setTouched(true);
    if (!username || !password) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch("/auth/login", { method: "POST", body: { username, password } });
      router.replace("/login/2fa");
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
      <Input label={t("auth.login.username")} name="username" autoComplete="username" autoCapitalize="none" value={username} onChange={(e) => setUsername(e.target.value)} error={touched && !username ? t("auth.required") : undefined} />
      <Input label={t("auth.login.password")} name="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} error={touched && !password ? t("auth.required") : undefined} />
      {error ? <p role="alert" data-testid="form-error" className="text-sm text-danger">{error}</p> : null}
      <Button type="submit" busy={busy} block>{t("auth.login.submit")}</Button>
    </form>
  );
}
