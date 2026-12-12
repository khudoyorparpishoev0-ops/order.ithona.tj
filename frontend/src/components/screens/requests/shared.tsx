"use client";
import { useTranslations } from "next-intl";
import { useMemo } from "react";
import { APPROVAL_TONE, Badge, DOCUMENT_TONE, PAYMENT_TONE } from "@/components/ui/Badge";
import { Money } from "@/components/ui/Money";
import { useResource } from "@/lib/hooks/useResource";

// request_out (backend/apps/requests/api/serializers.py). Состав totals зависит от роли: заявитель и главный инженер
// получают только «утверждено / оплачено / осталось оплатить». Отсутствующий показатель не досчитывается.
export interface Totals {
  approved: string; paid: string; remaining_to_pay: string;
  expense_recognized?: string; documents_pending_verification?: string; paid_without_verified_documents?: string;
  recognized_unpaid?: string; refunded?: string; over_limit?: string;
}
export interface RequestItem { name: string; manufacturer: string; model: string; quantity: string; unit: string; price: string; total: string }
export interface HistoryEvent { action: string; actor_id: string; comment: string; at: string; amount_before: string | null; amount_after: string | null }
export interface Req {
  id: string; number: string; created_at: string; purpose: string; initiator_id: string; responsible_id: string;
  project_id: string | null; budget_item: string; expense_category_id: string; supplier_id: string | null;
  currency: string; requested_amount: string; approved_amount: string | null; due_date: string | null; priority: string;
  comment: string; approval_status: string; payment_status: string; document_status: string; is_closed: boolean;
  totals: Totals; has_over_limit?: boolean; funding_mode?: string; budget_overrun?: boolean; can_self_close?: boolean;
  items?: RequestItem[]; history?: HistoryEvent[]; warnings?: string[];
  additional_approval_request?: { new_amount: string; reason: string; requested_by: string; requested_at: string } | null;
  verification_requested_at?: string | null;
}
export interface Payment { id: string; amount: string; currency: string; paid_on: string; paid_by: string; over_limit: boolean; comment: string; source_kind?: string; is_reversed?: boolean; journal_entry_id?: string }
export interface DocRow {
  id: string; source_document_id: string; document_id: string | null; doc_type: string; number: string; document_date: string;
  document_amount: string; amount: string; currency: string; received_on: string | null; fact_date: string | null;
  confirms_receipt: boolean; recognition_reversed?: boolean; verification_status: string; registered_by: string; comment: string;
  files?: { id: string; name: string; size: number; mime: string }[];
}
export interface Lookup { id: string; name: string }
export interface Category { id: string; name: string; kind: string; budget_item: string }

export const DOC_TYPES = ["WAYBILL", "CASH_RECEIPT", "SALES_RECEIPT", "ACCEPTANCE_ACT", "RECEIPT_SLIP", "ACKNOWLEDGEMENT", "INVOICE", "CONTRACT", "PAYMENT_ORDER", "PAYROLL_SHEET"] as const;
export const BUDGET_ITEMS = ["LABOR", "EQUIPMENT", "MATERIALS", "INSTALLATION", "SUBCONTRACTORS", "TRANSPORT", "MEALS", "TRAVEL", "EQUIPMENT_RENTAL", "OTHER"] as const;
export const PRIORITIES = ["LOW", "NORMAL", "HIGH", "URGENT"] as const;
export const APPROVAL_STATUSES = ["DRAFT", "SUBMITTED", "RETURNED", "APPROVED", "REJECTED", "CANCELLED"] as const;
export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Справочник для выбора в форме; сервер отдаёт только то, что роли разрешено (иначе 404 — список пуст). */
export function useLookup<T = Lookup>(path: string | null) {
  const { state } = useResource<{ results: T[] }>(path);
  return useMemo(() => (state.phase === "ready" ? state.data.results : []), [state]);
}

/** Три независимые оси статуса заявки и признак закрытия — всегда вместе. */
export function StatusBadges({ r }: { r: Pick<Req, "approval_status" | "payment_status" | "document_status" | "is_closed" | "has_over_limit" | "funding_mode"> }) {
  const t = useTranslations();
  return (
    <span className="flex flex-wrap gap-1" data-testid="request-statuses" data-approval={r.approval_status} data-payment={r.payment_status} data-document={r.document_status} data-closed={r.is_closed ? "true" : "false"}>
      <Badge tone={APPROVAL_TONE[r.approval_status] ?? "neutral"}>{t(`status.approval.${r.approval_status}`)}</Badge>
      <Badge tone={PAYMENT_TONE[r.payment_status] ?? "neutral"}>{t(`status.payment.${r.payment_status}`)}</Badge>
      <Badge tone={DOCUMENT_TONE[r.document_status] ?? "neutral"}>{t(`status.document.${r.document_status}`)}</Badge>
      {r.is_closed ? <Badge tone="success">{t("req.closed")}</Badge> : null}
      {r.has_over_limit ? <Badge tone="danger">{t("label.overLimit")}</Badge> : null}
      {r.funding_mode === "FUTURE_FUNDING" ? <Badge tone="unfunded">{t("reqCeo.futureFunding")}</Badge> : null}
    </span>
  );
}

const METRICS: readonly (readonly [keyof Totals, string])[] = [
  ["approved", "metric.approved"], ["paid", "metric.paid"], ["remaining_to_pay", "req.metric.remaining"],
  ["expense_recognized", "metric.recognized"], ["documents_pending_verification", "metric.pendingDocs"],
  ["paid_without_verified_documents", "metric.paidUnverified"], ["recognized_unpaid", "metric.recognizedUnpaid"],
  ["refunded", "req.metric.refunded"], ["over_limit", "label.overLimit"],
];

/** Показатели заявки: только те, что сервер прислал этой роли; значения не пересчитываются. */
export function Metrics({ totals, currency }: { totals: Totals; currency: string }) {
  const t = useTranslations();
  return (
    <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3" data-testid="request-metrics">
      {METRICS.filter(([key]) => typeof totals[key] === "string").map(([key, label]) => (
        <div key={key} className="rounded-md border border-border p-3">
          <dt className="text-sm text-text-secondary">{t(label)}</dt>
          <dd className="text-lg font-semibold" data-testid={`metric-${key}`} data-value={totals[key]}><Money value={totals[key] as string} currency={currency} /></dd>
        </div>
      ))}
    </dl>
  );
}
