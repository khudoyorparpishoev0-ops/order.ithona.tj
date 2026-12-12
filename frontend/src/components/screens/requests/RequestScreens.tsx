"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { registerRequestDocument } from "@/lib/api/upload";
import { CommandForm, type Field, type Values } from "@/components/data/CommandForm";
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
import { formatDate, formatDateTime } from "@/lib/format";
import { useCommand, useResource } from "@/lib/hooks/useResource";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { lineTotal, parseAmountInput, sumMoney, toCents } from "@/lib/money";
import { CommandError, Loaded, PageTitle } from "../common";
import { accountOption, useAccounts, useAppLocale, useMe } from "../money/shared";
import { AdditionalApprovalPanel, CorrectionRequest, ReopenPanel, ReturnNote, VerificationNote } from "./RequestExtras";
import { APPROVAL_STATUSES, BUDGET_ITEMS, DOC_TYPES, Metrics, PRIORITIES, StatusBadges, useLookup, type Category, type DocRow, type Payment, type Req } from "./shared";

const enc = encodeURIComponent;
// GET /payment-requests/{id}/supplier-refunds (backend/apps/requests/api/serializers.py: refund_out).
interface Refund { id: string; amount: string; currency: string; received_on: string; received_by: string; comment: string; is_reversed: boolean }

