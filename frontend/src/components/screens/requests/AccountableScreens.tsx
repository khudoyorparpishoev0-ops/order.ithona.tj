"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { CommandForm } from "@/components/data/CommandForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Money } from "@/components/ui/Money";
import { Table, type Column } from "@/components/ui/Table";
import { formatDate } from "@/lib/format";
import { useCommand, useResource } from "@/lib/hooks/useResource";
import { CommandError, Loaded, PageTitle } from "../common";
import { accountOption, TRANSFER_TONE, useAccounts, useAppLocale, useMe } from "../money/shared";
import { useLookup, type Req } from "./shared";

// issue_out / return_out / balances (backend/apps/accountable/api/views.py).
interface Issue { id: string; payment_request_id: string; employee_id: string; amount: string; received_amount: string | null; currency: string; status: string; purpose: string; report_due_date: string | null; issued_by: string; created_at: string }
interface Ret { id: string; payment_request_id: string; employee_id: string; amount: string; received_amount: string | null; currency: string; status: string; created_at: string }
interface CardRow { currency: string; received: string; paid: string; supplier_refunds: string; returned: string; balance: string; must_return_to_cash: string; overdue: string }
interface Balance { employee_id: string; currencies: CardRow[] }

const enc = encodeURIComponent;
const tone = (s: string) => TRANSFER_TONE[s === "SENT" ? "AWAITING_CONFIRMATION" : s] ?? "neutral";

/** Имена сотрудников доступны только директору (GET /users); остальным список не отдаётся, и имя не показывается. */
function useEmployeeNames(enabled: boolean) {
  const users = useLookup<{ id: string; full_name: string }>(enabled ? "/users" : null);
  return useCallback((id: string) => users.find((u) => u.id === id)?.full_name ?? null, [users]);
}

/** Остатки подотчёта: директор — по всем сотрудникам, остальные — только свой. Считает сервер. */
export function BalancesCard({ version = 0 }: { version?: number }) {
  const t = useTranslations();
  const me = useMe();
  const nameOf = useEmployeeNames(me?.isCeo === true);
  const { state, reload } = useResource<{ results: Balance[] }>(`/accountable/balances?v=${version}`);
  return (
    <Card title={t("acc.balances")}>
      <Loaded state={state} reload={reload}>
        {(data) => {
          const rows = data.results.flatMap((b) => b.currencies.map((c) => ({ ...c, employee_id: b.employee_id })));
          return rows.length === 0 ? <p className="text-sm text-text-secondary" data-testid="acc-balances-empty">{t("acc.noBalances")}</p> : (
            <div data-testid="acc-balances">
              <Table
                caption={t("acc.balances")} rows={rows} rowKey={(r) => `${r.employee_id}-${r.currency}`}
                columns={[
                  ...(me?.isCeo ? [{ key: "e", header: t("acc.employee"), cell: (r: (typeof rows)[number]) => <Link className="text-accent underline" href={`/accountable/employees/${r.employee_id}`}>{nameOf(r.employee_id) ?? t("acc.employee")}</Link> }] : []),
                  { key: "rec", header: t("acc.received"), numeric: true, cell: (r) => <Money value={r.received} currency={r.currency} /> },
                  { key: "paid", header: t("metric.paid"), numeric: true, cell: (r) => <Money value={r.paid} currency={r.currency} /> },
                  { key: "ref", header: t("acc.supplierRefunds"), numeric: true, cell: (r) => <Money value={r.supplier_refunds} currency={r.currency} /> },
                  { key: "ret", header: t("acc.returned"), numeric: true, cell: (r) => <Money value={r.returned} currency={r.currency} /> },
                  { key: "bal", header: t("metric.balance"), numeric: true, cell: (r) => <span data-testid={`acc-balance-${r.currency}`} data-value={r.balance}><Money value={r.balance} currency={r.currency} /></span> },
                  { key: "must", header: t("acc.mustReturn"), numeric: true, cell: (r) => <Money value={r.must_return_to_cash} currency={r.currency} /> },
                  { key: "over", header: t("acc.overdue"), numeric: true, cell: (r) => <Money value={r.overdue} currency={r.currency} /> },
                ]}
              />
            </div>
          );
        }}
      </Loaded>
    </Card>
  );
}

