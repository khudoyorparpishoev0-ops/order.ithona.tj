"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { useState, type ReactNode } from "react";
import { apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { HideAmountsProvider, HideAmountsToggle } from "./HideAmounts";
import { NotificationBell } from "./NotificationBell";
import { LanguageSwitcher, ThemeSwitcher } from "./Switchers";

export interface ShellMenuItem { id: string; href: string; label: string }

export interface AppShellProps {
  /** Меню уже отфильтровано сервером по роли: названия чужих разделов в браузер не передаются. */
  menu: readonly ShellMenuItem[];
  userName: string;
  roleLabel: string;
  companyName: string;
  theme: "light" | "dark";
  children: ReactNode;
}

const MOBILE_MAIN = 4;

function isActive(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function AppShell({ menu, userName, roleLabel, companyName, theme, children }: AppShellProps) {
  const t = useTranslations();
  const pathname = usePathname();
  const [drawer, setDrawer] = useState(false);
  const [leaving, setLeaving] = useState(false);

  async function logout() {
    setLeaving(true);
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      // Сессия могла уже истечь — в любом случае уходим на экран входа.
    }
    window.location.assign("/login");
  }

  const link = (item: ShellMenuItem, onClick?: () => void) => (
    <Link
      key={item.id}
      href={item.href}
      onClick={onClick}
      aria-current={isActive(pathname, item.href) ? "page" : undefined}
      className={`flex min-h-touch items-center rounded-md px-3 text-sm ${isActive(pathname, item.href) ? "bg-accent-subtle font-semibold text-accent" : "text-text hover:bg-surface-sunken"}`}
    >
      {item.label}
    </Link>
  );

  const controls = (
    <div className="flex flex-wrap items-center gap-2">
      <LanguageSwitcher />
      <ThemeSwitcher initial={theme} />
      <HideAmountsToggle />
      <Button variant="secondary" data-testid="logout" busy={leaving} onClick={logout}>{t("auth.logout")}</Button>
    </div>
  );

  return (
    <HideAmountsProvider>
      <a href="#content" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-toast focus:rounded-md focus:bg-surface focus:p-2">{t("shell.skipToContent")}</a>
      <div className="flex min-h-dvh">
        <nav data-testid="sidebar" aria-label={t("shell.menu")} className="hidden w-sidebar shrink-0 flex-col gap-1 border-r border-border bg-surface p-3 lg:flex">
          <p className="px-3 py-2 text-lg font-semibold text-text">{t("app.name")}</p>
          {menu.map((m) => link(m))}
        </nav>
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center justify-between gap-3 border-b border-border bg-surface px-4 py-2">
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold text-text">{companyName || t("app.name")}</p>
              <p data-testid="user-role" className="truncate text-xs text-text-secondary">{userName} · {roleLabel}</p>
              <Link data-testid="profile-link" href="/profile" className="text-xs text-accent underline">{t("shell.profile")}</Link>
            </div>
            <div className="flex items-center gap-2">
              <NotificationBell />
              <div className="hidden md:block">{controls}</div>
            </div>
          </header>
          <main id="content" className="mx-auto w-full max-w-content flex-1 p-4 pb-12 md:p-6 lg:pb-6">{children}</main>
        </div>
      </div>

      <nav data-testid="bottom-nav" aria-label={t("shell.menu")} className="fixed inset-x-0 bottom-0 z-nav flex border-t border-border bg-surface lg:hidden">
        {menu.slice(0, MOBILE_MAIN).map((m) => (
          <Link key={m.id} href={m.href} aria-current={isActive(pathname, m.href) ? "page" : undefined} className={`flex min-h-touch min-w-0 flex-1 items-center justify-center px-1 text-center text-xs ${isActive(pathname, m.href) ? "font-semibold text-accent" : "text-text"}`}>
            <span className="truncate">{m.label}</span>
          </Link>
        ))}
        <button type="button" data-testid="more" aria-expanded={drawer} onClick={() => setDrawer(true)} className="flex min-h-touch min-w-touch flex-1 items-center justify-center text-xs text-text">{t("shell.more")}</button>
      </nav>

      {drawer ? (
        <div className="fixed inset-0 z-dialog lg:hidden">
          <button type="button" aria-label={t("shell.close")} className="absolute inset-0 bg-overlay" onClick={() => setDrawer(false)} />
          <div role="dialog" aria-modal="true" aria-label={t("shell.menu")} data-testid="drawer" className="absolute inset-x-0 bottom-0 flex max-h-[85dvh] flex-col gap-1 overflow-y-auto rounded-t-lg bg-surface p-4 shadow-lg">
            <div className="mb-2 flex items-center justify-between">
              <p className="text-lg font-semibold text-text">{t("shell.menu")}</p>
              <Button variant="ghost" onClick={() => setDrawer(false)}>{t("shell.close")}</Button>
            </div>
            {menu.map((m) => link(m, () => setDrawer(false)))}
            <div className="mt-3 border-t border-border pt-3">{controls}</div>
          </div>
        </div>
      ) : null}
    </HideAmountsProvider>
  );
}
