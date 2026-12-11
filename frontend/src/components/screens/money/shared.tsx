"use client";
import { useLocale, useTranslations } from "next-intl";
import { useMemo } from "react";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { useResource } from "@/lib/hooks/useResource";
import { DEFAULT_LOCALE, isLocale, type Locale } from "@/lib/nav/types";

// GET /money-accounts (backend/apps/treasury/api/serializers.py: account_out). Поле balance отсутствует, когда роли
// остаток не показывается (бухгалтер и банковский счёт); is_confidential приходит только директору.
export interface Account {
  id: string;
  name: string;
  kind: string;
  currency: string;
  responsible_user_id: string | null;
  is_active: boolean;
  last_reconciled_at: string | null;
  is_confidential?: boolean;
  balance?: string;
}

// transfer_out: сторона передачи. Для не-директора конфиденциальная сторона — только display («Генеральный директор»).
export interface Party { id?: string; display: string; kind?: string }
export interface Transfer {
  id: string;
  number: string;
  kind: string;
  status: string;
  from: Party;
  to: Party;
  currency: string;
  amount: string;
  received_amount: string | null;
  purpose: string;
  comment: string;
  sender_id: string;
  receiver_id: string;
  created_at: string;
  sent_at: string | null;
  confirmed_at: string | null;
  discrepancy_resolution: string | null;
}

export const TRANSFER_TONE: Record<string, BadgeTone> = { CREATED: "neutral", SENT: "transit", AWAITING_CONFIRMATION: "pending", RECEIVED: "success", DISCREPANCY: "danger", CANCELLED: "neutral" };
export const TRANSFER_STATUSES = ["CREATED", "AWAITING_CONFIRMATION", "RECEIVED", "DISCREPANCY", "CANCELLED"] as const;
/** Системные счета, с которыми пользователь напрямую не работает. */
export const SYSTEM_KINDS: readonly string[] = ["TRANSIT", "ACCOUNTABLE"];
export const BASE_CURRENCY = "TJS";
export const LIST_LIMIT = 200; // предел страницы API казначейства (limit/offset)

export function useAppLocale(): Locale {
  const raw = useLocale();
  return isLocale(raw) ? raw : DEFAULT_LOCALE;
}

interface Me { user: { id: string; role: string } }
/** Кто работает: идентификатор нужен, чтобы показывать команды только отправителю или получателю передачи. */
export function useMe() {
  const { state } = useResource<Me>("/auth/me");
  return state.phase === "ready" ? { id: state.data.user.id, role: state.data.user.role, isCeo: state.data.user.role === "CEO" } : null;
}

/** Счета, видимые роли. Фильтрует сервер: не-директор получает только свои неконфиденциальные счета. */
export function useAccounts() {
  const { state, reload } = useResource<{ results: Account[] }>(`/money-accounts?limit=${LIST_LIMIT}`);
  const accounts = useMemo(() => (state.phase === "ready" ? state.data.results : []), [state]);
  return { state, accounts, reload };
}

/**
 * Название вида счёта. Названия видов счетов директора лежат в разделе словаря, который получает только директор,
 * а в клиентском коде эти виды не перечисляются: в общий JS-бандл их названия и коды не попадают.
 */
export function useKindLabel() {
  const t = useTranslations();
  return (kind: string) => (t.has(`money.kind.${kind}`) ? t(`money.kind.${kind}`) : t.has(`moneyCeo.kind.${kind}`) ? t(`moneyCeo.kind.${kind}`) : kind);
}

export function TransferStatus({ status }: { status: string }) {
  const t = useTranslations();
  return <span data-testid="transfer-status" data-status={status}><Badge tone={TRANSFER_TONE[status] ?? "neutral"}>{t.has(`money.transfer.status.${status}`) ? t(`money.transfer.status.${status}`) : status}</Badge></span>;
}

export const accountOption = (a: Account) => ({ value: a.id, label: `${a.name} · ${a.currency}` });