/** Выдачи под отчёт. Отправляет выдавший (кассир), получение подтверждает сотрудник — обе стороны, как у передач. */
export function IssuesCard({ version, onChanged }: { version: number; onChanged: () => void }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const { state, reload } = useResource<{ results: Issue[] }>(`/accountable/issues?v=${version}`);
  const cmd = useCommand(onChanged);
  const columns = useMemo<Column<Issue>[]>(
    () => [
      { key: "d", header: t("req.date"), cell: (r) => formatDate(r.created_at, locale) },
      { key: "p", header: t("acc.purpose"), cell: (r) => <Link className="text-accent underline" href={`/requests/${r.payment_request_id}`}>{r.purpose}</Link> },
      { key: "a", header: t("acc.amount"), numeric: true, cell: (r) => <Money value={r.amount} currency={r.currency} /> },
      { key: "due", header: t("acc.due"), cell: (r) => (r.report_due_date ? formatDate(r.report_due_date, locale) : "—") },
      { key: "s", header: t("req.status"), cell: (r) => <span data-testid="issue-status" data-status={r.status}><Badge tone={tone(r.status)}>{t(`acc.status.${r.status}`)}</Badge></span> },
      {
        key: "act", header: "",
        cell: (r) => {
          const path = `/accountable/issues/${enc(r.id)}`;
          return (
            <span className="flex flex-wrap gap-2">
              {me && r.status === "CREATED" && (r.issued_by === me.id || me.role === "CASHIER") ? <Button variant="secondary" data-testid="issue-send" busy={cmd.busy === `send:${r.id}`} onClick={() => void cmd.run(`send:${r.id}`, `${path}/send`)}>{t("acc.send")}</Button> : null}
              {me && r.status === "CREATED" && (r.issued_by === me.id || me.isCeo) ? <Button variant="ghost" data-testid="issue-cancel" busy={cmd.busy === `cancel:${r.id}`} onClick={() => void cmd.run(`cancel:${r.id}`, `${path}/cancel`)}>{t("acc.cancel")}</Button> : null}
              {me && r.status === "SENT" && r.employee_id === me.id ? <Button variant="secondary" data-testid="issue-confirm" busy={cmd.busy === `ok:${r.id}`} onClick={() => void cmd.run(`ok:${r.id}`, `${path}/confirm-receipt`)}>{t("acc.confirm")}</Button> : null}
            </span>
          );
        },
      },
    ],
    [t, locale, me, cmd],
  );
  return (
    <Card title={t("acc.issues")}>
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="issues-empty">{t("acc.noIssues")}</p> : <div data-testid="issues-list"><Table caption={t("acc.issues")} columns={columns} rows={data.results} rowKey={(r) => r.id} /></div>}
      </Loaded>
      <CommandError error={cmd.error} />
    </Card>
  );
}

/** Возвраты неиспользованных средств кассиру: получение подтверждает кассир (или директор). */
export function ReturnsCard({ version, onChanged }: { version: number; onChanged: () => void }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const { state, reload } = useResource<{ results: Ret[] }>(`/accountable/returns?v=${version}`);
  const cmd = useCommand(onChanged);
  const canConfirm = me?.role === "CEO" || me?.role === "CASHIER";
  return (
    <Card title={t("acc.returns")}>
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="returns-empty">{t("acc.noReturns")}</p> : (
          <div data-testid="returns-list">
            <Table
              caption={t("acc.returns")} rows={data.results} rowKey={(r) => r.id}
              columns={[
                { key: "d", header: t("req.date"), cell: (r) => formatDate(r.created_at, locale) },
                { key: "a", header: t("acc.amount"), numeric: true, cell: (r) => <Money value={r.amount} currency={r.currency} /> },
                { key: "s", header: t("req.status"), cell: (r) => <span data-testid="return-status" data-status={r.status}><Badge tone={tone(r.status)}>{t(`acc.status.${r.status}`)}</Badge></span> },
                { key: "act", header: "", cell: (r) => (canConfirm && r.status === "SENT" ? <Button variant="secondary" data-testid="return-confirm" busy={cmd.busy === r.id} onClick={() => void cmd.run(r.id, `/accountable/returns/${enc(r.id)}/confirm-receipt`)}>{t("acc.confirm")}</Button> : null) },
              ]}
            />
          </div>
        )}
      </Loaded>
      <CommandError error={cmd.error} />
    </Card>
  );
}

/** P-055 «Подотчётные средства» (директор, кассир). */
export function AccountableScreen() {
  const t = useTranslations();
  const [v, setV] = useState(0);
  const bump = useCallback(() => setV((n) => n + 1), []);
  return (
    <div className="flex flex-col gap-4" data-testid="accountable-screen">
      <PageTitle aside={<Link href="/accountable/issue" data-testid="issue-link" className="rounded-md border border-border-strong px-3 py-2 text-sm text-text">{t("acc.issueTitle")}</Link>}>{t("acc.title")}</PageTitle>
      <BalancesCard version={v} />
      <IssuesCard version={v} onChanged={bump} />
      <ReturnsCard version={v} onChanged={bump} />
    </div>
  );
}

