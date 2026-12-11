"use client";
import { useLocale, useTranslations } from "next-intl";
import { useMemo, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { DataList } from "@/components/data/DataList";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import type { Column } from "@/components/ui/Table";

// Фактический ответ GET /auth/sessions: {results: [{id, ip, user_agent, created_at, last_seen_at, mfa_passed_at, current}]}.
interface SessionRow { id: string; user_agent?: string; ip?: string | null; last_seen_at?: string; current?: boolean }

/** P-006: свои активные сессии с завершением. Завершается только чужая для этого браузера сессия; текущая — кнопкой «Выйти». */
export function SessionsList() {
  const t = useTranslations();
  const locale = useLocale();
  const [reload, setReload] = useState(0);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const columns = useMemo<Column<SessionRow>[]>(() => {
    async function revoke(id: string) {
      setBusyId(id);
      setError(null);
      try {
        await apiFetch(`/auth/sessions/${encodeURIComponent(id)}/terminate`, { method: "POST" });
        setReload((n) => n + 1);
      } catch (err) {
        const kind = err instanceof ApiError ? err.kind : "unknown";
        setError(kind === "step_up_required" ? t("account.sessions.needCode") : kind === "network" ? t("states.error.network") : t("account.sessions.failed"));
      } finally {
        setBusyId(null);
      }
    }
    const when = new Intl.DateTimeFormat(locale === "tg" ? "tg-TJ" : locale === "en" ? "en-GB" : "ru-RU", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Dushanbe" });
    return [
      { key: "device", header: t("account.sessions.device"), cell: (r) => <span>{r.user_agent || "—"} {r.current ? <Badge tone="info">{t("account.sessions.current")}</Badge> : null}</span> },
      { key: "ip", header: t("account.sessions.ip"), cell: (r) => <span className="num">{r.ip || "—"}</span> },
      { key: "seen", header: t("account.sessions.lastSeen"), cell: (r) => (r.last_seen_at && !Number.isNaN(Date.parse(r.last_seen_at)) ? when.format(new Date(r.last_seen_at)) : "—") },
      { key: "action", header: t("account.sessions.action"), cell: (r) => (r.current ? null : <Button variant="secondary" busy={busyId === r.id} onClick={() => void revoke(r.id)} data-testid={`revoke-${r.id}`}>{t("account.sessions.revoke")}</Button>) },
    ];
  }, [t, locale, busyId]);

  return (
    <div className="flex flex-col gap-3">
      {error ? <p role="alert" data-testid="sessions-error" className="text-sm text-danger">{error}</p> : null}
      <DataList<SessionRow> path="/auth/sessions" caption={t("account.sessions.title")} columns={columns} rowKey={(r) => r.id} reloadToken={reload} />
    </div>
  );
}
