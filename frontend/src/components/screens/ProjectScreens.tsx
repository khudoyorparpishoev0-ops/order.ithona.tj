"use client";
import { BudgetOverruns } from "./cards/DetailCards";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { DataList } from "@/components/data/DataList";
import { ServerForm } from "@/components/data/ServerForm";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Money } from "@/components/ui/Money";
import { Select } from "@/components/ui/Select";
import { Table, type Column } from "@/components/ui/Table";
import { formatDate } from "@/lib/format";
import { useCommand, useResource } from "@/lib/hooks/useResource";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { DEFAULT_LOCALE, isLocale } from "@/lib/nav/types";
import { CommandError, Loaded, PageTitle, normalizeAmount } from "./common";

// Формы ответов — backend/apps/projects/api/serializers.py. Суммы — строки Decimal.
export interface Project { id: string; code: string; name: string; customer: string | null; status: string; status_reason: string; description: string; created_at: string }
interface Stage { id: string; position: number; name: string; stage_type: string; amount: string; due_condition: string; due_days: number | null; due_date: string | null }
interface Contract { id: string; number: string; signed_on: string | null; amount: string; effective_amount: string; currency: string; payment_terms: string; stages: Stage[] }
interface BudgetLine { budget_item: string; amount: string }
interface Budget { id: string; version: number; status: string; warn_threshold_pct: number; lines: BudgetLine[]; total: string; approved_at: string | null }
interface BudgetStatus { budget_id: string | null; version: number | null; warn_threshold_pct: number | null; items: { budget_item: string; limit: string; occupied: string; available: string; state: string }[] }
interface List<T> { results: T[] }
// GET /projects/{id}/finance (D-39, канон §9.5) — docs/API_SPECIFICATION.md. Все суммы — строки Decimal в TJS.
const FIN_FIELDS = ["approved", "paid", "expense_recognized", "documents_pending_verification", "paid_without_verified_documents", "recognized_unpaid", "reserved", "recognized_without_request"] as const;
type FinField = (typeof FIN_FIELDS)[number];
interface FinanceRow extends Record<FinField, string> { budget_item: string; limit: string; occupied: string; available: string; overrun?: string; state?: string }
interface ProjectFinanceData { project_id: string; currency: string; budget_id: string | null; budget_version: number | null; warn_threshold_pct: number | null; items: FinanceRow[]; totals: Omit<FinanceRow, "budget_item" | "state" | "overrun"> }

// Статьи бюджета проекта (канон §5; «Оплата труда» добавлена решением директора №8).
export const BUDGET_ITEMS = ["LABOR", "EQUIPMENT", "MATERIALS", "INSTALLATION", "SUBCONTRACTORS", "TRANSPORT", "MEALS", "TRAVEL", "EQUIPMENT_RENTAL", "OTHER"] as const;
const PROJECT_STATUSES = ["PLANNED", "ACTIVE", "SUSPENDED", "COMPLETED", "CANCELLED"] as const;
const STATUS_TONE: Record<string, BadgeTone> = { PLANNED: "neutral", ACTIVE: "success", SUSPENDED: "warning", COMPLETED: "info", CANCELLED: "danger" };
// Допустимые команды по статусу; окончательно переход проверяет сервер (invalid_transition).
const COMMANDS: Record<string, readonly string[]> = { PLANNED: ["activate", "cancel"], ACTIVE: ["suspend", "complete", "cancel"], SUSPENDED: ["resume", "cancel"], COMPLETED: [], CANCELLED: [] };
const NEEDS_REASON = new Set(["suspend", "cancel"]);
export const STATE_TONE: Record<string, BadgeTone> = { OK: "success", WARN: "warning", EXCEEDED: "danger" };
// Валюта бюджета — основная валюта учёта (лимиты и занятость сервер считает в ней).
const BASE_CURRENCY = "TJS";

function useLoc() {
  const raw = useLocale();
  return isLocale(raw) ? raw : DEFAULT_LOCALE;
}

function StatusBadge({ status }: { status: string }) {
  const t = useTranslations();
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{PROJECT_STATUSES.includes(status as never) ? t(`projects.status.${status}`) : status}</Badge>;
}

