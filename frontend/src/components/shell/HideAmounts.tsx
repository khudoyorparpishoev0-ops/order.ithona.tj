"use client";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

const Ctx = createContext<{ hidden: boolean; toggle: () => void }>({ hidden: false, toggle: () => {} });

/** «Скрыть суммы» — состояние только в памяти вкладки: в хранилище браузера ничего не пишется. */
export function HideAmountsProvider({ children }: { children: ReactNode }) {
  const [hidden, setHidden] = useState(false);
  const value = useMemo(() => ({ hidden, toggle: () => setHidden((h) => !h) }), [hidden]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useHideAmounts() {
  return useContext(Ctx);
}

export function HideAmountsToggle() {
  const t = useTranslations("shell");
  const { hidden, toggle } = useHideAmounts();
  return (
    <button type="button" data-testid="hide-amounts" aria-pressed={hidden} onClick={toggle} className="h-control min-w-touch rounded-md border border-border-strong bg-surface px-3 text-sm text-text hover:bg-surface-sunken">
      {hidden ? t("showAmounts") : t("hideAmounts")}
    </button>
  );
}
