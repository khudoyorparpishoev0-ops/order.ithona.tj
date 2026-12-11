"use client";
import { useTranslations } from "next-intl";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, apiFetch, setStepUpHandler } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";

/**
 * Повторное подтверждение кодом 2FA. Подключается один раз в оболочке: API-клиент сам открывает диалог,
 * когда сервер отвечает «требуется свежий 2FA», и после подтверждения повторяет исходный запрос.
 */
export function StepUpDialog() {
  const t = useTranslations();
  const ref = useRef<HTMLDialogElement>(null);
  const resolver = useRef<((ok: boolean) => void) | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setStepUpHandler(
      () =>
        new Promise<boolean>((resolve) => {
          resolver.current?.(false);
          resolver.current = resolve;
          setCode("");
          setError(null);
          setBusy(false);
          ref.current?.showModal();
        }),
    );
    return () => setStepUpHandler(null);
  }, []);

  function finish(ok: boolean) {
    ref.current?.close();
    resolver.current?.(ok);
    resolver.current = null;
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!/^\d{6}$/.test(code)) {
      setError(t("auth.twoFactor.invalid"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await apiFetch("/auth/2fa/step-up", { method: "POST", body: { code }, noStepUp: true });
      finish(true);
    } catch (err) {
      const kind = err instanceof ApiError ? err.kind : "unknown";
      if (kind === "unauthenticated") {
        window.location.assign("/login");
        return;
      }
      setError(kind === "rate_limited" ? t("auth.login.locked") : kind === "network" ? t("states.error.network") : t("auth.twoFactor.invalid"));
      setCode("");
      setBusy(false);
    }
  }

  return (
    <dialog ref={ref} data-testid="step-up-dialog" aria-labelledby="step-up-title" onCancel={(e) => { e.preventDefault(); finish(false); }} className="w-[min(24rem,calc(100vw-2rem))] rounded-lg border border-border bg-surface p-5 text-text backdrop:bg-black/40">
      <form onSubmit={submit} noValidate className="flex flex-col gap-4">
        <h2 id="step-up-title" className="text-lg font-semibold">{t("auth.stepUp.title")}</h2>
        <p className="text-sm text-text-secondary">{t("auth.stepUp.text")}</p>
        <Input label={t("auth.twoFactor.code")} name="step-up-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} numeric value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
        {error ? <p role="alert" data-testid="step-up-error" className="text-sm text-danger">{error}</p> : null}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => finish(false)}>{t("form.cancel")}</Button>
          <Button type="submit" busy={busy}>{t("auth.twoFactor.submit")}</Button>
        </div>
      </form>
    </dialog>
  );
}