/** Индикатор занятости статьи: текст состояния обязателен, цвет — дополнение. */
export function BudgetStateBadge({ state }: { state: string }) {
  const t = useTranslations();
  return <Badge tone={STATE_TONE[state] ?? "neutral"}><span data-testid="budget-state" data-state={state}>{state in STATE_TONE ? t(`budget.state.${state}`) : state}</span></Badge>;
}

/** P-065: проекты. */
export function ProjectsList() {
  const t = useTranslations();
  const columns = useMemo<Column<Project>[]>(
    () => [
      { key: "code", header: t("projects.code"), cell: (p) => <span className="num">{p.code}</span> },
      { key: "name", header: t("projects.name"), cell: (p) => <Link className="text-accent underline" href={`/projects/${p.id}`}>{p.name}</Link> },
      { key: "status", header: t("projects.statusLabel"), cell: (p) => <StatusBadge status={p.status} /> },
    ],
    [t],
  );
  return (
    <div className="flex flex-col gap-4" data-testid="projects-screen">
      <PageTitle aside={<Link className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-text-on-accent" href="/projects/new">{t("projects.new")}</Link>}>{t("projects.title")}</PageTitle>
      <DataList<Project>
        path="/projects"
        caption={t("projects.title")}
        columns={columns}
        rowKey={(p) => p.id}
        filters={[{ name: "status", label: t("projects.statusLabel"), type: "select", options: PROJECT_STATUSES.map((s) => ({ value: s, label: t(`projects.status.${s}`) })) }]}
      />
    </div>
  );
}

/** P-070: новый проект. Создаёт только генеральный директор (сервер: остальным 404). */
export function ProjectNew() {
  const t = useTranslations();
  const customers = useResource<List<{ id: string; name: string }>>("/customers");
  const [name, setName] = useState("");
  const [customer, setCustomer] = useState("");
  const [description, setDescription] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const submit = useCallback((key: string) => apiFetch<Project>("/projects", { method: "POST", idempotencyKey: key, body: { name: name.trim(), customer: customer || null, description: description.trim() } }), [name, customer, description]);
  const done = useCallback((p: Project) => window.location.assign(`/projects/${p.id}`), []);
  const form = useServerForm(submit, done);
  const options = [{ value: "", label: t("projects.noCustomer") }, ...(customers.state.phase === "ready" ? customers.state.data.results.map((c) => ({ value: c.id, label: c.name })) : [])];
  return (
    <div className="flex max-w-[36rem] flex-col gap-4" data-testid="project-new-screen">
      <PageTitle>{t("projects.new")}</PageTitle>
      <Card>
        <ServerForm state={form} onSubmit={() => { const e: Record<string, string> = name.trim() ? {} : { name: t("auth.required") }; setLocal(e); if (!e.name) void form.run(); }} submitLabel={t("projects.createSubmit")} testId="project-create-form">
          <Input label={t("projects.name")} name="name" value={name} onChange={(e) => setName(e.target.value)} error={local.name ?? form.fieldErrors.name} />
          <Select label={t("projects.customer")} name="customer" value={customer} options={options} onChange={(e) => setCustomer(e.target.value)} />
          <Input label={t("projects.description")} name="description" value={description} onChange={(e) => setDescription(e.target.value)} error={form.fieldErrors.description} />
        </ServerForm>
      </Card>
    </div>
  );
}

function BudgetStatusTable({ status }: { status: BudgetStatus }) {
  const t = useTranslations();
  const columns: Column<BudgetStatus["items"][number]>[] = [
    { key: "item", header: t("budget.item"), cell: (r) => t(`budget.items.${r.budget_item}`) },
    { key: "limit", header: t("budget.limit"), numeric: true, cell: (r) => <Money value={r.limit} currency={BASE_CURRENCY} /> },
    { key: "occ", header: t("budget.occupied"), numeric: true, cell: (r) => <Money value={r.occupied} currency={BASE_CURRENCY} /> },
    { key: "avail", header: t("budget.available"), numeric: true, cell: (r) => <Money value={r.available} currency={BASE_CURRENCY} colored /> },
    { key: "state", header: t("budget.stateLabel"), cell: (r) => <BudgetStateBadge state={r.state} /> },
  ];
  if (!status.budget_id) return <p className="text-sm text-text-secondary" data-testid="no-approved-budget">{t("budget.noApproved")}</p>;
  return (
    <div className="flex flex-col gap-2" data-testid="budget-status">
      <p className="text-sm text-text-secondary">{t("budget.approvedVersion", { version: status.version ?? 0, pct: status.warn_threshold_pct ?? 0 })}</p>
      <Table caption={t("budget.control")} columns={columns} rows={status.items} rowKey={(r) => r.budget_item} />
      <p className="text-xs text-text-secondary">{t("budget.occupiedHint")}</p>
    </div>
  );
}

const TOTAL_KEY = "__TOTAL__";

/** D-39: раздельно по статьям — бюджет, занятость, утверждено, оплачено, признано, на проверке, 1210, 2010, резервы. */
function ProjectFinanceTable({ data }: { data: ProjectFinanceData }) {
  const t = useTranslations();
  const cur = data.currency || BASE_CURRENCY;
  const rows: FinanceRow[] = [...data.items, { ...data.totals, budget_item: TOTAL_KEY }];
  function money(k: keyof FinanceRow, colored = false) {
    return function FinanceMoneyCell(r: FinanceRow) {
      return <span data-testid={`fin-${r.budget_item}-${String(k)}`}><Money value={String(r[k] ?? "0.00")} currency={cur} colored={colored} /></span>;
    };
  }
  const columns: Column<FinanceRow>[] = [
    { key: "item", header: t("budget.item"), cell: (r) => (r.budget_item === TOTAL_KEY ? <strong>{t("budget.total")}</strong> : t(`budget.items.${r.budget_item}`)) },
    { key: "limit", header: t("budget.limit"), numeric: true, cell: money("limit") },
    { key: "occupied", header: t("budget.occupied"), numeric: true, cell: money("occupied") },
    { key: "available", header: t("budget.available"), numeric: true, cell: money("available", true) },
    { key: "state", header: t("budget.stateLabel"), cell: (r) => (r.state ? <BudgetStateBadge state={r.state} /> : null) },
    ...FIN_FIELDS.map((f) => ({ key: f, header: t(`projectFinance.${f}`), numeric: true, cell: money(f) })),
  ];
  if (data.items.length === 0) return <p className="text-sm text-text-secondary" data-testid="project-finance-empty">{data.budget_id ? t("projectFinance.empty") : t("budget.noApproved")}</p>;
  return (
    <div className="flex flex-col gap-2" data-testid="project-finance">
      <Table caption={t("projectFinance.title")} columns={columns} rows={rows} rowKey={(r) => r.budget_item} />
      <p className="text-xs text-text-secondary">{t("projectFinance.hint")}</p>
    </div>
  );
}

/** Раздел финансов проекта. Закрытый маршрут (404) не показывается вовсе: ни раздела, ни сообщения об ошибке. */
function ProjectFinance({ id }: { id: string }) {
  const t = useTranslations();
  const fin = useResource<ProjectFinanceData>(`/projects/${id}/finance`);
  if (fin.state.phase === "error" && fin.state.error?.kind === "not_found") return null;
  return (
    <Card title={t("projectFinance.title")}>
      <Loaded state={fin.state} reload={fin.reload}>{(d) => <ProjectFinanceTable data={d} />}</Loaded>
    </Card>
  );
}

/** P-066: карточка проекта — статус, команды статуса, занятость бюджета. */
export function ProjectCard({ id }: { id: string }) {
  const t = useTranslations();
  const project = useResource<Project>(`/projects/${id}`);
  const status = useResource<BudgetStatus>(`/projects/${id}/budget-status`);
  const cmd = useCommand(project.reload);
  const [reason, setReason] = useState("");
  return (
    <Loaded state={project.state} reload={project.reload}>
      {(p) => (
        <div className="flex flex-col gap-4" data-testid="project-card">
          <PageTitle aside={<StatusBadge status={p.status} />}>{p.name}</PageTitle>
          <Card>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
              <dt className="text-text-secondary">{t("projects.code")}</dt><dd className="num" data-testid="project-code">{p.code}</dd>
              <dt className="text-text-secondary">{t("projects.description")}</dt><dd>{p.description || "—"}</dd>
              {p.status_reason ? (<><dt className="text-text-secondary">{t("projects.reason")}</dt><dd>{p.status_reason}</dd></>) : null}
            </dl>
            <div className="mt-4 flex flex-wrap gap-4 text-sm">
              <Link className="text-accent underline" href={`/projects/${p.id}/contract`}>{t("projects.contractLink")}</Link>
              <Link className="text-accent underline" href={`/projects/${p.id}/budget`}>{t("projects.budgetLink")}</Link>
            </div>
          </Card>
          {(COMMANDS[p.status] ?? []).length ? (
            <Card title={t("projects.commands")}>
              <div className="flex flex-col gap-3">
                <Input label={t("projects.reason")} name="reason" value={reason} onChange={(e) => setReason(e.target.value)} hint={t("projects.reasonHint")} />
                <div className="flex flex-wrap gap-2">
                  {(COMMANDS[p.status] ?? []).map((c) => (
                    <Button key={c} variant={c === "cancel" ? "ghost" : "secondary"} busy={cmd.busy === c} disabled={NEEDS_REASON.has(c) && !reason.trim()} data-testid={`project-${c}`} onClick={() => void cmd.run(c, `/projects/${p.id}/${c}`, { reason: reason.trim() }).then((ok) => ok && setReason(""))}>
                      {t(`projects.command.${c}`)}
                    </Button>
                  ))}
                </div>
                <CommandError error={cmd.error} />
              </div>
            </Card>
          ) : null}
          <Card title={t("budget.control")}>
            <Loaded state={status.state} reload={status.reload}>{(s) => <BudgetStatusTable status={s} />}</Loaded>
          </Card>
          <ProjectFinance id={p.id} />
        </div>
      )}
    </Loaded>
  );
}

const STAGE_TYPES = ["ADVANCE", "MILESTONE", "FINAL"] as const;
const DUE = ["FIXED_DATE", "AFTER_SIGNING", "AFTER_ACCEPTANCE"] as const;

function StageForm({ contract, onDone }: { contract: Contract; onDone: () => void }) {
  const t = useTranslations();
  const [name, setName] = useState("");
  const [type, setType] = useState<string>("ADVANCE");
  const [amount, setAmount] = useState("");
  const [due, setDue] = useState<string>("AFTER_SIGNING");
  const [days, setDays] = useState("");
  const [date, setDate] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const submit = useCallback(
    (key: string) => apiFetch(`/contracts/${contract.id}/stages`, { method: "POST", idempotencyKey: key, body: { name: name.trim(), stage_type: type, amount: normalizeAmount(amount), due_condition: due, ...(due === "FIXED_DATE" ? { due_date: date } : { due_days: Number.parseInt(days, 10) }) } }),
    [contract.id, name, type, amount, due, days, date],
  );
  const done = useCallback(() => { setName(""); setAmount(""); setDays(""); setDate(""); onDone(); }, [onDone]);
  const form = useServerForm(submit, done);
  function onSubmit() {
    const e: Record<string, string> = {};
    if (!name.trim()) e.name = t("auth.required");
    if (!normalizeAmount(amount)) e.amount = t("projects.amountInvalid");
    if (due === "FIXED_DATE" ? !date : !/^\d{1,4}$/.test(days)) e.due = t("auth.required");
    setLocal(e);
    if (Object.keys(e).length === 0) void form.run();
  }
  return (
    <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("projects.stageAdd")} testId="stage-form">
      <Input label={t("projects.stageName")} name="stage_name" value={name} onChange={(e) => setName(e.target.value)} error={local.name ?? form.fieldErrors.name} />
      <Select label={t("projects.stageType")} name="stage_type" value={type} options={STAGE_TYPES.map((s) => ({ value: s, label: t(`projects.stageTypes.${s}`) }))} onChange={(e) => setType(e.target.value)} />
      <Input label={t("projects.amount", { currency: contract.currency })} name="stage_amount" inputMode="decimal" numeric value={amount} onChange={(e) => setAmount(e.target.value)} error={local.amount ?? form.fieldErrors.amount} />
      <Select label={t("projects.due")} name="due_condition" value={due} options={DUE.map((d) => ({ value: d, label: t(`projects.dueConditions.${d}`) }))} onChange={(e) => setDue(e.target.value)} />
      {due === "FIXED_DATE" ? (
        <Input label={t("projects.dueDate")} name="due_date" type="date" value={date} onChange={(e) => setDate(e.target.value)} error={local.due ?? form.fieldErrors.due_date} />
      ) : (
        <Input label={t("projects.dueDays")} name="due_days" inputMode="numeric" numeric value={days} onChange={(e) => setDays(e.target.value.replace(/\D/g, ""))} error={local.due ?? form.fieldErrors.due_days} />
      )}
    </ServerForm>
  );
}

