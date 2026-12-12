"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import { Table } from "@/components/ui/Table";
import { formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { Loaded, PageTitle } from "../common";
import { useAppLocale } from "../money/shared";

// Разделы директора на API чтения AGENT-01 и AGENT-03. Для остальных ролей сервер отвечает 404, страницы и раздел
// словаря не существуют. Все экраны только читают: команд, меняющих данные, здесь нет.
const enc = encodeURIComponent;
const PAGE = 50;

interface AuditEvent { id: string; seq: number; created_at: string; actor_id: string | null; actor_role: string; action: string; object_type: string; object_id: string; data: unknown; ip: string | null }
interface Integrity { ok: boolean; checked: number; broken_seq: number | null; checked_at: string }

/** P-186 «Журнал аудита»: кто, что, когда, откуда; проверка хеш-цепочки пересчётом на сервере. Секреты сервер скрывает. */
export function AuditScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const [draft, setDraft] = useState({ action: "", object_type: "", date_from: "", date_to: "" });
  const [filter, setFilter] = useState(draft);
  const [offset, setOffset] = useState(0);
  const [openId, setOpenId] = useState<string | null>(null);
  const [verify, setVerify] = useState(0);
  const query = Object.entries(filter).filter(([, v]) => v !== "").map(([k, v]) => `&${k}=${enc(v)}`).join("");
  const { state, reload } = useResource<{ count: number; results: AuditEvent[] }>(`/audit/events?limit=${PAGE}&offset=${offset}${query}`);
  const integrity = useResource<Integrity>(verify ? `/audit/integrity?v=${verify}` : null);
  return (
    <div className="flex flex-col gap-4" data-testid="audit-screen">
      <PageTitle>{t("audit.title")}</PageTitle>
      <Card title={t("audit.integrityTitle")}>
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="secondary" data-testid="audit-verify" onClick={() => setVerify((n) => n + 1)}>{t("audit.verify")}</Button>
          {verify ? (
            <Loaded state={integrity.state} reload={integrity.reload}>
              {(r) => (
                <p role="status" data-testid="audit-integrity" data-ok={r.ok ? "1" : "0"} className={`text-sm ${r.ok ? "text-text" : "text-danger"}`}>
                  {r.ok ? t("audit.intact", { count: r.checked }) : t("audit.broken", { seq: r.broken_seq ?? 0 })} · {formatDateTime(r.checked_at, locale)}
                </p>
              )}
            </Loaded>
          ) : <p className="text-sm text-text-secondary">{t("audit.integrityHint")}</p>}
        </div>
      </Card>
      <Card>
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); setOffset(0); setFilter(draft); }}>
          <div className="w-56"><Input label={t("audit.action")} name="action" maxLength={80} value={draft.action} onChange={(e) => setDraft({ ...draft, action: e.target.value.trim() })} hint={t("audit.actionHint")} /></div>
          <div className="w-48"><Input label={t("audit.object")} name="object_type" maxLength={60} value={draft.object_type} onChange={(e) => setDraft({ ...draft, object_type: e.target.value.trim() })} /></div>
          <div className="w-44"><Input label={t("audit.from")} name="date_from" type="date" value={draft.date_from} onChange={(e) => setDraft({ ...draft, date_from: e.target.value })} /></div>
          <div className="w-44"><Input label={t("audit.to")} name="date_to" type="date" value={draft.date_to} onChange={(e) => setDraft({ ...draft, date_to: e.target.value })} /></div>
          <Button type="submit" variant="secondary" data-testid="audit-apply">{t("audit.apply")}</Button>
        </form>
      </Card>
      <Loaded state={state} reload={reload}>
        {(data) => (
          <>
            <p className="text-sm text-text-secondary" data-testid="audit-count" data-count={data.count}>{t("audit.total", { count: data.count })}</p>
            {data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="audit-empty">{t("audit.empty")}</p> : (
              <div data-testid="audit-rows" data-count={data.results.length}>
                <Table
                  caption={t("audit.title")} rows={data.results} rowKey={(e) => e.id}
                  columns={[
                    { key: "s", header: "№", numeric: true, cell: (e) => e.seq },
                    { key: "w", header: t("audit.when"), cell: (e) => formatDateTime(e.created_at, locale) },
                    { key: "r", header: t("audit.who"), cell: (e) => (e.actor_id ? <Link className="text-accent underline" href={`/settings/users/${e.actor_id}`}>{t.has(`shell.role.${e.actor_role}`) ? t(`shell.role.${e.actor_role}`) : e.actor_role || "—"}</Link> : t("audit.system")) },
                    { key: "a", header: t("audit.action"), cell: (e) => <span data-testid="audit-action" data-action={e.action}>{e.action}</span> },
                    { key: "o", header: t("audit.object"), cell: (e) => (e.object_type ? `${e.object_type} ${e.object_id}` : "—") },
                    { key: "i", header: t("audit.ip"), cell: (e) => e.ip ?? "—" },
                    { key: "d", header: t("audit.details"), cell: (e) => (
                      <div>
                        <button type="button" className="text-accent underline" aria-expanded={openId === e.id} data-testid={`audit-details-${e.seq}`} onClick={() => setOpenId(openId === e.id ? null : e.id)}>{openId === e.id ? t("audit.hide") : t("audit.show")}</button>
                        {openId === e.id ? <pre className="mt-1 max-w-md overflow-x-auto whitespace-pre-wrap break-all text-xs" data-testid="audit-data">{JSON.stringify(e.data, null, 1)}</pre> : null}
                      </div>
                    ) },
                  ]}
                />
              </div>
            )}
            <div className="flex items-center gap-3">
              <Button variant="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("audit.prev")}</Button>
              <Button variant="ghost" disabled={offset + data.results.length >= data.count} data-testid="audit-next" onClick={() => setOffset(offset + PAGE)}>{t("audit.next")}</Button>
            </div>
          </>
        )}
      </Loaded>
    </div>
  );
}

