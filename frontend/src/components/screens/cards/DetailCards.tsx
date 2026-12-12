"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { CommandForm } from "@/components/data/CommandForm";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Money } from "@/components/ui/Money";
import { Table } from "@/components/ui/Table";
import { formatDate, formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { Loaded, PageTitle } from "../common";
import { UserLoginHistory } from "../control/AdminScreens";
import { useAppLocale, useMe } from "../money/shared";
import { BUDGET_ITEMS } from "../requests/shared";

type Row = Record<string, string | number | boolean | null>;
const enc = encodeURIComponent;
const DATE_TIME = new Set(["created_at", "last_login"]);
const DATES = new Set(["received_on"]);

/** Поля карточки: только перечисленные и только те, что сервер отдал этой роли; суммы — строкой Decimal. */
function Fields({ row, fields, ns, money = [], currency = "" }: { row: Row; fields: readonly string[]; ns: string; money?: readonly string[]; currency?: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  return (
    <dl className="grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-2" data-testid="card-fields">
      {fields.filter((f) => f in row).map((f) => {
        const v = row[f];
        const text = v === null || v === "" ? "—" : typeof v === "boolean" ? t(v ? "cards.yes" : "cards.no") : DATE_TIME.has(f) ? formatDateTime(String(v), locale) : DATES.has(f) ? formatDate(String(v), locale) : String(v);
        return (
          <div key={f} className="contents">
            <dt className="text-text-secondary">{t(`${ns}.${f}`)}</dt>
            <dd data-field={f} data-value={String(v ?? "")}>{money.includes(f) && typeof v === "string" ? <Money value={v} currency={currency} /> : text}</dd>
          </div>
        );
      })}
    </dl>
  );
}

const PARTY_FIELDS = ["name", "short_name", "tax_id", "contact_person", "phone", "email", "address", "notes", "default_currency", "payment_terms_days", "created_at"] as const;
const EDITABLE = ["name", "contact_person", "phone", "email", "address", "notes"] as const;

/** P-086 / P-076: карточка поставщика или заказчика. Изменяет только директор (сервер проверяет сам). */
export function CounterpartyCard({ kind, id }: { kind: "suppliers" | "customers"; id: string }) {
  const t = useTranslations();
  const me = useMe();
  const [v, setV] = useState(0);
  const { state, reload } = useResource<Row>(`/${kind}/${enc(id)}?v=${v}`);
  return (
    <div className="flex flex-col gap-4" data-testid="counterparty-card">
      <Loaded state={state} reload={reload}>
        {(row) => (
          <>
            <PageTitle aside={<Badge tone={row.is_active ? "success" : "neutral"}>{t(row.is_active ? "dir.active" : "dir.inactive")}</Badge>}>{String(row.name)}</PageTitle>
            <Card><Fields row={row} fields={PARTY_FIELDS} ns="cards.party" /></Card>
            {me?.isCeo ? (
              <CommandForm
                key={v} testId="counterparty-edit-form" title={t("cards.edit")} submitLabel={t("cards.save")} successText={t("cards.saved")}
                fields={EDITABLE.map((f) => ({ name: f, label: t(`cards.party.${f}`), initial: row[f] === null || row[f] === undefined ? "" : String(row[f]), required: f === "name" }))}
                submit={(val) => apiFetch(`/${kind}/${enc(id)}`, { method: "PATCH", body: Object.fromEntries(EDITABLE.map((f) => [f, val[f]])) })}
                onDone={() => setV((n) => n + 1)}
              />
            ) : null}
            <p className="text-sm"><Link className="underline" href={`/${kind}`}>{t(`dir.${kind}.title`)}</Link></p>
          </>
        )}
      </Loaded>
    </div>
  );
}

const USER_FIELDS = ["email", "full_name", "role", "language", "is_active", "mfa_enrolled", "requires_credential_change", "last_login", "created_at"] as const;

/** P-184: карточка пользователя (директор). Команды над учётной записью — в списке пользователей. */
export function UserCard({ id }: { id: string }) {
  const t = useTranslations();
  const { state, reload } = useResource<Row>(`/users/${enc(id)}`);
  return (
    <div className="flex flex-col gap-4" data-testid="user-card">
      <Loaded state={state} reload={reload}>
        {(row) => (
          <>
            <PageTitle>{String(row.full_name || row.email)}</PageTitle>
            <Card><Fields row={{ ...row, role: t.has(`shell.role.${String(row.role)}`) ? t(`shell.role.${String(row.role)}`) : String(row.role) }} fields={USER_FIELDS} ns="cardsCeo.user" /></Card>
            <UserLoginHistory userId={id} />
            <p className="text-sm"><Link className="underline" href="/settings/users">{t("users.title")}</Link></p>
          </>
        )}
      </Loaded>
    </div>
  );
}

const RECEIPT_FIELDS = ["number", "kind", "method", "received_on", "amount", "advance", "paid_for_accepted_work", "comment", "created_at"] as const;

/** P-078: карточка поступления (директор). Поступление — аванс или оплата принятых работ, но не выручка. */
export function ReceiptCard({ id }: { id: string }) {
  const t = useTranslations();
  const { state, reload } = useResource<Row>(`/customer-receipts/${enc(id)}`);
  return (
    <div className="flex flex-col gap-4" data-testid="receipt-card">
      <Loaded state={state} reload={reload}>
        {(row) => (
          <>
            <PageTitle>{t("cardsCeo.receiptTitle", { number: String(row.number) })}</PageTitle>
            <Card>
              <Fields row={{ ...row, kind: t.has(`recv.kinds.${String(row.kind)}`) ? t(`recv.kinds.${String(row.kind)}`) : String(row.kind) }} fields={RECEIPT_FIELDS} ns="cardsCeo.receipt" money={["amount", "advance", "paid_for_accepted_work"]} currency={String(row.currency ?? "")} />
              <p className="mt-3 text-sm text-text-secondary">{t("recv.advanceNotRevenue")}</p>
            </Card>
            <p className="text-sm"><Link className="underline" href="/receipts">{t("recv.receiptsTitle")}</Link></p>
          </>
        )}
      </Loaded>
    </div>
  );
}

interface Overrun { id: string; budget_item: string; payment_request_id: string | null; amount: string; reason: string; created_at: string }

/** Разрешения директора на превышение бюджета проекта: запись неизменяема, причина обязательна. */
export function BudgetOverruns({ projectId, currency }: { projectId: string; currency: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const [v, setV] = useState(0);
  const { state, reload } = useResource<{ results: Overrun[] }>(`/projects/${enc(projectId)}/budget-overruns?v=${v}`);
  return (
    <Card title={t("budget.overrun.title")}>
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="overruns-empty">{t("budget.overrun.empty")}</p> : (
          <div data-testid="overruns-list">
            <Table
              caption={t("budget.overrun.title")} rows={data.results} rowKey={(o) => o.id}
              columns={[
                { key: "d", header: t("budget.overrun.date"), cell: (o) => formatDateTime(o.created_at, locale) },
                { key: "i", header: t("budget.item"), cell: (o) => t(`budget.items.${o.budget_item}`) },
                { key: "a", header: t("budget.overrun.amount"), numeric: true, cell: (o) => <span data-testid="overrun-row" data-amount={o.amount}><Money value={o.amount} currency={currency} /></span> },
                { key: "r", header: t("budget.overrun.reason"), cell: (o) => o.reason || "—" },
              ]}
            />
          </div>
        )}
      </Loaded>
      <CommandForm
        testId="overrun-form" submitLabel={t("budget.overrun.submit")} successText={t("budget.overrun.done")}
        fields={[
          { name: "budget_item", label: t("budget.item"), type: "select", initial: BUDGET_ITEMS[0], options: BUDGET_ITEMS.map((i) => ({ value: i, label: t(`budget.items.${i}`) })) },
          { name: "amount", label: t("budget.overrun.amount"), type: "amount", required: true },
          { name: "reason", label: t("budget.overrun.reason"), required: true },
        ]}
        submit={(val, key) => apiFetch(`/projects/${enc(projectId)}/budget-overruns`, { method: "POST", idempotencyKey: key, body: { budget_item: val.budget_item, amount: val.amount, reason: val.reason } })}
        onDone={() => setV((n) => n + 1)}
      >
        <p className="text-sm text-text-secondary">{t("budget.overrun.hint")}</p>
      </CommandForm>
    </Card>
  );
}
