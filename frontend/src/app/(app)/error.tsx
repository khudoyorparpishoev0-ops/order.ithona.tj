"use client";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/Button";
import { ErrorState } from "@/components/ui/States";

export default function AppError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const t = useTranslations("states.error");
  return <ErrorState title={t("title")} requestId={error.digest ?? null} action={<Button variant="secondary" onClick={reset}>{t("retry")}</Button>} />;
}
