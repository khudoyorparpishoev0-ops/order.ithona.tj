"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { CommandForm } from "@/components/data/CommandForm";
import { Card } from "@/components/ui/Card";
import { Money } from "@/components/ui/Money";
import { Table } from "@/components/ui/Table";
import { formatDate } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { fromCents, parseAmountInput, toCents } from "@/lib/money";
import { Input } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Select } from "@/components/ui/Select";
import { Loaded, PageTitle } from "../common";
import { SYSTEM_KINDS, useAccounts, useAppLocale, useKindLabel } from "../money/shared";

// Только директор: для остальных ролей этих адресов API, страниц и строк словаря (раздел recv) не существует.
// receivables_report / receipt_out / acceptance_out (backend/apps/receivables/api/views.py).
interface ContractRow { contract_id: string; project_id: string; number: string; currency: string; contract_amount: string; advances_received: string; accepted: string; advance_offset: string; paid_for_accepted_work: string; advance_balance: string; receivable: string; remaining_contract_value: string; overdue?: string; receivable_not_due?: string; receivable_due_date_undefined?: string; oldest_overdue_due_date?: string | null; days_overdue?: number }
interface StageRow { id: string; name: string; amount: string }
interface Receipt { id: string; number: string; kind: string; method: string; received_on: string; amount: string; currency: string; contract_id: string; paid_for_accepted_work: string; advance: string; comment: string }
interface Acceptance { id: string; number: string; accepted_on: string; amount: string; currency: string; contract_id: string; advance_offset: string; to_pay: string }

const KINDS = ["ADVANCE", "PARTIAL", "STAGE", "FINAL"] as const;
/** M-071, решение директора №82: при открытой дебиторке распределяет только директор, без автоматики.
 * Сводка — GET /customer-receipts/allocation-summary; регистрация — POST /customer-receipts с allocations[]. */
interface SummaryContract { contract_id: string; number: string; project_id: string; project_name: string; currency: string; contract_amount: string; receivable: string; advance_balance: string }
interface AllocationSummary { customer_id: string; currency: string; total_receivable: string; total_advance_balance: string; allocation_required: boolean; contracts: SummaryContract[] }
export interface AllocationInput { receivable: string; advance: string }
export type AllocationLine = { target: "RECEIVABLE" | "ADVANCE"; contract_id: string; amount: string };

/** Строит allocations[] из ввода директора. Ничего не распределяет само: пустой ввод — ошибка. */
export function buildAllocations(amount: bigint, contracts: readonly { contract_id: string; receivable: string }[], input: Readonly<Record<string, AllocationInput>>):
  { ok: true; lines: AllocationLine[] } | { ok: false; code: "allocation_required" | "allocation_sum_mismatch" | "allocation_exceeds_receivable" | "invalid_amount" } {
  const lines: AllocationLine[] = [];
  let total = 0n;
  for (const c of contracts) {
    const v = input[c.contract_id];
    if (!v) continue;
    for (const [target, raw] of [["RECEIVABLE", v.receivable], ["ADVANCE", v.advance]] as const) {
      if (!raw.trim()) continue;
      const parsed = parseAmountInput(raw);
      if (parsed === null) return { ok: false, code: "invalid_amount" };
      const cents = toCents(parsed);
      if (cents < 0n) return { ok: false, code: "invalid_amount" };
      if (cents === 0n) continue;
      if (target === "RECEIVABLE" && cents > toCents(c.receivable)) return { ok: false, code: "allocation_exceeds_receivable" };
      total += cents;
      lines.push({ target, contract_id: c.contract_id, amount: fromCents(cents) });
    }
  }
  if (lines.length === 0) return { ok: false, code: "allocation_required" };
  if (total !== amount) return { ok: false, code: "allocation_sum_mismatch" };
  return { ok: true, lines };
}

function useContracts(version: number, overdueOnly = false) {
  return useResource<{ results: ContractRow[] }>(`/receivables?v=${version}${overdueOnly ? "&overdue=true" : ""}`);
}

