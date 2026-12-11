import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { SetupTwoFactor } from "@/components/auth/SetupTwoFactor";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// P-003. Доступна после ввода пароля (первый вход) и из раздела «Безопасность».
export default async function SetupTwoFactorPage() {
  const session = await currentSession();
  if (session.status === "unauthenticated") redirect("/login");
  const t = await getTranslations("auth.setup");
  return (
    <AuthFrame title={t("title")}>
      <SetupTwoFactor />
    </AuthFrame>
  );
}