/** Таблица заявок: общая для списка, очередей и панелей. Какие заявки вернуть — решает сервер по роли. */
export function RequestsTable({ rows, caption }: { rows: readonly Req[]; caption: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const columns = useMemo<Column<Req>[]>(
    () => [
      { key: "num", header: t("req.number"), cell: (r) => <Link className="text-accent underline" data-testid={`request-${r.number}`} href={`/requests/${r.id}`}>{r.number}</Link> },
      { key: "date", header: t("req.date"), cell: (r) => formatDate(r.created_at, locale) },
      { key: "purpose", header: t("req.purpose"), cell: (r) => r.purpose },
      { key: "asked", header: t("req.requested"), numeric: true, cell: (r) => <Money value={r.requested_amount} currency={r.currency} /> },
      { key: "appr", header: t("metric.approved"), numeric: true, cell: (r) => (r.approved_amount ? <Money value={r.approved_amount} currency={r.currency} /> : "—") },
      { key: "paid", header: t("metric.paid"), numeric: true, cell: (r) => <Money value={r.totals.paid} currency={r.currency} /> },
      { key: "st", header: t("req.status"), cell: (r) => <StatusBadges r={r} /> },
    ],
    [t, locale],
  );
  return <Table caption={caption} columns={columns} rows={rows} rowKey={(r) => r.id} />;
}

/** Очередь заявок по запросу к серверу с необязательным отбором по присланным показателям (без пересчёта сумм). */
export function RequestQueue({ title, query, pick, testId, emptyText }: { title: string; query: string; pick?: (r: Req) => boolean; testId: string; emptyText?: string }) {
  const t = useTranslations();
  const { state, reload } = useResource<{ results: Req[] }>(`/payment-requests${query}`);
  return (
    <Card title={title}>
      <Loaded state={state} reload={reload}>
        {(data) => {
          const rows = pick ? data.results.filter(pick) : data.results;
          return (
            <div data-testid={testId} data-count={rows.length}>
              {rows.length === 0 ? <p className="text-sm text-text-secondary">{emptyText ?? t("req.queueEmpty")}</p> : <RequestsTable rows={rows} caption={title} />}
            </div>
          );
        }}
      </Loaded>
    </Card>
  );
}

/** P-040 «Заявки»: заявитель и главный инженер видят свои, бухгалтер — свои и назначенные, директор — все. */
export function RequestsList() {
  const t = useTranslations();
  const me = useMe();
  const canCreate = me !== null && me.role !== "CASHIER"; // P-041 кассиру недоступна
  const locale = useAppLocale();
  const columns = useMemo<Column<Req>[]>(
    () => [
      { key: "num", header: t("req.number"), cell: (r) => <Link className="text-accent underline" data-testid={`request-${r.number}`} href={`/requests/${r.id}`}>{r.number}</Link> },
      { key: "date", header: t("req.date"), cell: (r) => formatDate(r.created_at, locale) },
      { key: "purpose", header: t("req.purpose"), cell: (r) => <span data-testid={`purpose-${r.purpose}`}>{r.purpose}</span> },
      { key: "asked", header: t("req.requested"), numeric: true, cell: (r) => <Money value={r.requested_amount} currency={r.currency} /> },
      { key: "appr", header: t("metric.approved"), numeric: true, cell: (r) => (r.approved_amount ? <Money value={r.approved_amount} currency={r.currency} /> : "—") },
      { key: "paid", header: t("metric.paid"), numeric: true, cell: (r) => <Money value={r.totals.paid} currency={r.currency} /> },
      { key: "st", header: t("req.status"), cell: (r) => <StatusBadges r={r} /> },
    ],
    [t, locale],
  );
  return (
    <div className="flex flex-col gap-4" data-testid="requests-screen">
      <PageTitle aside={canCreate ? <Link href="/requests/new" data-testid="request-new-link" className="rounded-md border border-border-strong px-3 py-2 text-sm text-text">{t("req.new")}</Link> : null}>{t("req.title")}</PageTitle>
      <DataList<Req>
        path="/payment-requests"
        caption={t("req.title")}
        columns={columns}
        rowKey={(r) => r.id}
        filters={[
          { name: "awaiting", label: t("req.awaiting.label"), type: "select", options: [{ value: "", label: t("req.all") }, { value: "additional_approval", label: t("req.awaiting.additional_approval") }, { value: "verification", label: t("req.awaiting.verification") }] },
          { name: "approval_status", label: t("req.status"), type: "select", options: [{ value: "", label: t("req.all") }, ...APPROVAL_STATUSES.map((s) => ({ value: s, label: t(`status.approval.${s}`) }))] },
          { name: "is_closed", label: t("req.closedFilter"), type: "select", options: [{ value: "", label: t("req.all") }, { value: "false", label: t("req.open") }, { value: "true", label: t("req.closed") }] },
        ]}
      />
    </div>
  );
}

interface ItemDraft { name: string; manufacturer: string; model: string; quantity: string; unit: string; price: string }
const EMPTY_ITEM: ItemDraft = { name: "", manufacturer: "", model: "", quantity: "", unit: "", price: "" };

/** P-041 «Новая заявка»: черновик или сразу отправка директору. Сумму позиций считает и проверяет сервер. */
export function RequestNew({ existing }: { existing?: Req } = {}) {
  const t = useTranslations();
  const router = useRouter();
  const categories = useLookup<Category>("/expense-categories");
  const projects = useLookup("/projects/lookup");
  const suppliers = useLookup("/suppliers/lookup");
  const [h, setH] = useState(() => ({ purpose: existing?.purpose ?? "", expense_category_id: existing?.expense_category_id ?? "", project_id: existing?.project_id ?? "", budget_item: existing?.budget_item ?? "", supplier_id: existing?.supplier_id ?? "", currency: existing?.currency ?? "TJS", requested_amount: existing?.requested_amount ?? "", due_date: existing?.due_date ?? "", priority: existing?.priority ?? "NORMAL", comment: existing?.comment ?? "" }));
  const [items, setItems] = useState<ItemDraft[]>(() => (existing?.items ?? []).map((i) => ({ name: i.name, manufacturer: i.manufacturer, model: i.model, quantity: i.quantity.replace(/\.?0+$/, ""), unit: i.unit, price: i.price })));
  const [local, setLocal] = useState<Record<string, string>>({});
  const [andSubmit, setAndSubmit] = useState(false);
  const set = (k: keyof typeof h, v: string) => setH((s) => ({ ...s, [k]: v }));
  const category = categories.find((c) => c.id === h.expense_category_id);
  const totals = items.map((i) => lineTotal(i.quantity, i.price));
  const itemsSum = items.length > 0 && totals.every((x): x is string => x !== null) ? sumMoney(totals) : null;

  const submit = useCallback(
    async (key: string) => {
      const amount = itemsSum ?? parseAmountInput(h.requested_amount);
      // Правка своей заявки (черновик или возвращённая) — PATCH; очищенные поля отправляются явным null.
      const created = await apiFetch<Req>(existing ? `/payment-requests/${enc(existing.id)}` : "/payment-requests", {
        method: existing ? "PATCH" : "POST",
        idempotencyKey: key,
        body: {
          purpose: h.purpose.trim(), expense_category_id: h.expense_category_id, requested_amount: amount, currency: h.currency, priority: h.priority, comment: h.comment.trim(),
          ...(h.project_id ? { project_id: h.project_id, budget_item: h.budget_item || category?.budget_item || "" } : existing ? { project_id: null } : {}),
          ...(h.supplier_id ? { supplier_id: h.supplier_id } : existing ? { supplier_id: null } : {}),
          ...(h.due_date ? { due_date: h.due_date } : existing ? { due_date: null } : {}),
          items: items.map((i) => ({ name: i.name.trim(), manufacturer: i.manufacturer.trim(), model: i.model.trim(), quantity: i.quantity.replace(",", "."), unit: i.unit.trim(), price: parseAmountInput(i.price) })),
        },
      });
      // Отправка — отдельная команда со своим ключом, производным от ключа формы: повтор не создаёт второй заявки.
      if (andSubmit) await apiFetch(`/payment-requests/${enc(created.id)}/submit`, { method: "POST", idempotencyKey: `${key}-submit`, body: {} });
      return created;
    },
    [h, items, itemsSum, category, andSubmit, existing],
  );
  const form = useServerForm(submit, (created) => router.push(`/requests/${created.id}`));
  function validate(): boolean {
    const errors: Record<string, string> = {};
    if (!h.purpose.trim()) errors.purpose = t("auth.required");
    if (!h.expense_category_id) errors.expense_category_id = t("auth.required");
    if (category?.kind === "PROJECT" && !h.project_id) errors.project_id = t("req.projectRequired");
    if (items.length === 0) {
      const v = parseAmountInput(h.requested_amount);
      if (!v || toCents(v) <= 0n) errors.requested_amount = t("form.amountInvalid");
    } else if (itemsSum === null || items.some((i) => !i.name.trim())) errors.items = t("req.itemsInvalid");
    setLocal(errors);
    return Object.keys(errors).length === 0;
  }
  const err = (f: string) => local[f] ?? form.fieldErrors[f];
  const opt = (rows: readonly { id: string; name: string }[]) => [{ value: "", label: t("req.notSelected") }, ...rows.map((r) => ({ value: r.id, label: r.name }))];
  const setItem = (idx: number, k: keyof ItemDraft, v: string) => setItems((rows) => rows.map((r, i) => (i === idx ? { ...r, [k]: v } : r)));

  return (
    <div className="flex flex-col gap-4" data-testid={existing ? "request-edit-screen" : "request-new-screen"}>
      <PageTitle>{existing ? t("req.editTitle", { number: existing.number }) : t("req.new")}</PageTitle>
      <Card>
        <ServerForm state={form} onSubmit={() => { if (validate()) void form.run(); }} submitLabel={t(andSubmit ? "req.saveAndSubmit" : existing ? "req.saveChanges" : "req.saveDraft")} testId="request-form">
          <Input label={t("req.purpose")} name="purpose" value={h.purpose} onChange={(e) => set("purpose", e.target.value)} error={err("purpose")} />
          <div>
            <Select label={t("req.category")} name="expense_category_id" value={h.expense_category_id} options={opt(categories)} onChange={(e) => set("expense_category_id", e.target.value)} />
            {err("expense_category_id") ? <p role="alert" className="text-sm text-danger">{err("expense_category_id")}</p> : null}
          </div>
          <div>
            <Select label={t("req.project")} name="project_id" value={h.project_id} options={opt(projects)} onChange={(e) => set("project_id", e.target.value)} />
            {err("project_id") ? <p role="alert" className="text-sm text-danger">{err("project_id")}</p> : null}
          </div>
          {h.project_id && t.has("reqBudget.budgetItem") ? <Select label={t("reqBudget.budgetItem")} name="budget_item" value={h.budget_item || category?.budget_item || ""} options={[{ value: "", label: t("req.notSelected") }, ...BUDGET_ITEMS.map((b) => ({ value: b, label: t(`reqBudget.items.${b}`) }))]} onChange={(e) => set("budget_item", e.target.value)} /> : null}
          <Select label={t("req.supplier")} name="supplier_id" value={h.supplier_id} options={opt(suppliers)} onChange={(e) => set("supplier_id", e.target.value)} />
          <Select label={t("req.currency")} name="currency" value={h.currency} options={["TJS", "USD"].map((c) => ({ value: c, label: c }))} onChange={(e) => set("currency", e.target.value)} />
          <fieldset className="flex flex-col gap-3 rounded-md border border-border p-3" data-testid="request-items">
            <legend className="px-1 text-sm font-medium text-text">{t("req.positions")}</legend>
            {items.map((i, idx) => (
              <div key={idx} className="grid grid-cols-1 gap-2 border-b border-border pb-3 sm:grid-cols-2 lg:grid-cols-6" data-testid={`item-${idx}`}>
                <Input label={t("req.item.name")} name={`item-name-${idx}`} value={i.name} onChange={(e) => setItem(idx, "name", e.target.value)} />
                <Input label={t("req.item.manufacturer")} name={`item-manufacturer-${idx}`} value={i.manufacturer} onChange={(e) => setItem(idx, "manufacturer", e.target.value)} />
                <Input label={t("req.item.model")} name={`item-model-${idx}`} value={i.model} onChange={(e) => setItem(idx, "model", e.target.value)} />
                <Input label={t("req.item.quantity")} name={`item-quantity-${idx}`} inputMode="decimal" numeric value={i.quantity} onChange={(e) => setItem(idx, "quantity", e.target.value)} />
                <Input label={t("req.item.unit")} name={`item-unit-${idx}`} value={i.unit} onChange={(e) => setItem(idx, "unit", e.target.value)} />
                <Input label={t("req.item.price")} name={`item-price-${idx}`} inputMode="decimal" numeric value={i.price} onChange={(e) => setItem(idx, "price", e.target.value)} />
                <p className="text-sm text-text-secondary sm:col-span-2 lg:col-span-5">{t("req.item.total")}: {totals[idx] ? <span data-testid={`item-total-${idx}`}><Money value={totals[idx] as string} currency={h.currency} /></span> : "—"}</p>
                <Button variant="ghost" onClick={() => setItems((rows) => rows.filter((_, n) => n !== idx))}>{t("req.item.remove")}</Button>
              </div>
            ))}
            <div><Button variant="secondary" data-testid="item-add" onClick={() => setItems((rows) => [...rows, EMPTY_ITEM])}>{t("req.item.add")}</Button></div>
            {err("items") ? <p role="alert" className="text-sm text-danger">{err("items")}</p> : null}
          </fieldset>
          {items.length === 0 ? (
            <Input label={t("req.requested")} name="requested_amount" inputMode="decimal" numeric value={h.requested_amount} onChange={(e) => set("requested_amount", e.target.value)} error={err("requested_amount")} />
          ) : (
            <p className="text-sm text-text" data-testid="items-sum">{t("req.requested")}: {itemsSum ? <Money value={itemsSum} currency={h.currency} /> : "—"}</p>
          )}
          <Input label={t("req.dueDate")} name="due_date" type="date" value={h.due_date} onChange={(e) => set("due_date", e.target.value)} error={err("due_date")} />
          <Select label={t("req.priority")} name="priority" value={h.priority} options={PRIORITIES.map((p) => ({ value: p, label: t(`req.priorities.${p}`) }))} onChange={(e) => set("priority", e.target.value)} />
          <Input label={t("req.comment")} name="comment" value={h.comment} onChange={(e) => set("comment", e.target.value)} />
          <label className="flex items-center gap-2 text-sm text-text">
            <input type="checkbox" name="and_submit" checked={andSubmit} onChange={(e) => setAndSubmit(e.target.checked)} />
            <span>{t("req.submitNow")}</span>
          </label>
        </ServerForm>
      </Card>
    </div>
  );
}

/** Решение директора по отправленной заявке. Предупреждения о бюджете и нехватке свободных средств — от сервера. */
function ApprovePanel({ r, onDone }: { r: Req; onDone: (result: unknown) => void }) {
  const t = useTranslations();
  const [need, setNeed] = useState<{ budget: boolean; funds: boolean }>({ budget: false, funds: false });
  const path = `/payment-requests/${enc(r.id)}`;
  const fields = useMemo<Field[]>(
    () => [
      { name: "approved_amount", label: t("reqCeo.approve.amount"), type: "amount", hint: t("reqCeo.approve.amountHint") },
      { name: "comment", label: t("req.comment") },
      ...(need.budget ? [{ name: "allow_budget_overrun", label: t("reqCeo.approve.allowOverrun"), type: "checkbox" as const }, { name: "overrun_reason", label: t("reqCeo.approve.overrunReason") }] : []),
      ...(need.funds ? [{ name: "allow_unfunded", label: t("reqCeo.approve.allowUnfunded"), type: "checkbox" as const }] : []),
    ],
    [t, need],
  );
  const onError = useCallback((e: ApiError) => {
    if (e.code === "budget_exceeded") setNeed((n) => ({ ...n, budget: true }));
    if (e.code === "insufficient_free_funds") setNeed((n) => ({ ...n, funds: true }));
  }, []);
  const approve = useCallback(
    (v: Values, key: string) =>
      apiFetch(`${path}/approve`, { method: "POST", idempotencyKey: key, body: { comment: v.comment, ...(v.approved_amount ? { approved_amount: v.approved_amount } : {}), ...(v.allow_budget_overrun === true ? { allow_budget_overrun: true, overrun_reason: v.overrun_reason } : {}), ...(v.allow_unfunded === true ? { allow_unfunded: true } : {}) } }),
    [path],
  );
  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="decision-panel">
      <CommandForm title={t("reqCeo.approve.title")} testId="approve-form" submitLabel={t("reqCeo.approve.submit")} fields={fields} submit={approve} onDone={onDone} onError={onError}>
        {need.budget ? <p role="alert" data-testid="warn-budget" className="rounded-md border border-warning bg-warning-bg p-2 text-sm text-text">{t("reqCeo.approve.budgetWarning")}</p> : null}
        {need.funds ? <p role="alert" data-testid="warn-funds" className="rounded-md border border-warning bg-warning-bg p-2 text-sm text-text">{t("reqCeo.approve.fundsWarning")}</p> : null}
      </CommandForm>
      <CommandForm title={t("reqCeo.return.title")} testId="return-form" submitLabel={t("reqCeo.return.submit")} fields={[{ name: "comment", label: t("req.comment"), required: true }]} submit={(v, key) => apiFetch(`${path}/return`, { method: "POST", idempotencyKey: key, body: { comment: v.comment } })} onDone={onDone} />
      <CommandForm title={t("reqCeo.reject.title")} testId="reject-form" submitLabel={t("reqCeo.reject.submit")} fields={[{ name: "reason", label: t("req.reason"), required: true }]} submit={(v, key) => apiFetch(`${path}/reject`, { method: "POST", idempotencyKey: key, body: { reason: v.reason } })} onDone={onDone} />
    </div>
  );
}