/** Этапы выбранного договора (необязательны): срок оплаты приёмки сервер берёт из этапа; без этапа срок не определён. */
function useStages(contractId: string) {
  const { state } = useResource<{ stages: StageRow[] }>(contractId ? `/contracts/${encodeURIComponent(contractId)}` : null);
  return contractId && state.phase === "ready" ? state.data.stages : [];
}
const positive = (v: string | undefined) => typeof v === "string" && toCents(v) > 0n;

/** P-077 «Поступления»: регистрирует только директор; наличные принимаются на счёт директора, безналичные — на банк. */
export function ReceiptsScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const kindLabel = useKindLabel();
  const [v, setV] = useState(0);
  const bump = useCallback(() => setV((n) => n + 1), []);
  const contracts = useContracts(v);
  const list = useResource<{ results: Receipt[] }>(`/customer-receipts?v=${v}`);
  const { accounts } = useAccounts();
  const rows = contracts.state.phase === "ready" ? contracts.state.data.results : [];
  const numberOf = (id: string) => rows.find((c) => c.contract_id === id)?.number ?? "—";
  const targets = accounts.filter((a) => a.is_active && !SYSTEM_KINDS.includes(a.kind));
  const [contractId, setContractId] = useState("");
  const [amountText, setAmountText] = useState("");
  const [alloc, setAlloc] = useState<Record<string, AllocationInput>>({});
  const stages = useStages(contractId);
  const contract = useResource<{ project: string; currency: string }>(contractId ? `/contracts/${encodeURIComponent(contractId)}` : null);
  const projectId = contract.state.phase === "ready" ? contract.state.data.project : "";
  const project = useResource<{ customer: string | null }>(projectId ? `/projects/${encodeURIComponent(projectId)}` : null);
  const customerId = project.state.phase === "ready" ? project.state.data.customer ?? "" : "";
  const currency = contract.state.phase === "ready" ? contract.state.data.currency : "TJS";
  const summary = useResource<AllocationSummary>(customerId ? `/customer-receipts/allocation-summary?customer_id=${encodeURIComponent(customerId)}&currency=${encodeURIComponent(currency)}&v=${v}` : null);
  const debt = summary.state.phase === "ready" && summary.state.data.allocation_required ? summary.state.data : null;
  const amountCents = (() => { const p = parseAmountInput(amountText); return p === null ? null : toCents(p); })();
  const allocated = debt ? Object.values(alloc).reduce((sum, x) => {
    for (const raw of [x.receivable, x.advance]) { const p = raw.trim() ? parseAmountInput(raw) : null; if (p !== null) sum += toCents(p); }
    return sum;
  }, 0n) : 0n;
  const setLine = (id: string, field: keyof AllocationInput, value: string) => setAlloc((a) => ({ ...a, [id]: { receivable: a[id]?.receivable ?? "", advance: a[id]?.advance ?? "", [field]: value } }));
  return (
    <div className="flex flex-col gap-4" data-testid="receipts-screen">
      <PageTitle>{t("recv.receiptsTitle")}</PageTitle>
      <CommandForm
        testId="receipt-form" title={t("recv.newReceipt")} submitLabel={t("recv.register")} successText={t("recv.registered")}
        fields={[
          { name: "contract_id", label: t("recv.contract"), type: "select", required: true, options: [{ value: "", label: t("req.notSelected") }, ...rows.map((c) => ({ value: c.contract_id, label: `${c.number} · ${c.currency}` }))] },
          ...(stages.length ? [{ name: "stage_id", label: t("recv.stage"), type: "select" as const, hint: t("recv.stageHint"), options: [{ value: "", label: t("recv.noStage") }, ...stages.map((x) => ({ value: x.id, label: x.name }))] }] : []),
          { name: "kind", label: t("recv.kind"), type: "select", initial: "ADVANCE", options: KINDS.map((k) => ({ value: k, label: t(`recv.kinds.${k}`) })) },
          { name: "money_account_id", label: t("recv.account"), type: "select", required: true, hint: t("recv.accountHint"), options: [{ value: "", label: t("req.notSelected") }, ...targets.map((a) => ({ value: a.id, label: `${a.name} · ${kindLabel(a.kind)} · ${a.currency}` }))] },
          { name: "amount", label: t("recv.amount"), type: "amount", required: true },
          { name: "received_on", label: t("recv.receivedOn"), type: "date" },
          { name: "comment", label: t("req.comment") },
        ]}
        submit={(val, key) => {
          let allocations: AllocationLine[] | undefined;
          if (debt) {
            const r = buildAllocations(toCents(String(val.amount)), debt.contracts, alloc);
            if (!r.ok) return Promise.reject(new ApiError({ status: 422, code: r.code, message: t(`recv.allocation.errors.${r.code}`) }));
            allocations = r.lines;
          }
          return apiFetch("/customer-receipts", { method: "POST", idempotencyKey: key, body: { contract_id: val.contract_id, kind: val.kind, money_account_id: val.money_account_id, amount: val.amount, comment: val.comment, ...(val.stage_id ? { stage_id: val.stage_id } : {}), ...(val.received_on ? { received_on: val.received_on } : {}), ...(allocations ? { allocations } : {}) } });
        }}
        onChange={(name, value) => { if (name === "contract_id") { setContractId(String(value)); setAlloc({}); } if (name === "amount") setAmountText(String(value)); }}
        onDone={() => { setContractId(""); setAlloc({}); setAmountText(""); bump(); }}
      >
        {debt ? (
          <div className="flex flex-col gap-2 rounded-md border border-border p-3 text-sm" data-testid="receipt-allocation">
            <p className="font-medium">{t("recv.allocation.title")}</p>
            <p>{t("recv.allocation.openDebt")}: <span data-testid="allocation-open-debt"><Money value={debt.total_receivable} currency={debt.currency} /></span> · {t("recv.asAdvance")}: <Money value={debt.total_advance_balance} currency={debt.currency} /></p>
            <p className="text-text-secondary">{t("recv.allocation.noAuto")}</p>
            {debt.contracts.map((c) => (
              <div key={c.contract_id} className="grid gap-2 sm:grid-cols-[1fr_auto_auto]" data-testid={`allocation-row-${c.number}`}>
                <div><p className="font-medium">{c.number} · {c.project_name}</p><p className="text-text-secondary">{t("recv.allocation.openDebt")}: <Money value={c.receivable} currency={c.currency} /></p>
                  {amountCents !== null && amountCents > 0n ? (
                    <div className="mt-1 flex flex-wrap gap-2">
                      {amountCents <= toCents(c.receivable) ? <Button variant="secondary" data-testid={`alloc-all-debt-${c.number}`} onClick={() => setAlloc({ [c.contract_id]: { receivable: fromCents(amountCents), advance: "" } })}>{t("recv.allocation.modes.RECEIVABLE")}</Button> : null}
                      <Button variant="secondary" data-testid={`alloc-all-advance-${c.number}`} onClick={() => setAlloc({ [c.contract_id]: { receivable: "", advance: fromCents(amountCents) } })}>{t("recv.allocation.modes.ADVANCE")}</Button>
                    </div>
                  ) : null}
                </div>
                <Input label={t("recv.allocation.toReceivable")} name={`alloc-r-${c.contract_id}`} inputMode="decimal" numeric value={alloc[c.contract_id]?.receivable ?? ""} onChange={(e) => setLine(c.contract_id, "receivable", e.target.value)} />
                <Input label={t("recv.allocation.toAdvance")} name={`alloc-a-${c.contract_id}`} inputMode="decimal" numeric value={alloc[c.contract_id]?.advance ?? ""} onChange={(e) => setLine(c.contract_id, "advance", e.target.value)} />
              </div>
            ))}
            <p data-testid="allocation-counter" data-ok={amountCents !== null && allocated === amountCents ? "true" : "false"}>{t("recv.allocation.counter", { allocated: fromCents(allocated), total: amountCents === null ? "—" : fromCents(amountCents) })}</p>
          </div>
        ) : null}
        <p className="text-sm text-text-secondary">{t("recv.advanceNotRevenue")}</p>
      </CommandForm>
      <Card title={t("recv.receiptsTitle")}>
        <Loaded state={list.state} reload={list.reload}>
          {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="receipts-empty">{t("recv.noReceipts")}</p> : (
            <div data-testid="receipts-list">
              <Table
                caption={t("recv.receiptsTitle")} rows={data.results} rowKey={(r) => r.id}
                columns={[
                  { key: "n", header: t("req.number"), cell: (r) => <Link className="underline num" data-testid={`receipt-link-${r.number}`} href={`/receipts/${r.id}`}>{r.number}</Link> },
                  { key: "d", header: t("recv.receivedOn"), cell: (r) => formatDate(r.received_on, locale) },
                  { key: "c", header: t("recv.contract"), cell: (r) => numberOf(r.contract_id) },
                  { key: "k", header: t("recv.kind"), cell: (r) => t(`recv.kinds.${r.kind}`) },
                  { key: "a", header: t("recv.amount"), numeric: true, cell: (r) => <span data-testid="receipt-row" data-amount={r.amount}><Money value={r.amount} currency={r.currency} /></span> },
                  { key: "adv", header: t("recv.asAdvance"), numeric: true, cell: (r) => <Money value={r.advance} currency={r.currency} /> },
                  { key: "w", header: t("recv.forAccepted"), numeric: true, cell: (r) => <Money value={r.paid_for_accepted_work} currency={r.currency} /> },
                ]}
              />
            </div>
          )}
        </Loaded>
      </Card>
    </div>
  );
}

