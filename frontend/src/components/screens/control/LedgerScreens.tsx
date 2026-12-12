"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import { Table } from "@/components/ui/Table";
import { businessToday, formatDate, formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { periodFor } from "@/lib/period";
import { Loaded, PageTitle } from "../common";
import { BASE_CURRENCY, useAppLocale } from "../money/shared";

// Чтение главной книги (backend/apps/ledger/api: journal_entry_out, journal_line_out). Только директор: остальным
// ролям сервер отвечает 404, а страницы и раздел словаря для них не существуют. Проводки здесь только читаются.
interface Entry {
  id: string; number: string; fiscal_year: number; date: string; fact_date: string | null; posted_at: string; operation_type: string; status: string;
  description: string; source_type: string; source_id: string | null; reversal_of_id: string | null; reversed_by_id: string | null; adjustment_id: string | null;
  is_confidential: boolean; is_historical: boolean; doc_confirmation: string;
}
interface Line {
  line_no: number; account: string; side: "DEBIT" | "CREDIT"; currency: string; amount: string; fx_rate: string; amount_base: string; budget_item: string | null;
  payment_request_id: string | null; project_id: string | null;
}
interface EntryFull extends Entry { lines: Line[]; total_debit_base: string; total_credit_base: string }
interface AccountRow { code: string; name: string; type: string; opening?: string; debit: string; credit: string; closing?: string; balance?: string }

const enc = encodeURIComponent;
const PAGE = 50;

function EntryFlags({ e }: { e: Entry }) {
  const t = useTranslations();
  return (
    <span className="inline-flex flex-wrap gap-1">
      <span data-testid="entry-status" data-status={e.status}><Badge tone={e.status === "REVERSED" ? "danger" : "success"}>{t.has(`ledger.status.${e.status}`) ? t(`ledger.status.${e.status}`) : e.status}</Badge></span>
      {e.is_confidential ? <Badge tone="confidential">{t("ledger.confidential")}</Badge> : null}
      {e.is_historical ? <Badge tone="historical">{t("ledger.historical")}</Badge> : null}
    </span>
  );
}

/** P-143 «Журнал проводок». */
export function JournalScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const month = useMemo(() => periodFor("month", businessToday()), []);
  const [draft, setDraft] = useState({ date_from: month.date_from, date_to: month.date_to, account: "", operation_type: "", status: "" });
  const [filter, setFilter] = useState(draft);
  const [offset, setOffset] = useState(0);
  const query = Object.entries(filter).filter(([, v]) => v !== "").map(([k, v]) => `${k}=${enc(v)}`).join("&");
  const { state, reload } = useResource<{ results: Entry[] }>(`/journal-entries?limit=${PAGE}&offset=${offset}${query ? `&${query}` : ""}`);
  return (
    <div className="flex flex-col gap-4" data-testid="journal-screen">
      <PageTitle aside={<Link className="rounded-md border border-border-strong px-3 py-2 text-sm text-text" href="/ledger/accounts">{t("ledger.accountsTitle")}</Link>}>{t("ledger.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("ledger.hint")}</p>
      <Card>
        <form className="flex flex-wrap items-end gap-3" data-testid="journal-filter" onSubmit={(e) => { e.preventDefault(); setOffset(0); setFilter(draft); }}>
          <div className="w-44"><Input label={t("ledger.from")} name="date_from" type="date" value={draft.date_from} onChange={(e) => setDraft({ ...draft, date_from: e.target.value })} /></div>
          <div className="w-44"><Input label={t("ledger.to")} name="date_to" type="date" value={draft.date_to} onChange={(e) => setDraft({ ...draft, date_to: e.target.value })} /></div>
          <div className="w-32"><Input label={t("ledger.account")} name="account" inputMode="numeric" maxLength={8} value={draft.account} onChange={(e) => setDraft({ ...draft, account: e.target.value.replace(/\D/g, "") })} /></div>
          <div className="w-56"><Input label={t("ledger.operation")} name="operation_type" maxLength={40} value={draft.operation_type} onChange={(e) => setDraft({ ...draft, operation_type: e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "") })} /></div>
          <div className="w-44"><Select label={t("ledger.statusLabel")} name="status" value={draft.status} options={[{ value: "", label: t("ledger.any") }, { value: "POSTED", label: t("ledger.status.POSTED") }, { value: "REVERSED", label: t("ledger.status.REVERSED") }]} onChange={(e) => setDraft({ ...draft, status: e.target.value })} /></div>
          <Button type="submit" variant="secondary" data-testid="journal-apply">{t("ledger.apply")}</Button>
        </form>
      </Card>
      <Loaded state={state} reload={reload}>
        {(data) => (
          <>
            {data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="journal-empty">{t("ledger.empty")}</p> : (
              <div data-testid="journal-rows" data-count={data.results.length}>
                <Table
                  caption={t("ledger.title")} rows={data.results} rowKey={(e) => e.id}
                  columns={[
                    { key: "n", header: t("ledger.number"), cell: (e) => <Link className="text-accent underline" data-testid="journal-entry-link" data-operation={e.operation_type} href={`/ledger/entries/${e.id}`}>{e.number}</Link> },
                    { key: "d", header: t("ledger.date"), cell: (e) => formatDate(e.date, locale) },
                    { key: "o", header: t("ledger.operation"), cell: (e) => e.operation_type },
                    { key: "c", header: t("ledger.description"), cell: (e) => e.description || "—" },
                    { key: "s", header: t("ledger.statusLabel"), cell: (e) => <EntryFlags e={e} /> },
                  ]}
                />
              </div>
            )}
            <div className="flex items-center gap-3">
              <Button variant="ghost" disabled={offset === 0} data-testid="journal-prev" onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("ledger.prev")}</Button>
              <Button variant="ghost" disabled={data.results.length < PAGE} data-testid="journal-next" onClick={() => setOffset(offset + PAGE)}>{t("ledger.next")}</Button>
            </div>
          </>
        )}
      </Loaded>
    </div>
  );
}

