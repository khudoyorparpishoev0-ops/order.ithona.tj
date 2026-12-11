"use client";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { Select } from "@/components/ui/Select";
import { LOCALES } from "@/lib/nav/types";

const YEAR = 60 * 60 * 24 * 365;

/** P-005: язык и тема. Предпочтение применяется сразу (cookie) и хранится в этом браузере. */
export function ProfilePreferences({ initialTheme }: { initialTheme: "light" | "dark" }) {
  const t = useTranslations();
  const locale = useLocale();
  const router = useRouter();
  const [theme, setTheme] = useState(initialTheme);
  const [note, setNote] = useState<"localOnly" | null>(null);

  // В API identity нет команды сохранения предпочтений: выбор хранится в cookie этого браузера, о чём и сообщаем.
  async function save() {
    setNote("localOnly");
  }

  return (
    <div className="flex flex-col gap-4" data-testid="profile-preferences">
      <Select
        data-testid="profile-language"
        label={t("shell.language")}
        value={locale}
        options={LOCALES.map((l) => ({ value: l, label: t(`lang.${l}`) }))}
        onChange={(e) => {
          document.cookie = `locale=${e.target.value}; Path=/; Max-Age=${YEAR}; SameSite=Lax`;
          void save().then(() => router.refresh());
        }}
      />
      <Select
        data-testid="profile-theme"
        label={t("shell.themeLabel")}
        value={theme}
        options={[{ value: "light", label: t("shell.theme.light") }, { value: "dark", label: t("shell.theme.dark") }]}
        onChange={(e) => {
          const next = e.target.value === "dark" ? "dark" : "light";
          setTheme(next);
          document.documentElement.dataset.theme = next;
          document.cookie = `theme=${next}; Path=/; Max-Age=${YEAR}; SameSite=Lax`;
          void save();
        }}
      />
      {note ? <p role="status" data-testid="profile-note" className="text-sm text-text-secondary">{t(`account.profile.${note}`)}</p> : null}
    </div>
  );
}