/** P-060 «Выдача под отчёт»: по утверждённой заявке, из офисной кассы, ответственному по заявке. */
export function IssueScreen() {
  const t = useTranslations();
  const [v, setV] = useState(0);
  const bump = useCallback(() => setV((n) => n + 1), []);
  const requests = useLookup<Req>("/payment-requests?approval_status=APPROVED&is_closed=false");
  const { accounts } = useAccounts();
  const cash = accounts.filter((a) => a.is_active && a.kind === "OFFICE_CASH");
  return (
    <div className="flex flex-col gap-4" data-testid="issue-screen">
      <PageTitle>{t("acc.issueTitle")}</PageTitle>
      <CommandForm
        testId="issue-form" title={t("acc.issueNew")} submitLabel={t("acc.issueSubmit")} successText={t("acc.issueCreated")}
        fields={[
          { name: "payment_request_id", label: t("acc.request"), type: "select", required: true, options: [{ value: "", label: t("req.notSelected") }, ...requests.map((r) => ({ value: r.id, label: `${r.number} · ${r.purpose} · ${r.totals.remaining_to_pay} ${r.currency}` }))] },
          { name: "from_account_id", label: t("acc.fromCash"), type: "select", required: true, options: [{ value: "", label: t("req.notSelected") }, ...cash.map(accountOption)] },
          { name: "amount", label: t("acc.amount"), type: "amount", required: true },
          { name: "purpose", label: t("acc.purpose") },
          { name: "report_due_date", label: t("acc.due"), type: "date", hint: t("acc.dueHint") },
        ]}
        submit={(val, key) => apiFetch("/accountable/issues", { method: "POST", idempotencyKey: key, body: { payment_request_id: val.payment_request_id, from_account_id: val.from_account_id, amount: val.amount, purpose: val.purpose, ...(val.report_due_date ? { report_due_date: val.report_due_date } : {}) } })}
        onDone={bump}
      >
        <p className="text-sm text-text-secondary">{t("acc.issueHint")}</p>
      </CommandForm>
      <IssuesCard version={v} onChanged={bump} />
    </div>
  );
}

/** P-056 «Мой подотчёт» (бухгалтер): остаток, подтверждение получения, возврат кассиру. Оплата — в карточке заявки. */
export function MyAccountableScreen() {
  const t = useTranslations();
  const [v, setV] = useState(0);
  const bump = useCallback(() => setV((n) => n + 1), []);
  const issues = useLookup<Issue>(`/accountable/issues?v=${v}`);
  const options = useMemo(() => {
    const seen = new Map<string, string>();
    for (const i of issues) if (i.status === "RECEIVED" || i.status === "DISCREPANCY") seen.set(i.payment_request_id, i.purpose);
    return [...seen].map(([value, label]) => ({ value, label }));
  }, [issues]);
  return (
    <div className="flex flex-col gap-4" data-testid="my-accountable-screen">
      <PageTitle>{t("acc.myTitle")}</PageTitle>
      <BalancesCard version={v} />
      <IssuesCard version={v} onChanged={bump} />
      <CommandForm
        testId="return-funds-form" title={t("acc.returnTitle")} submitLabel={t("acc.returnSubmit")} successText={t("acc.returnCreated")}
        fields={[
          { name: "payment_request_id", label: t("acc.request"), type: "select", required: true, options: [{ value: "", label: t("req.notSelected") }, ...options] },
          { name: "amount", label: t("acc.amount"), type: "amount", required: true },
        ]}
        submit={(val, key) => apiFetch("/accountable/returns", { method: "POST", idempotencyKey: key, body: { payment_request_id: val.payment_request_id, amount: val.amount } })}
        onDone={bump}
      >
        <p className="text-sm text-text-secondary">{t("acc.returnHint")}</p>
      </CommandForm>
      <ReturnsCard version={v} onChanged={bump} />
    </div>
  );
}

/** P-057 «Подотчёт сотрудника» (директор). */
export function EmployeeAccountableScreen({ id }: { id: string }) {
  const t = useTranslations();
  const nameOf = useEmployeeNames(true);
  const { state, reload } = useResource<{ employee_id: string; currencies: CardRow[] }>(`/accountable/employees/${enc(id)}`);
  return (
    <div className="flex flex-col gap-4" data-testid="employee-accountable-screen">
      <PageTitle>{nameOf(id) ?? t("acc.employee")}</PageTitle>
      <Loaded state={state} reload={reload}>
        {(data) => data.currencies.length === 0 ? <p className="text-sm text-text-secondary">{t("acc.noBalances")}</p> : (
          <div className="grid gap-3 md:grid-cols-2">
            {data.currencies.map((c) => (
              <dl key={c.currency} className="grid grid-cols-2 gap-x-4 gap-y-1 rounded-md border border-border p-3 text-sm">
                <dt className="col-span-2 font-semibold text-text">{c.currency}</dt>
                {([["acc.received", c.received], ["metric.paid", c.paid], ["acc.supplierRefunds", c.supplier_refunds], ["acc.returned", c.returned], ["metric.balance", c.balance], ["acc.mustReturn", c.must_return_to_cash], ["acc.overdue", c.overdue]] as const).map(([k, val]) => (
                  <div key={k} className="contents"><dt className="text-text-secondary">{t(k)}</dt><dd className="text-right"><Money value={val} currency={c.currency} /></dd></div>
                ))}
              </dl>
            ))}
          </div>
        )}
      </Loaded>
    </div>
  );
}
