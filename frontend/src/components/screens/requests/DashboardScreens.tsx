"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { Card } from "@/components/ui/Card";
import { Money } from "@/components/ui/Money";
import { useResource } from "@/lib/hooks/useResource";
import { Loaded, PageTitle } from "../common";
import { FundSummary } from "../money/MoneyScreens";
import { useAccounts, useKindLabel, type Transfer } from "../money/shared";
import { BalancesCard, IssuesCard, ReturnsCard } from "./AccountableScreens";
import { RequestQueue, hasPendingDocs, paidWithoutDocs } from "./RequestScreens";

function Go({ href, children, testId }: { href: string; children: string; testId?: string }) {
  return <Link href={href} data-testid={testId} className="text-sm text-accent underline">{children}</Link>;
}

/** Передачи, ожидающие подтверждения: переход к исходным операциям. */
function PendingTransfers() {
  const t = useTranslations();
  const { state, reload } = useResource<{ results: Transfer[] }>("/transfers?status=AWAITING_CONFIRMATION&limit=200");
  return (
    <Card title={t("dash.transfersPending")}>
      <Loaded state={state} reload={reload}>
        {(data) => (
          <div className="flex flex-col gap-2" data-testid="dash-transfers" data-count={data.results.length}>
            {data.results.length === 0 ? <p className="text-sm text-text-secondary">{t("dash.nothing")}</p> : (
              <ul className="flex flex-col gap-1 text-sm">
                {data.results.map((r) => <li key={r.id} className="flex flex-wrap justify-between gap-2"><span>{r.number} · {r.from.display} → {r.to.display}</span><Money value={r.amount} currency={r.currency} /></li>)}
              </ul>
            )}
            <Go href="/transfers">{t("dash.open")}</Go>
          </div>
        )}
      </Loaded>
    </Card>
  );
}

/** Свои счета роли с остатками, которые сервер этой роли показывает. */
function OwnAccounts() {
  const t = useTranslations();
  const kindLabel = useKindLabel();
  const { state, reload } = useAccounts();
  return (
    <Card title={t("dash.myAccounts")}>
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary">{t("dash.nothing")}</p> : (
          <ul className="flex flex-col gap-1 text-sm" data-testid="dash-accounts">
            {data.results.map((a) => <li key={a.id} className="flex flex-wrap justify-between gap-2"><span>{a.name} · {kindLabel(a.kind)}</span>{a.balance === undefined ? <span>—</span> : <Money value={a.balance} currency={a.currency} />}</li>)}
          </ul>
        )}
      </Loaded>
    </Card>
  );
}

interface OverdueRow { contract_id: string; number: string; currency: string; receivable: string; overdue?: string; days_overdue?: number }
interface AdjRow { id: string; number: string; reason: string }
interface ReconRow { id: string; date: string; status: string }

/** Список с числом записей и переходом к исходным операциям; сами суммы не складываются (разные валюты считает сервер). */
function CountList<T>({ title, path, testId, href, row, pick }: { title: string; path: string; testId: string; href: string; row: (r: T) => { key: string; node: React.ReactNode }; pick?: (r: T) => boolean }) {
  const t = useTranslations();
  const { state, reload } = useResource<{ results: T[] }>(path);
  return (
    <Card title={title}>
      <Loaded state={state} reload={reload}>
        {(data) => {
          const rows = pick ? data.results.filter(pick) : data.results;
          return (
            <div className="flex flex-col gap-2" data-testid={testId} data-count={rows.length}>
              {rows.length === 0 ? <p className="text-sm text-text-secondary">{t("dash.nothing")}</p> : (
                <ul className="flex flex-col gap-1 text-sm">{rows.slice(0, 10).map((r) => { const x = row(r); return <li key={x.key} className="flex flex-wrap justify-between gap-2">{x.node}</li>; })}</ul>
              )}
              <Go href={href}>{t("dash.open")}</Go>
            </div>
          );
        }}
      </Loaded>
    </Card>
  );
}

/** Показатель, для которого ещё нет API: значение не выдумывается. */
function Pending({ title }: { title: string }) {
  const t = useTranslations();
  return <Card title={title}><p className="text-sm text-text-secondary" data-testid="dash-pending">{t("dash.noApiYet")}</p></Card>;
}

