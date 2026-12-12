"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { DataList } from "@/components/data/DataList";
import { ServerForm } from "@/components/data/ServerForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import { EmptyState } from "@/components/ui/States";
import type { Column } from "@/components/ui/Table";
import { businessToday, formatDate } from "@/lib/format";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { parseAmountInput, subtractMoney, toCents } from "@/lib/money";
import { CommandError, Loaded, PageTitle } from "../common";
import { ReconAdjustmentRequest } from "../control/ControlScreens";
import { accountOption, BASE_CURRENCY, LIST_LIMIT, SYSTEM_KINDS, useAccounts, useAppLocale, type Account } from "./shared";

const PREVIEW_ROWS = [["opening", "opening"], ["received", "received"], ["issued", "issued"], ["paid", "paid"], ["returned", "returned"], ["fx_in", "fxIn"], ["fx_out", "fxOut"], ["other_out", "otherOut"], ["calculated", "calculated"]] as const;
type PreviewField = (typeof PREVIEW_ROWS)[number][0];
type Preview = Record<PreviewField, string> & { currency: string };
interface Reconciliation extends Record<PreviewField, string> { id: string; money_account_id: string; date: string; status: string; explanation: string; actual: string; difference: string }

const RECON_TONE = { MATCHED: "success", DISCREPANCY: "danger", OPEN: "neutral" } as const;
function ReconStatus({ status }: { status: string }) {
  const t = useTranslations();
  return <span data-testid="recon-status" data-status={status}><Badge tone={RECON_TONE[status as keyof typeof RECON_TONE] ?? "neutral"}>{t.has(`recon.status.${status}`) ? t(`recon.status.${status}`) : status}</Badge></span>;
}

/**
 * P-029: ежедневная сверка кассы. Расчётный остаток считает сервер по главной книге; пользователь вводит фактический.
 * При расхождении остаток не исправляется: фиксируется расхождение с объяснением, решение — за директором.
 */
