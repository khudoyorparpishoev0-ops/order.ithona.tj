import type { ReactNode } from "react";
import { getTranslations } from "next-intl/server";
import { Card } from "@/components/ui/Card";
import { LanguageSwitcher, ThemeSwitcher } from "@/components/shell/Switchers";
import { currentTheme } from "@/lib/session";

export async function AuthFrame({ title, children }: { title: string; children: ReactNode }) {
  const t = await getTranslations("app");
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-[26rem] flex-col justify-center gap-4 p-4">
      <div>
        <p className="text-xl font-semibold text-text">{t("name")}</p>
        <p className="text-sm text-text-secondary">{t("tagline")}</p>
      </div>
      <Card>
        <h1 className="mb-4 text-lg font-semibold text-text">{title}</h1>
        {children}
      </Card>
      <div className="flex gap-2">
        <LanguageSwitcher />
        <ThemeSwitcher initial={await currentTheme()} />
      </div>
    </main>
  );
}