interface CloseCheck { blockers: string[]; requires_ceo: boolean }

/**
 * Закрытие: препятствия перечисляет сервер; бухгалтер закрывает сам только в пределах лимита, иначе — директор.
 * D-32: панель не пересоздаётся при обновлении карточки, а перечитывает close-check. Нажатие во время
 * перечитывания не теряется: кнопка показывает ожидание, а команда уходит после ответа сервера — только если
 * препятствий по-прежнему нет (иначе на экране остаются препятствия). Повторные нажатия второй команды не дают.
 */
function ClosePanel({ r, isCeo, onDone, version }: { r: Req; isCeo: boolean; onDone: () => void; version: number }) {
  const t = useTranslations();
  const { state, reload, refreshing } = useResource<CloseCheck>(`/payment-requests/${enc(r.id)}/close-check?v=${version}`);
  const cmd = useCommand(onDone);
  const [pending, setPending] = useState(false);
  const allowed = (c: CloseCheck) => c.blockers.length === 0 && (isCeo || !c.requires_ceo);
  const submit = useCallback(() => { void cmd.run("close", `/payment-requests/${enc(r.id)}/close`); }, [cmd, r.id]);
  useEffect(() => {
    if (!pending || refreshing) return;
    setPending(false);
    if (state.phase === "ready" && allowed(state.data)) submit();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, refreshing, state]);
  const click = () => { if (refreshing) setPending(true); else submit(); };
  return (
    <Card title={t("reqOps.close.title")}>
      <Loaded state={state} reload={reload}>
        {(check) => (
          <div className="flex flex-col gap-2" data-testid="close-panel" data-blockers={check.blockers.join(",")} data-requires-ceo={check.requires_ceo ? "true" : "false"} data-refreshing={refreshing ? "true" : "false"}>
            {check.blockers.length > 0 ? (
              <ul className="list-disc pl-5 text-sm text-text" data-testid="close-blockers">
                {check.blockers.map((b) => <li key={b}>{t.has(`reqOps.close.blocker.${b}`) ? t(`reqOps.close.blocker.${b}`) : b}</li>)}
              </ul>
            ) : <p className="text-sm text-text-secondary">{t("reqOps.close.ready")}</p>}
            {!isCeo && check.requires_ceo ? <p className="text-sm text-text-secondary" data-testid="close-requires-ceo">{t("reqOps.close.requiresCeo")}</p> : null}
            {allowed(check) ? <div><Button data-testid="close-request" data-pending={pending ? "true" : "false"} busy={cmd.busy === "close" || pending} onClick={click}>{t("reqOps.close.submit")}</Button></div> : null}
            <CommandError error={cmd.error} />
          </div>
        )}
      </Loaded>
    </Card>
  );
}

