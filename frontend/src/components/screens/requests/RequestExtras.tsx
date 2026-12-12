"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { CommandForm } from "@/components/data/CommandForm";
import { Button } from "@/components/ui/Button";
import { Money } from "@/components/ui/Money";
import { formatDateTime } from "@/lib/format";
import { useCommand } from "@/lib/hooks/useResource";
import { CommandError } from "../common";
import { useAppLocale } from "../money/shared";
import type { Req } from "./shared";

const enc = encodeURIComponent;

/** Замечание директора при возврате заявки на доработку — последнее событие возврата из истории. */
export function ReturnNote({ r }: { r: Req }) {
  const t = useTranslations();
  if (r.approval_status !== "RETURNED") return null;
  const last = [...(r.history ?? [])].reverse().find((e) => /return/i.test(e.action) && e.comment);
  if (!last) return null;
  return <p role="status" data-testid="return-note" className="rounded-md border border-warning bg-warning-bg p-3 text-sm text-text">{t("req.returnedNote")}: {last.comment}</p>;
}

/** Отметка «документы переданы на проверку»: ставит инициатор или ответственный; сама проверка — отдельная команда. */
export function VerificationNote({ r, canSubmit, onDone }: { r: Req; canSubmit: boolean; onDone: () => void }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const cmd = useCommand(onDone);
  if (r.verification_requested_at)
    return <p role="status" data-testid="verification-requested" className="text-sm text-text-secondary">{t("req.verificationRequested", { at: formatDateTime(r.verification_requested_at, locale) })}</p>;
  if (!canSubmit) return null;
  return (
    <div className="flex flex-col gap-1">
      <div><Button variant="secondary" data-testid="cmd-submit-verification" busy={cmd.busy === "sv"} onClick={() => void cmd.run("sv", `/payment-requests/${enc(r.id)}/submit-for-verification`)}>{t("req.cmd.submitForVerification")}</Button></div>
      <CommandError error={cmd.error} testId="submit-verification-error" />
    </div>
  );
}

/**
 * Превышение утверждённой суммы (ТЗ §13): ответственный или бухгалтер запрашивает, решает только директор.
 * Утверждение — существующей командой approve-additional, отказ — decline-additional. Строки решения лежат в разделе
 * словаря директора.
 */
export function AdditionalApprovalPanel({ r, isCeo, canRequest, onDone }: { r: Req; isCeo: boolean; canRequest: boolean; onDone: (result: unknown) => void }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const base = `/payment-requests/${enc(r.id)}`;
  const pending = r.additional_approval_request ?? null;
  if (!pending && !canRequest) return null;
  return (
    <div className="flex flex-col gap-3" data-testid="additional-panel" data-pending={pending ? "true" : "false"}>
      {pending ? (
        <p role="status" data-testid="additional-pending" data-amount={pending.new_amount} className="rounded-md border border-warning bg-warning-bg p-3 text-sm text-text">
          {t("req.additional.pending")}: <Money value={pending.new_amount} currency={r.currency} /> · {formatDateTime(pending.requested_at, locale)} — {pending.reason}
        </p>
      ) : null}
      {pending && isCeo ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <CommandForm
            title={t("reqCeo.additional.approveTitle")} testId="additional-approve-form" submitLabel={t("reqCeo.additional.submit")}
            fields={[{ name: "new_amount", label: t("reqCeo.additional.amount"), type: "amount", required: true, initial: pending.new_amount }, { name: "comment", label: t("req.reason"), required: true, initial: pending.reason }, { name: "allow_budget_overrun", label: t("reqCeo.approve.allowOverrun"), type: "checkbox" }, { name: "overrun_reason", label: t("reqCeo.approve.overrunReason") }, { name: "allow_unfunded", label: t("reqCeo.approve.allowUnfunded"), type: "checkbox" }]}
            submit={(v, key) => apiFetch(`${base}/approve-additional`, { method: "POST", idempotencyKey: key, body: { new_amount: v.new_amount, comment: v.comment, allow_budget_overrun: v.allow_budget_overrun === true, overrun_reason: v.overrun_reason, allow_unfunded: v.allow_unfunded === true } })}
            onDone={onDone}
          />
          <CommandForm
            title={t("reqCeo.additional.declineTitle")} testId="additional-decline-form" submitLabel={t("reqCeo.additional.decline")}
            fields={[{ name: "reason", label: t("req.reason"), required: true }]}
            submit={(v, key) => apiFetch(`${base}/decline-additional`, { method: "POST", idempotencyKey: key, body: { reason: v.reason } })}
            onDone={onDone}
          />
        </div>
      ) : null}
      {!pending && canRequest ? (
        <CommandForm
          title={t("req.additional.requestTitle")} testId="additional-request-form" submitLabel={t("req.additional.request")} successText={t("req.additional.requested")}
          fields={[{ name: "new_amount", label: t("req.additional.newAmount"), type: "amount", required: true }, { name: "reason", label: t("req.reason"), required: true }]}
          submit={(v, key) => apiFetch(`${base}/request-additional-approval`, { method: "POST", idempotencyKey: key, body: { new_amount: v.new_amount, reason: v.reason } })}
          onDone={onDone}
        >
          <p className="text-sm text-text-secondary">{t("req.additional.hint")}</p>
        </CommandForm>
      ) : null}
    </div>
  );
}