/** P-067: договор и этапы оплаты. Условия оплаты задаёт договор; предоплата — лишь один из вариантов. */
export function ProjectContract({ id }: { id: string }) {
  const t = useTranslations();
  const locale = useLoc();
  const contracts = useResource<List<Contract>>(`/projects/${id}/contracts`);
  const [number, setNumber] = useState("");
  const [signed, setSigned] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("TJS");
  const [local, setLocal] = useState<Record<string, string>>({});
  const submit = useCallback((key: string) => apiFetch(`/projects/${id}/contracts`, { method: "POST", idempotencyKey: key, body: { number: number.trim(), signed_on: signed || null, amount: normalizeAmount(amount), currency } }), [id, number, signed, amount, currency]);
  const done = useCallback(() => { setNumber(""); setSigned(""); setAmount(""); contracts.reload(); }, [contracts]);
  const form = useServerForm(submit, done);
  function onSubmit() {
    const e: Record<string, string> = {};
    if (!number.trim()) e.number = t("auth.required");
    if (!normalizeAmount(amount)) e.amount = t("projects.amountInvalid");
    setLocal(e);
    if (Object.keys(e).length === 0) void form.run();
  }
  return (
    <div className="flex flex-col gap-4" data-testid="project-contract-screen">
      <PageTitle aside={<Link className="text-sm text-accent underline" href={`/projects/${id}`}>{t("projects.back")}</Link>}>{t("projects.contractTitle")}</PageTitle>
      <Loaded state={contracts.state} reload={contracts.reload}>
        {(list) => (
          <>
            {list.results.length === 0 ? <p className="text-sm text-text-secondary">{t("projects.noContract")}</p> : null}
            {list.results.map((c) => {
              const columns: Column<Stage>[] = [
                { key: "pos", header: "№", numeric: true, cell: (s) => s.position },
                { key: "name", header: t("projects.stageName"), cell: (s) => s.name },
                { key: "type", header: t("projects.stageType"), cell: (s) => (STAGE_TYPES.includes(s.stage_type as never) ? t(`projects.stageTypes.${s.stage_type}`) : s.stage_type) },
                { key: "amount", header: t("projects.amount", { currency: c.currency }), numeric: true, cell: (s) => <Money value={s.amount} currency={c.currency} /> },
                { key: "due", header: t("projects.due"), cell: (s) => (s.due_condition === "FIXED_DATE" && s.due_date ? formatDate(s.due_date, locale) : `${DUE.includes(s.due_condition as never) ? t(`projects.dueConditions.${s.due_condition}`) : s.due_condition}${s.due_days != null ? `: ${s.due_days}` : ""}`) },
              ];
              return (
                <Card key={c.id} title={t("projects.contractNo", { number: c.number })}>
                  <div className="flex flex-col gap-3" data-testid={`contract-${c.number}`}>
                    <p className="text-sm text-text">{t("projects.contractAmount")}: <span data-testid="contract-amount"><Money value={c.effective_amount} currency={c.currency} /></span>{c.signed_on ? ` · ${formatDate(c.signed_on, locale)}` : ""}</p>
                    {c.stages.length ? <Table caption={t("projects.stages")} columns={columns} rows={c.stages} rowKey={(s) => s.id} /> : <p className="text-sm text-text-secondary">{t("projects.noStages")}</p>}
                    <h3 className="text-sm font-semibold text-text">{t("projects.stageAdd")}</h3>
                    <StageForm contract={c} onDone={contracts.reload} />
                  </div>
                </Card>
              );
            })}
          </>
        )}
      </Loaded>
      <Card title={t("projects.contractAdd")}>
        <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("projects.contractAdd")} testId="contract-form">
          <Input label={t("projects.contractNumber")} name="number" value={number} onChange={(e) => setNumber(e.target.value)} error={local.number ?? form.fieldErrors.number} />
          <Input label={t("projects.signedOn")} name="signed_on" type="date" value={signed} onChange={(e) => setSigned(e.target.value)} error={form.fieldErrors.signed_on} />
          <Input label={t("projects.contractAmount")} name="amount" inputMode="decimal" numeric value={amount} onChange={(e) => setAmount(e.target.value)} error={local.amount ?? form.fieldErrors.amount} />
          <Select label={t("dir.currency")} name="currency" value={currency} options={[{ value: "TJS", label: "TJS" }, { value: "USD", label: "USD" }]} onChange={(e) => setCurrency(e.target.value)} />
        </ServerForm>
      </Card>
    </div>
  );
}

