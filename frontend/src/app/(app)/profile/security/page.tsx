import Link from "next/link";
import { notFound } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { SessionsList } from "@/components/account/SessionsList";
import { Card } from "@/components/ui/Card";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// P-006: пароль, 2FA, активные сессии.
export default async function SecurityPage() {
  const session = await currentSession();
  if (session.status !== "ok") notFound();
  const t = await getTranslations("account");
  return (
    <div className="flex flex-col gap-4" data-testid="security-page">
      <h1 className="text-2xl font-semibold text-text">{t("security.title")}</h1>
      <Card>
        <div className="flex flex-wrap gap-4 text-sm">
          <Link className="text-accent underline" href="/change-password">{t("password.title")}</Link>
          <Link className="text-accent underline" href="/setup-2fa">{t("security.rebind")}</Link>
        </div>
      </Card>
      <h2 className="text-lg font-semibold text-text">{t("sessions.title")}</h2>
      <SessionsList />
    </div>
  );
}
