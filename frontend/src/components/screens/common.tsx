"use client";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorState, Skeleton } from "@/components/ui/States";
import type { Resource } from "@/lib/hooks/useResource";

export function PageTitle({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-2xl font-semibold text-text">{children}</h1>
      {aside}
    </div>
  );
}

/** Отказ команды: текст сервера, а если его нет — локализованный текст по виду ошибки. */
export function CommandError({ error, testId = "command-error" }: { error: { message: string; kind: string } | null; testId?: string }) {
  const t = useTranslations();
  if (!error) return null;
  const fallback = error.kind === "network" ? t("states.error.network") : error.kind === "step_up_required" ? t("auth.stepUp.cancelled") : error.kind === "conflict" ? t("form.error.conflict") : error.kind === "forbidden" ? t("form.error.forbidden") : t("form.error.unknown");
  return <p role="alert" data-testid={testId} className="text-sm text-danger">{error.message || fallback}</p>;
}

/** Обёртка чтения ресурса: загрузка и ошибка с повтором; содержимое — только когда данные получены. */
export function Loaded<T>({ state, reload, children }: { state: Resource<T>; reload: () => void; children: (data: T) => ReactNode }) {
  const t = useTranslations();
  if (state.phase === "loading") return <Skeleton lines={4} label={t("states.loading")} />;
  if (state.phase === "error") {
    // Закрытый или несуществующий объект выглядит одинаково.
    if (state.error?.kind === "not_found") return <ErrorState title={t("states.notFound.title")} text={t("states.notFound.text")} />;
    return (
      <ErrorState
        title={t("states.error.title")}
        text={state.error?.kind === "network" ? t("states.error.network") : undefined}
        requestId={state.error?.requestId}
        action={<Button variant="secondary" onClick={reload}>{t("states.error.retry")}</Button>}
      />
    );
  }
  return <>{children(state.data)}</>;
}

/** Сумма для отправки: строка Decimal с точкой, не более двух знаков; число с плавающей точкой не используется. */
export function normalizeAmount(input: string): string | null {
  const v = input.replace(/\s/g, "").replace(",", ".");
  return /^\d{1,18}(\.\d{1,2})?$/.test(v) ? v : null;
}