function BudgetEditor({ projectId, draft, onDone }: { projectId: string; draft: Budget | null; onDone: () => void }) {
  const t = useTranslations();
  const [amounts, setAmounts] = useState<Record<string, string>>(() => Object.fromEntries((draft?.lines ?? []).map((l) => [l.budget_item, l.amount])));
  const [pct, setPct] = useState(draft ? String(draft.warn_threshold_pct) : "");
  const [invalid, setInvalid] = useState<string | null>(null);
  const submit = useCallback(
    (key: string) => {
      const lines = BUDGET_ITEMS.flatMap((item) => { const v = normalizeAmount(amounts[item] ?? ""); return v ? [{ budget_item: item, amount: v }] : []; });
      const body = { lines, ...(pct ? { warn_threshold_pct: Number.parseInt(pct, 10) } : {}) };
      // Изменять можно только черновик; утверждённая версия заменяется новой (сервер: budget_not_draft).
      return draft ? apiFetch(`/budgets/${draft.id}`, { method: "PATCH", body }) : apiFetch(`/projects/${projectId}/budgets`, { method: "POST", idempotencyKey: key, body });
    },
    [amounts, pct, draft, projectId],
  );
  const form = useServerForm(submit, onDone);
  function onSubmit() {
    const bad = BUDGET_ITEMS.find((item) => (amounts[item] ?? "").trim() && !normalizeAmount(amounts[item] ?? ""));
    const badPct = pct && !(Number.parseInt(pct, 10) >= 1 && Number.parseInt(pct, 10) <= 100);
    setInvalid(bad ? t("projects.amountInvalid") : badPct ? t("budget.thresholdInvalid") : null);
    if (!bad && !badPct) void form.run();
  }
  return (
    <ServerForm state={form} onSubmit={onSubmit} submitLabel={t(draft ? "budget.saveDraft" : "budget.createDraft")} successText={t("budget.saved")} testId="budget-form">
      <div className="grid gap-3 sm:grid-cols-2">
        {BUDGET_ITEMS.map((item) => (
          <Input key={item} label={t(`budget.items.${item}`)} name={`line-${item}`} inputMode="decimal" numeric value={amounts[item] ?? ""} onChange={(e) => setAmounts({ ...amounts, [item]: e.target.value })} />
        ))}
      </div>
      <Input label={t("budget.threshold")} name="warn_threshold_pct" inputMode="numeric" numeric value={pct} onChange={(e) => setPct(e.target.value.replace(/\D/g, ""))} hint={t("budget.thresholdHint")} />
      {invalid ? <p role="alert" className="text-sm text-danger">{invalid}</p> : null}
    </ServerForm>
  );
}