export function ReconciliationScreen() {
  const t = useTranslations();
  const { state, accounts, reload } = useAccounts();
  const usable = useMemo(() => accounts.filter((a) => a.is_active && !SYSTEM_KINDS.includes(a.kind) && a.balance !== undefined), [accounts]);
  const [account, setAccount] = useState("");
  const [day, setDay] = useState(businessToday());
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewError, setPreviewError] = useState<{ message: string; kind: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [actual, setActual] = useState("");
  const [explanation, setExplanation] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const [result, setResult] = useState<Reconciliation | null>(null);
  const selected = account || (usable.length === 1 ? usable[0]?.id ?? "" : "");

  async function loadPreview() {
    if (!selected || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return;
    setBusy(true);
    setPreviewError(null);
    setResult(null);
    try {
      setPreview(await apiFetch<Preview>(`/cash-reconciliations/preview?money_account_id=${encodeURIComponent(selected)}&date=${encodeURIComponent(day)}`));
    } catch (err) {
      setPreview(null);
      setPreviewError(err instanceof ApiError ? { message: err.message, kind: err.kind } : { message: "", kind: "unknown" });
    } finally {
      setBusy(false);
    }
  }
  const actualValue = parseAmountInput(actual);
  // Разность — по копейкам целыми числами; это подсказка, итог фиксирует сервер.
  const difference = preview && actualValue ? subtractMoney(actualValue, preview.calculated) : null;
  const differs = difference !== null && toCents(difference) !== 0n;
  const submit = useCallback(
    (key: string) => apiFetch<Reconciliation>("/cash-reconciliations", { method: "POST", idempotencyKey: key, body: { money_account_id: selected, date: day, actual_balance: actualValue, explanation: explanation.trim() } }),
    [selected, day, actualValue, explanation],
  );
  const done = useCallback((rec: Reconciliation) => {
    setResult(rec);
    setPreview(null);
    setActual("");
    setExplanation("");
    reload();
  }, [reload]);
  const form = useServerForm(submit, done);
  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!actualValue) errors.actual = t("recon.actualInvalid");
    if (differs && !explanation.trim()) errors.explanation = t("recon.explanationRequired");
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  return (
    <div className="flex flex-col gap-4" data-testid="reconciliation-screen">
      <PageTitle aside={<Link className="text-sm underline" href="/reconciliation/history">{t("recon.historyTitle")}</Link>}>{t("recon.title")}</PageTitle>
      <Loaded state={state} reload={reload}>
        {() => usable.length === 0 ? <EmptyState title={t("states.empty.title")} text={t("recon.noAccounts")} /> : (
          <>
            <Card>
              <div className="flex flex-wrap items-end gap-3">
                <Select label={t("money.account")} name="money_account_id" value={selected} options={[...(usable.length === 1 ? [] : [{ value: "", label: t("money.transfer.choose") }]), ...usable.map(accountOption)]} onChange={(e) => { setAccount(e.target.value); setPreview(null); }} />
                <Input label={t("recon.date")} name="date" type="date" value={day} max={businessToday()} onChange={(e) => { setDay(e.target.value); setPreview(null); }} />
                <Button variant="secondary" busy={busy} disabled={!selected} data-testid="recon-preview" onClick={() => void loadPreview()}>{t("recon.preview")}</Button>
              </div>
              <div className="mt-3"><CommandError error={previewError} testId="recon-preview-error" /></div>
            </Card>
            {preview ? (
              <Card title={t("recon.calculatedTitle")}>
                <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm" data-testid="recon-preview-data">
                  {PREVIEW_ROWS.map(([field, key]) => (
                    <div key={field} className="contents">
                      <dt className={field === "calculated" ? "font-semibold text-text" : "text-text-secondary"}>{t(`recon.${key}`)}</dt>
                      <dd className="text-right" data-testid={`recon-${field}`}><Money value={preview[field]} currency={preview.currency} /></dd>
                    </div>
                  ))}
                </dl>
                <div className="mt-4">
                  <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("recon.submit")} testId="recon-form">
                    <Input label={t("recon.actual")} name="actual_balance" inputMode="decimal" numeric value={actual} onChange={(e) => setActual(e.target.value)} error={local.actual ?? form.fieldErrors.actual_balance} />
                    {difference !== null ? <p className="text-sm text-text" data-testid="recon-difference">{t("recon.difference")}: <Money value={difference} currency={preview.currency} colored /></p> : null}
                    {differs ? <Input label={t("recon.explanation")} name="explanation" value={explanation} onChange={(e) => setExplanation(e.target.value)} error={local.explanation ?? form.fieldErrors.explanation} /> : null}
                  </ServerForm>
                </div>
              </Card>
            ) : null}
            {result ? (
              <div data-testid="recon-result">
                <Card>
                  <div className="flex flex-wrap items-center gap-2 text-sm text-text">
                    <ReconStatus status={result.status} />
                    <span>{t(result.status === "MATCHED" ? "recon.matched" : "recon.discrepancySaved")}</span>
                  </div>
                </Card>
              </div>
            ) : null}
          </>
        )}
      </Loaded>
    </div>
  );
}

/** P-030: история сверок. */
export function ReconciliationHistoryScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const { accounts } = useAccounts();
  const [adjust, setAdjust] = useState<string | null>(null);
  const [requested, setRequested] = useState(false);
  const byId = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
  const columns = useMemo<Column<Reconciliation>[]>(() => {
    const cur = (r: Reconciliation) => byId.get(r.money_account_id)?.currency ?? "";
    return [
      { key: "day", header: t("recon.date"), cell: (r) => <span className="num">{formatDate(r.date, locale)}</span> },
      { key: "acc", header: t("money.account"), cell: (r) => byId.get(r.money_account_id)?.name ?? "—" },
      { key: "calc", header: t("recon.calculated"), numeric: true, cell: (r) => <Money value={r.calculated} currency={cur(r)} /> },
      { key: "actual", header: t("recon.actual"), numeric: true, cell: (r) => <Money value={r.actual} currency={cur(r)} /> },
      { key: "diff", header: t("recon.difference"), numeric: true, cell: (r) => <Money value={r.difference} currency={cur(r)} colored /> },
      { key: "status", header: t("recon.statusLabel"), cell: (r) => <ReconStatus status={r.status} /> },
      { key: "exp", header: t("recon.explanation"), cell: (r) => r.explanation || "—" },
      { key: "adj", header: "", cell: (r) => (r.status === "DISCREPANCY" ? <Button variant="secondary" data-testid={`recon-adjust-${r.date}`} onClick={() => setAdjust(r.id)}>{t("recon.requestAdjustment")}</Button> : null) },
    ];
  }, [t, locale, byId]);
  return (
    <div className="flex flex-col gap-4" data-testid="reconciliation-history">
      <PageTitle>{t("recon.historyTitle")}</PageTitle>
      {adjust ? <ReconAdjustmentRequest key={adjust} reconciliationId={adjust} onDone={() => { setAdjust(null); setRequested(true); }} /> : null}
      {requested ? <p role="status" className="text-sm text-success" data-testid="recon-adjust-done">{t("adj.requested")}</p> : null}
      <DataList<Reconciliation> path="/cash-reconciliations" caption={t("recon.historyTitle")} columns={columns} rowKey={(r) => r.id} pageSize={LIST_LIMIT} />
    </div>
  );
}

