import "server-only";
import { cache } from "react";
import { cookies } from "next/headers";
import { getMe } from "@/lib/api/server";

/** Один запрос профиля на серверный рендер: и оболочка, и страница проверяют одну и ту же сессию. */
export const currentSession = cache(getMe);

export async function currentTheme(): Promise<"light" | "dark"> {
  const jar = await cookies();
  return jar.get("theme")?.value === "dark" ? "dark" : "light";
}