interface Attempt { id: string; email: string; stage: string; success: boolean; reason: string; ip: string | null; created_at: string }

/** История входов одного пользователя (карточка P-184): последние попытки, успешные и нет. */
export function UserLoginHistory({ userId }: { userId: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const { state, reload } = useResource<{ results: Attempt[] }>(`/users/${enc(userId)}/login-attempts`);
  return (
    <Card title={t("adminCeo.loginHistory")}>
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="user-logins-empty">{t("adminCeo.noLogins")}</p> : (
          <div data-testid="user-logins" data-count={data.results.length}>
            <Table
              caption={t("adminCeo.loginHistory")} rows={data.results} rowKey={(a) => a.id}
              columns={[
                { key: "w", header: t("adminCeo.when"), cell: (a) => formatDateTime(a.created_at, locale) },
                { key: "s", header: t("adminCeo.stage"), cell: (a) => (t.has(`refCeo.stages.${a.stage}`) ? t(`refCeo.stages.${a.stage}`) : a.stage) },
                { key: "r", header: t("adminCeo.result"), cell: (a) => <Badge tone={a.success ? "success" : "danger"}>{a.success ? t("refCeo.success") : t("refCeo.failure")}</Badge> },
                { key: "c", header: t("adminCeo.reason"), cell: (a) => a.reason || "—" },
                { key: "i", header: t("adminCeo.ip"), cell: (a) => a.ip ?? "—" },
              ]}
            />
          </div>
        )}
      </Loaded>
    </Card>
  );
}

interface Currency { code: string; name: string; is_active: boolean; is_base: boolean }

