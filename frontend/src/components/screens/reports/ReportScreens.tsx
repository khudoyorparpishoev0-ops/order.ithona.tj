"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useMemo, useState } from "react";
import { ApiError, apiDownload } from "@/lib/api/client";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { Table } from "@/components/ui/Table";
import { useHideAmounts } from "@/components/shell/HideAmounts";
import { businessToday, formatDate, formatDateTime } from "@/lib/format";
import { useResource } from "@/lib/hooks/useResource";
import { formatAmount, HIDDEN_AMOUNT, isDecimalString } from "@/lib/money";
import { isValidPeriod, PERIOD_PRESETS, periodFor, type Period, type PeriodPreset } from "@/lib/period";
import { CommandError, Loaded, PageTitle } from "../common";
import { useAppLocale } from "../money/shared";

// GET /reports (backend/apps/reports/api/serializers.py: catalogue_out). Сервер отдаёт только отчёты роли:
// закрытый отчёт для неё не существует, и его кода и названия в клиентском коде нет.
interface CatalogueItem { code: string; title: string; confidential: boolean; uses_period: boolean; export_formats: string[] }
interface Column { key: string; title: string; type: string }
interface Row { key: string; label: string; kind: "LINE" | "SECTION" | "TOTAL"; cells: Record<string, string | null>; drill: boolean }
interface Report {
  code: string; title: string; confidential: boolean; params: Record<string, string>; columns: Column[]; rows: Row[];
  control: { reconciled: boolean; checks: { name: string; report: string; ledger: string; ok: boolean }[] }; notes: string[]; generated_at: string;
}
interface Operation { date: string; type?: string; operation_type?: string; number?: string; side?: string; amount: string; currency: string; description?: string; status?: string; account?: string; payment_request_id?: string | null; entry_id?: string }

const enc = encodeURIComponent;
// Названия отчётов лежат в разделах словаря по ролям; чего в словаре роли нет — показывается текстом сервера.
const TITLE_SECTIONS = ["reports.titles", "reportsCash.titles", "reportsCeo.titles"] as const;
const NOTE_SECTIONS = ["reports.notes", "reportsCeo.notes"] as const;

function useReportTitle() {
  const t = useTranslations();
  return (code: string, fallback: string) => {
    const section = TITLE_SECTIONS.find((s) => t.has(`${s}.${code}`));
    return section ? t(`${section}.${code}`) : fallback;
  };
}

