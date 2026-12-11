import type { ReactNode } from "react";
import { redirect } from "next/navigation";
import { getLocale, getTranslations } from "next-intl/server";
import { StepUpDialog } from "@/components/auth/StepUpDialog";
import { AppShell } from "@/components/shell/AppShell";
import { ErrorState } from "@/components/ui/States";
import { menuFor } from "@/lib/nav/access";
import { DEFAULT_LOCALE, isLocale } from "@/lib/nav/types";
import { currentSession, currentTheme } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function AppLayout({ children }: { children: ReactNode }) {
  const session = await currentSession();
  if (session.status === "unauthenticated") redirect("/login");
  if (session.status === "two_factor_required") redirect("/login/2fa");
  const t = await getTranslations();
  if (session.status === "unavailable") {
    return (
      <main className="mx-auto max-w-content p-6">
        <ErrorState title={t("states.error.title")} text={t("states.error.unavailable")} />
      </main>
    );
  }
  const raw = await getLocale();
  const locale = isLocale(raw) ? raw : DEFAULT_LOCALE;
  const { me } = session;
  return (
    <AppShell menu={menuFor(me.role, locale)} userName={me.fullName} roleLabel={t(`shell.role.${me.role}`)} companyName={me.companyName} theme={await currentTheme()}>
      {children}
      <StepUpDialog />
    </AppShell>
  );
}