/** P-185 «Валюты»: справочник валют компании. Курсы — на странице курсов; включение валют сервер пока не предоставляет. */
export function CurrenciesScreen() {
  const t = useTranslations();
  const { state, reload } = useResource<{ results: Currency[] }>("/currencies");
  return (
    <div className="flex flex-col gap-4" data-testid="currencies-screen">
      <PageTitle aside={<Link className="rounded-md border border-border-strong px-3 py-2 text-sm text-text" href="/fx/rates">{t("adminCeo.rates")}</Link>}>{t("adminCeo.currenciesTitle")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("adminCeo.currenciesHint")}</p>
      <Loaded state={state} reload={reload}>
        {(data) => (
          <div data-testid="currency-rows" data-count={data.results.length}>
            <Table
              caption={t("adminCeo.currenciesTitle")} rows={data.results} rowKey={(c) => c.code}
              columns={[
                { key: "c", header: t("adminCeo.code"), cell: (c) => <span data-testid={`currency-${c.code}`} data-active={c.is_active ? "1" : "0"} data-base={c.is_base ? "1" : "0"}>{c.code}</span> },
                { key: "n", header: t("adminCeo.name"), cell: (c) => c.name },
                { key: "s", header: t("adminCeo.state"), cell: (c) => <span className="inline-flex gap-1"><Badge tone={c.is_active ? "success" : "neutral"}>{c.is_active ? t("adminCeo.active") : t("adminCeo.inactive")}</Badge>{c.is_base ? <Badge tone="info">{t("adminCeo.base")}</Badge> : null}</span> },
              ]}
            />
          </div>
        )}
      </Loaded>
    </div>
  );
}

interface BackupStatus {
  configured: boolean; count: number; problem?: string;
  latest: { name: string; created_at: string | null; age_hours: number | null; database: string | null; documents_count: number | null; files: { name: string; size: number }[]; verified: boolean | null; problems: string[] } | null;
}

/** P-188 «Резервные копии»: состояние последней копии по её манифесту; проверка целостности — по запросу. Пути сервера не показываются. */
export function BackupsScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const [verify, setVerify] = useState(false);
  const { state, reload } = useResource<BackupStatus>(`/backups/status${verify ? "?verify=1" : ""}`);
  return (
    <div className="flex flex-col gap-4" data-testid="backups-screen">
      <PageTitle>{t("adminCeo.backupsTitle")}</PageTitle>
      <Loaded state={state} reload={reload}>
        {(s) => (
          <Card>
            <div data-testid="backup-state" data-configured={s.configured ? "1" : "0"} data-count={s.count} className="flex flex-col gap-3 text-sm">
              {!s.configured ? <p role="alert" className="text-danger" data-testid="backup-not-configured">{t("adminCeo.backupNotConfigured")}</p>
                : s.problem ? <p role="alert" className="text-danger">{t("adminCeo.backupUnavailable")}</p>
                : s.latest === null ? <p role="alert" className="text-danger" data-testid="backup-none">{t("adminCeo.backupNone")}</p> : (
                  <>
                    <dl className="grid gap-x-6 gap-y-2 md:grid-cols-2">
                      <div><dt className="text-text-secondary">{t("adminCeo.backupLatest")}</dt><dd data-testid="backup-latest">{s.latest.name}</dd></div>
                      <div><dt className="text-text-secondary">{t("adminCeo.backupCreated")}</dt><dd>{s.latest.created_at ? formatDateTime(s.latest.created_at, locale) : "—"}</dd></div>
                      <div><dt className="text-text-secondary">{t("adminCeo.backupAge")}</dt><dd data-testid="backup-age" data-hours={s.latest.age_hours ?? ""}>{s.latest.age_hours === null ? "—" : t("adminCeo.hours", { count: s.latest.age_hours })}</dd></div>
                      <div><dt className="text-text-secondary">{t("adminCeo.backupCount")}</dt><dd>{s.count}</dd></div>
                      <div><dt className="text-text-secondary">{t("adminCeo.backupDocuments")}</dt><dd>{s.latest.documents_count ?? "—"}</dd></div>
                      <div><dt className="text-text-secondary">{t("adminCeo.backupVerified")}</dt><dd data-testid="backup-verified" data-verified={s.latest.verified === null ? "" : s.latest.verified ? "1" : "0"}>{s.latest.verified === null ? t("adminCeo.backupNotChecked") : s.latest.verified ? <Badge tone="success">{t("adminCeo.backupOk")}</Badge> : <Badge tone="danger">{t("adminCeo.backupBad")}</Badge>}</dd></div>
                    </dl>
                    {s.latest.problems.length ? <ul className="list-disc pl-5 text-danger" data-testid="backup-problems">{s.latest.problems.map((p) => <li key={p}>{p}</li>)}</ul> : null}
                    {s.latest.age_hours !== null && s.latest.age_hours > 24 ? <p role="alert" className="text-danger" data-testid="backup-stale">{t("adminCeo.backupStale")}</p> : null}
                  </>
                )}
              <div><Button variant="secondary" data-testid="backup-verify" onClick={() => { if (verify) reload(); else setVerify(true); }}>{t("adminCeo.backupVerify")}</Button></div>
              <p className="text-text-secondary">{t("adminCeo.backupHint")}</p>
            </div>
          </Card>
        )}
      </Loaded>
    </div>
  );
}

