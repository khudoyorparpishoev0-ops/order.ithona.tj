"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { CommandForm } from "@/components/data/CommandForm";
import { DataList } from "@/components/data/DataList";
import { ServerForm } from "@/components/data/ServerForm";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import type { Column } from "@/components/ui/Table";
import { Table } from "@/components/ui/Table";
import { formatDate, formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { isDecimalString, parseAmountInput } from "@/lib/money";
import { CommandError, Loaded, PageTitle } from "../common";
import { LIST_LIMIT, useAppLocale, useMe } from "../money/shared";

// adjustment_out (backend/apps/adjustments/api/serializers.py). Сотрудник видит только свои неконфиденциальные запросы.
interface PreviewLine { account: string; side: string; amount: string }
interface Adjustment {
  id: string; number: string; target_type: string; target_id: string; kind: string; status: string; reason: string;
  requested_by: string; requested_at: string; decided_by: string | null; decided_at: string | null;
  decision_comment: string; self_approved: boolean; posted_at: string | null;
  original_data?: Record<string, unknown>; corrected_data?: Record<string, unknown>;
  preview?: { operation_type: string; lines: PreviewLine[] }[];
}

const ADJ_TONE: Record<string, BadgeTone> = { REQUESTED: "pending", APPROVED: "pending", REJECTED: "neutral", POSTED: "success" };
const ADJ_STATUSES = ["REQUESTED", "APPROVED", "REJECTED", "POSTED"] as const;

function AdjStatus({ status }: { status: string }) {
  const t = useTranslations();
  return <span data-testid="adj-status" data-status={status}><Badge tone={ADJ_TONE[status] ?? "neutral"}>{t.has(`adj.status.${status}`) ? t(`adj.status.${status}`) : status}</Badge></span>;
}
// Подпись «сверка кассы» лежит в разделе recon: его получают только директор и кассир.
const label = (t: ReturnType<typeof useTranslations>, group: string, code: string) =>
  t.has(`adj.${group}.${code}`) ? t(`adj.${group}.${code}`) : group === "targets" && code === "cash_reconciliation" && t.has("recon.adjTarget") ? t("recon.adjTarget") : code;

/** P-058: запросы на корректировку. Проведённое не редактируется: исправление — только сторно по решению директора. */
export function AdjustmentsScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const [token, setToken] = useState(0);
  const columns = useMemo<Column<Adjustment>[]>(
    () => [
      { key: "n", header: t("adj.number"), cell: (a) => <Link className="underline num" data-testid={`adj-${a.number}`} href={`/adjustments/${a.id}`}>{a.number}</Link> },
      { key: "t", header: t("adj.target"), cell: (a) => label(t, "targets", a.target_type) },
      { key: "k", header: t("adj.kindLabel"), cell: (a) => label(t, "kinds", a.kind) },
      { key: "r", header: t("adj.reason"), cell: (a) => a.reason },
      { key: "d", header: t("adj.requestedAt"), cell: (a) => formatDateTime(a.requested_at, locale) },
      { key: "s", header: t("adj.statusLabel"), cell: (a) => <AdjStatus status={a.status} /> },
    ],
    [t, locale],
  );
  const filters = useMemo(() => [{ name: "status", label: t("adj.statusLabel"), type: "select" as const, options: ADJ_STATUSES.map((s) => ({ value: s, label: t(`adj.status.${s}`) })) }], [t]);
  return (
    <div className="flex flex-col gap-4" data-testid="adjustments-screen">
      <PageTitle>{t("adj.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("adj.hint")}</p>
      <DataList<Adjustment> path="/adjustments" caption={t("adj.title")} columns={columns} rowKey={(a) => a.id} filters={filters} pageSize={LIST_LIMIT} reloadToken={token} emptyText={t("adj.empty")} />
      {me?.isCeo ? (
        <CommandForm
          testId="adj-entry-form" title={t("adjCeo.reverseEntry")} submitLabel={t("adj.request")} successText={t("adj.requested")}
          fields={[
            { name: "target_id", label: t("adjCeo.entryId"), required: true, hint: t("adjCeo.entryIdHint") },
            { name: "reason", label: t("adj.reason"), required: true },
          ]}
          submit={(v, key) => apiFetch("/adjustments", { method: "POST", idempotencyKey: key, body: { target_type: "journal_entry", target_id: v.target_id, reason: v.reason } })}
          onDone={() => setToken((n) => n + 1)}
        />
      ) : null}
    </div>
  );
}

/** Значения «было / стало»: суммы показываются как деньги (строка Decimal), остальное — как текст. */
function DataPairs({ data, testId }: { data: Record<string, unknown> | undefined; testId: string }) {
  const t = useTranslations();
  const entries = Object.entries(data ?? {}).filter(([, v]) => v === null || ["string", "number", "boolean"].includes(typeof v));
  if (entries.length === 0) return <p className="text-sm text-text-secondary" data-testid={testId}>—</p>;
  return (
    <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm" data-testid={testId}>
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-text-secondary">{t.has(`adj.fields.${k}`) ? t(`adj.fields.${k}`) : k}</dt>
          <dd className="num" data-field={k} data-value={String(v ?? "")}>{v === null || v === "" ? "—" : isDecimalString(v) && /\.\d{2}$/.test(v) ? <Money value={v} currency="" /> : String(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

/** P-059: карточка запроса. Утверждает и отклоняет только директор; утверждение сразу проводит сторно или корректировку. */
export function AdjustmentCard({ id }: { id: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const { state, reload } = useResource<Adjustment>(`/adjustments/${encodeURIComponent(id)}`);
  return (
    <div className="flex flex-col gap-4" data-testid="adjustment-card">
      <Loaded state={state} reload={reload}>
        {(a) => (
          <>
            <PageTitle aside={<AdjStatus status={a.status} />}>{t("adj.cardTitle", { number: a.number })}</PageTitle>
            <Card>
              <dl className="grid grid-cols-2 gap-2 text-sm">
                <dt className="text-text-secondary">{t("adj.target")}</dt><dd>{label(t, "targets", a.target_type)}</dd>
                <dt className="text-text-secondary">{t("adj.kindLabel")}</dt><dd>{label(t, "kinds", a.kind)}</dd>
                <dt className="text-text-secondary">{t("adj.reason")}</dt><dd data-testid="adj-reason">{a.reason}</dd>
                <dt className="text-text-secondary">{t("adj.requestedAt")}</dt><dd>{formatDateTime(a.requested_at, locale)}</dd>
                <dt className="text-text-secondary">{t("adj.decidedAt")}</dt><dd>{a.decided_at ? formatDateTime(a.decided_at, locale) : "—"}</dd>
                <dt className="text-text-secondary">{t("adj.decisionComment")}</dt><dd>{a.decision_comment || "—"}</dd>
                <dt className="text-text-secondary">{t("adj.postedAt")}</dt><dd>{a.posted_at ? formatDateTime(a.posted_at, locale) : "—"}</dd>
              </dl>
              {a.self_approved ? <p className="mt-2 text-sm text-warning" data-testid="adj-self-approved">{t("adj.selfApproved")}</p> : null}
            </Card>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <Card title={t("adj.before")}><DataPairs data={a.original_data} testId="adj-before" /></Card>
              <Card title={t("adj.after")}><DataPairs data={a.corrected_data} testId="adj-after" /></Card>
            </div>
            {(a.preview ?? []).map((p, i) => (
              <Card key={i} title={`${t("adj.entryPreview")}: ${label(t, "kinds", p.operation_type)}`}>
                <Table
                  caption={t("adj.entryPreview")} rows={p.lines.map((ln, n) => ({ ...ln, n }))} rowKey={(ln) => String(ln.n)}
                  columns={[
                    { key: "a", header: t("adj.account"), cell: (ln) => (t.has(`adj.accounts.${ln.account}`) ? t(`adj.accounts.${ln.account}`) : ln.account) },
                    { key: "s", header: t("adj.side"), cell: (ln) => t(`adj.sides.${ln.side}`) },
                    { key: "m", header: t("adj.amount"), numeric: true, cell: (ln) => <Money value={String(ln.amount)} currency="" /> },
                  ]}
                />
              </Card>
            ))}
            {me?.isCeo && a.status === "REQUESTED" ? (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2" data-testid="adj-decision">
                <CommandForm
                  testId="adj-approve-form" title={t("adjCeo.approveTitle")} submitLabel={t("adjCeo.approve")}
                  fields={[{ name: "comment", label: t("adj.decisionComment") }]}
                  submit={(v, key) => apiFetch(`/adjustments/${a.id}/approve`, { method: "POST", idempotencyKey: key, body: { comment: v.comment } })}
                  onDone={reload}
                >
                  <p className="text-sm text-text-secondary">{t("adjCeo.approveHint")}</p>
                </CommandForm>
                <CommandForm
                  testId="adj-reject-form" title={t("adjCeo.rejectTitle")} submitLabel={t("adjCeo.reject")}
                  fields={[{ name: "reason", label: t("adj.reason"), required: true }]}
                  submit={(v, key) => apiFetch(`/adjustments/${a.id}/reject`, { method: "POST", idempotencyKey: key, body: { reason: v.reason } })}
                  onDone={reload}
                />
              </div>
            ) : null}
          </>
        )}
      </Loaded>
    </div>
  );
}

/** Запрос корректировки по расхождению сверки (кассир или директор): остаток меняется только после решения директора. */
export function ReconAdjustmentRequest({ reconciliationId, onDone }: { reconciliationId: string; onDone: () => void }) {
  const t = useTranslations();
  return (
    <CommandForm
      testId="recon-adjust-form" title={t("adj.fromRecon")} submitLabel={t("adj.request")} successText={t("adj.requested")}
      fields={[{ name: "explanation", label: t("adj.reason"), required: true }]}
      submit={(v, key) => apiFetch(`/cash-reconciliations/${reconciliationId}/request-adjustment`, { method: "POST", idempotencyKey: key, body: { explanation: v.explanation } })}
      onDone={onDone}
    />
  );
}

/** Запрос корректировки по расхождению передачи (директор): возврат отправителю или потеря — выбирает директор. */
export function TransferAdjustmentRequest({ transferId, onDone }: { transferId: string; onDone: () => void }) {
  const t = useTranslations();
  return (
    <CommandForm
      testId="transfer-adjust-form" title={t("adjCeo.fromTransfer")} submitLabel={t("adj.request")} successText={t("adj.requested")}
      fields={[
        { name: "resolution", label: t("adjCeo.resolution"), type: "select", initial: "RETURN", options: [{ value: "RETURN", label: t("adjCeo.resolutions.RETURN") }, { value: "LOSS", label: t("adjCeo.resolutions.LOSS") }] },
        { name: "reason", label: t("adj.reason"), required: true },
      ]}
      submit={(v, key) => apiFetch("/adjustments", { method: "POST", idempotencyKey: key, body: { target_type: "transfer", target_id: transferId, reason: v.reason, corrected_data: { resolution: v.resolution } } })}
      onDone={onDone}
    />
  );
}

// period_out / close_check (backend/apps/ledger/api). Только директор.
interface Period { id: string; type: string; start: string; end: string; status: string; closed_at: string | null; reopened_at: string | null; reopen_reason: string }
interface Issue { code: string; title: string; count: number; blocking: boolean; items: string[] }
interface CloseCheck { can_close: boolean; issues: Issue[] }
interface OpeningSource { mode: string | null; provisional_entries: number; historical_entries: number; invariant_ok: boolean }
const PERIOD_TONE: Record<string, BadgeTone> = { OPEN: "neutral", CLOSED: "success", REOPENED: "pending" };

/** P-140: закрытие и повторное открытие периодов. Незакрытое не скрывается: чек-лист показывает всё, что мешает. */
export function PeriodsScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const [token, setToken] = useState(0);
  const [type, setType] = useState("MONTH");
  const [start, setStart] = useState("");
  const [check, setCheck] = useState<CloseCheck | null>(null);
  const [checkError, setCheckError] = useState<{ message: string; kind: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [reopen, setReopen] = useState<Period | null>(null);
  const source = useResource<OpeningSource>("/history/opening-source");
  const valid = /^\d{4}-\d{2}-\d{2}$/.test(start);
  async function loadCheck() {
    if (!valid) return;
    setBusy(true);
    setCheckError(null);
    try {
      setCheck(await apiFetch<CloseCheck>(`/periods/close-check?type=${encodeURIComponent(type)}&start=${encodeURIComponent(start)}`));
    } catch (err) {
      setCheck(null);
      setCheckError(err instanceof ApiError ? { message: err.message, kind: err.kind } : { message: "", kind: "unknown" });
    } finally {
      setBusy(false);
    }
  }
  const close = useCallback((key: string) => apiFetch<Period>("/periods/close", { method: "POST", idempotencyKey: key, body: { type, start } }), [type, start]);
  const closed = useCallback(() => {
    setCheck(null);
    setToken((n) => n + 1);
  }, []);
  const form = useServerForm(close, closed);
  const columns = useMemo<Column<Period>[]>(
    () => [
      { key: "t", header: t("periods.type"), cell: (p) => t(`periods.types.${p.type}`) },
      { key: "s", header: t("periods.start"), cell: (p) => <span className="num" data-testid={`period-${p.type}-${p.start}`}>{formatDate(p.start, locale)}</span> },
      { key: "e", header: t("periods.end"), cell: (p) => <span className="num">{formatDate(p.end, locale)}</span> },
      { key: "st", header: t("periods.statusLabel"), cell: (p) => <span data-testid={`period-status-${p.type}-${p.start}`} data-status={p.status}><Badge tone={PERIOD_TONE[p.status] ?? "neutral"}>{t(`periods.status.${p.status}`)}</Badge></span> },
      { key: "r", header: t("periods.reopenReason"), cell: (p) => p.reopen_reason || "—" },
      { key: "a", header: "", cell: (p) => (p.status === "CLOSED" && p.type !== "DAY" ? <Button variant="secondary" data-testid={`reopen-${p.type}-${p.start}`} onClick={() => setReopen(p)}>{t("periods.reopen")}</Button> : null) },
    ],
    [t, locale],
  );
  return (
    <div className="flex flex-col gap-4" data-testid="periods-screen">
      <PageTitle>{t("periods.title")}</PageTitle>
      <Loaded state={source.state} reload={source.reload}>
        {(s) => (
          <p className="text-sm text-text-secondary" data-testid="opening-source" data-mode={s.mode ?? ""} data-ok={s.invariant_ok ? "true" : "false"}>
            {t("periods.openingSource")}: {s.mode ? t(`periods.modes.${s.mode}`) : t("periods.modes.NONE")}
            {s.invariant_ok ? null : <span className="ml-2 text-danger">{t("periods.invariantBroken")}</span>}
          </p>
        )}
      </Loaded>
      <Card title={t("periods.closeTitle")}>
        <ServerForm state={form} onSubmit={() => { if (check?.can_close) void form.run(); }} submitLabel={t("periods.close")} successText={t("periods.closed")} testId="period-close-form">
          <Select label={t("periods.type")} name="type" value={type} options={[{ value: "MONTH", label: t("periods.types.MONTH") }, { value: "YEAR", label: t("periods.types.YEAR") }]} onChange={(e) => { setType(e.target.value); setCheck(null); }} />
          <Input label={t("periods.start")} name="start" type="date" value={start} hint={t("periods.startHint")} onChange={(e) => { setStart(e.target.value); setCheck(null); }} />
          <div><Button variant="secondary" busy={busy} data-testid="period-check" onClick={() => void loadCheck()}>{t("periods.check")}</Button></div>
          <CommandError error={checkError} testId="period-check-error" />
          {check ? (
            <div data-testid="period-checklist" data-can-close={check.can_close ? "true" : "false"}>
              {check.issues.length === 0 ? <p className="text-sm text-success">{t("periods.noIssues")}</p> : (
                <ul className="flex flex-col gap-1 text-sm">
                  {check.issues.map((i) => (
                    <li key={i.code} data-testid={`issue-${i.code}`} data-blocking={i.blocking ? "true" : "false"} className={i.blocking ? "text-danger" : "text-warning"}>
                      {i.title} — {i.count} · {i.blocking ? t("periods.blocking") : t("periods.warning")}
                    </li>
                  ))}
                </ul>
              )}
              {check.can_close ? null : <p className="mt-2 text-sm text-text-secondary">{t("periods.cannotClose")}</p>}
            </div>
          ) : <p className="text-sm text-text-secondary">{t("periods.checkFirst")}</p>}
        </ServerForm>
      </Card>
      {reopen ? (
        <CommandForm
          key={reopen.id} testId="period-reopen-form" title={t("periods.reopenTitle", { start: formatDate(reopen.start, locale) })} submitLabel={t("periods.reopen")}
          fields={[{ name: "reason", label: t("periods.reopenReason"), required: true }]}
          submit={(v, key) => apiFetch(`/periods/${reopen.id}/reopen`, { method: "POST", idempotencyKey: key, body: { reason: v.reason } })}
          onDone={() => { setReopen(null); setToken((n) => n + 1); }}
        />
      ) : null}
      <Card title={t("periods.listTitle")}>
        <DataList<Period> path="/periods" caption={t("periods.listTitle")} columns={columns} rowKey={(p) => p.id} pageSize={LIST_LIMIT} reloadToken={token} emptyText={t("periods.empty")} />
      </Card>
    </div>
  );
}

// GET/PATCH /settings/company (backend/apps/core/api/views.py). Только директор; изменение — со свежим вторым фактором.
type CompanySettings = Record<string, string | number | null>;
const MONEY_SETTINGS = ["accountant_self_close_limit", "fx_exchange_limit_per_operation", "fx_exchange_limit_per_day"] as const;
const NULLABLE = new Set<string>(["fx_exchange_limit_per_operation", "fx_exchange_limit_per_day"]);
const OTHER_SETTINGS = ["budget_warn_threshold_pct", "accountable_report_days", "transfer_confirm_hours", "cash_day_close_time"] as const;

function SettingsForm({ current, onSaved }: { current: CompanySettings; onSaved: () => void }) {
  const t = useTranslations();
  const initial = useMemo(() => Object.fromEntries([...MONEY_SETTINGS, ...OTHER_SETTINGS].filter((k) => k in current).map((k) => [k, current[k] === null ? "" : String(current[k])])), [current]);
  const [values, setValues] = useState<Record<string, string>>(initial);
  const [local, setLocal] = useState<Record<string, string>>({});
  // Отправляются только изменённые поля; суммы — строкой Decimal, ноль допустим («бухгалтер не закрывает сам ничего»).
  const changes = useCallback(() => {
    const out: Record<string, string | null> = {};
    const errors: Record<string, string> = {};
    for (const [k, raw] of Object.entries(values)) {
      const v = raw.trim();
      if (v === initial[k]) continue;
      if ((MONEY_SETTINGS as readonly string[]).includes(k)) {
        if (v === "" && NULLABLE.has(k)) out[k] = null;
        else {
          const parsed = parseAmountInput(v);
          if (parsed === null) errors[k] = t("settings.amountInvalid");
          else out[k] = parsed;
        }
      } else if (v === "") errors[k] = t("auth.required");
      else out[k] = v;
    }
    return { out, errors };
  }, [values, initial, t]);
  const send = useCallback((_key: string) => apiFetch<CompanySettings>("/settings/company", { method: "PATCH", body: changes().out }), [changes]);
  const form = useServerForm(send, onSaved);
  function onSubmit() {
    const { out, errors } = changes();
    setLocal(Object.keys(out).length === 0 && Object.keys(errors).length === 0 ? { _form: t("settings.noChanges") } : errors);
    if (Object.keys(errors).length === 0 && Object.keys(out).length > 0) void form.run();
  }
  const field = (k: string, money: boolean) => (
    <Input
      key={k} label={t(`settings.fields.${k}`)} name={k} value={values[k] ?? ""} inputMode={money ? "decimal" : undefined} numeric={money}
      hint={t.has(`settings.hints.${k}`) ? t(`settings.hints.${k}`) : undefined} error={local[k] ?? form.fieldErrors[k]}
      onChange={(e) => setValues((s) => ({ ...s, [k]: e.target.value }))}
    />
  );
  return (
    <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("settings.save")} successText={t("settings.saved")} testId="settings-form">
      {MONEY_SETTINGS.filter((k) => k in initial).map((k) => field(k, true))}
      {OTHER_SETTINGS.filter((k) => k in initial).map((k) => field(k, false))}
      {local._form ? <p className="text-sm text-text-secondary" data-testid="settings-nochanges">{local._form}</p> : null}
    </ServerForm>
  );
}

/** P-182: финансовые правила компании — лимит самостоятельного закрытия бухгалтером, лимиты обмена, сроки и пороги. */
export function FinanceSettingsScreen() {
  const t = useTranslations();
  const { state, reload } = useResource<CompanySettings>("/settings/company");
  const [version, setVersion] = useState(0);
  return (
    <div className="flex flex-col gap-4" data-testid="finance-settings">
      <PageTitle>{t("settings.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("settings.hint")}</p>
      <Card>
        <Loaded state={state} reload={reload}>
          {(s) => <SettingsForm key={`${version}:${JSON.stringify(s)}`} current={s} onSaved={() => { setVersion((n) => n + 1); reload(); }} />}
        </Loaded>
      </Card>
    </div>
  );
}

// GET/POST /fx-rates (backend/apps/treasury/api/views.py). Читают роли с денежными разделами; вводит только директор.
interface FxRate { id: string; currency: string; rate: string; date: string; source: string; created_at: string }

/** P-032: курсы валют. Курс — строка Decimal до 8 знаков; прошлые записи не изменяются, новая запись добавляется. */
export function FxRatesScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const [token, setToken] = useState(0);
  const columns = useMemo<Column<FxRate>[]>(
    () => [
      { key: "d", header: t("money.fxRates.date"), cell: (r) => <span className="num">{formatDate(r.date, locale)}</span> },
      { key: "c", header: t("money.currency"), cell: (r) => r.currency },
      { key: "r", header: t("money.fxRates.rate"), numeric: true, cell: (r) => <span className="num" data-testid={`rate-${r.currency}-${r.date}`} data-rate={r.rate}>{r.rate}</span> },
      { key: "s", header: t("money.fxRates.source"), cell: (r) => (t.has(`money.fxRates.sources.${r.source}`) ? t(`money.fxRates.sources.${r.source}`) : r.source) },
    ],
    [t, locale],
  );
  const filters = useMemo(() => [{ name: "currency", label: t("money.currency"), type: "text" as const }, { name: "date", label: t("money.fxRates.onDate"), type: "date" as const }], [t]);
  return (
    <div className="flex flex-col gap-4" data-testid="fx-rates-screen">
      <PageTitle>{t("money.fxRates.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("money.fxRates.hint")}</p>
      <DataList<FxRate> path="/fx-rates" caption={t("money.fxRates.title")} columns={columns} rowKey={(r) => r.id} filters={filters} pageSize={LIST_LIMIT} reloadToken={token} emptyText={t("money.fxRates.empty")} />
      {me?.isCeo ? (
        <CommandForm
          testId="fx-rate-form" title={t("money.fxRates.add")} submitLabel={t("money.fxRates.submit")} successText={t("money.fxRates.done")}
          fields={[
            { name: "currency", label: t("money.currency"), required: true, hint: t("money.fxRates.currencyHint") },
            { name: "rate", label: t("money.fxRates.rate"), required: true, hint: t("money.fxRates.rateHint") },
            { name: "date", label: t("money.fxRates.date"), type: "date", required: true },
          ]}
          submit={(v, key) => apiFetch("/fx-rates", { method: "POST", idempotencyKey: key, body: { currency: String(v.currency).toUpperCase(), rate: String(v.rate).replace(/\s/g, "").replace(",", "."), date: v.date } })}
          onDone={() => setToken((n) => n + 1)}
        />
      ) : null}
    </div>
  );
}