/** P-130 «Отчёты»: каталог отчётов, доступных роли. */
export function ReportsCatalogue() {
  const t = useTranslations();
  const title = useReportTitle();
  const { state, reload } = useResource<{ results: CatalogueItem[] }>("/reports");
  return (
    <div className="flex flex-col gap-4" data-testid="reports-screen">
      <PageTitle>{t("reports.title")}</PageTitle>
      <Loaded state={state} reload={reload}>
        {(data) => data.results.length === 0 ? <p className="text-sm text-text-secondary" data-testid="reports-empty">{t("reports.empty")}</p> : (
          <ul className="grid gap-3 md:grid-cols-2" data-testid="reports-list" data-count={data.results.length}>
            {data.results.map((r) => (
              <li key={r.code}>
                <Link href={`/reports/${enc(r.code)}`} data-testid={`report-link-${r.code}`} className="flex items-center justify-between gap-3 rounded-lg border border-border bg-surface p-4 text-text hover:border-border-strong">
                  <span className="font-medium">{title(r.code, r.title)}</span>
                  {r.confidential ? <Badge tone="confidential">{t("reports.confidential")}</Badge> : null}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Loaded>
    </div>
  );
}

function Amount({ value }: { value: string }) {
  const locale = useAppLocale();
  const { hidden } = useHideAmounts();
  // Сумма — строка Decimal от сервера; в число не преобразуется.
  return <span className="num whitespace-nowrap">{hidden ? HIDDEN_AMOUNT : isDecimalString(value) ? formatAmount(value, locale) : value}</span>;
}

function Drilldown({ code, line, query, onClose }: { code: string; line: Row; query: string; onClose: () => void }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const { state, reload } = useResource<{ operations: Operation[] }>(`/reports/${enc(code)}/drilldown?line=${enc(line.key)}${query ? `&${query}` : ""}`);
  const typeLabel = (o: Operation) => {
    const raw = o.type ?? o.operation_type ?? "";
    return t.has(`reports.opTypes.${raw}`) ? t(`reports.opTypes.${raw}`) : raw;
  };
  return (
    <Card title={t("reports.drillTitle", { line: line.label })}>
      <div data-testid="report-drill" data-line={line.key} className="flex flex-col gap-3">
        <Loaded state={state} reload={reload}>
          {(data) => data.operations.length === 0 ? <p className="text-sm text-text-secondary" data-testid="report-drill-empty">{t("reports.drillEmpty")}</p> : (
            <div data-testid="report-drill-rows" data-count={data.operations.length}>
              <Table
                caption={t("reports.drillTitle", { line: line.label })} rows={data.operations.map((o, i) => ({ ...o, i }))} rowKey={(o) => String(o.i)}
                columns={[
                  { key: "d", header: t("reports.op.date"), cell: (o) => (o.date.length > 10 ? formatDateTime(o.date, locale) : formatDate(o.date, locale)) },
                  { key: "t", header: t("reports.op.type"), cell: (o) => typeLabel(o) || "—" },
                  // Идентификатор проводки сервер отдаёт только директору: ссылка на карточку проводки есть только у него.
                  { key: "n", header: t("reports.op.number"), cell: (o) => (o.entry_id ? <Link className="text-accent underline" data-testid="report-drill-entry" href={`/ledger/entries/${o.entry_id}`}>{o.number}</Link> : o.number ?? "—") },
                  { key: "a", header: t("reports.op.amount"), numeric: true, cell: (o) => <><Amount value={o.amount} /> {o.currency}</> },
                  { key: "c", header: t("reports.op.description"), cell: (o) => o.description || o.account || "—" },
                  { key: "r", header: t("reports.op.request"), cell: (o) => (o.payment_request_id ? <Link className="text-accent underline" href={`/requests/${o.payment_request_id}`}>{t("reports.op.open")}</Link> : "—") },
                ]}
              />
            </div>
          )}
        </Loaded>
        <div><Button variant="ghost" data-testid="report-drill-close" onClick={onClose}>{t("reports.close")}</Button></div>
      </div>
    </Card>
  );
}

/**
 * P-131 «Отчёт» (и P-134 — тот же шаблон с кодом expense-recognition). Цифры считает сервер; экран только показывает
 * строки и колонки отчёта. Несверенный с главной книгой отчёт помечен и не экспортируется (отказ сервера).
 */
export function ReportView({ code }: { code: string }) {
  const t = useTranslations();
  const locale = useAppLocale();
  const title = useReportTitle();
  const today = useMemo(() => businessToday(), []);
  const [preset, setPreset] = useState<PeriodPreset>("month");
  const [period, setPeriod] = useState<Period>(() => periodFor("month", today));
  const [draft, setDraft] = useState<Period>(period);
  const [line, setLine] = useState<Row | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; kind: string } | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const catalogue = useResource<{ results: CatalogueItem[] }>("/reports");
  const meta = catalogue.state.phase === "ready" ? catalogue.state.data.results.find((r) => r.code === code) ?? null : null;
  // Пока каталог не получен, отчёт не запрашивается: неизвестно, нужен ли ему период.
  const query = meta?.uses_period ? `date_from=${period.date_from}&date_to=${period.date_to}` : "";
  const report = useResource<Report>(meta ? `/reports/${enc(code)}${query ? `?${query}` : ""}` : null);

  const choose = (next: PeriodPreset) => {
    setPreset(next);
    setLine(null);
    if (next !== "custom") {
      const p = periodFor(next, today);
      setPeriod(p);
      setDraft(p);
    }
  };
  const exportAs = async (format: string) => {
    setBusy(format);
    setError(null);
    setSaved(null);
    try {
      const params = meta?.uses_period ? period : {};
      setSaved(await apiDownload(`/reports/${enc(code)}/exports`, { method: "POST", body: { format, params } }, `${code}.${format.toLowerCase()}`));
    } catch (err) {
      setError(err instanceof ApiError ? { message: err.message, kind: err.kind } : { message: "", kind: "unknown" });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="flex flex-col gap-4" data-testid="report-screen" data-code={code}>
      <Loaded state={catalogue.state} reload={catalogue.reload}>
        {() => meta === null ? <p className="text-sm text-text-secondary" data-testid="report-missing">{t("states.notFound.text")}</p> : (
          <>
            <PageTitle aside={meta.confidential ? <Badge tone="confidential">{t("reports.confidential")}</Badge> : null}>{title(meta.code, meta.title)}</PageTitle>
            {meta.uses_period ? (
              <Card>
                <div className="flex flex-wrap items-end gap-3" data-testid="report-period" data-from={period.date_from} data-to={period.date_to}>
                  <div className="w-48"><Select label={t("reports.period")} name="preset" value={preset} options={PERIOD_PRESETS.map((p) => ({ value: p, label: t(`reports.presets.${p}`) }))} onChange={(e) => choose(e.target.value as PeriodPreset)} /></div>
                  {preset === "custom" ? (
                    <>
                      <div className="w-44"><Input label={t("reports.from")} name="date_from" type="date" value={draft.date_from} onChange={(e) => setDraft({ ...draft, date_from: e.target.value })} /></div>
                      <div className="w-44"><Input label={t("reports.to")} name="date_to" type="date" value={draft.date_to} onChange={(e) => setDraft({ ...draft, date_to: e.target.value })} /></div>
                      <Button variant="secondary" data-testid="report-apply" disabled={!isValidPeriod(draft)} onClick={() => { setLine(null); setPeriod(draft); }}>{t("reports.apply")}</Button>
                    </>
                  ) : <p className="pb-2 text-sm text-text-secondary">{formatDate(period.date_from, locale)} — {formatDate(period.date_to, locale)}</p>}
                </div>
                <p className="mt-2 text-xs text-text-secondary">{t("reports.tzHint")}</p>
              </Card>
            ) : <p className="text-sm text-text-secondary" data-testid="report-snapshot">{t("reports.snapshot")}</p>}
            <Loaded state={report.state} reload={report.reload}>
              {(data) => (
                <>
                  {data.control.reconciled ? null : <p role="alert" data-testid="report-not-reconciled" className="rounded-md border border-danger p-3 text-sm text-danger">{t("reports.notReconciled")}</p>}
                  <div data-testid="report-table" data-reconciled={data.control.reconciled ? "1" : "0"} data-rows={data.rows.length}>
                    {data.rows.length === 0 ? <p className="text-sm text-text-secondary" data-testid="report-empty">{t("reports.noRows")}</p> : (
                      <Table
                        caption={title(meta.code, meta.title)} rows={data.rows} rowKey={(r) => r.key}
                        columns={[
                          { key: "__label", header: t("reports.indicator"), cell: (r) => (
                            <span data-testid={`report-row-${r.key}`} className={r.kind === "LINE" ? "" : "font-semibold"}>
                              {r.label}
                              {r.drill ? <> <button type="button" className="text-accent underline" data-testid={`report-drill-open-${r.key}`} onClick={() => setLine(r)}>{t("reports.drill")}</button></> : null}
                            </span>
                          ) },
                          ...data.columns.map((c) => ({
                            key: c.key, header: c.title, numeric: c.type === "money",
                            cell: (r: Row) => {
                              const v = r.cells[c.key];
                              if (v === null || v === undefined) return "";
                              return c.type === "money" ? <span className={r.kind === "LINE" ? "" : "font-semibold"} data-testid={`report-cell-${r.key}-${c.key}`} data-value={v}><Amount value={v} /></span> : v;
                            },
                          })),
                        ]}
                      />
                    )}
                  </div>
                  {line ? <Drilldown key={line.key} code={code} line={line} query={query} onClose={() => setLine(null)} /> : null}
                  <div className="flex flex-col gap-1 text-xs text-text-secondary">
                    <p data-testid="report-generated">{t("reports.generated", { when: formatDateTime(data.generated_at, locale) })} · {data.control.reconciled ? t("reports.reconciled") : t("reports.notReconciledShort")}</p>
                    {data.notes.map((n) => {
                      const section = NOTE_SECTIONS.find((s) => t.has(`${s}.${n}`));
                      return section ? <p key={n}>{t(`${section}.${n}`)}</p> : null;
                    })}
                  </div>
                  <Card title={t("reports.exportTitle")}>
                    <div className="flex flex-wrap items-center gap-3">
                      {meta.export_formats.map((f) => (
                        <Button key={f} variant="secondary" data-testid={`report-export-${f}`} disabled={busy !== null || !data.control.reconciled} onClick={() => void exportAs(f)}>{t.has(`reports.export.${f}`) ? t(`reports.export.${f}`) : f}</Button>
                      ))}
                    </div>
                    <p className="mt-2 text-xs text-text-secondary">{meta.confidential ? t("reports.exportConfidential") : t("reports.exportHint")}</p>
                    {saved ? <p className="mt-2 text-sm text-text" role="status" data-testid="report-export-done" data-file={saved}>{t("reports.exportDone", { file: saved })}</p> : null}
                    <CommandError error={error} testId="report-export-error" />
                  </Card>
                </>
              )}
            </Loaded>
            <p className="text-sm"><Link className="underline" href="/reports">{t("reports.title")}</Link></p>
          </>
        )}
      </Loaded>
    </div>
  );
}