/** P-068: бюджет проекта — версии, статьи, утверждение, занятость. */
export function ProjectBudget({ id }: { id: string }) {
  const t = useTranslations();
  const budgets = useResource<List<Budget>>(`/projects/${id}/budgets`);
  const status = useResource<BudgetStatus>(`/projects/${id}/budget-status`);
  const reloadAll = useCallback(() => { budgets.reload(); status.reload(); }, [budgets, status]);
  const cmd = useCommand(reloadAll);
  return (
    <div className="flex flex-col gap-4" data-testid="project-budget-screen">
      <PageTitle aside={<Link className="text-sm text-accent underline" href={`/projects/${id}`}>{t("projects.back")}</Link>}>{t("budget.title")}</PageTitle>
      <Card title={t("budget.control")}>
        <Loaded state={status.state} reload={status.reload}>{(s) => <BudgetStatusTable status={s} />}</Loaded>
      </Card>
      <Loaded state={budgets.state} reload={budgets.reload}>
        {(list) => {
          const draft = list.results.find((b) => b.status === "DRAFT") ?? null;
          return (
            <>
              <Card title={t("budget.versions")}>
                {list.results.length === 0 ? <p className="text-sm text-text-secondary">{t("budget.noVersions")}</p> : (
                  <Table<Budget>
                    caption={t("budget.versions")}
                    rows={list.results}
                    rowKey={(b) => b.id}
                    columns={[
                      { key: "v", header: t("budget.version"), numeric: true, cell: (b) => b.version },
                      { key: "s", header: t("projects.statusLabel"), cell: (b) => <Badge tone={b.status === "APPROVED" ? "success" : b.status === "DRAFT" ? "info" : "neutral"}><span data-testid={`budget-v${b.version}-status`}>{["DRAFT", "APPROVED", "SUPERSEDED"].includes(b.status) ? t(`budget.status.${b.status}`) : b.status}</span></Badge> },
                      { key: "t", header: t("budget.total"), numeric: true, cell: (b) => <Money value={b.total} currency={BASE_CURRENCY} /> },
                      { key: "a", header: "", cell: (b) => (b.status === "DRAFT" ? <Button variant="secondary" busy={cmd.busy === "approve"} data-testid="budget-approve" onClick={() => void cmd.run("approve", `/budgets/${b.id}/approve`)}>{t("budget.approve")}</Button> : null) },
                    ]}
                  />
                )}
                <CommandError error={cmd.error} />
              </Card>
              <Card title={t(draft ? "budget.editDraft" : "budget.newVersion")}>
                <BudgetEditor key={draft ? `${draft.id}:${draft.total}` : "new"} projectId={id} draft={draft} onDone={reloadAll} />
              </Card>
            </>
          );
        }}
      </Loaded>
      <BudgetOverruns projectId={id} currency={BASE_CURRENCY} />
    </div>
  );
}

