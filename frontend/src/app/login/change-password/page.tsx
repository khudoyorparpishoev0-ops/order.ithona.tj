import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { ChangePasswordForm } from "@/components/account/ChangePasswordForm";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { pendingPath } from "@/lib/api/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// Обязательная смена временного пароля (user.requires_credential_change): до неё приложение и второй фактор недоступны.
export default async function ForcedChangePasswordPage() {
  const session = await currentSession();
  if (session.status !== "password_change_required") redirect(pendingPath(session) ?? "/dashboard");
  const t = await getTranslations("account.password");
  return (
    <AuthFrame title={t("forcedTitle")}>
      <p className="mb-4 text-sm text-text-secondary">{t("forcedText")}</p>
      <ChangePasswordForm next="/login" />
    </AuthFrame>
  );
}