/** P-010 «Панель директора» (базовая): только показатели, которые уже считает сервер; каждый ведёт к исходным операциям. */
export function CeoDashboard() {
  const t = useTranslations();
  return (
    <div className="flex flex-col gap-4" data-testid="dashboard-ceo">
      <PageTitle>{t("dashCeo.title")}</PageTitle>
      <FundSummary />
      <div className="flex flex-wrap gap-4"><Go href="/money" testId="dash-go-money">{t("dashCeo.goMoney")}</Go><Go href="/reservations">{t("dashCeo.goReservations")}</Go><Go href="/money/in-transit">{t("dashCeo.goTransit")}</Go><Go href="/accountable">{t("dashCeo.goAccountable")}</Go><Go href="/receivables">{t("dashCeo.goReceivables")}</Go></div>
      <RequestQueue title={t("reqCeo.toApprove")} query="?approval_status=SUBMITTED" testId="dash-approve" />
      <RequestQueue title={t("reqOps.toVerify")} query="?is_closed=false" pick={hasPendingDocs} testId="dash-verify" />
      <RequestQueue title={t("reqOps.paidNoDocs")} query="?is_closed=false&approval_status=APPROVED" pick={paidWithoutDocs} testId="dash-nodocs" />
      <RequestQueue title={t("dashCeo.additional")} query="?awaiting=additional_approval" testId="dash-additional" emptyText={t("dash.nothing")} />
      <RequestQueue title={t("dashCeo.notClosed")} query="?approval_status=APPROVED&is_closed=false" testId="dash-open" emptyText={t("dash.nothing")} />
      <div className="grid gap-4 lg:grid-cols-2">
        <PendingTransfers />
        <BalancesCard />
        <CountList<OverdueRow> title={t("dashCeo.overdue")} path="/receivables?overdue=true" testId="dash-overdue" href="/receivables" row={(c) => ({ key: c.contract_id, node: <><span>{c.number} · {t("dashCeo.days", { days: c.days_overdue ?? 0 })}</span><Money value={c.overdue ?? "0.00"} currency={c.currency} /></> })} />
        <CountList<OverdueRow> title={t("dashCeo.receivable")} path="/receivables" testId="dash-receivable" href="/receivables" pick={(c) => !/^0+(\.0+)?$/.test(c.receivable)} row={(c) => ({ key: c.contract_id, node: <><span>{c.number}</span><Money value={c.receivable} currency={c.currency} /></> })} />
        <CountList<Transfer> title={t("dashCeo.transferDiscrepancies")} path="/transfers?status=DISCREPANCY&limit=200" testId="dash-transfer-disc" href="/transfers" row={(r) => ({ key: r.id, node: <><span>{r.number} · {r.from.display} → {r.to.display}</span><Money value={r.amount} currency={r.currency} /></> })} />
        <CountList<ReconRow> title={t("dashCeo.reconDiscrepancies")} path="/cash-reconciliations?limit=200" testId="dash-recon-disc" href="/reconciliation/history" pick={(r) => r.status === "DISCREPANCY"} row={(r) => ({ key: r.id, node: <span>{r.date}</span> })} />
        <CountList<AdjRow> title={t("dashCeo.adjustments")} path="/adjustments?status=REQUESTED&limit=200" testId="dash-adjustments" href="/adjustments" row={(a) => ({ key: a.id, node: <><Link className="underline num" href={`/adjustments/${a.id}`}>{a.number}</Link><span className="text-text-secondary">{a.reason}</span></> })} />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Pending title={t("dashCeo.pnl")} />
        <Pending title={t("dashCeo.calendar")} />
        <Pending title={t("dashCeo.aiAudit")} />
      </div>
    </div>
  );
}

/** P-011 «Панель кассира»: своя касса и очередь работ. */
export function CashierDashboard() {
  const t = useTranslations();
  const [v, setV] = useState(0);
  const bump = () => setV((n) => n + 1);
  return (
    <div className="flex flex-col gap-4" data-testid="dashboard-cashier">
      <PageTitle>{t("dash.cashierTitle")}</PageTitle>
      <OwnAccounts />
      <PendingTransfers />
      <RequestQueue title={t("reqOps.toPay")} query="?approval_status=APPROVED&is_closed=false" pick={(r) => r.payment_status !== "PAID" && r.payment_status !== "OVERPAID"} testId="dash-topay" />
      <IssuesCard version={v} onChanged={bump} />
      <ReturnsCard version={v} onChanged={bump} />
    </div>
  );
}

/** P-012 «Панель бухгалтера»: свой подотчёт и заявки, по которым нужны документы. */
export function AccountantDashboard() {
  const t = useTranslations();
  const [v, setV] = useState(0);
  const bump = () => setV((n) => n + 1);
  return (
    <div className="flex flex-col gap-4" data-testid="dashboard-accountant">
      <PageTitle>{t("dash.accountantTitle")}</PageTitle>
      <BalancesCard version={v} />
      <IssuesCard version={v} onChanged={bump} />
      <RequestQueue title={t("reqOps.paidNoDocs")} query="?is_closed=false&approval_status=APPROVED" pick={paidWithoutDocs} testId="dash-nodocs" />
      <RequestQueue title={t("reqOps.toVerify")} query="?is_closed=false" pick={hasPendingDocs} testId="dash-verify" />
    </div>
  );
}

/** P-013 / P-014: главный инженер и заявитель видят только свои заявки. */
export function OwnRequestsDashboard({ titleKey = "dash.ownTitle" }: { titleKey?: string }) {
  const t = useTranslations();
  return (
    <div className="flex flex-col gap-4" data-testid="dashboard-own">
      <PageTitle aside={<Link href="/requests/new" data-testid="request-new-link" className="rounded-md border border-border-strong px-3 py-2 text-sm text-text">{t("req.new")}</Link>}>{t(titleKey)}</PageTitle>
      <RequestQueue title={t("req.queue.needsAction")} query="?is_closed=false" pick={(r) => ["DRAFT", "RETURNED"].includes(r.approval_status)} testId="dash-action" />
      <RequestQueue title={t("req.queue.mine")} query="" testId="dash-mine" />
    </div>
  );
}