interface PayableTotals { currency: string; invoiced: string; paid: string; advances: string; debt: string; overdue: string; debt_not_due: string; debt_due_date_undefined: string }
interface PayableRow { supplier_id: string; supplier_name: string; totals: PayableTotals[] }

/** P-089 «Кредиторская задолженность»: по поставщикам и валютам, отдельно от займов. Суммы считает сервер. */
export function PayablesScreen() {
  const t = useTranslations();
  const [overdue, setOverdue] = useState("");
  const { state, reload } = useResource<{ results: PayableRow[] }>(`/payables${overdue ? "?overdue=true" : ""}`);
  return (
    <div className="flex flex-col gap-4" data-testid="payables-screen">
      <PageTitle>{t("payables.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("payables.hint")}</p>
      <div className="max-w-xs"><Select label={t("payables.show")} name="overdue" value={overdue} options={[{ value: "", label: t("payables.all") }, { value: "1", label: t("payables.overdueOnly") }]} onChange={(e) => setOverdue(e.target.value)} /></div>
      <Loaded state={state} reload={reload}>
        {(data) => {
          const rows = data.results.flatMap((r) => r.totals.map((x) => ({ ...x, supplier_id: r.supplier_id, supplier_name: r.supplier_name })));
          return rows.length === 0 ? <p className="text-sm text-text-secondary" data-testid="payables-empty">{t("payables.empty")}</p> : (
            <div data-testid="payables-rows" data-count={rows.length}>
              <Table
                caption={t("payables.title")} rows={rows} rowKey={(r) => `${r.supplier_id}|${r.currency}`}
                columns={[
                  { key: "s", header: t("payables.supplier"), cell: (r) => <Link className="text-accent underline" href={`/suppliers/${r.supplier_id}`}>{r.supplier_name || "—"}</Link> },
                  { key: "i", header: t("payables.invoiced"), numeric: true, cell: (r) => <Money value={r.invoiced} currency={r.currency} /> },
                  { key: "p", header: t("payables.paid"), numeric: true, cell: (r) => <Money value={r.paid} currency={r.currency} /> },
                  { key: "a", header: t("payables.advances"), numeric: true, cell: (r) => <Money value={r.advances} currency={r.currency} /> },
                  { key: "d", header: t("payables.debt"), numeric: true, cell: (r) => <span data-testid="payable-debt" data-value={r.debt}><Money value={r.debt} currency={r.currency} /></span> },
                  { key: "o", header: t("payables.overdue"), numeric: true, cell: (r) => <Money value={r.overdue} currency={r.currency} /> },
                  { key: "u", header: t("payables.noDueDate"), numeric: true, cell: (r) => <Money value={r.debt_due_date_undefined} currency={r.currency} /> },
                ]}
              />
            </div>
          );
        }}
      </Loaded>
    </div>
  );
}
