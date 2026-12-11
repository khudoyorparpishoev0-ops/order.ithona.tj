"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState, type FormEvent } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";

/** Вход по одноразовому резервному коду, когда устройство с приложением-аутентификатором недоступно. */
export function RecoveryCodeForm() {
  const t = useTranslations();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const value = code.trim().toLowerCase();
    if (value.length < 8) {
      setError(t("auth.recovery.invalid"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await apiFetch("/auth/2fa/verify", { method: "POST", body: { recovery_code: value } });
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
      setError(kind === "rate_limited" ? t("auth.login.locked") : kind === "network" ? t("states.error.network") : kind === "unavailable" ? t("states.error.unavailable") : t("auth.recovery.invalid"));
      setCode("");
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <Input label={t("auth.recovery.code")} name="recovery_code" autoComplete="off" autoCapitalize="none" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value)} hint={t("auth.recovery.hint")} />
      {error ? <p role="alert" data-testid="form-error" className="text-sm text-danger">{error}</p> : null}
      <Button type="submit" busy={busy} block>{t("auth.twoFactor.submit")}</Button>
      <Link href="/login/2fa" className="text-center text-sm text-accent underline">{t("auth.recovery.back")}</Link>
    </form>
  );
}
