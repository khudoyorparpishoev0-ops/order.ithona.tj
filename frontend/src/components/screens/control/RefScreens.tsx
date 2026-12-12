"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { CommandForm } from "@/components/data/CommandForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import { Table } from "@/components/ui/Table";
import { formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { CommandError, Loaded, PageTitle } from "../common";
import { useAppLocale } from "../money/shared";

interface Category { id: string; code: string; name: string; kind: string; budget_item: string; is_capital_asset: boolean; is_active: boolean; sort_order: number }
interface Rule { doc_type: string; requirement: string; payment_form: string; min_amount: string | null; max_amount: string | null }

/** P-045 «Печатная форма заявки»: документ формирует сервер по правам роли; страница только показывает его. */
export function RequestPrint({ id }: { id: string }) {
  const t = useTranslations();
  const src = `/api/v1/payment-requests/${encodeURIComponent(id)}/print`;
  return (
    <div className="flex flex-col gap-3" data-testid="request-print-screen">
      <PageTitle aside={<a className="rounded-md border border-border-strong px-3 py-2 text-sm text-text" href={src} target="_blank" rel="noopener noreferrer">{t("req.printOpen")}</a>}>{t("req.print")}</PageTitle>
      <iframe title={t("req.print")} src={src} data-testid="request-print-frame" className="h-[70vh] w-full rounded-md border border-border bg-white" />
      <p className="text-sm"><Link className="text-accent underline" href={`/requests/${id}`}>{t("req.backToCard")}</Link></p>
    </div>
  );
}

/** P-050 «Обязательные документы»: матрица по категории расхода. Чтение — директор и бухгалтер; правила задаёт директор. */
export function DocumentRequirementsScreen() {
  const t = useTranslations();
  const cats = useResource<{ results: Category[] }>("/expense-categories");
  const [id, setId] = useState("");
  const rules = useResource<{ rules: Rule[] }>(id ? `/expense-categories/${encodeURIComponent(id)}/required-documents` : null);
  return (
    <div className="flex flex-col gap-4" data-testid="doc-requirements-screen">
      <PageTitle>{t("docReq.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("docReq.hint")}</p>
      <Loaded state={cats.state} reload={cats.reload}>
        {(data) => (
          <div className="max-w-md"><Select label={t("req.category")} name="category" value={id} options={[{ value: "", label: t("req.notSelected") }, ...data.results.map((c) => ({ value: c.id, label: c.name }))]} onChange={(e) => setId(e.target.value)} /></div>
        )}
      </Loaded>
      {id ? (
        <Card title={t("docReq.rules")}>
          <Loaded state={rules.state} reload={rules.reload}>
            {(data) => data.rules.length === 0 ? <p className="text-sm text-text-secondary" data-testid="doc-rules-empty">{t("docReq.empty")}</p> : (
              <div data-testid="doc-rules" data-count={data.rules.length}>
                <Table
                  caption={t("docReq.rules")} rows={data.rules} rowKey={(r) => `${r.doc_type}|${r.payment_form}`}
                  columns={[
                    { key: "t", header: t("req.doc.type"), cell: (r) => (t.has(`req.doc.types.${r.doc_type}`) ? t(`req.doc.types.${r.doc_type}`) : r.doc_type) },
                    { key: "r", header: t("docReq.requirement"), cell: (r) => (t.has(`docReq.requirements.${r.requirement}`) ? t(`docReq.requirements.${r.requirement}`) : r.requirement) },
                    { key: "p", header: t("docReq.paymentForm"), cell: (r) => (t.has(`docReq.forms.${r.payment_form}`) ? t(`docReq.forms.${r.payment_form}`) : r.payment_form) },
                    { key: "min", header: t("docReq.from"), numeric: true, cell: (r) => (r.min_amount ? <Money value={r.min_amount} currency="TJS" /> : "—") },
                    { key: "max", header: t("docReq.to"), numeric: true, cell: (r) => (r.max_amount ? <Money value={r.max_amount} currency="TJS" /> : "—") },
                  ]}
                />
              </div>
            )}
          </Loaded>
        </Card>
      ) : null}
    </div>
  );
}

/** P-110 «Категории расходов» (директор): перечень, переименование не меняет кода; отключённая категория не предлагается в заявках. */
export function ExpenseCategoriesScreen() {
  const t = useTranslations();
  const [v, setV] = useState(0);
  const { state, reload } = useResource<{ results: Category[] }>(`/expense-categories?v=${v}`);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; kind: string } | null>(null);
  async function toggle(c: Category) {
    setBusy(c.id);
    setError(null);
    try {
      await apiFetch(`/expense-categories/${encodeURIComponent(c.id)}`, { method: "PATCH", body: { is_active: !c.is_active } });
      setV((n) => n + 1);
    } catch (err) {
      const e = err as { message?: string; kind?: string };
      setError({ message: e.message ?? "", kind: e.kind ?? "unknown" });
    } finally {
      setBusy(null);
    }
  }
  return (
    <div className="flex flex-col gap-4" data-testid="expense-categories-screen">
      <PageTitle>{t("refCeo.categoriesTitle")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("refCeo.categoriesHint")}</p>
      <CommandError error={error} />
      <Loaded state={state} reload={reload}>
        {(data) => (
          <div data-testid="categories-list" data-count={data.results.length}>
            <Table
              caption={t("refCeo.categoriesTitle")} rows={data.results} rowKey={(c) => c.id}
              columns={[
                { key: "c", header: t("refCeo.code"), cell: (c) => <span className="num">{c.code}</span> },
                { key: "n", header: t("refCeo.name"), cell: (c) => c.name },
                { key: "k", header: t("refCeo.kind"), cell: (c) => (t.has(`refCeo.kinds.${c.kind}`) ? t(`refCeo.kinds.${c.kind}`) : c.kind) },
                { key: "b", header: t("reqBudget.budgetItem"), cell: (c) => (c.budget_item && t.has(`reqBudget.items.${c.budget_item}`) ? t(`reqBudget.items.${c.budget_item}`) : "—") },
                { key: "a", header: t("refCeo.state"), cell: (c) => <span data-testid={`cat-state-${c.code}`} data-active={c.is_active ? "true" : "false"}><Badge tone={c.is_active ? "success" : "neutral"}>{t(c.is_active ? "refCeo.active" : "refCeo.inactive")}</Badge></span> },
                { key: "x", header: "", cell: (c) => <Button variant="ghost" data-testid={`cat-toggle-${c.code}`} busy={busy === c.id} onClick={() => void toggle(c)}>{t(c.is_active ? "refCeo.deactivate" : "refCeo.activate")}</Button> },
              ]}
            />
          </div>
        )}
      </Loaded>
    </div>
  );
}

interface Attempt { id: string; user: string | null; email: string; stage: string; success: boolean; reason: string; ip: string | null; user_agent: string; created_at: string }

/** P-187 «События безопасности» (директор): журнал входов компании — успешные и неуспешные попытки. */
export function SecurityEventsScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const { state, reload } = useResource<{ results: Attempt[] }>("/security/login-attempts");
  const [onlyFailed, setOnlyFailed] = useState(false);
  return (
    <div className="flex flex-col gap-4" data-testid="security-events-screen">
      <PageTitle>{t("refCeo.securityTitle")}</PageTitle>
      <div className="max-w-xs"><Select label={t("refCeo.show")} name="only_failed" value={onlyFailed ? "1" : ""} options={[{ value: "", label: t("refCeo.allAttempts") }, { value: "1", label: t("refCeo.failedOnly") }]} onChange={(e) => setOnlyFailed(e.target.value === "1")} /></div>
      <Loaded state={state} reload={reload}>
        {(data) => {
          const rows = onlyFailed ? data.results.filter((a) => !a.success) : data.results;
          return rows.length === 0 ? <p className="text-sm text-text-secondary">{t("refCeo.noAttempts")}</p> : (
            <div data-testid="login-attempts" data-count={rows.length}>
              <Table
                caption={t("refCeo.securityTitle")} rows={rows} rowKey={(a) => a.id}
                columns={[
                  { key: "d", header: t("refCeo.when"), cell: (a) => formatDateTime(a.created_at, locale) },
                  { key: "e", header: t("refCeo.account"), cell: (a) => a.email },
                  { key: "s", header: t("refCeo.stage"), cell: (a) => (t.has(`refCeo.stages.${a.stage}`) ? t(`refCeo.stages.${a.stage}`) : a.stage) },
                  { key: "r", header: t("refCeo.result"), cell: (a) => <Badge tone={a.success ? "success" : "danger"}>{t(a.success ? "refCeo.success" : "refCeo.failure")}</Badge> },
                  { key: "why", header: t("refCeo.reason"), cell: (a) => a.reason || "—" },
                  { key: "ip", header: "IP", cell: (a) => <span className="num">{a.ip ?? "—"}</span> },
                ]}
              />
            </div>
          );
        }}
      </Loaded>
    </div>
  );
}

const SETTINGS_LINKS = [["/settings/company", "refCeo.links.company"], ["/settings/finance", "refCeo.links.finance"], ["/settings/users", "refCeo.links.users"], ["/settings/expense-categories", "refCeo.links.categories"], ["/settings/document-requirements", "refCeo.links.documents"], ["/fx/rates", "refCeo.links.rates"], ["/periods", "refCeo.links.periods"], ["/audit/security", "refCeo.links.security"], ["/audit", "refCeo.links.audit"], ["/settings/currencies", "refCeo.links.currencies"], ["/settings/backups", "refCeo.links.backups"], ["/ledger/accounts", "refCeo.links.ledgerAccounts"]] as const;

/** P-180 «Настройки» (директор): оглавление разделов настроек, которые уже работают. */
export function SettingsIndexScreen() {
  const t = useTranslations();
  return (
    <div className="flex flex-col gap-4" data-testid="settings-index-screen">
      <PageTitle>{t("refCeo.settingsTitle")}</PageTitle>
      <ul className="grid gap-3 sm:grid-cols-2">
        {SETTINGS_LINKS.map(([href, key]) => (
          <li key={href}><Link href={href} data-testid={`settings-link-${href}`} className="block rounded-md border border-border p-3 text-sm text-text hover:border-border-strong">{t(key)}</Link></li>
        ))}
      </ul>
    </div>
  );
}

interface Company { cash_day_close_time?: string | null; transfer_confirm_hours?: number | null; accountable_report_days?: number | null; budget_warn_threshold_pct?: string | number | null }
const COMPANY_FIELDS = ["cash_day_close_time", "transfer_confirm_hours", "accountable_report_days", "budget_warn_threshold_pct"] as const;

/** P-181 «Компания» (директор): общие сроки и пороги. Изменение требует свежего второго фактора и пишется в аудит. */
export function CompanySettingsScreen() {
  const t = useTranslations();
  const [v, setV] = useState(0);
  const { state, reload } = useResource<Company>(`/settings/company?v=${v}`);
  return (
    <div className="flex flex-col gap-4" data-testid="company-settings-screen">
      <PageTitle>{t("refCeo.companyTitle")}</PageTitle>
      <Loaded state={state} reload={reload}>
        {(c) => (
          <>
            <Card>
              <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2" data-testid="company-settings">
                {COMPANY_FIELDS.map((f) => (
                  <div key={f} className="contents"><dt className="text-text-secondary">{t(`refCeo.company.${f}`)}</dt><dd className="num" data-testid={`company-${f}`} data-value={String(c[f] ?? "")}>{c[f] === null || c[f] === undefined || c[f] === "" ? t("refCeo.notSet") : String(c[f])}</dd></div>
                ))}
              </dl>
            </Card>
            <CommandForm
              key={v} testId="company-settings-form" title={t("refCeo.companyEdit")} submitLabel={t("refCeo.save")} successText={t("refCeo.saved")}
              fields={COMPANY_FIELDS.map((f) => ({ name: f, label: t(`refCeo.company.${f}`), initial: c[f] === null || c[f] === undefined ? "" : String(c[f]) }))}
              submit={(val) => apiFetch("/settings/company", { method: "PATCH", body: Object.fromEntries(COMPANY_FIELDS.filter((f) => String(val[f] ?? "") !== String(c[f] ?? "") && String(val[f] ?? "") !== "").map((f) => [f, f === "cash_day_close_time" || f === "budget_warn_threshold_pct" ? String(val[f]) : Number.parseInt(String(val[f]), 10)])) })}
              onDone={() => setV((n) => n + 1)}
            />
          </>
        )}
      </Loaded>
    </div>
  );
}
