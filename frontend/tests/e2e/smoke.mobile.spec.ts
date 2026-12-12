import { expect, test } from "@playwright/test";
import { login } from "./helpers";

// Базовая проверка профилей устройств; полную независимую проверку пишет AGENT-05.
test("вход и главная панель без горизонтальной прокрутки", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/dashboard");
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