function ProjectBudgetRow({ project }: { project: Project }) {
  const t = useTranslations();
  const status = useResource<BudgetStatus>(`/projects/${project.id}/budget-status`);
  if (status.state.phase !== "ready") return <span className="text-sm text-text-secondary">{status.state.phase === "loading" ? t("states.loading") : "—"}</span>;
  const s = status.state.data;
  if (!s.budget_id) return <span className="text-sm text-text-secondary">{t("budget.noApproved")}</span>;
  // Худшее состояние по статьям: EXCEEDED важнее WARN, WARN важнее OK.
  const worst = s.items.some((i) => i.state === "EXCEEDED") ? "EXCEEDED" : s.items.some((i) => i.state === "WARN") ? "WARN" : "OK";
  return <BudgetStateBadge state={worst} />;
}

/** P-069: контроль бюджетов по всем проектам. */
export function BudgetsControl() {
  const t = useTranslations();
  const columns = useMemo<Column<Project>[]>(
    () => [
      { key: "name", header: t("projects.name"), cell: (p) => <Link className="text-accent underline" href={`/projects/${p.id}/budget`}>{p.name}</Link> },
      { key: "status", header: t("projects.statusLabel"), cell: (p) => <StatusBadge status={p.status} /> },
      { key: "budget", header: t("budget.stateLabel"), cell: (p) => <ProjectBudgetRow project={p} /> },
    ],
    [t],
  );
  return (
    <div className="flex flex-col gap-4" data-testid="budgets-screen">
      <PageTitle>{t("budget.controlAll")}</PageTitle>
      <DataList<Project> path="/projects" caption={t("budget.controlAll")} columns={columns} rowKey={(p) => p.id} />
    </div>
  );
}
