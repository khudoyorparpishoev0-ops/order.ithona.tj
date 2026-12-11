import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { SetupTwoFactor } from "@/components/auth/SetupTwoFactor";
import { pendingPath } from "@/lib/api/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// P-003. Доступна после ввода пароля, пока второй фактор не привязан.
export default async function SetupTwoFactorPage() {
  const session = await currentSession();
  // Привязанное устройство через этот экран не заменяется (backend: 409 mfa_already_enrolled) — сброс делает директор.
  if (session.status === "ok") redirect("/profile/security");
  const pending = pendingPath(session);
  if (pending && pending !== "/setup-2fa") redirect(pending);
  const t = await getTranslations("auth.setup");
  return (
    <AuthFrame title={t("title")}>
      <SetupTwoFactor />
    </AuthFrame>
  );
}
