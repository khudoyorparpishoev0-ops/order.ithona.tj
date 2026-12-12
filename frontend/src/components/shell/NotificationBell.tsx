"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api/client";

const REFRESH_MS = 60_000;
const CHANGED = "notifications-changed";

/** Колокольчик: число непрочитанных собственных уведомлений. Счётчик считает сервер и только по доступным строкам. */
export function NotificationBell() {
  const t = useTranslations();
  const pathname = usePathname();
  const [unread, setUnread] = useState<number | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () => {
      apiFetch<{ unread: number }>("/notifications/unread-count").then(
        (d) => { if (alive) setUnread(typeof d.unread === "number" ? d.unread : null); },
        () => { if (alive) setUnread(null); }, // сбой счётчика не мешает работе: колокольчик остаётся ссылкой
      );
    };
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    window.addEventListener(CHANGED, load);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener(CHANGED, load);
    };
  }, [pathname]);

  return (
    <Link href="/notifications" data-testid="bell" data-unread={unread ?? ""} aria-label={unread ? `${t("notif.bell")}. ${t("notif.unreadCount", { count: unread })}` : t("notif.bell")} className="relative flex min-h-touch min-w-touch items-center justify-center rounded-md px-2 text-sm text-text hover:bg-surface-sunken">
      <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" /></svg>
      {unread ? <span data-testid="bell-count" className="num absolute right-0 top-0 rounded-full bg-accent px-1 text-xs font-semibold text-text-on-accent">{unread > 99 ? "99+" : unread}</span> : null}
    </Link>
  );
}
