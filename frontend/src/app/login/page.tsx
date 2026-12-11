import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { LoginForm } from "@/components/auth/LoginForm";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function LoginPage() {
  const session = await currentSession();
  if (session.status === "ok") redirect("/dashboard");
  if (session.status === "two_factor_required") redirect("/login/2fa");
  const t = await getTranslations("auth.login");
  return (
    <AuthFrame title={t("title")}>
      <LoginForm />
    </AuthFrame>
  );
}
