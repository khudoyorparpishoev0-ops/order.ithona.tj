"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { DataList } from "@/components/data/DataList";
import { ServerForm } from "@/components/data/ServerForm";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import type { Column } from "@/components/ui/Table";
import { formatDateTime } from "@/lib/format";
import { useCommand, useResource } from "@/lib/hooks/useResource";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { parseAmountInput, toCents } from "@/lib/money";
import { TransferAdjustmentRequest } from "../control/ControlScreens";
import { CommandError, Loaded, PageTitle } from "../common";
import { accountOption, LIST_LIMIT, SYSTEM_KINDS, TRANSFER_STATUSES, TransferStatus, useAccounts, useAppLocale, useMe, type Account, type Transfer } from "./shared";

type Mode = "confirm" | "discrepancy";

/**
 * Подтверждение получения или сообщение о расхождении. Подтвердить можно только всю сумму; меньшую — отдельной
 * командой, после которой разница остаётся «в пути» до решения директора. Автоматического исправления нет.
 */
function ReceivePanel({ transfer, mode, creditAccounts, onDone, onClose }: { transfer: Transfer; mode: Mode; creditAccounts: Account[]; onDone: () => void; onClose: () => void }) {
  const t = useTranslations();
  const [received, setReceived] = useState("");
  const [credit, setCredit] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  // Передача адресована директору без счёта: счёт зачисления он выбирает сам при получении.
  const needCredit = transfer.to.id === undefined && creditAccounts.length > 0;
  const submit = useCallback(
    (key: string) => {
      const body: Record<string, string> = needCredit ? { to_money_account_id: credit } : {};
      if (mode === "discrepancy") body.received_amount = parseAmountInput(received) ?? "";
      return apiFetch<Transfer>(`/transfers/${encodeURIComponent(transfer.id)}/${mode === "confirm" ? "confirm-receipt" : "report-discrepancy"}`, { method: "POST", idempotencyKey: key, body });
    },
    [transfer.id, mode, received, credit, needCredit],
  );
  const form = useServerForm(submit, onDone);
  function onSubmit() {
    const errors: Record<string, string> = {};
    if (needCredit && !credit) errors.credit = t("money.transfer.accountRequired");
    if (mode === "discrepancy") {
      const value = parseAmountInput(received);
      if (!value || toCents(value) >= toCents(transfer.amount)) errors.received = t("money.transfer.receivedInvalid");
    }
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  return (
    <div data-testid="receive-panel">
      <Card title={t(mode === "confirm" ? "money.transfer.confirmTitle" : "money.transfer.discrepancyTitle", { number: transfer.number })}>
        <ServerForm state={form} onSubmit={onSubmit} submitLabel={t(mode === "confirm" ? "money.transfer.confirm" : "money.transfer.discrepancy")} testId="receive-form">
          <p className="text-sm text-text">
            {t(mode === "confirm" ? "money.transfer.confirmText" : "money.transfer.discrepancyText")} <Money value={transfer.amount} currency={transfer.currency} />
          </p>
          {needCredit ? (
            <>
              <Select label={t("moneyCeo.creditAccount")} name="to_money_account_id" value={credit} options={[{ value: "", label: t("money.transfer.choose") }, ...creditAccounts.map(accountOption)]} onChange={(e) => setCredit(e.target.value)} />
              {local.credit ? <p role="alert" className="text-sm text-danger">{local.credit}</p> : null}
            </>
          ) : null}
          {mode === "discrepancy" ? <Input label={t("money.transfer.receivedAmount")} name="received_amount" inputMode="decimal" numeric value={received} onChange={(e) => setReceived(e.target.value)} error={local.received ?? form.fieldErrors.received_amount} /> : null}
        </ServerForm>
        <div className="mt-3"><Button variant="ghost" onClick={onClose}>{t("money.transfer.close")}</Button></div>
      </Card>
    </div>
  );
}

/** Команды по передаче: только те, что доступны этому пользователю в текущем статусе. Окончательно проверяет сервер. */
function useTransferActions(me: ReturnType<typeof useMe>, refresh: () => void) {
  const cmd = useCommand(refresh);
  const [panel, setPanel] = useState<{ transfer: Transfer; mode: Mode } | null>(null);
  const can = (r: Transfer) => ({
    send: me !== null && r.status === "CREATED" && r.sender_id === me.id,
    cancel: me !== null && r.status === "CREATED" && (r.sender_id === me.id || me.isCeo),
    receive: me !== null && r.status === "AWAITING_CONFIRMATION" && r.receiver_id === me.id,
  });
  return { cmd, panel, setPanel, can };
}

function TransferButtons({ r, actions }: { r: Transfer; actions: ReturnType<typeof useTransferActions> }) {
  const t = useTranslations();
  const { cmd, setPanel, can } = actions;
  const c = can(r);
  const path = `/transfers/${encodeURIComponent(r.id)}`;
  return (
    <span className="flex flex-wrap gap-2">
      {c.send ? <Button variant="secondary" busy={cmd.busy === `send:${r.id}`} data-testid={`send-${r.number}`} onClick={() => void cmd.run(`send:${r.id}`, `${path}/send`)}>{t("money.transfer.send")}</Button> : null}
      {c.receive ? <Button variant="secondary" data-testid={`confirm-${r.number}`} onClick={() => setPanel({ transfer: r, mode: "confirm" })}>{t("money.transfer.confirm")}</Button> : null}
      {c.receive ? <Button variant="ghost" data-testid={`discrepancy-${r.number}`} onClick={() => setPanel({ transfer: r, mode: "discrepancy" })}>{t("money.transfer.discrepancy")}</Button> : null}
      {c.cancel ? <Button variant="ghost" busy={cmd.busy === `cancel:${r.id}`} data-testid={`cancel-${r.number}`} onClick={() => void cmd.run(`cancel:${r.id}`, `${path}/cancel`)}>{t("money.transfer.cancel")}</Button> : null}
    </span>
  );
}

function CreateTransfer({ accounts, isCeo, onCreated }: { accounts: Account[]; isCeo: boolean; onCreated: () => void }) {
  const t = useTranslations();
  const sources = useMemo(() => accounts.filter((a) => a.is_active && !SYSTEM_KINDS.includes(a.kind)), [accounts]);
  const [instant, setInstant] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [amount, setAmount] = useState("");
  const [purpose, setPurpose] = useState("");
  const [comment, setComment] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const source = sources.find((a) => a.id === from);
  // Получатель: директор выбирает счёт в той же валюте; сотрудник передаёт деньги директору, счетов которого не видит.
  const targets = useMemo(() => sources.filter((a) => a.id !== from && (!source || a.currency === source.currency)), [sources, from, source]);
  const submit = useCallback(
    (key: string) => {
      const base = { from_money_account_id: from, amount: parseAmountInput(amount), purpose: purpose.trim() };
      if (instant) return apiFetch<Transfer>("/transfers/instant", { method: "POST", idempotencyKey: key, body: { ...base, to_money_account_id: to } });
      return apiFetch<Transfer>("/transfers", { method: "POST", idempotencyKey: key, body: { ...base, comment: comment.trim(), ...(isCeo ? { to_money_account_id: to } : { to_ceo: true }) } });
    },
    [from, to, amount, purpose, comment, instant, isCeo],
  );
  const created = useCallback(() => {
    setAmount("");
    setPurpose("");
    setComment("");
    onCreated();
  }, [onCreated]);
  const form = useServerForm(submit, created);
  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!from) errors.from = t("money.transfer.accountRequired");
    if (isCeo && !to) errors.to = t("money.transfer.accountRequired");
    const value = parseAmountInput(amount);
    if (!value || toCents(value) <= 0n) errors.amount = t("money.transfer.amountInvalid");
    if (!purpose.trim() && !instant) errors.purpose = t("money.transfer.purposeRequired");
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  const err = (f: string) => local[f] ?? form.fieldErrors[f];
  if (sources.length === 0) return <p className="text-sm text-text-secondary" data-testid="no-own-accounts">{t("money.transfer.noOwnAccounts")}</p>;
  return (
    <Card title={t("money.transfer.create")}>
      <ServerForm state={form} onSubmit={onSubmit} submitLabel={t(instant ? "moneyCeo.instant.submit" : "money.transfer.createSubmit")} successText={t(instant ? "moneyCeo.instant.done" : "money.transfer.createdOk")} testId="transfer-create-form">
        {isCeo ? (
          <Select label={t("moneyCeo.instant.label")} name="mode" value={instant ? "instant" : "regular"} options={[{ value: "regular", label: t("moneyCeo.instant.regular") }, { value: "instant", label: t("moneyCeo.instant.instant") }]} onChange={(e) => setInstant(e.target.value === "instant")} />
        ) : null}
        <Select label={t("money.transfer.fromAccount")} name="from_money_account_id" value={from} options={[{ value: "", label: t("money.transfer.choose") }, ...sources.map(accountOption)]} onChange={(e) => { setFrom(e.target.value); setTo(""); }} />
        {err("from") ? <p role="alert" className="text-sm text-danger">{err("from")}</p> : null}
        {isCeo ? (
          <>
            <Select label={t("money.transfer.toAccount")} name="to_money_account_id" value={to} options={[{ value: "", label: t("money.transfer.choose") }, ...targets.map(accountOption)]} onChange={(e) => setTo(e.target.value)} />
            {err("to") ? <p role="alert" className="text-sm text-danger">{err("to")}</p> : null}
          </>
        ) : (
          <p className="text-sm text-text" data-testid="transfer-recipient">{t("money.transfer.toAccount")}: {t("money.transfer.toCeo")}</p>
        )}
        <Input label={t("money.transfer.amount")} name="amount" inputMode="decimal" numeric value={amount} onChange={(e) => setAmount(e.target.value)} error={err("amount")} />
        <Input label={t("money.transfer.purpose")} name="purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)} error={err("purpose")} />
        {instant ? null : <Input label={t("money.transfer.comment")} name="comment" value={comment} onChange={(e) => setComment(e.target.value)} />}
      </ServerForm>
    </Card>
  );
}