// exchange_out / quote_exchange
interface Exchange { id: string; from_money_account_id: string; to_money_account_id: string; from_amount: string; to_amount: string; actual_rate: string; realized_difference: string; fee_amount: string; fee_currency: string | null; executed_at: string; comment: string }
interface Quote { actual_rate: string; reference_rate: string | null; deviation_pct: string | null; realized_difference: string }

/** P-031: обмен валют между своим счётом в TJS и счётом в иностранной валюте. Курс и разницу считает сервер. */
export function FxScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const { state, accounts, reload } = useAccounts();
  const usable = useMemo(() => accounts.filter((a) => a.is_active && !SYSTEM_KINDS.includes(a.kind)), [accounts]);
  const byId = useMemo(() => new Map(accounts.map((a) => [a.id, a])), [accounts]);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [fromAmount, setFromAmount] = useState("");
  const [toAmount, setToAmount] = useState("");
  const [fee, setFee] = useState("");
  const [comment, setComment] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const [quote, setQuote] = useState<Quote | null>(null);
  const [quoteError, setQuoteError] = useState<{ message: string; kind: string } | null>(null);
  const [quoting, setQuoting] = useState(false);
  const [listToken, setListToken] = useState(0);
  const source = byId.get(from);
  // Обмен — всегда между TJS и иностранной валютой.
  const targets = useMemo(() => usable.filter((a: Account) => source !== undefined && a.currency !== source.currency && (a.currency === BASE_CURRENCY || source.currency === BASE_CURRENCY)), [usable, source]);
  const possible = usable.some((a) => a.currency === BASE_CURRENCY) && usable.some((a) => a.currency !== BASE_CURRENCY);

  function validate(): Record<string, string> | null {
    const errors: Record<string, string> = {};
    if (!from) errors.from = t("money.transfer.accountRequired");
    if (!to) errors.to = t("money.transfer.accountRequired");
    for (const [name, raw] of [["from_amount", fromAmount], ["to_amount", toAmount]] as const) {
      const value = parseAmountInput(raw);
      if (!value || toCents(value) <= 0n) errors[name] = t("money.transfer.amountInvalid");
    }
    if (fee && !parseAmountInput(fee)) errors.fee_amount = t("money.transfer.amountInvalid");
    setLocal(errors);
    return Object.keys(errors).length === 0 ? null : errors;
  }
  const body = useCallback(
    () => ({ from_money_account_id: from, to_money_account_id: to, from_amount: parseAmountInput(fromAmount), to_amount: parseAmountInput(toAmount), ...(fee ? { fee_amount: parseAmountInput(fee) } : {}), comment: comment.trim() }),
    [from, to, fromAmount, toAmount, fee, comment],
  );
  async function loadQuote() {
    if (validate()) return;
    setQuoting(true);
    setQuoteError(null);
    try {
      setQuote(await apiFetch<Quote>("/fx-exchanges/quote", { method: "POST", body: body() }));
    } catch (err) {
      setQuote(null);
      setQuoteError(err instanceof ApiError ? { message: err.message, kind: err.kind } : { message: "", kind: "unknown" });
    } finally {
      setQuoting(false);
    }
  }
  const submit = useCallback((key: string) => apiFetch<Exchange>("/fx-exchanges", { method: "POST", idempotencyKey: key, body: body() }), [body]);
  const done = useCallback(() => {
    setFromAmount("");
    setToAmount("");
    setFee("");
    setComment("");
    setQuote(null);
    setListToken((n) => n + 1);
    reload();
  }, [reload]);
  const form = useServerForm(submit, done);
  const err = (f: string) => local[f] ?? form.fieldErrors[f];
  const columns = useMemo<Column<Exchange>[]>(() => {
    const cur = (id: string) => byId.get(id)?.currency ?? "";
    return [
      { key: "date", header: t("money.fx.date"), cell: (x) => <span className="num">{formatDate(x.executed_at, locale)}</span> },
      { key: "from", header: t("money.fx.fromAmount"), numeric: true, cell: (x) => <Money value={x.from_amount} currency={cur(x.from_money_account_id)} /> },
      { key: "to", header: t("money.fx.toAmount"), numeric: true, cell: (x) => <Money value={x.to_amount} currency={cur(x.to_money_account_id)} /> },
      { key: "rate", header: t("money.fx.rate"), numeric: true, cell: (x) => <span data-testid="fx-row-rate">{x.actual_rate}</span> },
      { key: "diff", header: t("money.fx.difference"), numeric: true, cell: (x) => <Money value={x.realized_difference} currency={BASE_CURRENCY} colored /> },
      { key: "fee", header: t("money.fx.fee"), numeric: true, cell: (x) => (x.fee_currency ? <Money value={x.fee_amount} currency={x.fee_currency} /> : "—") },
      { key: "comment", header: t("money.transfer.comment"), cell: (x) => x.comment || "—" },
    ];
  }, [t, locale, byId]);
  return (
    <div className="flex flex-col gap-4" data-testid="fx-screen">
      <PageTitle>{t("money.fx.title")}</PageTitle>
      <Loaded state={state} reload={reload}>
        {() => !possible ? <p className="text-sm text-text-secondary" data-testid="fx-unavailable">{t("money.fx.needTwo")}</p> : (
          <Card title={t("money.fx.create")}>
            <ServerForm state={form} onSubmit={() => { if (!validate()) void form.run(); }} submitLabel={t("money.fx.submit")} successText={t("money.fx.done")} testId="fx-form">
              <Select label={t("money.fx.from")} name="from_money_account_id" value={from} options={[{ value: "", label: t("money.transfer.choose") }, ...usable.map(accountOption)]} onChange={(e) => { setFrom(e.target.value); setTo(""); setQuote(null); }} />
              {err("from") ? <p role="alert" className="text-sm text-danger">{err("from")}</p> : null}
              <Select label={t("money.fx.to")} name="to_money_account_id" value={to} options={[{ value: "", label: t("money.transfer.choose") }, ...targets.map(accountOption)]} onChange={(e) => { setTo(e.target.value); setQuote(null); }} />
              {err("to") ? <p role="alert" className="text-sm text-danger">{err("to")}</p> : null}
              <Input label={t("money.fx.fromAmount")} name="from_amount" inputMode="decimal" numeric value={fromAmount} onChange={(e) => { setFromAmount(e.target.value); setQuote(null); }} error={err("from_amount")} />
              <Input label={t("money.fx.toAmount")} name="to_amount" inputMode="decimal" numeric value={toAmount} onChange={(e) => { setToAmount(e.target.value); setQuote(null); }} error={err("to_amount")} />
              <Input label={t("money.fx.fee")} name="fee_amount" inputMode="decimal" numeric value={fee} onChange={(e) => setFee(e.target.value)} error={err("fee_amount")} />
              <Input label={t("money.transfer.comment")} name="comment" value={comment} onChange={(e) => setComment(e.target.value)} />
              <div><Button variant="secondary" busy={quoting} data-testid="fx-quote" onClick={() => void loadQuote()}>{t("money.fx.quote")}</Button></div>
              <CommandError error={quoteError} testId="fx-quote-error" />
              {quote ? (
                <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm" data-testid="fx-quote-data">
                  <dt className="text-text-secondary">{t("money.fx.rate")}</dt><dd className="num text-right" data-testid="fx-rate">{quote.actual_rate}</dd>
                  <dt className="text-text-secondary">{t("money.fx.refRate")}</dt><dd className="num text-right">{quote.reference_rate ?? t("money.fx.noRef")}</dd>
                  <dt className="text-text-secondary">{t("money.fx.deviation")}</dt><dd className="num text-right">{quote.deviation_pct ?? "—"}</dd>
                  <dt className="text-text-secondary">{t("money.fx.difference")}</dt><dd className="text-right"><Money value={quote.realized_difference} currency={BASE_CURRENCY} colored /></dd>
                </dl>
              ) : null}
            </ServerForm>
          </Card>
        )}
      </Loaded>
      <Card title={t("money.fx.history")}>
        <DataList<Exchange> path="/fx-exchanges" caption={t("money.fx.history")} columns={columns} rowKey={(x) => x.id} pageSize={LIST_LIMIT} reloadToken={listToken} />
      </Card>
    </div>
  );
}
