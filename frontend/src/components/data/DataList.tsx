"use client";
import { useTranslations } from "next-intl";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ApiError, apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/States";
import { Table, type Column } from "@/components/ui/Table";
import { buildListQuery, parseListResponse } from "@/lib/hooks/list";

export interface ListFilter {
  name: string;
  label: string;
  type?: "text" | "date" | "select";
  options?: readonly { value: string; label: string }[];
}

export interface DataListProps<T> {
  /** Путь API без префикса, например "/auth/sessions". */
  path: string;
  caption: string;
  columns: readonly Column<T>[];
  rowKey: (row: T) => string;
  filters?: readonly ListFilter[];
  pageSize?: number;
  emptyText?: string;
  /** Меняется снаружи, чтобы перечитать список после действия над строкой. */
  reloadToken?: number;
  toolbar?: ReactNode;
}

type Load<T> = { phase: "loading" } | { phase: "error"; error: ApiError | null } | { phase: "ready"; rows: T[]; next: string | null; prev: string | null };

/**
 * Общий список: фильтрация и пагинация выполняются сервером, клиент не хранит и не досчитывает данные.
 * Состояния: загрузка, ошибка с повтором, пусто, пусто по фильтру.
 */
export function DataList<T>({ path, caption, columns, rowKey, filters = [], pageSize = 50, emptyText, reloadToken = 0, toolbar }: DataListProps<T>) {
  const t = useTranslations();
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [applied, setApplied] = useState<Record<string, string>>({});
  const [cursor, setCursor] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [load, setLoad] = useState<Load<T>>({ phase: "loading" });

  useEffect(() => {
    const ctrl = new AbortController();
    setLoad({ phase: "loading" });
    apiFetch<unknown>(`${path}${path.includes("?") ? "&" : "?"}${buildListQuery(applied, pageSize, cursor)}`, { signal: ctrl.signal }).then(
      (body) => {
        const page = parseListResponse<T>(body);
        setLoad({ phase: "ready", rows: page.rows, next: page.nextCursor, prev: page.prevCursor });
      },
      (err) => {
        if (!ctrl.signal.aborted) setLoad({ phase: "error", error: err instanceof ApiError ? err : null });
      },
    );
    return () => ctrl.abort();
  }, [path, applied, pageSize, cursor, attempt, reloadToken]);

  const apply = useCallback((next: Record<string, string>) => {
    setCursor(null);
    setApplied(next);
  }, []);
  const filtered = Object.values(applied).some((v) => v.trim());

  return (
    <div className="flex flex-col gap-3" data-testid="data-list">
      {filters.length || toolbar ? (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            apply(draft);
          }}
        >
          {filters.map((f) =>
            f.type === "select" ? (
              <Select key={f.name} label={f.label} value={draft[f.name] ?? ""} onChange={(e) => { const next = { ...draft, [f.name]: e.target.value }; setDraft(next); apply(next); }} options={[{ value: "", label: t("list.any") }, ...(f.options ?? [])]} />
            ) : (
              <Input key={f.name} label={f.label} type={f.type === "date" ? "date" : "search"} value={draft[f.name] ?? ""} onChange={(e) => setDraft({ ...draft, [f.name]: e.target.value })} />
            ),
          )}
          {filters.length ? <Button type="submit" variant="secondary">{t("list.apply")}</Button> : null}
          {filtered ? <Button variant="ghost" onClick={() => { setDraft({}); apply({}); }}>{t("states.emptyFiltered.reset")}</Button> : null}
          {toolbar ? <div className="ml-auto">{toolbar}</div> : null}
        </form>
      ) : null}

      {load.phase === "loading" ? <Skeleton lines={5} label={t("states.loading")} /> : null}
      {load.phase === "error" ? (
        <ErrorState
          title={t("states.error.title")}
          text={load.error?.kind === "network" ? t("states.error.network") : load.error?.kind === "unavailable" ? t("states.error.unavailable") : undefined}
          requestId={load.error?.requestId}
          action={<Button variant="secondary" onClick={() => setAttempt((n) => n + 1)}>{t("states.error.retry")}</Button>}
        />
      ) : null}
      {load.phase === "ready" && load.rows.length === 0 ? (
        filtered ? (
          <EmptyState title={t("states.emptyFiltered.title")} action={<Button variant="secondary" onClick={() => { setDraft({}); apply({}); }}>{t("states.emptyFiltered.reset")}</Button>} />
        ) : (
          <EmptyState title={t("states.empty.title")} text={emptyText} />
        )
      ) : null}
      {load.phase === "ready" && load.rows.length > 0 ? (
        <>
          <Table caption={caption} columns={columns} rows={load.rows} rowKey={rowKey} />
          <div className="flex items-center justify-between gap-3">
            <p className="text-sm text-text-secondary" data-testid="list-count">{t("states.items", { count: load.rows.length })}</p>
            {load.prev || load.next ? (
              <div className="flex gap-2">
                <Button variant="secondary" disabled={!load.prev} onClick={() => setCursor(load.prev)}>{t("list.prev")}</Button>
                <Button variant="secondary" disabled={!load.next} onClick={() => setCursor(load.next)}>{t("list.next")}</Button>
              </div>
            ) : null}
          </div>
        </>
      ) : null}
    </div>
  );
}