/** P-027: передачи денег. Список отдаёт сервер: директор видит все, сотрудник — только свои неконфиденциальные. */
export function TransfersScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const { accounts, reload: reloadAccounts } = useAccounts();
  const [reload, setReload] = useState(0);
  const refresh = useCallback(() => {
    setReload((n) => n + 1);
    reloadAccounts();
  }, [reloadAccounts]);
  const actions = useTransferActions(me, refresh);
  const { panel, setPanel, cmd } = actions;
  // Счета, на которые директор может зачислить адресованную ему передачу (признак приходит только директору).
  const creditAccounts = useMemo(() => (panel ? accounts.filter((a) => a.is_confidential === true && a.is_active && a.currency === panel.transfer.currency) : []), [accounts, panel]);
  const columns = useMemo<Column<Transfer>[]>(
    () => [
      { key: "num", header: t("money.transfer.number"), cell: (r) => <span className="num" data-testid={`transfer-${r.number}`}>{me?.isCeo ? <Link className="underline" href={`/transfers/${r.id}`}>{r.number}</Link> : r.number}</span> },
      { key: "from", header: t("money.transfer.from"), cell: (r) => r.from.display },
      { key: "to", header: t("money.transfer.to"), cell: (r) => r.to.display },
      { key: "amount", header: t("money.transfer.amount"), numeric: true, cell: (r) => <Money value={r.amount} currency={r.currency} /> },
      { key: "purpose", header: t("money.transfer.purpose"), cell: (r) => r.purpose || "—" },
      { key: "created", header: t("money.transfer.created"), cell: (r) => formatDateTime(r.created_at, locale) },
      { key: "status", header: t("money.transfer.statusLabel"), cell: (r) => <span data-testid={`status-${r.number}`}><TransferStatus status={r.status} /></span> },
      { key: "act", header: t("money.transfer.actions"), cell: (r) => <TransferButtons r={r} actions={actions} /> },
    ],
    [t, locale, me, actions],
  );
  const filters = useMemo(() => [{ name: "status", label: t("money.transfer.statusLabel"), type: "select" as const, options: TRANSFER_STATUSES.map((s) => ({ value: s, label: t(`money.transfer.status.${s}`) })) }], [t]);
  return (
    <div className="flex flex-col gap-4" data-testid="transfers-screen">
      <PageTitle>{t("money.transfer.title")}</PageTitle>
      <CommandError error={cmd.error} />
      {panel ? <ReceivePanel key={`${panel.transfer.id}:${panel.mode}`} transfer={panel.transfer} mode={panel.mode} creditAccounts={creditAccounts} onClose={() => setPanel(null)} onDone={() => { setPanel(null); refresh(); }} /> : null}
      <DataList<Transfer> path="/transfers" caption={t("money.transfer.title")} columns={columns} rowKey={(r) => r.id} filters={filters} pageSize={LIST_LIMIT} reloadToken={reload} />
      {me ? <CreateTransfer accounts={accounts} isCeo={me.isCeo} onCreated={refresh} /> : null}
    </div>
  );
}

