"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Select";
import { formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { CommandError, Loaded, PageTitle } from "./common";
import { useAppLocale } from "./money/shared";

export interface NotificationRow {
  id: string; kind: string; severity: "INFO" | "WARNING" | "CRITICAL"; params: Record<string, string | number>;
  object_type: string; object_id: string; created_at: string; read_at: string | null;
}

/** Событие окна: список изменился — колокольчик в шапке перечитывает счётчик. */
export const NOTIFICATIONS_CHANGED = "notifications-changed";

// Сервер присылает только код события и номер объекта — без сумм и остатков. Текст берётся из словаря роли:
// разделы событий директора в словарь других ролей не попадают, поэтому ключ сначала проверяется.
const SECTIONS = ["notif.kind", "adjNotif", "notifCeo.kind"] as const;
const LINKS: Record<string, (id: string) => string> = {
  payment_request: (id) => `/requests/${id}`,
  adjustment: (id) => `/adjustments/${id}`,
  transfer: (id) => `/transfers/${id}`,
};
const TONE = { INFO: "info", WARNING: "warning", CRITICAL: "danger" } as const;

/** P-900 «Уведомления»: пользователь видит только свои; чужие и закрытые уведомления сервер не отдаёт. */
export function NotificationsScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const [onlyUnread, setOnlyUnread] = useState(false);
  const { state, reload } = useResource<{ results: NotificationRow[] }>(`/notifications?limit=100${onlyUnread ? "&unread=true" : ""}`);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; kind: string } | null>(null);

  async function command(name: string, path: string) {
    setBusy(name);
    setError(null);
    try {
      await apiFetch(path, { method: "POST", body: {}, idempotencyKey: crypto.randomUUID() });
      window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
      reload();
    } catch (err) {
      setError({ message: err instanceof Error ? err.message : "", kind: "error" });
    } finally {
      setBusy(null);
    }
  }

  function text(n: NotificationRow): string {
    for (const section of SECTIONS) {
      const key = `${section}.${n.kind}`;
      if (t.has(key)) return t(key, { number: "", ...n.params });
    }
    return t("notif.generic");
  }

  return (
    <div className="flex flex-col gap-4" data-testid="notifications-screen">
      <PageTitle aside={<Button variant="secondary" data-testid="notif-read-all" busy={busy === "all"} onClick={() => command("all", "/notifications/read-all")}>{t("notif.markAll")}</Button>}>{t("notif.title")}</PageTitle>
      <div className="max-w-xs">
        <Select label={t("notif.show")} name="only_unread" value={onlyUnread ? "1" : ""} options={[{ value: "", label: t("notif.all") }, { value: "1", label: t("notif.onlyUnread") }]} onChange={(e) => setOnlyUnread(e.target.value === "1")} />
      </div>
      <CommandError error={error} />
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p data-testid="notif-empty" className="text-sm text-text-secondary">{t("notif.empty")}</p> : (
          <ul data-testid="notif-list" data-count={data.results.length} className="flex flex-col gap-2">
            {data.results.map((n) => {
              const href = LINKS[n.object_type]?.(n.object_id);
              return (
                <li key={n.id} data-testid={`notif-${n.kind}`} data-read={n.read_at ? "1" : "0"} className={`flex flex-wrap items-center justify-between gap-3 rounded-md border border-border p-3 ${n.read_at ? "bg-surface" : "bg-accent-subtle"}`}>
                  <div className="min-w-0">
                    <p className="text-sm text-text">
                      {n.read_at ? null : <span className="mr-2"><Badge tone={TONE[n.severity] ?? "info"}>{t("notif.unread")}</Badge></span>}
                      {text(n)}
                    </p>
                    <p className="num text-xs text-text-secondary">{formatDateTime(n.created_at, locale)}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    {href && n.object_id ? <Link className="text-sm text-accent underline" data-testid="notif-open" href={href}>{t("notif.open")}</Link> : null}
                    {n.read_at ? null : <Button variant="ghost" data-testid="notif-read" busy={busy === n.id} onClick={() => command(n.id, `/notifications/${n.id}/read`)}>{t("notif.markRead")}</Button>}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Loaded>
    </div>
  );
}
