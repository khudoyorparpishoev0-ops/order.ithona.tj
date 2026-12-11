import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getMessages } from "next-intl/server";
import { currentTheme } from "@/lib/session";
import "@/styles/globals.css";

export const metadata: Metadata = { title: "IT-HONA FINANCE", robots: { index: false, follow: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default async function RootLayout({ children }: { children: ReactNode }) {
  const [locale, messages, theme] = await Promise.all([getLocale(), getMessages(), currentTheme()]);
  return (
    <html lang={locale} data-theme={theme}>
      <body>
        <NextIntlClientProvider locale={locale} messages={messages} timeZone="Asia/Dushanbe">
          {children}
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
