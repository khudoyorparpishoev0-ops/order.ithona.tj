"use client";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";

/** Перевыпуск резервных кодов (POST /auth/2fa/recovery-codes/regenerate). Сервер требует свежий код второго фактора. */
export function RecoveryCodes() {
  const t = useTranslations();
  const [codes, setCodes] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function regenerate() {
    setBusy(true);
    setError(null);
    try {
      const res = await apiFetch<{ recovery_codes?: unknown }>("/auth/2fa/recovery-codes/regenerate", { method: "POST" });
      setCodes(Array.isArray(res?.recovery_codes) ? res.recovery_codes.filter((c): c is string => typeof c === "string") : []);
    } catch (err) {
      const kind = err instanceof ApiError ? err.kind : "unknown";
      setError(kind === "step_up_required" ? t("auth.stepUp.cancelled") : kind === "network" ? t("states.error.network") : (err instanceof ApiError && err.message) || t("form.error.unknown"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="flex flex-col gap-3" data-testid="recovery-regenerate">
      <p className="text-sm text-text-secondary">{t("account.security.regenerateText")}</p>
      <div><Button variant="secondary" busy={busy} onClick={() => void regenerate()}>{t("account.security.regenerate")}</Button></div>
      {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
      {codes ? (
        <>
          <p className="text-sm text-text">{t("auth.setup.codesText")}</p>
          <ul className="num grid grid-cols-2 gap-2 rounded-md bg-surface-sunken p-3 text-sm text-text" data-testid="recovery-codes">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
        </>
      ) : null}
    </div>
  );
}