/** P-028: карточка передачи (директор). */
export function TransferCard({ id }: { id: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const { accounts } = useAccounts();
  const { state, reload } = useResource<Transfer>(`/transfers/${encodeURIComponent(id)}`);
  const actions = useTransferActions(me, reload);
  const { panel, setPanel, cmd } = actions;
  const creditAccounts = useMemo(() => (panel ? accounts.filter((a) => a.is_confidential === true && a.is_active && a.currency === panel.transfer.currency) : []), [accounts, panel]);
  return (
    <div className="flex flex-col gap-4" data-testid="transfer-card">
      <Loaded state={state} reload={reload}>
        {(r) => (
          <>
            <PageTitle aside={<TransferStatus status={r.status} />}>{t("money.transfer.cardTitle", { number: r.number })}</PageTitle>
            <CommandError error={cmd.error} />
            <Card>
              <dl className="grid grid-cols-2 gap-2 text-sm">
                <dt className="text-text-secondary">{t("money.transfer.from")}</dt><dd>{r.from.display}</dd>
                <dt className="text-text-secondary">{t("money.transfer.to")}</dt><dd>{r.to.display}</dd>
                <dt className="text-text-secondary">{t("money.transfer.amount")}</dt><dd><Money value={r.amount} currency={r.currency} /></dd>
                {r.received_amount === null ? null : <><dt className="text-text-secondary">{t("money.transfer.received")}</dt><dd data-testid="received-amount"><Money value={r.received_amount} currency={r.currency} /></dd></>}
                <dt className="text-text-secondary">{t("money.transfer.kindLabel")}</dt><dd>{t.has(`money.transfer.kind.${r.kind}`) ? t(`money.transfer.kind.${r.kind}`) : r.kind}</dd>
                <dt className="text-text-secondary">{t("money.transfer.purpose")}</dt><dd>{r.purpose || "—"}</dd>
                <dt className="text-text-secondary">{t("money.transfer.comment")}</dt><dd>{r.comment || "—"}</dd>
                <dt className="text-text-secondary">{t("money.transfer.created")}</dt><dd>{formatDateTime(r.created_at, locale)}</dd>
                <dt className="text-text-secondary">{t("money.transfer.sent")}</dt><dd>{r.sent_at ? formatDateTime(r.sent_at, locale) : "—"}</dd>
                <dt className="text-text-secondary">{t("money.transfer.confirmed")}</dt><dd>{r.confirmed_at ? formatDateTime(r.confirmed_at, locale) : "—"}</dd>
              </dl>
              <div className="mt-3"><TransferButtons r={r} actions={actions} /></div>
              {r.status === "DISCREPANCY" && !r.discrepancy_resolution ? <p className="mt-3 text-sm text-text-secondary" data-testid="resolve-note">{t("moneyCeo.resolveNote")}</p> : null}
            </Card>
            {panel ? <ReceivePanel key={`${panel.transfer.id}:${panel.mode}`} transfer={panel.transfer} mode={panel.mode} creditAccounts={creditAccounts} onClose={() => setPanel(null)} onDone={() => { setPanel(null); reload(); }} /> : null}
            {me?.isCeo && r.status === "DISCREPANCY" && !r.discrepancy_resolution ? <TransferAdjustmentRequest transferId={r.id} onDone={reload} /> : null}
          </>
        )}
      </Loaded>
    </div>
  );
}
