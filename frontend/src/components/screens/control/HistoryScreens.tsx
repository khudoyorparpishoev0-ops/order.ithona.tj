"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { CommandForm } from "@/components/data/CommandForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Table } from "@/components/ui/Table";
import { formatDate, formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { toCents } from "@/lib/money";
import { CommandError, Loaded, PageTitle } from "../common";
import { accountOption, useAccounts, useAppLocale } from "../money/shared";

// Только директор: для остальных ролей этих адресов API, страниц и строк словаря (раздел hist) не существует.
// history_summary / provisional_balances / history_reconciliation (backend/apps/ledger/services.py).
interface Summary { mode: string | null; provisional_entries: number; historical_entries: number; invariant_ok: boolean; year: number; confirmed_entries: number; unconfirmed_entries: number; not_applicable_entries: number; import_batches: number; reconciliation_entries: number; year_closed: boolean }
interface Provisional { entry_id: string; number: string; date: string; account: string; side: string; currency: string; amount: string; amount_base: string; money_account_id: string | null }
interface ReconItem { id: string; account: string; currency: string; money_account_id: string | null; calculated: string; actual: string; difference: string; note: string }
interface Recon { as_of: string; items: ReconItem[]; open_differences: number; reconciliation_entries: number; mode: string | null }

/** P-164 «Источник начальных остатков 2027»: состояние источника и действующие временные остатки. Только чтение. */
export function OpeningSourceScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const summary = useResource<Summary>("/history/summary");
  const prov = useResource<{ results: Provisional[] }>("/history/provisional-balances");
  const { accounts } = useAccounts();
  const accName = (id: string | null) => (id ? accounts.find((a) => a.id === id)?.name ?? "—" : "—");
  return (
    <div className="flex flex-col gap-4" data-testid="opening-source-screen">
      <PageTitle>{t("hist.sourceTitle")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("hist.sourceHint")}</p>
      <Loaded state={summary.state} reload={summary.reload}>
        {(s) => (
          <Card title={t("hist.state")}>
            <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2" data-testid="history-summary" data-mode={s.mode ?? "NONE"} data-invariant={s.invariant_ok ? "ok" : "broken"}>
              <dt className="text-text-secondary">{t("hist.mode")}</dt><dd>{t(`hist.modes.${s.mode ?? "NONE"}`)}</dd>
              <dt className="text-text-secondary">{t("hist.provisionalEntries")}</dt><dd className="num">{s.provisional_entries}</dd>
              <dt className="text-text-secondary">{t("hist.historicalEntries")}</dt><dd className="num">{s.historical_entries}</dd>
              <dt className="text-text-secondary">{t("hist.confirmed")}</dt><dd className="num">{s.confirmed_entries}</dd>
              <dt className="text-text-secondary">{t("hist.unconfirmed")}</dt><dd className="num">{s.unconfirmed_entries}</dd>
              <dt className="text-text-secondary">{t("hist.batches")}</dt><dd className="num">{s.import_batches}</dd>
              <dt className="text-text-secondary">{t("hist.reconEntries")}</dt><dd className="num">{s.reconciliation_entries}</dd>
              <dt className="text-text-secondary">{t("hist.yearClosed", { year: s.year })}</dt><dd>{t(s.year_closed ? "hist.yes" : "hist.no")}</dd>
            </dl>
            {s.invariant_ok ? <p className="mt-2 text-sm text-text-secondary">{t("hist.invariantOk")}</p> : <p role="alert" data-testid="history-invariant-broken" className="mt-2 text-sm text-danger">{t("hist.invariantBroken")}</p>}
            {s.unconfirmed_entries > 0 ? <p className="mt-2 text-sm text-text">{t("hist.unconfirmedNote")}</p> : null}
            <p className="mt-2 text-sm"><Link className="text-accent underline" href="/history-2026/reconciliation" data-testid="go-history-recon">{t("hist.reconTitle")}</Link></p>
          </Card>
        )}
      </Loaded>
      <Card title={t("hist.provisionalTitle")}>
        <Loaded state={prov.state} reload={prov.reload}>
          {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="provisional-empty">{t("hist.provisionalEmpty")}</p> : (
            <div data-testid="provisional-list" data-count={data.results.length}>
              <Table
                caption={t("hist.provisionalTitle")} rows={data.results} rowKey={(r) => `${r.entry_id}|${r.account}|${r.side}|${r.money_account_id ?? ""}`}
                columns={[
                  { key: "n", header: t("req.number"), cell: (r) => <span className="num">{r.number}</span> },
                  { key: "d", header: t("req.date"), cell: (r) => formatDate(r.date, locale) },
                  { key: "a", header: t("hist.account"), cell: (r) => <span className="num">{r.account}</span> },
                  { key: "m", header: t("hist.moneyAccount"), cell: (r) => accName(r.money_account_id) },
                  { key: "s", header: t("hist.side"), cell: (r) => t(`hist.sides.${r.side}`) },
                  { key: "v", header: t("hist.amount"), numeric: true, cell: (r) => <span data-testid="provisional-row" data-amount={r.amount}><Money value={r.amount} currency={r.currency} /></span> },
                ]}
              />
            </div>
          )}
        </Loaded>
      </Card>
      <p className="text-sm text-text-secondary">{t("hist.switchNote")}</p>
    </div>
  );
}

