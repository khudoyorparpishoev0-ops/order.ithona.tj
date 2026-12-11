import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { TwoFactorForm } from "@/components/auth/TwoFactorForm";
import { pendingPath } from "@/lib/api/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function TwoFactorPage() {
  const session = await currentSession();
  if (session.status === "ok") redirect("/dashboard");
  const pending = pendingPath(session);
  if (pending && pending !== "/login/2fa") redirect(pending);
  const t = await getTranslations("auth.twoFactor");
  return (
    <AuthFrame title={t("title")}>
      <TwoFactorForm />
    </AuthFrame>
  );
}
