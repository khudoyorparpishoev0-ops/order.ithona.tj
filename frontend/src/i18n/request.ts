import { cookies } from "next/headers";
import { getRequestConfig } from "next-intl/server";
import { DEFAULT_LOCALE, isLocale } from "@/lib/nav/types";

export const LOCALE_COOKIE = "locale";

// Язык не входит в адрес: он хранится в cookie (и в профиле на сервере),
// поэтому ссылка из уведомления открывается на языке получателя.
export default getRequestConfig(async () => {
  const jar = await cookies();
  const raw = jar.get(LOCALE_COOKIE)?.value;
  const locale = isLocale(raw) ? raw : DEFAULT_LOCALE;
  const messages = (await import(`../../messages/${locale}.json`)).default;
  return { locale, messages, timeZone: "Asia/Dushanbe" };
});
