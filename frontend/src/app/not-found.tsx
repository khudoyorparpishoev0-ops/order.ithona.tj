import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { EmptyState } from "@/components/ui/States";

export default async function NotFound() {
  const t = await getTranslations("states.notFound");
  return (
    <main className="mx-auto max-w-content p-6" data-testid="not-found">
      <EmptyState title={t("title")} text={t("text")} action={<Link className="text-sm text-accent underline" href="/dashboard">{t("home")}</Link>} />
    </main>
  );
}
