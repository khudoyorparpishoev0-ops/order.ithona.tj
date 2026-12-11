import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { EmptyState } from "@/components/ui/States";

// Один и тот же экран для несуществующего адреса и для раздела, недоступного роли:
// по ответу нельзя узнать, существует ли закрытый раздел.
export default async function AppNotFound() {
  const t = await getTranslations("states.notFound");
  return (
    <div data-testid="not-found">
      <EmptyState title={t("title")} text={t("text")} action={<Link className="text-sm text-accent underline" href="/dashboard">{t("home")}</Link>} />
    </div>
  );
}