/** P-163 «Сверка на 31.12.2026»: расчётный остаток по книге против фактического. Ввод факта учёт не меняет. */
export function HistoryReconciliationScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const [v, setV] = useState(0);
  const { state, reload } = useResource<Recon>(`/history/reconciliation?v=${v}`);
  const { accounts } = useAccounts();
  const accName = (id: string | null) => (id ? accounts.find((a) => a.id === id)?.name ?? "—" : "—");
  return (
    <div className="flex flex-col gap-4" data-testid="history-recon-screen">
      <PageTitle>{t("hist.reconTitle")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("hist.reconHint")}</p>
      <Loaded state={state} reload={reload}>
        {(r) => (
          <Card title={t("hist.reconAsOf", { date: formatDate(r.as_of, locale) })}>
            <div data-testid="history-recon" data-open={r.open_differences} data-count={r.items.length} className="flex flex-col gap-2">
              {r.items.length === 0 ? <p className="text-sm text-text-secondary">{t("hist.reconEmpty")}</p> : (
                <Table
                  caption={t("hist.reconTitle")} rows={r.items} rowKey={(i) => i.id}
                  columns={[
                    { key: "a", header: t("hist.account"), cell: (i) => <span className="num">{i.account}</span> },
                    { key: "m", header: t("hist.moneyAccount"), cell: (i) => accName(i.money_account_id) },
                    { key: "c", header: t("hist.calculated"), numeric: true, cell: (i) => <Money value={i.calculated} currency={i.currency} /> },
                    { key: "f", header: t("hist.actual"), numeric: true, cell: (i) => <span data-testid={`actual-${i.account}`} data-value={i.actual}><Money value={i.actual} currency={i.currency} /></span> },
                    { key: "d", header: t("hist.difference"), numeric: true, cell: (i) => <span data-testid={`diff-${i.account}`} data-value={i.difference} className={toCents(i.difference) !== 0n ? "text-danger" : undefined}><Money value={i.difference} currency={i.currency} /></span> },
                    { key: "n", header: t("req.comment"), cell: (i) => i.note || "—" },
                  ]}
                />
              )}
              <p className="text-sm text-text">{r.open_differences > 0 ? <Badge tone="danger">{t("hist.openDifferences", { count: r.open_differences })}</Badge> : <Badge tone="success">{t("hist.noDifferences")}</Badge>}</p>
            </div>
          </Card>
        )}
      </Loaded>
      <CommandForm
        testId="history-actual-form" title={t("hist.actualTitle")} submitLabel={t("hist.actualSave")} successText={t("hist.actualSaved")}
        fields={[
          { name: "account", label: t("hist.account"), required: true, hint: t("hist.accountHint") },
          { name: "money_account_id", label: t("hist.moneyAccount"), type: "select", options: [{ value: "", label: t("req.notSelected") }, ...accounts.map(accountOption)] },
          { name: "currency", label: t("req.currency"), type: "select", initial: "TJS", options: ["TJS", "USD"].map((c) => ({ value: c, label: c })) },
          { name: "amount", label: t("hist.actual"), type: "amount", required: true, allowZero: true },
          { name: "note", label: t("req.comment") },
        ]}
        submit={(val) => apiFetch("/history/reconciliation", { method: "PUT", body: { items: [{ account: val.account, currency: val.currency, amount: val.amount, note: val.note, ...(val.money_account_id ? { money_account_id: val.money_account_id } : {}) }] } })}
        onDone={() => setV((n) => n + 1)}
      >
        <p className="text-sm text-text-secondary">{t("hist.actualHint")}</p>
      </CommandForm>
    </div>
  );
}

interface PreviewRow { account: string; currency: string; amount: string; base_before: string; base_after: string; delta: string; rate: string; rate_date: string; rate_source: string; money_account_id?: string }
interface Revaluation { id: string; date: string; currency: string; rate: string; rate_source: string; rate_date: string; trigger: string; gain_total: string; loss_total: string; created_at: string }

