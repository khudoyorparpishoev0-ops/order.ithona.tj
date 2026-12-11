import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { AuthFrame } from "@/components/auth/AuthFrame";
import { RecoveryCodeForm } from "@/components/auth/RecoveryCodeForm";
import { pendingPath } from "@/lib/api/server";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function RecoveryPage() {
  const session = await currentSession();
  if (session.status === "ok") redirect("/dashboard");
  if (session.status !== "two_factor_required" || !session.enrolled) redirect(pendingPath(session) ?? "/login");
  const t = await getTranslations("auth.recovery");
  return (
    <AuthFrame title={t("title")}>
      <RecoveryCodeForm />
    </AuthFrame>
  );
}
