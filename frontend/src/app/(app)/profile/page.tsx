import Link from "next/link";
import { notFound } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { ProfilePreferences } from "@/components/account/ProfilePreferences";
import { Card } from "@/components/ui/Card";
import { currentSession, currentTheme } from "@/lib/session";

export const dynamic = "force-dynamic";

// P-005. Сессию проверяет оболочка (layout); здесь — только данные своего профиля.
export default async function ProfilePage() {
  const session = await currentSession();
  if (session.status !== "ok") notFound();
  const t = await getTranslations();
  const { me } = session;
  return (
    <div className="flex max-w-[40rem] flex-col gap-4" data-testid="profile-page">
      <h1 className="text-2xl font-semibold text-text">{t("account.profile.title")}</h1>
      <Card>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          <dt className="text-text-secondary">{t("account.profile.name")}</dt>
          <dd className="text-text" data-testid="profile-name">{me.fullName || "—"}</dd>
          <dt className="text-text-secondary">{t("account.profile.role")}</dt>
          <dd className="text-text">{t(`shell.role.${me.role}`)}</dd>
        </dl>
      </Card>
      <Card>
        <ProfilePreferences initialTheme={await currentTheme()} />
      </Card>
      <Link className="text-sm text-accent underline" href="/profile/security">{t("account.security.title")}</Link>
    </div>
  );
}
