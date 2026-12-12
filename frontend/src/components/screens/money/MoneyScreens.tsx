"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { DataList } from "@/components/data/DataList";
import { ServerForm } from "@/components/data/ServerForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import { EmptyState } from "@/components/ui/States";
import { Table, type Column } from "@/components/ui/Table";
import { businessToday, formatDate, formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { parseAmountInput } from "@/lib/money";
import { Loaded, PageTitle } from "../common";
import { accountOption, BASE_CURRENCY, LIST_LIMIT, SYSTEM_KINDS, TransferStatus, useAccounts, useAppLocale, useKindLabel, type Account, type Transfer } from "./shared";

// operation_out: строка журнала счёта. side — сторона проводки по счёту денег: DEBIT — приход, CREDIT — расход.
interface Operation { entry_id: string; number: string; date: string; operation_type: string; side: string; amount: string; currency: string; description: string; status: string }

/** Журнал операций счёта: строки главной книги по этому счёту, от новых к старым. Считает и фильтрует сервер. */
export function AccountJournal({ account }: { account: Account }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const columns = useMemo<Column<Operation>[]>(
    () => [
      { key: "date", header: t("money.op.date"), cell: (o) => <span className="num">{formatDate(o.date, locale)}</span> },
      { key: "number", header: t("money.op.number"), cell: (o) => <span className="num">{o.number}</span> },
      { key: "type", header: t("money.op.type"), cell: (o) => <span>{o.operation_type}{o.status === "REVERSED" ? <> <Badge tone="warning">{t("money.op.reversed")}</Badge></> : null}</span> },
      { key: "in", header: t("money.op.in"), numeric: true, cell: (o) => (o.side === "DEBIT" ? <Money value={o.amount} currency={o.currency} /> : "") },
      { key: "out", header: t("money.op.out"), numeric: true, cell: (o) => (o.side === "CREDIT" ? <Money value={o.amount} currency={o.currency} /> : "") },
      { key: "desc", header: t("money.op.description"), cell: (o) => o.description || "—" },
    ],
    [t, locale],
  );
  return (
    <div data-testid="account-journal">
      <Card title={t("money.journalOf", { name: account.name })}>
        <DataList<Operation> path={`/money-accounts/${encodeURIComponent(account.id)}/operations`} caption={t("money.journal")} columns={columns} rowKey={(o) => `${o.entry_id}:${o.side}:${o.amount}`} pageSize={LIST_LIMIT} />
      </Card>
    </div>
  );
}

function AccountsTable({ accounts, selected, onJournal }: { accounts: Account[]; selected: string | null; onJournal: (id: string | null) => void }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const kindLabel = useKindLabel();
  const columns = useMemo<Column<Account>[]>(
    () => [
      {
        key: "name", header: t("money.name"),
        cell: (a) => (
          <span className="flex flex-wrap items-center gap-2" data-testid={`account-${a.name}`}>
            {a.name}
            {a.is_confidential ? <Badge tone="confidential">{t("label.confidential")}</Badge> : null}
            {a.is_active ? null : <Badge>{t("money.inactive")}</Badge>}
          </span>
        ),
      },
      { key: "kind", header: t("money.kindLabel"), cell: (a) => kindLabel(a.kind) },
      { key: "cur", header: t("money.currency"), cell: (a) => a.currency },
      // Остатка в ответе нет, если роли он не показывается: ячейка остаётся пустой, значение не досчитывается.
      { key: "bal", header: t("money.balance"), numeric: true, cell: (a) => (a.balance === undefined ? "—" : <span data-testid={`balance-${a.name}`}><Money value={a.balance} currency={a.currency} /></span>) },
      { key: "rec", header: t("money.lastReconciled"), cell: (a) => (a.last_reconciled_at ? formatDateTime(a.last_reconciled_at, locale) : t("money.never")) },
      {
        key: "act", header: t("money.journal"),
        cell: (a) => a.balance === undefined ? null : (
          <Button variant="ghost" data-testid={`journal-${a.name}`} onClick={() => onJournal(selected === a.id ? null : a.id)}>{t(selected === a.id ? "money.hideJournal" : "money.journal")}</Button>
        ),
      },
    ],
    [t, locale, kindLabel, selected, onJournal],
  );
  return <Table caption={t("money.account")} columns={columns} rows={accounts} rowKey={(a) => a.id} />;
}

// GET /treasury/summary — только директор.
interface FundRow { currency: string; balance_total: string; balance_on_accounts?: string; balance_with_transit?: string; in_transit: string; accountable: string; reserved_funded: string; reserved_future_funding: string; free: string }

/** Сводка по валютам: общий остаток, резервы, свободные средства. Все числа считает сервер. */
export function FundSummary() {
  const t = useTranslations();
  const { state, reload } = useResource<{ results: FundRow[] }>("/treasury/summary");
  return (
    <Card title={t("moneyCeo.summary.title")}>
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary">{t("moneyCeo.summary.empty")}</p> : (
          <div className="grid gap-3 md:grid-cols-2" data-testid="fund-summary">
            {data.results.map((r) => (
              <dl key={r.currency} className="grid grid-cols-2 gap-x-4 gap-y-1 rounded-md border border-border p-3 text-sm" data-testid={`fund-${r.currency}`}>
                <dt className="col-span-2 font-semibold text-text">{r.currency}</dt>
                {([["total", r.balance_on_accounts ?? r.balance_total], ...(r.balance_with_transit === undefined ? [] : [["withTransit", r.balance_with_transit] as const]), ["reservedFunded", r.reserved_funded], ["free", r.free], ["inTransit", r.in_transit], ["accountable", r.accountable], ["reservedFuture", r.reserved_future_funding]] as const).map(([key, value]) => (
                  <div key={key} className="contents">
                    <dt className="text-text-secondary">{t(`moneyCeo.summary.${key}`)}</dt>
                    <dd className="text-right" data-testid={`fund-${r.currency}-${key}`}><Money value={value} currency={r.currency} /></dd>
                  </div>
                ))}
              </dl>
            ))}
          </div>
        )}
      </Loaded>
    </Card>
  );
}

