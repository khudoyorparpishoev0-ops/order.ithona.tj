"use client";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/Button";
import { ErrorState } from "@/components/ui/States";

// Текст исключения пользователю не показывается: в нём могут оказаться внутренние сведения.
export default function ErrorPage({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const t = useTranslations("states.error");
  return (
    <main className="mx-auto max-w-content p-6">
      <ErrorState title={t("title")} requestId={error.digest ?? null} action={<Button variant="secondary" onClick={reset}>{t("retry")}</Button>} />
    </main>
  );
}
