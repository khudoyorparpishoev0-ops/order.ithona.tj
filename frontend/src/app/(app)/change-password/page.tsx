import { notFound } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { ChangePasswordForm } from "@/components/account/ChangePasswordForm";
import { Card } from "@/components/ui/Card";
import { currentSession } from "@/lib/session";

export const dynamic = "force-dynamic";

// P-004.
export default async function ChangePasswordPage() {
  const session = await currentSession();
  if (session.status !== "ok") notFound();
  const t = await getTranslations("account.password");
  return (
    <div className="flex max-w-[28rem] flex-col gap-4">
      <h1 className="text-2xl font-semibold text-text">{t("title")}</h1>
      <Card>
        <ChangePasswordForm />
      </Card>
    </div>
  );
}