function DocumentsPanel({ r, canVerify, correctorId, onChanged, version }: { r: Req; canVerify: boolean; correctorId: string | null; onChanged: () => void; version: number }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const path = `/payment-requests/${enc(r.id)}/documents`;
  const { state, reload } = useResource<{ results: DocRow[] }>(`${path}?v=${version}`);
  // Признания расхода — только ролям, работающим с оплатой; correctorId «*» — директор, иначе тот, кто сам признал расход.
  const recs = useResource<{ results: { id: string; allocation_id: string; recognized_by: string; is_reversed: boolean }[] }>(correctorId && !r.is_closed ? `/payment-requests/${enc(r.id)}/expense-recognitions?v=${version}` : null);
  const recognitions = useMemo(() => (recs.state.phase === "ready" ? recs.state.data.results : []), [recs.state]);
  const [open, setOpen] = useState<string | null>(null);
  const verify = useCallback(
    (docId: string, result: "VERIFIED" | "DISCREPANCY") => (v: Values, key: string) =>
      apiFetch(`${path}/${enc(docId)}/verify`, { method: "POST", idempotencyKey: key, body: { result, comment: v.comment, ...(v.received_on ? { received_on: v.received_on } : {}) } }),
    [path],
  );
  const columns = useMemo<Column<DocRow>[]>(
    () => [
      { key: "type", header: t("req.doc.type"), cell: (d) => <span data-testid={`doc-${d.number || d.id}`}>{t(`req.doc.types.${d.doc_type}`)}</span> },
      { key: "num", header: t("req.doc.number"), cell: (d) => d.number || "—" },
      { key: "date", header: t("req.doc.date"), cell: (d) => formatDate(d.document_date, locale) },
      { key: "sum", header: t("req.doc.amount"), numeric: true, cell: (d) => <Money value={d.amount} currency={d.currency} /> },
      { key: "fact", header: t("req.doc.receivedOn"), cell: (d) => (d.fact_date ?? d.received_on ? formatDate((d.fact_date ?? d.received_on) as string, locale) : "—") },
      { key: "st", header: t("req.status"), cell: (d) => <span data-testid={`doc-status-${d.number || d.id}`} data-status={d.verification_status}><Badge tone={d.verification_status === "VERIFIED" ? "success" : d.verification_status === "PENDING_VERIFICATION" ? "pending" : "danger"}>{t(`req.doc.status.${d.verification_status}`)}</Badge>{d.recognition_reversed ? <span data-testid="recognition-reversed"> <Badge tone="danger">{t("req.recognitionReversed")}</Badge></span> : null}</span> },
      { key: "file", header: t("req.doc.file"), cell: (d) => (d.files?.length ? <span className="flex flex-col">{d.files.map((f) => <a key={f.id} className="text-accent underline" data-testid={`doc-file-${d.number}`} title={f.name} href={`/api/v1/documents/files/${enc(f.id)}/content`}>{t("req.doc.download")}</a>)}</span> : "—") },
      { key: "act", header: "", cell: (d) => {
        if (canVerify && d.verification_status === "PENDING_VERIFICATION") return <Button variant="secondary" data-testid={`check-${d.number || d.id}`} onClick={() => setOpen(open === d.id ? null : d.id)}>{t("reqOps.check")}</Button>;
        const rec = recognitions.find((x) => x.allocation_id === d.id && !x.is_reversed && (correctorId === "*" || x.recognized_by === correctorId));
        return rec ? <CorrectionRequest requestId={r.id} kind="RECOGNITION" operationId={rec.id} testId={`correct-doc-${d.number || d.id}`} /> : null;
      } },
    ],
    [t, locale, canVerify, open, recognitions, correctorId, r.id],
  );
  const done = useCallback(() => {
    setOpen(null);
    reload();
    onChanged();
  }, [reload, onChanged]);
  return (
    <Card title={t("req.doc.title")}>
      <Loaded state={state} reload={reload}>
        {(data) => (
          <div className="flex flex-col gap-3" data-testid="documents-panel">
            {data.results.length === 0 ? <p className="text-sm text-text-secondary">{t("req.doc.empty")}</p> : <Table caption={t("req.doc.title")} columns={columns} rows={data.results} rowKey={(d) => d.id} />}
            {open ? (
              <div className="grid gap-3 md:grid-cols-2" data-testid="verify-panel">
                <CommandForm title={t("reqOps.verifyTitle")} testId="verify-form" submitLabel={t("reqOps.verify")} fields={[{ name: "received_on", label: t("req.doc.receivedOn"), type: "date", hint: t("req.doc.receivedHint") }, { name: "comment", label: t("req.comment") }]} submit={verify(open, "VERIFIED")} onDone={done} />
                <CommandForm title={t("reqOps.discrepancyTitle")} testId="discrepancy-form" submitLabel={t("reqOps.discrepancy")} fields={[{ name: "comment", label: t("req.reason"), required: true }]} submit={verify(open, "DISCREPANCY")} onDone={done} />
              </div>
            ) : null}
          </div>
        )}
      </Loaded>
    </Card>
  );
}

