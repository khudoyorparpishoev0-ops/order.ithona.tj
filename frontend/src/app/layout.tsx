import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getMessages } from "next-intl/server";
import { messagesForRole } from "@/lib/nav/messages";
import { currentSession, currentTheme } from "@/lib/session";
import "@/styles/globals.css";

export const metadata: Metadata = { title: "IT-HONA FINANCE", robots: { index: false, follow: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

// Concept A подключается только флагом окружения при запуске (по умолчанию выключен): неутверждённый дизайн
// не заменяет действующий интерфейс (STAGE 3 §38). Значение читается на сервере, в сборку не вшивается.
function uiConcept(): string | undefined {
  return process.env.UI_CONCEPT === "a" ? "a" : undefined;
}

export default async function RootLayout({ children }: { children: ReactNode }) {
  const [locale, all, theme, session] = await Promise.all([getLocale(), getMessages(), currentTheme(), currentSession()]);
  // В браузер уходит только словарь разделов, существующих для роли пользователя.
  const messages = messagesForRole(all, session.status === "ok" ? session.me.role : null);
  return (
    <html lang={locale} data-theme={theme} data-ui-concept={uiConcept()}>
      <body>
        <NextIntlClientProvider locale={locale} messages={messages} timeZone="Asia/Dushanbe">
          {children}
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
