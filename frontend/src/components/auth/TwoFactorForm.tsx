"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState, type FormEvent } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";

export function TwoFactorForm() {
  const t = useTranslations();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!/^\d{6}$/.test(code)) {
      setError(t("auth.twoFactor.invalid"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await apiFetch("/auth/2fa/verify", { method: "POST", body: { code } });
      // Полная загрузка: серверная оболочка строится заново уже с ролью пользователя.
      window.location.assign("/dashboard");
    } catch (err) {
      const kind = err instanceof ApiError ? err.kind : "unknown";
      if (kind === "unauthenticated") {
        window.location.assign("/login");
        return;
      }
      if (err instanceof ApiError && err.code === "mfa_not_enrolled") {
        window.location.assign("/setup-2fa");
        return;
      }
      setError(kind === "rate_limited" ? t("auth.login.locked") : kind === "network" ? t("states.error.network") : kind === "unavailable" ? t("states.error.unavailable") : t("auth.twoFactor.invalid"));
      setCode("");
      setBusy(false);
    }
  }

  async function back() {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      // Незавершённая сессия могла уже истечь.
    }
    window.location.assign("/login");
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <Input label={t("auth.twoFactor.code")} name="code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} numeric value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} hint={t("auth.twoFactor.hint")} />
      {error ? <p role="alert" data-testid="form-error" className="text-sm text-danger">{error}</p> : null}
      <Button type="submit" busy={busy} block>{t("auth.twoFactor.submit")}</Button>
      <Link href="/login/2fa/recovery" className="text-center text-sm text-accent underline">{t("auth.recovery.link")}</Link>
      <Button variant="ghost" onClick={back} block>{t("auth.twoFactor.back")}</Button>
    </form>
  );
}