/**
 * Список счетов с журналом операций. kinds и ключ заголовка задаёт серверный реестр страниц, поэтому коды и названия
 * счетов директора не входят в общий клиентский код. Какие счета вернуть — решает сервер по роли.
 */
export function AccountsScreen({ titleKey, kinds, summary = false }: { titleKey: string; kinds?: readonly string[]; summary?: boolean }) {
  const t = useTranslations();
  const { state, reload } = useAccounts();
  const [journal, setJournal] = useState<string | null>(null);
  return (
    <div className="flex flex-col gap-4" data-testid="accounts-screen">
      <PageTitle>{t(titleKey)}</PageTitle>
      {summary ? <FundSummary /> : null}
      <Loaded state={state} reload={reload}>
        {(data) => {
          const rows = data.results.filter((a) => (kinds ? kinds.includes(a.kind) : true));
          const open = rows.find((a) => a.id === journal);
          return rows.length === 0 ? <EmptyState title={t("states.empty.title")} text={t("money.noAccounts")} /> : (
            <>
              <AccountsTable accounts={rows} selected={journal} onJournal={setJournal} />
              {open ? <AccountJournal account={open} /> : null}
            </>
          );
        }}
      </Loaded>
    </div>
  );
}

/** P-025: карточка банковского счёта. Бухгалтеру остаток и журнал не отдаются сервером. */
export function AccountCard({ id }: { id: string }) {
  const t = useTranslations();
  const kindLabel = useKindLabel();
  const { state, reload } = useResource<Account>(`/money-accounts/${encodeURIComponent(id)}`);
  return (
    <div className="flex flex-col gap-4" data-testid="account-card">
      <Loaded state={state} reload={reload}>
        {(a) => (
          <>
            <PageTitle>{a.name}</PageTitle>
            <Card>
              <dl className="grid grid-cols-2 gap-2 text-sm">
                <dt className="text-text-secondary">{t("money.kindLabel")}</dt><dd>{kindLabel(a.kind)}</dd>
                <dt className="text-text-secondary">{t("money.currency")}</dt><dd>{a.currency}</dd>
                {a.balance === undefined ? null : <><dt className="text-text-secondary">{t("money.balance")}</dt><dd><Money value={a.balance} currency={a.currency} /></dd></>}
              </dl>
            </Card>
            {a.balance === undefined ? null : <AccountJournal account={a} />}
          </>
        )}
      </Loaded>
    </div>
  );
}

/** P-026: деньги в пути — передачи, отправленные и ещё не подтверждённые получателем, и передачи с расхождением. */
export function InTransitScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const columns = useMemo<Column<Transfer>[]>(
    () => [
      { key: "num", header: t("money.transfer.number"), cell: (r) => <Link className="num underline" href={`/transfers/${r.id}`}>{r.number}</Link> },
      { key: "from", header: t("money.transfer.from"), cell: (r) => r.from.display },
      { key: "to", header: t("money.transfer.to"), cell: (r) => r.to.display },
      { key: "amount", header: t("money.transfer.amount"), numeric: true, cell: (r) => <Money value={r.amount} currency={r.currency} /> },
      { key: "sent", header: t("money.transfer.sent"), cell: (r) => (r.sent_at ? formatDateTime(r.sent_at, locale) : "—") },
      { key: "status", header: t("money.transfer.statusLabel"), cell: (r) => <TransferStatus status={r.status} /> },
    ],
    [t, locale],
  );
  return (
    <div className="flex flex-col gap-4" data-testid="in-transit-screen">
      <PageTitle>{t("moneyCeo.inTransitTitle")}</PageTitle>
      <FundSummary />
      {(["AWAITING_CONFIRMATION", "DISCREPANCY"] as const).map((status) => (
        <Card key={status} title={t(`money.transfer.status.${status}`)}>
          <DataList<Transfer> path={`/transfers?status=${status}`} caption={t(`money.transfer.status.${status}`)} columns={columns} rowKey={(r) => r.id} pageSize={LIST_LIMIT} emptyText={t("moneyCeo.inTransitEmpty")} />
        </Card>
      ))}
    </div>
  );
}