/** P-144 «Проводка»: строки дебета и кредита, итоги в базовой валюте, связанное сторно. Изменить проводку нельзя. */
export function JournalEntryCard({ id }: { id: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const { state, reload } = useResource<EntryFull>(`/journal-entries/${enc(id)}`);
  return (
    <div className="flex flex-col gap-4" data-testid="entry-card">
      <Loaded state={state} reload={reload}>
        {(e) => (
          <>
            <PageTitle aside={<EntryFlags e={e} />}>{t("ledger.entryTitle", { number: e.number })}</PageTitle>
            <Card>
              <dl className="grid gap-x-6 gap-y-2 text-sm md:grid-cols-2">
                <div><dt className="text-text-secondary">{t("ledger.date")}</dt><dd>{formatDate(e.date, locale)}</dd></div>
                {e.fact_date ? <div><dt className="text-text-secondary">{t("ledger.factDate")}</dt><dd>{formatDate(e.fact_date, locale)}</dd></div> : null}
                <div><dt className="text-text-secondary">{t("ledger.postedAt")}</dt><dd>{formatDateTime(e.posted_at, locale)}</dd></div>
                <div><dt className="text-text-secondary">{t("ledger.operation")}</dt><dd data-testid="entry-operation">{e.operation_type}</dd></div>
                <div className="md:col-span-2"><dt className="text-text-secondary">{t("ledger.description")}</dt><dd>{e.description || "—"}</dd></div>
              </dl>
              <p className="mt-3 text-sm text-text-secondary">{t("ledger.immutable")}</p>
              <ul className="mt-2 flex flex-col gap-1 text-sm">
                {e.reversal_of_id ? <li><Link className="text-accent underline" data-testid="entry-reversal-of" href={`/ledger/entries/${e.reversal_of_id}`}>{t("ledger.reversalOf")}</Link></li> : null}
                {e.reversed_by_id ? <li><Link className="text-accent underline" data-testid="entry-reversed-by" href={`/ledger/entries/${e.reversed_by_id}`}>{t("ledger.reversedBy")}</Link></li> : null}
                {e.adjustment_id ? <li><Link className="text-accent underline" href={`/adjustments/${e.adjustment_id}`}>{t("ledger.adjustment")}</Link></li> : null}
              </ul>
            </Card>
            <Card title={t("ledger.lines")}>
              <div data-testid="entry-lines" data-count={e.lines.length} data-debit={e.total_debit_base} data-credit={e.total_credit_base}>
                <Table
                  caption={t("ledger.lines")} rows={e.lines} rowKey={(l) => String(l.line_no)}
                  columns={[
                    { key: "a", header: t("ledger.account"), cell: (l) => l.account },
                    { key: "dt", header: t("ledger.debit"), numeric: true, cell: (l) => (l.side === "DEBIT" ? <Money value={l.amount} currency={l.currency} /> : "") },
                    { key: "ct", header: t("ledger.credit"), numeric: true, cell: (l) => (l.side === "CREDIT" ? <Money value={l.amount} currency={l.currency} /> : "") },
                    { key: "r", header: t("ledger.rate"), numeric: true, cell: (l) => (l.currency === BASE_CURRENCY ? "—" : l.fx_rate) },
                    { key: "b", header: t("ledger.base"), numeric: true, cell: (l) => <Money value={l.amount_base} currency={BASE_CURRENCY} /> },
                    { key: "q", header: t("ledger.request"), cell: (l) => (l.payment_request_id ? <Link className="text-accent underline" href={`/requests/${l.payment_request_id}`}>{t("ledger.open")}</Link> : "—") },
                  ]}
                />
              </div>
              <p className="mt-3 text-sm" data-testid="entry-balance" data-ok={e.total_debit_base === e.total_credit_base ? "1" : "0"}>
                {t("ledger.totalDebit")}: <Money value={e.total_debit_base} currency={BASE_CURRENCY} /> · {t("ledger.totalCredit")}: <Money value={e.total_credit_base} currency={BASE_CURRENCY} />
              </p>
            </Card>
            <p className="text-sm"><Link className="underline" href="/ledger">{t("ledger.title")}</Link></p>
          </>
        )}
      </Loaded>
    </div>
  );
}

/** P-145 «План счетов и обороты»: оборотно-сальдовая ведомость за период в базовой валюте; итоги оборотов равны. */
export function AccountsTurnoverScreen() {
  const t = useTranslations();
  const month = useMemo(() => periodFor("month", businessToday()), []);
  const [draft, setDraft] = useState(month);
  const [period, setPeriod] = useState(month);
  const { state, reload } = useResource<{ results: AccountRow[]; total_debit: string; total_credit: string }>(`/trial-balance?date_from=${period.date_from}&date_to=${period.date_to}`);
  return (
    <div className="flex flex-col gap-4" data-testid="accounts-turnover-screen">
      <PageTitle>{t("ledger.accountsTitle")}</PageTitle>
      <Card>
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); setPeriod(draft); }}>
          <div className="w-44"><Input label={t("ledger.from")} name="date_from" type="date" required value={draft.date_from} onChange={(e) => setDraft({ ...draft, date_from: e.target.value })} /></div>
          <div className="w-44"><Input label={t("ledger.to")} name="date_to" type="date" required value={draft.date_to} onChange={(e) => setDraft({ ...draft, date_to: e.target.value })} /></div>
          <Button type="submit" variant="secondary" data-testid="turnover-apply">{t("ledger.apply")}</Button>
        </form>
      </Card>
      <Loaded state={state} reload={reload}>
        {(data) => (
          <>
            <div data-testid="turnover-rows" data-count={data.results.length}>
              <Table
                caption={t("ledger.accountsTitle")} rows={data.results} rowKey={(a) => a.code}
                columns={[
                  { key: "c", header: t("ledger.account"), cell: (a) => <span data-testid={`account-${a.code}`}>{a.code}</span> },
                  { key: "n", header: t("ledger.accountName"), cell: (a) => a.name },
                  { key: "t", header: t("ledger.type"), cell: (a) => (t.has(`ledger.types.${a.type}`) ? t(`ledger.types.${a.type}`) : a.type) },
                  { key: "o", header: t("ledger.opening"), numeric: true, cell: (a) => (a.opening !== undefined ? <Money value={a.opening} currency={BASE_CURRENCY} /> : "—") },
                  { key: "d", header: t("ledger.debit"), numeric: true, cell: (a) => <Money value={a.debit} currency={BASE_CURRENCY} /> },
                  { key: "k", header: t("ledger.credit"), numeric: true, cell: (a) => <Money value={a.credit} currency={BASE_CURRENCY} /> },
                  { key: "e", header: t("ledger.closing"), numeric: true, cell: (a) => (a.closing !== undefined ? <Money value={a.closing} currency={BASE_CURRENCY} /> : "—") },
                ]}
              />
            </div>
            <p className="text-sm" data-testid="turnover-totals" data-debit={data.total_debit} data-credit={data.total_credit} data-ok={data.total_debit === data.total_credit ? "1" : "0"}>
              {t("ledger.totalDebit")}: <Money value={data.total_debit} currency={BASE_CURRENCY} /> · {t("ledger.totalCredit")}: <Money value={data.total_credit} currency={BASE_CURRENCY} />
              {data.total_debit === data.total_credit ? <> · {t("ledger.balanced")}</> : <span className="text-danger"> · {t("ledger.unbalanced")}</span>}
            </p>
          </>
        )}
      </Loaded>
      <p className="text-sm"><Link className="underline" href="/ledger">{t("ledger.title")}</Link></p>
    </div>
  );
}