/** P-079 «Дебиторская задолженность» и приёмка работ: выручка возникает только из приёмки, аванс зачитывается сам. */
export function ReceivablesScreen() {
  const t = useTranslations();
  const locale = useAppLocale();
  const [v, setV] = useState(0);
  const bump = useCallback(() => setV((n) => n + 1), []);
  const [overdueOnly, setOverdueOnly] = useState(false);
  const contracts = useContracts(v, overdueOnly);
  const all = useContracts(v);
  const [contractId, setContractId] = useState("");
  const stages = useStages(contractId);
  const list = useResource<{ results: Acceptance[] }>(`/work-acceptances?v=${v}`);
  const rows = all.state.phase === "ready" ? all.state.data.results : [];
  const numberOf = (id: string) => rows.find((c) => c.contract_id === id)?.number ?? "—";
  return (
    <div className="flex flex-col gap-4" data-testid="receivables-screen">
      <PageTitle>{t("recv.title")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("recv.receivableHint")}</p>
      <p className="text-sm text-text-secondary">{t("recv.overdueHint")}</p>
      <div className="max-w-xs"><Select label={t("recv.show")} name="overdue_filter" value={overdueOnly ? "true" : ""} options={[{ value: "", label: t("recv.showAll") }, { value: "true", label: t("recv.showOverdue") }]} onChange={(e) => setOverdueOnly(e.target.value === "true")} /></div>
      <Loaded state={contracts.state} reload={contracts.reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="receivables-empty">{t(overdueOnly ? "recv.noOverdue" : "recv.noContracts")}</p> : (
          <div data-testid="receivables-table">
            <Table
              caption={t("recv.title")} rows={data.results} rowKey={(c) => c.contract_id}
              columns={[
                { key: "n", header: t("recv.contract"), cell: (c) => c.number },
                { key: "amt", header: t("recv.contractAmount"), numeric: true, cell: (c) => <Money value={c.contract_amount} currency={c.currency} /> },
                { key: "adv", header: t("recv.advances"), numeric: true, cell: (c) => <Money value={c.advances_received} currency={c.currency} /> },
                { key: "acc", header: t("recv.accepted"), numeric: true, cell: (c) => <span data-testid={`accepted-${c.number}`} data-value={c.accepted}><Money value={c.accepted} currency={c.currency} /></span> },
                { key: "off", header: t("recv.offset"), numeric: true, cell: (c) => <Money value={c.advance_offset} currency={c.currency} /> },
                { key: "ab", header: t("recv.advanceBalance"), numeric: true, cell: (c) => <span data-testid={`advance-${c.number}`} data-value={c.advance_balance}><Money value={c.advance_balance} currency={c.currency} /></span> },
                { key: "due", header: t("recv.receivable"), numeric: true, cell: (c) => <span data-testid={`receivable-${c.number}`} data-value={c.receivable}><Money value={c.receivable} currency={c.currency} /></span> },
                { key: "ovd", header: t("recv.overdue"), numeric: true, cell: (c) => (c.overdue === undefined ? "—" : <span data-testid={`overdue-${c.number}`} data-value={c.overdue} data-days={c.days_overdue ?? 0} className="flex flex-col items-end"><Money value={c.overdue} currency={c.currency} />{positive(c.overdue) ? <Badge tone="danger">{t("recv.daysOverdue", { days: c.days_overdue ?? 0 })}{c.oldest_overdue_due_date ? ` · ${formatDate(c.oldest_overdue_due_date, locale)}` : ""}</Badge> : null}</span>) },
                { key: "nd", header: t("recv.notDue"), numeric: true, cell: (c) => (c.receivable_not_due === undefined ? "—" : <Money value={c.receivable_not_due} currency={c.currency} />) },
                { key: "und", header: t("recv.dueUndefined"), numeric: true, cell: (c) => (c.receivable_due_date_undefined === undefined ? "—" : <span data-testid={`undefined-${c.number}`} data-value={c.receivable_due_date_undefined}><Money value={c.receivable_due_date_undefined} currency={c.currency} /></span>) },
                { key: "rest", header: t("recv.remaining"), numeric: true, cell: (c) => <Money value={c.remaining_contract_value} currency={c.currency} /> },
              ]}
            />
          </div>
        )}
      </Loaded>
      <CommandForm
        testId="acceptance-form" title={t("recv.newAcceptance")} submitLabel={t("recv.accept")} successText={t("recv.acceptedDone")}
        fields={[
          { name: "contract_id", label: t("recv.contract"), type: "select", required: true, options: [{ value: "", label: t("req.notSelected") }, ...rows.map((c) => ({ value: c.contract_id, label: `${c.number} · ${c.currency}` }))] },
          ...(stages.length ? [{ name: "stage_id", label: t("recv.stage"), type: "select" as const, hint: t("recv.stageHint"), options: [{ value: "", label: t("recv.noStage") }, ...stages.map((x) => ({ value: x.id, label: x.name }))] }] : []),
          { name: "amount", label: t("recv.acceptedAmount"), type: "amount", required: true },
          { name: "accepted_on", label: t("recv.acceptedOn"), type: "date" },
          { name: "comment", label: t("req.comment") },
        ]}
        submit={(val, key) => apiFetch("/work-acceptances", { method: "POST", idempotencyKey: key, body: { contract_id: val.contract_id, amount: val.amount, comment: val.comment, ...(val.stage_id ? { stage_id: val.stage_id } : {}), ...(val.accepted_on ? { accepted_on: val.accepted_on } : {}) } })}
        onChange={(name, value) => { if (name === "contract_id") setContractId(String(value)); }}
        onDone={() => { setContractId(""); bump(); }}
      >
        <p className="text-sm text-text-secondary">{t("recv.acceptanceHint")}</p>
      </CommandForm>
      <Card title={t("recv.acceptances")}>
        <Loaded state={list.state} reload={list.reload}>
          {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary">{t("recv.noAcceptances")}</p> : (
            <Table
              caption={t("recv.acceptances")} rows={data.results} rowKey={(a) => a.id}
              columns={[
                { key: "n", header: t("req.number"), cell: (a) => a.number },
                { key: "d", header: t("recv.acceptedOn"), cell: (a) => formatDate(a.accepted_on, locale) },
                { key: "c", header: t("recv.contract"), cell: (a) => numberOf(a.contract_id) },
                { key: "a", header: t("recv.acceptedAmount"), numeric: true, cell: (a) => <Money value={a.amount} currency={a.currency} /> },
                { key: "o", header: t("recv.offset"), numeric: true, cell: (a) => <Money value={a.advance_offset} currency={a.currency} /> },
                { key: "p", header: t("recv.toPay"), numeric: true, cell: (a) => <Money value={a.to_pay} currency={a.currency} /> },
              ]}
            />
          )}
        </Loaded>
      </Card>
    </div>
  );
}