// reservation_out
interface Reservation { id: string; payment_request_id: string; currency: string; initial_amount: string; amount: string; funding_mode: string; status: string; created_at: string }

/** P-034: резервы под утверждённые заявки и свободные средства. Резерв — по общему фонду валюты, не по счёту. */
export function ReservationsScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const columns = useMemo<Column<Reservation>[]>(
    () => [
      { key: "req", header: t("moneyCeo.reservations.request"), cell: (r) => <span className="num">{r.payment_request_id}</span> },
      { key: "initial", header: t("moneyCeo.reservations.initial"), numeric: true, cell: (r) => <Money value={r.initial_amount} currency={r.currency} /> },
      { key: "amount", header: t("moneyCeo.reservations.amount"), numeric: true, cell: (r) => <Money value={r.amount} currency={r.currency} /> },
      { key: "mode", header: t("moneyCeo.reservations.mode"), cell: (r) => <Badge tone={r.funding_mode === "FUNDED" ? "reserve" : "unfunded"}>{t.has(`moneyCeo.reservations.${r.funding_mode}`) ? t(`moneyCeo.reservations.${r.funding_mode}`) : r.funding_mode}</Badge> },
      { key: "status", header: t("moneyCeo.reservations.status"), cell: (r) => <Badge tone={r.status === "ACTIVE" ? "info" : "neutral"}>{t.has(`moneyCeo.reservations.${r.status}`) ? t(`moneyCeo.reservations.${r.status}`) : r.status}</Badge> },
      { key: "created", header: t("moneyCeo.reservations.created"), cell: (r) => formatDateTime(r.created_at, locale) },
    ],
    [t, locale],
  );
  const filters = useMemo(() => [{ name: "status", label: t("moneyCeo.reservations.status"), type: "select" as const, options: (["ACTIVE", "RELEASED"] as const).map((s) => ({ value: s, label: t(`moneyCeo.reservations.${s}`) })) }], [t]);
  return (
    <div className="flex flex-col gap-4" data-testid="reservations-screen">
      <PageTitle>{t("moneyCeo.reservations.title")}</PageTitle>
      <FundSummary />
      <p className="text-sm text-text-secondary">{t("moneyCeo.reservations.note")}</p>
      <DataList<Reservation> path="/reservations" caption={t("moneyCeo.reservations.title")} columns={columns} rowKey={(r) => r.id} filters={filters} pageSize={LIST_LIMIT} />
    </div>
  );
}

interface UserRow { id: string; email: string; full_name: string; role: string; is_active: boolean }
const CURRENCIES = ["TJS", "USD"] as const; // активные валюты (канон)

/**
 * P-035: справочник денежных счетов и создание счёта (только директор). Перечень видов передаёт серверный реестр:
 * в общем клиентском коде виды счетов директора не перечислены.
 */
