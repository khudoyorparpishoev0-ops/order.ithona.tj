import { notFound, redirect } from "next/navigation";
import { getLocale, getTranslations } from "next-intl/server";
import { SCREENS } from "@/components/screens/registry";
import { Badge } from "@/components/ui/Badge";
import { EmptyState } from "@/components/ui/States";
import { resolvePage } from "@/lib/nav/access";
import { DEFAULT_LOCALE, isLocale } from "@/lib/nav/types";
import { pendingPath } from "@/lib/api/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** Страницы, параметр которых — не UUID. P-131: код отчёта; существует ли отчёт для роли, решает сервер. */
const PARAM_PATTERNS: Record<string, RegExp> = { "P-131": /^[a-z][a-z0-9-]{1,40}$/ };

// Страница модуля: рабочий экран, если он уже есть, иначе заглушка. Права проверяются на сервере при каждом запросе:
// адрес, недоступный роли, отвечает так же, как несуществующий.
export default async function ModulePage({ params }: { params: Promise<{ slug: string[] }> }) {
  const { slug } = await params;
  const session = await currentSession();
  const pending = pendingPath(session);
  if (pending) redirect(pending);
  if (session.status !== "ok") notFound();
  const page = resolvePage(`/${slug.join("/")}`, session.me.role);
  if (!page) notFound();
  const screen = SCREENS[page.id];
  if (screen) {
    // Идентификатор объекта из адреса: только UUID (для отчёта — код отчёта), иначе страницы не существует.
    const parts = page.route.split("/").filter(Boolean);
    const at = parts.findIndex((seg) => seg.startsWith(":"));
    const objectId = at >= 0 ? slug[at] ?? "" : "";
    const pattern = PARAM_PATTERNS[page.id] ?? UUID;
    if (at >= 0 && !pattern.test(objectId)) notFound();
    return <div data-testid="module-page" data-page-id={page.id}>{screen(objectId)}</div>;
  }
  const raw = await getLocale();
  const locale = isLocale(raw) ? raw : DEFAULT_LOCALE;
  const t = await getTranslations();
  return (
    <div className="flex flex-col gap-4" data-testid="module-page" data-page-id={page.id}>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-2xl font-semibold text-text">{page.title[locale]}</h1>
        <Badge>{t("page.id", { id: page.id })}</Badge>
        <Badge tone="info">{t("page.wave", { wave: page.wave })}</Badge>
      </div>
      <EmptyState title={t("states.empty.title")} text={t("states.empty.module")} />
    </div>
  );
}
