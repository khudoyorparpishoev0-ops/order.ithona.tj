"use client";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Select } from "@/components/ui/Select";
import { LOCALES } from "@/lib/nav/types";

const YEAR = 60 * 60 * 24 * 365;

function setPreferenceCookie(name: string, value: string) {
  // Только предпочтения интерфейса (язык, тема); финансовых данных в cookie нет.
  document.cookie = `${name}=${value}; Path=/; Max-Age=${YEAR}; SameSite=Lax`;
}

export function LanguageSwitcher() {
  const t = useTranslations();
  const locale = useLocale();
  const router = useRouter();
  return (
    <Select
      data-testid="language-switcher"
      label={t("shell.language")}
      labelHidden
      value={locale}
      onChange={(e) => {
        setPreferenceCookie("locale", e.target.value);
        router.refresh();
      }}
      options={LOCALES.map((l) => ({ value: l, label: t(`lang.${l}`) }))}
    />
  );
}

export function ThemeSwitcher({ initial }: { initial: "light" | "dark" }) {
  const t = useTranslations("shell");
  const [theme, setTheme] = useState(initial);
  return (
    <Select
      data-testid="theme-switcher"
      label={t("themeLabel")}
      labelHidden
      value={theme}
      onChange={(e) => {
        const next = e.target.value === "dark" ? "dark" : "light";
        setTheme(next);
        document.documentElement.dataset.theme = next;
        setPreferenceCookie("theme", next);
      }}
      options={[{ value: "light", label: t("theme.light") }, { value: "dark", label: t("theme.dark") }]}
    />
  );
}
