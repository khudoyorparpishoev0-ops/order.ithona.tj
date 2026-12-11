"use client";
import QRCode from "qrcode";
import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { ErrorState, Skeleton } from "@/components/ui/States";

type Step = { name: "loading" } | { name: "failed" } | { name: "scan"; secret: string; qr: string } | { name: "codes"; codes: string[] };

/** P-003: привязка 2FA. Шаги: QR-код и ключ → проверка кода → резервные коды (показываются один раз). */
export function SetupTwoFactor({ next = "/dashboard" }: { next?: string }) {
  const t = useTranslations();
  const [step, setStep] = useState<Step>({ name: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let alive = true;
    setStep({ name: "loading" });
    apiFetch<{ secret?: unknown; otpauth_uri?: unknown }>("/auth/2fa/setup", { method: "POST" })
      .then(async (res) => {
        if (typeof res?.secret !== "string" || typeof res.otpauth_uri !== "string") throw new Error("bad response");
        // QR строится в браузере: секрет не уходит ни в какие сторонние сервисы.
        const qr = await QRCode.toDataURL(res.otpauth_uri, { margin: 1, width: 208 });
        if (alive) setStep({ name: "scan", secret: res.secret, qr });
      })
      .catch((err) => {
        if (err instanceof ApiError && err.kind === "unauthenticated") window.location.assign("/login");
        else if (err instanceof ApiError && err.code === "mfa_already_enrolled") window.location.assign("/login/2fa");
        else if (alive) setStep({ name: "failed" });
      });
    return () => {
      alive = false;
    };
  }, [attempt]);

  async function confirm(e: FormEvent) {
    e.preventDefault();
    if (!/^\d{6}$/.test(code)) {
      setError(t("auth.twoFactor.invalid"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await apiFetch<{ recovery_codes?: unknown }>("/auth/2fa/confirm", { method: "POST", body: { code } });
      const codes = Array.isArray(res?.recovery_codes) ? res.recovery_codes.filter((c): c is string => typeof c === "string") : [];
      setStep({ name: "codes", codes });
    } catch (err) {
      const kind = err instanceof ApiError ? err.kind : "unknown";
      setError(kind === "rate_limited" ? t("auth.login.locked") : kind === "network" ? t("states.error.network") : t("auth.twoFactor.invalid"));
      setCode("");
    } finally {
      setBusy(false);
    }
  }

  if (step.name === "loading") return <Skeleton lines={4} label={t("states.loading")} />;
  if (step.name === "failed") return <ErrorState title={t("states.error.title")} action={<Button variant="secondary" onClick={() => setAttempt((n) => n + 1)}>{t("states.error.retry")}</Button>} />;
  if (step.name === "scan") {
    return (
      <form onSubmit={confirm} noValidate className="flex flex-col gap-4" data-testid="setup-2fa-scan">
        <p className="text-sm text-text-secondary">{t("auth.setup.scan")}</p>
        {/* eslint-disable-next-line @next/next/no-img-element -- data: URL, оптимизатор изображений не нужен */}
        <img src={step.qr} alt={t("auth.setup.qrAlt")} width={208} height={208} className="self-center rounded-md border border-border bg-white p-2" />
        <div>
          <p className="text-sm font-medium text-text">{t("auth.setup.secret")}</p>
          <p data-testid="setup-secret" className="num break-all rounded-md bg-surface-sunken p-2 text-sm text-text">{step.secret}</p>
        </div>
        <Input label={t("auth.twoFactor.code")} name="code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} numeric value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} hint={t("auth.twoFactor.hint")} />
        {error ? <p role="alert" data-testid="form-error" className="text-sm text-danger">{error}</p> : null}
        <Button type="submit" busy={busy} block>{t("auth.twoFactor.submit")}</Button>
      </form>
    );
  }
  return (
    <div className="flex flex-col gap-4" data-testid="setup-2fa-codes">
      <p className="text-sm text-text">{t("auth.setup.codesText")}</p>
      <ul className="num grid grid-cols-2 gap-2 rounded-md bg-surface-sunken p-3 text-sm text-text" data-testid="recovery-codes">
        {step.codes.map((c) => <li key={c}>{c}</li>)}
      </ul>
      <label className="flex items-start gap-2 text-sm text-text">
        <input type="checkbox" className="mt-1" checked={saved} onChange={(e) => setSaved(e.target.checked)} />
        <span>{t("auth.setup.saved")}</span>
      </label>
      <Button disabled={!saved} block onClick={() => window.location.assign(next)}>{t("auth.setup.continue")}</Button>
    </div>
  );
}