/** P-043 «Карточка заявки». Команды показываются по роли и статусу; окончательно всё проверяет сервер. */
export function RequestCard({ id }: { id: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const me = useMe();
  const [version, setVersion] = useState(0);
  const base = `/payment-requests/${enc(id)}`;
  const { state, reload } = useResource<Req>(`${base}?v=${version}`);
  const pays = useResource<{ results: Payment[] }>(`${base}/payments?v=${version}`);
  const refunds = useResource<{ results: Refund[] }>(`${base}/supplier-refunds?v=${version}`);
  const { accounts } = useAccounts();
  const suppliers = useLookup("/suppliers/lookup");
  const [warnings, setWarnings] = useState<string[]>([]);
  const refresh = useCallback(() => setVersion((n) => n + 1), []);
  const cmd = useCommand(refresh);
  const withWarnings = useCallback(
    (result: unknown) => {
      const w = (result as { warnings?: unknown } | null)?.warnings;
      setWarnings(Array.isArray(w) ? w.filter((x): x is string => typeof x === "string") : []);
      refresh();
    },
    [refresh],
  );
  return (
    <Loaded state={state} reload={reload}>
      {(r) => {
        const mine = me !== null && (r.initiator_id === me.id || r.responsible_id === me.id);
        const isCeo = me?.isCeo === true;
        const role = me?.role ?? "";
        const open = r.approval_status === "APPROVED" && !r.is_closed;
        const payAccounts = accounts.filter((a) => a.is_active && a.currency === r.currency && a.kind !== "TRANSIT");
        const canPay = open && ["CEO", "CASHIER", "ACCOUNTANT"].includes(role) && payAccounts.length > 0;
        const canDoc = !r.is_closed && !["REJECTED", "CANCELLED"].includes(r.approval_status) && (isCeo || mine || role === "CASHIER");
        const accOptions = [{ value: "", label: t("req.notSelected") }, ...payAccounts.map(accountOption)];
        return (
          <div className="flex flex-col gap-4" data-testid="request-card" data-number={r.number}>
            <PageTitle aside={<StatusBadges r={r} />}>{t("req.cardTitle", { number: r.number })}</PageTitle>
            <p className="text-sm print:hidden"><a className="underline" data-testid="request-print" href={`/api/v1/payment-requests/${encodeURIComponent(r.id)}/print`} target="_blank" rel="noopener noreferrer">{t("req.print")}</a></p>
            <Card>
              <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
                <dt className="text-text-secondary">{t("req.purpose")}</dt><dd className="text-text">{r.purpose}</dd>
                {r.supplier_id ? <><dt className="text-text-secondary">{t("req.supplier")}</dt><dd className="text-text">{suppliers.find((x) => x.id === r.supplier_id)?.name ?? "—"}</dd></> : null}
                <dt className="text-text-secondary">{t("req.requested")}</dt><dd><Money value={r.requested_amount} currency={r.currency} /></dd>
                <dt className="text-text-secondary">{t("req.date")}</dt><dd>{formatDateTime(r.created_at, locale)}</dd>
                <dt className="text-text-secondary">{t("req.dueDate")}</dt><dd>{r.due_date ? formatDate(r.due_date, locale) : "—"}</dd>
                <dt className="text-text-secondary">{t("req.priority")}</dt><dd>{t(`req.priorities.${r.priority}`)}</dd>
                {r.budget_item && t.has(`reqBudget.items.${r.budget_item}`) ? <><dt className="text-text-secondary">{t("reqBudget.budgetItem")}</dt><dd>{t(`reqBudget.items.${r.budget_item}`)}</dd></> : null}
                {r.comment ? <><dt className="text-text-secondary">{t("req.comment")}</dt><dd>{r.comment}</dd></> : null}
              </dl>
            </Card>
            <Metrics totals={r.totals} currency={r.currency} />
            {warnings.length > 0 ? (
              <ul role="status" data-testid="request-warnings" className="rounded-md border border-warning bg-warning-bg p-3 text-sm text-text">
                {warnings.map((w) => <li key={w} data-warning={w}>{t.has(`reqOps.warning.${w}`) ? t(`reqOps.warning.${w}`) : w}</li>)}
              </ul>
            ) : null}
            {r.budget_overrun ? <p className="text-sm text-danger" data-testid="budget-overrun">{t("reqCeo.budgetOverrun")}</p> : null}

            <div className="flex flex-wrap gap-2" data-testid="request-commands">
              {me !== null && r.initiator_id === me.id && ["DRAFT", "RETURNED"].includes(r.approval_status) ? <Link href={`/requests/${r.id}/edit`} data-testid="cmd-edit" className="rounded-md border border-border-strong px-3 py-2 text-sm text-text">{t("req.cmd.edit")}</Link> : null}
              {mine && ["DRAFT", "RETURNED"].includes(r.approval_status) ? <Button data-testid="cmd-submit" busy={cmd.busy === "submit"} onClick={() => void cmd.run("submit", `${base}/submit`)}>{t("req.cmd.submit")}</Button> : null}
              {mine && r.approval_status === "SUBMITTED" ? <Button variant="secondary" data-testid="cmd-withdraw" busy={cmd.busy === "withdraw"} onClick={() => void cmd.run("withdraw", `${base}/withdraw`)}>{t("req.cmd.withdraw")}</Button> : null}
              {(mine || isCeo) && ["DRAFT", "RETURNED", "SUBMITTED"].includes(r.approval_status) ? <Button variant="ghost" data-testid="cmd-cancel" busy={cmd.busy === "cancel"} onClick={() => void cmd.run("cancel", `${base}/cancel`, { reason: "" })}>{t("req.cmd.cancel")}</Button> : null}
            </div>
            <CommandError error={cmd.error} />

            <ReturnNote r={r} />
            <VerificationNote r={r} canSubmit={mine && open} onDone={refresh} />
            {isCeo && r.approval_status === "SUBMITTED" ? <ApprovePanel r={r} onDone={withWarnings} /> : null}
            <AdditionalApprovalPanel r={r} isCeo={isCeo} canRequest={open && !isCeo && (mine || role === "ACCOUNTANT")} onDone={withWarnings} />
            {isCeo && r.is_closed ? <ReopenPanel r={r} onDone={withWarnings} /> : null}

            {r.items && r.items.length > 0 ? (
              <Card title={t("req.positions")}>
                <Table
                  caption={t("req.positions")}
                  rowKey={(i) => `${i.name}|${i.model}|${i.price}|${i.quantity}`}
                  rows={r.items}
                  columns={[
                    { key: "n", header: t("req.item.name"), cell: (i) => i.name },
                    { key: "m", header: t("req.item.manufacturer"), cell: (i) => i.manufacturer || "—" },
                    { key: "mod", header: t("req.item.model"), cell: (i) => i.model || "—" },
                    { key: "q", header: t("req.item.quantity"), numeric: true, cell: (i) => <span className="num">{i.quantity.replace(/\.?0+$/, "")} {i.unit}</span> },
                    { key: "p", header: t("req.item.price"), numeric: true, cell: (i) => <Money value={i.price} currency={r.currency} /> },
                    { key: "t", header: t("req.item.total"), numeric: true, cell: (i) => <Money value={i.total} currency={r.currency} /> },
                  ]}
                />
              </Card>
            ) : null}

            {canPay ? (
              <div className="grid gap-4 lg:grid-cols-2">
                <CommandForm
                  title={t("reqOps.pay.title")} testId="pay-form" submitLabel={t("reqOps.pay.submit")} successText={t("reqOps.pay.done")}
                  fields={[
                    { name: "source_money_account_id", label: t("reqOps.pay.account"), type: "select", options: accOptions, required: true },
                    // Оплата всегда адресована поставщику (аналитика аванса): если в заявке его нет — выбирается здесь.
                    ...(r.supplier_id ? [] : [{ name: "recipient_supplier_id", label: t("reqOps.pay.supplier"), type: "select" as const, required: true, options: [{ value: "", label: t("req.notSelected") }, ...suppliers.map((x) => ({ value: x.id, label: x.name }))] }]),
                    { name: "amount", label: t("req.pay.amount"), type: "amount", required: true, hint: t("reqOps.pay.partialHint") },
                    { name: "comment", label: t("req.comment") },
                    { name: "confirm_not_duplicate", label: t("reqOps.pay.notDuplicate"), type: "checkbox" },
                    { name: "performed_outside_platform", label: t("reqOps.pay.outside"), type: "checkbox" },
                    { name: "violation_reason", label: t("reqOps.pay.violationReason") },
                  ]}
                  submit={(v, key) => apiFetch(`${base}/payments`, { method: "POST", idempotencyKey: key, body: { source_money_account_id: v.source_money_account_id, ...(v.recipient_supplier_id ? { recipient_supplier_id: v.recipient_supplier_id } : {}), amount: v.amount, comment: v.comment, confirm_not_duplicate: v.confirm_not_duplicate === true, performed_outside_platform: v.performed_outside_platform === true, violation_reason: v.violation_reason } })}
                  onDone={withWarnings}
                />
                <CommandForm
                  title={t("reqOps.refund.title")} testId="refund-form" submitLabel={t("reqOps.refund.submit")}
                  fields={[
                    { name: "money_account_id", label: t("reqOps.refund.account"), type: "select", options: accOptions, required: true },
                    { name: "amount", label: t("req.pay.amount"), type: "amount", required: true },
                    { name: "comment", label: t("req.comment") },
                  ]}
                  submit={(v, key) => apiFetch(`${base}/supplier-refunds`, { method: "POST", idempotencyKey: key, body: { money_account_id: v.money_account_id, amount: v.amount, comment: v.comment } })}
                  onDone={withWarnings}
                >
                  <p className="text-sm text-text-secondary">{t("reqOps.refund.hint")}</p>
                </CommandForm>
              </div>
            ) : null}

            {isCeo && open && !r.additional_approval_request ? (
              <CommandForm
                title={t("reqCeo.additional.title")} testId="additional-form" submitLabel={t("reqCeo.additional.submit")}
                fields={[{ name: "new_amount", label: t("reqCeo.additional.amount"), type: "amount", required: true }, { name: "comment", label: t("req.reason"), required: true }, { name: "allow_budget_overrun", label: t("reqCeo.approve.allowOverrun"), type: "checkbox" }, { name: "overrun_reason", label: t("reqCeo.approve.overrunReason") }, { name: "allow_unfunded", label: t("reqCeo.approve.allowUnfunded"), type: "checkbox" }]}
                submit={(v, key) => apiFetch(`${base}/approve-additional`, { method: "POST", idempotencyKey: key, body: { new_amount: v.new_amount, comment: v.comment, allow_budget_overrun: v.allow_budget_overrun === true, overrun_reason: v.overrun_reason, allow_unfunded: v.allow_unfunded === true } })}
                onDone={withWarnings}
              />
            ) : null}

            <Card title={t("req.pay.list")}>
              <Loaded state={pays.state} reload={pays.reload}>
                {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="payments-empty">{t("req.pay.empty")}</p> : (
                  <Table
                    caption={t("req.pay.list")} rows={data.results} rowKey={(p) => p.id}
                    columns={[
                      { key: "d", header: t("req.date"), cell: (p) => formatDate(p.paid_on, locale) },
                      { key: "a", header: t("req.pay.amount"), numeric: true, cell: (p) => <span data-testid="payment-row" data-amount={p.amount}><Money value={p.amount} currency={p.currency} /></span> },
                      { key: "o", header: t("label.overLimit"), cell: (p) => (p.over_limit ? <Badge tone="danger">{t("label.overLimit")}</Badge> : "—") },
                      { key: "c", header: t("req.comment"), cell: (p) => p.comment || "—" },
                      { key: "r", header: "", cell: (p) => (p.is_reversed ? <span data-testid="payment-reversed"><Badge tone="danger">{t("req.reversed")}</Badge></span> : !r.is_closed && (isCeo || (me !== null && p.paid_by === me.id)) ? <CorrectionRequest requestId={r.id} kind="PAYMENT" operationId={p.id} testId={`correct-${p.amount}`} /> : null) },
                    ]}
                  />
                )}
              </Loaded>
            </Card>

            {refunds.state.phase === "ready" && refunds.state.data.results.length > 0 ? (
              <Card title={t("req.refundList")}>
                <div data-testid="refund-rows" data-count={refunds.state.data.results.length}>
                  <Table
                    caption={t("req.refundList")} rows={refunds.state.data.results} rowKey={(x) => x.id}
                    columns={[
                      { key: "d", header: t("req.date"), cell: (x) => formatDate(x.received_on, locale) },
                      { key: "a", header: t("req.pay.amount"), numeric: true, cell: (x) => <span data-testid="refund-row" data-amount={x.amount}><Money value={x.amount} currency={x.currency} /></span> },
                      { key: "c", header: t("req.comment"), cell: (x) => x.comment || "—" },
                      // Возврат исправляется только сторно по утверждённой корректировке: запросить может директор или тот, кто провёл возврат.
                      { key: "r", header: "", cell: (x) => (x.is_reversed ? <span data-testid="refund-reversed"><Badge tone="danger">{t("req.reversed")}</Badge></span> : !r.is_closed && (isCeo || (me !== null && x.received_by === me.id)) ? <CorrectionRequest requestId={r.id} kind="REFUND" operationId={x.id} testId={`correct-refund-${x.amount}`} /> : null) },
                    ]}
                  />
                </div>
              </Card>
            ) : null}

            <DocumentsPanel r={r} canVerify={isCeo || role === "ACCOUNTANT"} correctorId={isCeo ? "*" : role === "ACCOUNTANT" || role === "CASHIER" ? me?.id ?? null : null} onChanged={refresh} version={version} />
            {canDoc ? (
              <CommandForm
                title={t("req.doc.add")} testId="document-form" submitLabel={t("req.doc.register")} successText={t("req.doc.registered")}
                fields={[
                  { name: "file", label: t("req.doc.file"), type: "file", required: true, hint: t("req.doc.fileHint") },
                  { name: "doc_type", label: t("req.doc.type"), type: "select", options: DOC_TYPES.map((d) => ({ value: d, label: t(`req.doc.types.${d}`) })), initial: "WAYBILL" },
                  { name: "number", label: t("req.doc.number") },
                  { name: "document_date", label: t("req.doc.date"), type: "date", required: true },
                  { name: "amount", label: t("req.doc.amount"), type: "amount", required: true },
                  { name: "received_on", label: t("req.doc.receivedOn"), type: "date", hint: t("req.doc.receivedHint") },
                ]}
                submit={(v, key, file) => registerRequestDocument(r.id, file, { doc_type: String(v.doc_type), number: String(v.number), document_date: String(v.document_date), amount: String(v.amount), received_on: v.received_on ? String(v.received_on) : null }, key)}
                onDone={refresh}
              >
                <p className="text-sm text-text-secondary">{t("req.doc.notExpenseYet")}</p>
              </CommandForm>
            ) : null}

            {open && (isCeo || role === "ACCOUNTANT") ? <ClosePanel r={r} isCeo={isCeo} onDone={refresh} version={version} /> : null}

            {r.history && r.history.length > 0 ? (
              <Card title={t("req.history")}>
                <ol className="flex flex-col gap-1 text-sm" data-testid="request-history">
                  {r.history.map((e, i) => (
                    <li key={i} data-action={e.action} className="flex flex-wrap gap-2">
                      <span className="num text-text-secondary">{formatDateTime(e.at, locale)}</span>
                      <span className="text-text">{t.has(`req.event.${e.action}`) ? t(`req.event.${e.action}`) : e.action}</span>
                      {e.amount_after ? <Money value={e.amount_after} currency={r.currency} /> : null}
                      {e.comment ? <span className="text-text-secondary">— {e.comment}</span> : null}
                    </li>
                  ))}
                </ol>
              </Card>
            ) : null}
          </div>
        );
      }}
    </Loaded>
  );
}

/** P-044 «Очередь решений» (директор): отправленные заявки. */
export function ApprovalsScreen() {
  const t = useTranslations();
  return (
    <div className="flex flex-col gap-4" data-testid="approvals-screen">
      <PageTitle>{t("reqCeo.approvalsTitle")}</PageTitle>
      <RequestQueue title={t("reqCeo.toApprove")} query="?approval_status=SUBMITTED" testId="queue-approve" />
    </div>
  );
}

/** Документы на проверке есть, если сервер прислал ненулевой показатель; сумма не пересчитывается. */
export const hasPendingDocs = (r: Req) => typeof r.totals.documents_pending_verification === "string" && toCents(r.totals.documents_pending_verification) > 0n;
export const paidWithoutDocs = (r: Req) => typeof r.totals.paid_without_verified_documents === "string" && toCents(r.totals.paid_without_verified_documents) > 0n;

/** P-049 «Проверка документов» (директор, бухгалтер): заявки с документами, ожидающими проверки. */
export function VerificationScreen() {
  const t = useTranslations();
  return (
    <div className="flex flex-col gap-4" data-testid="verification-screen">
      <PageTitle>{t("reqOps.verificationTitle")}</PageTitle>
      <p className="text-sm text-text-secondary">{t("reqOps.verificationHint")}</p>
      <RequestQueue title={t("reqOps.toVerify")} query="?is_closed=false" pick={hasPendingDocs} testId="queue-verify" />
      <RequestQueue title={t("reqOps.paidNoDocs")} query="?is_closed=false&approval_status=APPROVED" pick={paidWithoutDocs} testId="queue-nodocs" />
    </div>
  );
}

export function EmptyNote({ text }: { text: string }) {
  const t = useTranslations();
  return <EmptyState title={t("states.empty.title")} text={text} />;
}

/** P-042 «Редактирование заявки»: только инициатор и только черновик или возвращённая заявка; права проверяет сервер. */
export function RequestEdit({ id }: { id: string }) {
  const t = useTranslations();
  const me = useMe();
  const { state, reload } = useResource<Req>(`/payment-requests/${enc(id)}`);
  return (
    <Loaded state={state} reload={reload}>
      {(r) => (me !== null && r.initiator_id === me.id && ["DRAFT", "RETURNED"].includes(r.approval_status) ? (
        <div className="flex flex-col gap-3">
          <ReturnNote r={r} />
          <RequestNew existing={r} />
        </div>
      ) : (
        <div className="flex flex-col gap-3" data-testid="request-not-editable">
          <PageTitle>{t("req.editTitle", { number: r.number })}</PageTitle>
          <p className="text-sm text-text-secondary">{t("req.notEditable")}</p>
          <Link className="text-accent underline" href={`/requests/${r.id}`}>{t("req.backToCard")}</Link>
        </div>
      ))}
    </Loaded>
  );
}
