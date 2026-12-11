import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "success" | "warning" | "danger" | "info" | "reserve" | "unfunded" | "transit" | "pending" | "confidential" | "historical";

const TONE: Record<BadgeTone, string> = {
  neutral: "bg-surface-sunken text-text-secondary",
  success: "bg-success-bg text-success",
  warning: "bg-warning-bg text-warning",
  danger: "bg-danger-bg text-danger",
  info: "bg-info-bg text-info",
  reserve: "bg-finance-reserve-bg text-finance-reserve",
  unfunded: "bg-finance-unfunded-bg text-finance-unfunded",
  transit: "bg-finance-transit-bg text-finance-transit",
  pending: "bg-finance-pending-bg text-finance-pending",
  confidential: "bg-finance-confidential-bg text-finance-confidential",
  historical: "bg-finance-historical-bg text-finance-historical",
};

/** Смысл передаётся текстом, цвет — только дополнение (docs/DESIGN_SYSTEM.md). */
export function Badge({ tone = "neutral", children }: { tone?: BadgeTone; children: ReactNode }) {
  return <span className={`inline-flex items-center rounded-full px-2 py-1 text-xs font-medium ${TONE[tone]}`}>{children}</span>;
}

// Три независимых статуса заявки: согласование, оплата, документы.
export const APPROVAL_TONE: Record<string, BadgeTone> = { DRAFT: "neutral", SUBMITTED: "info", RETURNED: "warning", APPROVED: "success", REJECTED: "danger", CANCELLED: "neutral" };
export const PAYMENT_TONE: Record<string, BadgeTone> = { UNPAID: "neutral", PARTIALLY_PAID: "warning", PAID: "success", OVERPAID: "danger" };
export const DOCUMENT_TONE: Record<string, BadgeTone> = { NONE: "neutral", PARTIAL: "warning", COMPLETE: "pending", VERIFIED: "success", DISCREPANCY: "danger" };