export function AccountDirectoryScreen({ kinds }: { kinds: readonly string[] }) {
  const t = useTranslations();
  const kindLabel = useKindLabel();
  const { state, reload } = useAccounts();
  const users = useResource<{ results: UserRow[] }>(`/users?limit=${LIST_LIMIT}`);
  const [kind, setKind] = useState(kinds[0] ?? "");
  const [name, setName] = useState("");
  const [currency, setCurrency] = useState<string>("TJS");
  const [responsible, setResponsible] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const [journal, setJournal] = useState<string | null>(null);
  const submit = useCallback(
    (key: string) => apiFetch<Account>("/money-accounts", { method: "POST", idempotencyKey: key, body: { kind, name: name.trim(), currency, ...(responsible ? { responsible_user_id: responsible } : {}) } }),
    [kind, name, currency, responsible],
  );
  const created = useCallback(() => {
    setName("");
    reload();
  }, [reload]);
  const form = useServerForm(submit, created);
  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!name.trim()) errors.name = t("auth.required");
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  const userOptions = useMemo(() => [{ value: "", label: t("moneyCeo.directory.none") }, ...(users.state.phase === "ready" ? users.state.data.results.filter((u) => u.is_active).map((u) => ({ value: u.id, label: `${u.full_name || u.email} · ${t(`shell.role.${u.role}`)}` })) : [])], [users.state, t]);
  return (
    <div className="flex flex-col gap-4" data-testid="account-directory">
      <PageTitle>{t("moneyCeo.directory.title")}</PageTitle>
      <Loaded state={state} reload={reload}>
        {(data) => {
          const open = data.results.find((a) => a.id === journal);
          return data.results.length === 0 ? <EmptyState title={t("states.empty.title")} text={t("money.noAccounts")} /> : (
            <>
              <AccountsTable accounts={data.results} selected={journal} onJournal={setJournal} />
              {open ? <AccountJournal account={open} /> : null}
            </>
          );
        }}
      </Loaded>
      <Card title={t("moneyCeo.directory.create")}>
        <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("moneyCeo.directory.createSubmit")} successText={t("moneyCeo.directory.created")} testId="account-create-form">
          <Select label={t("moneyCeo.directory.kind")} name="kind" value={kind} options={kinds.map((k) => ({ value: k, label: kindLabel(k) }))} onChange={(e) => setKind(e.target.value)} />
          <Input label={t("money.name")} name="name" value={name} onChange={(e) => setName(e.target.value)} error={local.name ?? form.fieldErrors.name} />
          <Select label={t("money.currency")} name="currency" value={currency} options={CURRENCIES.map((c) => ({ value: c, label: c }))} onChange={(e) => setCurrency(e.target.value)} />
          <Select label={t("moneyCeo.directory.responsible")} name="responsible_user_id" value={responsible} options={userOptions} onChange={(e) => setResponsible(e.target.value)} />
          <p className="text-sm text-text-secondary">{t("moneyCeo.directory.responsibleHint")}</p>
        </ServerForm>
      </Card>
    </div>
  );
}

/** P-036: временные начальные остатки (Дт счёт / Кт 3090). Только директор. */
export function OpeningBalancesScreen() {
  const t = useTranslations();
  const { state, accounts, reload } = useAccounts();
  const usable = useMemo(() => accounts.filter((a) => a.is_active && a.kind !== "TRANSIT"), [accounts]);
  const [account, setAccount] = useState("");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(businessToday());
  const [rate, setRate] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const [number, setNumber] = useState("");
  const current = usable.find((a) => a.id === account);
  const foreign = current !== undefined && current.currency !== BASE_CURRENCY;
  const submit = useCallback(
    (key: string) => apiFetch<{ number: string }>(`/money-accounts/${encodeURIComponent(account)}/opening-balance`, { method: "POST", idempotencyKey: key, body: { amount: parseAmountInput(amount), date, ...(foreign && rate ? { fx_rate: rate.replace(",", ".") } : {}) } }),
    [account, amount, date, rate, foreign],
  );
  const done = useCallback((res: { number: string }) => {
    setNumber(res.number);
    setAmount("");
    reload();
  }, [reload]);
  const form = useServerForm(submit, done);
  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!account) errors.account = t("money.transfer.accountRequired");
    const value = parseAmountInput(amount);
    if (!value || /^0+\.00$/.test(value)) errors.amount = t("money.transfer.amountInvalid");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) errors.date = t("auth.required");
    if (foreign && rate && !/^\d{1,12}([.,]\d{1,8})?$/.test(rate)) errors.fx_rate = t("moneyCeo.opening.rateInvalid");
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  const err = (f: string) => local[f] ?? form.fieldErrors[f];
  return (
    <div className="flex flex-col gap-4" data-testid="opening-balances">
      <PageTitle>{t("moneyCeo.opening.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("moneyCeo.opening.text")}</p>
      <Loaded state={state} reload={reload}>
        {() => (
          <Card>
            <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("moneyCeo.opening.submit")} successText={number ? t("moneyCeo.opening.done", { number }) : undefined} testId="opening-form">
              <Select label={t("money.account")} name="account" value={account} options={[{ value: "", label: t("money.transfer.choose") }, ...usable.map(accountOption)]} onChange={(e) => setAccount(e.target.value)} />
              {err("account") ? <p role="alert" className="text-sm text-danger">{err("account")}</p> : null}
              <Input label={t("money.transfer.amount")} name="amount" inputMode="decimal" numeric value={amount} onChange={(e) => setAmount(e.target.value)} error={err("amount")} />
              <Input label={t("moneyCeo.opening.date")} name="date" type="date" value={date} onChange={(e) => setDate(e.target.value)} error={err("date")} />
              {foreign ? <Input label={t("moneyCeo.opening.rate")} name="fx_rate" inputMode="decimal" numeric value={rate} onChange={(e) => setRate(e.target.value)} error={err("fx_rate")} /> : null}
            </ServerForm>
          </Card>
        )}
      </Loaded>
    </div>
  );
}

export { SYSTEM_KINDS };