/** P-033 «Переоценка валюты»: предпросмотр на дату и проведение. Курсовой результат считает сервер. */
export function RevaluationScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const [date, setDate] = useState("");
  const [asked, setAsked] = useState<string | null>(null);
  const [v, setV] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ message: string; kind: string; code?: string } | null>(null);
  const preview = useResource<{ results: PreviewRow[] }>(asked ? `/fx-revaluations/preview?date=${encodeURIComponent(asked)}&v=${v}` : null);
  const list = useResource<{ results: Revaluation[] }>(`/fx-revaluations?limit=200&v=${v}`);
  const post = useCallback(async () => {
    if (!asked) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch("/fx-revaluations", { method: "POST", idempotencyKey: crypto.randomUUID(), body: { date: asked } });
      setV((n) => n + 1);
    } catch (err) {
      setError(err instanceof ApiError ? { message: err.message, kind: err.kind, code: err.code } : { message: "", kind: "unknown" });
    } finally {
      setBusy(false);
    }
  }, [asked]);
  return (
    <div className="flex flex-col gap-4" data-testid="revaluation-screen">
      <PageTitle>{t("fxReval.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("fxReval.hint")}</p>
      <Card title={t("fxReval.previewTitle")}>
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (date) { setError(null); setAsked(date); } }}>
          <Input label={t("fxReval.date")} name="reval_date" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
          <Button type="submit" variant="secondary" data-testid="reval-preview">{t("fxReval.preview")}</Button>
        </form>
        {asked ? (
          <div className="mt-3">
            <Loaded state={preview.state} reload={preview.reload}>
              {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="reval-empty">{t("fxReval.nothing")}</p> : (
                <div className="flex flex-col gap-3" data-testid="reval-preview-table" data-count={data.results.length}>
                  <Table
                    caption={t("fxReval.previewTitle")} rows={data.results} rowKey={(r) => `${r.account}|${r.currency}|${r.money_account_id ?? ""}|${r.amount}`}
                    columns={[
                      { key: "a", header: t("fxReval.account"), cell: (r) => <span className="num">{r.account}</span> },
                      { key: "v", header: t("fxReval.amount"), numeric: true, cell: (r) => <Money value={r.amount} currency={r.currency} /> },
                      { key: "r", header: t("fxReval.rate"), numeric: true, cell: (r) => <span className="num">{r.rate} · {formatDate(r.rate_date, locale)}</span> },
                      { key: "b", header: t("fxReval.before"), numeric: true, cell: (r) => <Money value={r.base_before} currency="TJS" /> },
                      { key: "n", header: t("fxReval.after"), numeric: true, cell: (r) => <Money value={r.base_after} currency="TJS" /> },
                      { key: "d", header: t("fxReval.delta"), numeric: true, cell: (r) => <span data-testid="reval-delta" data-value={r.delta}><Money value={r.delta} currency="TJS" /></span> },
                    ]}
                  />
                  <div><Button data-testid="reval-post" busy={busy} onClick={() => void post()}>{t("fxReval.post")}</Button></div>
                </div>
              )}
            </Loaded>
          </div>
        ) : null}
        {error?.code === "fx_revaluation_backdated" ? <p role="alert" data-testid="reval-backdated" className="mt-2 text-sm text-danger">{t("fxReval.backdated")}</p> : <CommandError error={error} testId="reval-error" />}
      </Card>
      <Card title={t("fxReval.listTitle")}>
        <Loaded state={list.state} reload={list.reload}>
          {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="reval-list-empty">{t("fxReval.listEmpty")}</p> : (
            <div data-testid="reval-list" data-count={data.results.length}>
              <Table
                caption={t("fxReval.listTitle")} rows={data.results} rowKey={(r) => r.id}
                columns={[
                  { key: "d", header: t("fxReval.date"), cell: (r) => formatDate(r.date, locale) },
                  { key: "c", header: t("req.currency"), cell: (r) => r.currency },
                  { key: "r", header: t("fxReval.rate"), numeric: true, cell: (r) => <span className="num">{r.rate}</span> },
                  { key: "g", header: t("fxReval.gain"), numeric: true, cell: (r) => <Money value={r.gain_total} currency="TJS" /> },
                  { key: "l", header: t("fxReval.loss"), numeric: true, cell: (r) => <Money value={r.loss_total} currency="TJS" /> },
                  { key: "t", header: t("fxReval.trigger"), cell: (r) => (t.has(`fxReval.triggers.${r.trigger}`) ? t(`fxReval.triggers.${r.trigger}`) : r.trigger) },
                  { key: "at", header: t("fxReval.createdAt"), cell: (r) => formatDateTime(r.created_at, locale) },
                ]}
              />
            </div>
          )}
        </Loaded>
      </Card>
    </div>
  );
}
