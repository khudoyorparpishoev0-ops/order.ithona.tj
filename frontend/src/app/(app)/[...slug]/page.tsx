import { notFound, redirect } from "next/navigation";
import { getLocale, getTranslations } from "next-intl/server";
import { Badge } from "@/components/ui/Badge";
import { EmptyState } from "@/components/ui/States";
import { resolvePage } from "@/lib/nav/access";
import { DEFAULT_LOCALE, isLocale } from "@/lib/nav/types";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// Страница-заглушка модуля. Права проверяются на сервере при каждом запросе:
// адрес, недоступный роли, отвечает так же, как несуществующий.
export default async function ModulePage({ params }: { params: Promise<{ slug: string[] }> }) {
  const { slug } = await params;
  const session = await currentSession();
  if (session.status === "unauthenticated") redirect("/login");
  if (session.status === "two_factor_required") redirect("/login/2fa");
  if (session.status !== "ok") notFound();
  const page = resolvePage(`/${slug.join("/")}`, session.me.role);
  if (!page) notFound();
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