/** Повторное открытие закрытой заявки — только директор, с причиной; предупреждения о резерве присылает сервер. */
export function ReopenPanel({ r, onDone }: { r: Req; onDone: (result: unknown) => void }) {
  const t = useTranslations();
  return (
    <CommandForm
      title={t("reqCeo.reopen.title")} testId="reopen-form" submitLabel={t("reqCeo.reopen.submit")}
      fields={[{ name: "reason", label: t("req.reason"), required: true }]}
      submit={(v, key) => apiFetch(`/payment-requests/${enc(r.id)}/reopen`, { method: "POST", idempotencyKey: key, body: { reason: v.reason } })}
      onDone={onDone}
    >
      <p className="text-sm text-text-secondary">{t("reqCeo.reopen.hint")}</p>
    </CommandForm>
  );
}

/**
 * Запрос корректировки операции заявки (оплата, возврат поставщика, признанный расход). Номер проводки клиенту не нужен:
 * сервер находит её по операции. Проведённая операция не меняется — сторно делает утверждение директора в разделе
 * корректировок, одной транзакцией с пересчётом заявки.
 */
export function CorrectionRequest({ requestId, kind, operationId, testId }: { requestId: string; kind: "PAYMENT" | "REFUND" | "RECOGNITION"; operationId: string; testId: string }) {
  const t = useTranslations();
  const [open, setOpen] = useState(false);
  const [created, setCreated] = useState<{ adjustment_id: string; number: string } | null>(null);
  if (created) return <Link className="text-accent underline" data-testid={`${testId}-link`} href={`/adjustments/${created.adjustment_id}`}>{t("reqOps.correction.created", { number: created.number })}</Link>;
  if (!open) return <Button variant="ghost" data-testid={testId} onClick={() => setOpen(true)}>{t("reqOps.correction.open")}</Button>;
  return (
    <CommandForm
      testId={`${testId}-form`} submitLabel={t("reqOps.correction.submit")}
      fields={[{ name: "reason", label: t("req.reason"), required: true }]}
      submit={(v, key) => apiFetch(`/payment-requests/${enc(requestId)}/corrections`, { method: "POST", idempotencyKey: key, body: { kind, operation_id: operationId, reason: v.reason } })}
      onDone={(result) => setCreated(result as { adjustment_id: string; number: string })}
    >
      <p className="text-sm text-text-secondary">{t("reqOps.correction.hint")}</p>
    </CommandForm>
  );
}
