import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { TwoFactorForm } from "@/components/auth/TwoFactorForm";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function TwoFactorPage() {
  const session = await currentSession();
  if (session.status === "ok") redirect("/dashboard");
  if (session.status === "unauthenticated") redirect("/login");
  const t = await getTranslations("auth.twoFactor");
  return (
    <AuthFrame title={t("title")}>
      <TwoFactorForm />
    </AuthFrame>
  );
}
