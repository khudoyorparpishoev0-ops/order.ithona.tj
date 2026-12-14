import { expect, test } from "@playwright/test";
import { login, type RoleName } from "./helpers";

// STAGE 3 §41: адаптивность на ширинах 360…1920 px (Chromium; это не проверка Safari и не реальные устройства —
// см. docs/MOBILE_DEVICE_ACCEPTANCE.md). Проверяется: нет горизонтальной прокрутки страницы, заголовок виден,
// навигация доступна (боковая панель или кнопка меню).
const WIDTHS = [360, 390, 430, 768, 1024, 1280, 1440, 1920];
const PAGES: Array<[RoleName, string]> = [
  ["CEO", "/dashboard"],
  ["CEO", "/requests"],
  ["CASHIER", "/dashboard"],
  ["ACCOUNTANT", "/requests"],
  ["REQUESTER", "/dashboard"],
];

for (const width of WIDTHS) {
  test(`ширина ${width}px: страницы ролей без горизонтальной прокрутки`, async ({ page }) => {
    await page.setViewportSize({ width, height: width < 768 ? 800 : 900 });
    for (const [role, path] of PAGES) {
      await page.context().clearCookies();
      await login(page, role);
      await page.goto(path);
      await expect(page.locator("h1").first()).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, `${role} ${path} @${width}`).toBeLessThanOrEqual(0);
      const nav = page.getByRole("navigation").first();
      const menu = page.getByRole("button", { name: /меню/i }).first();
      const navigable = (await nav.isVisible().catch(() => false)) || (await menu.isVisible().catch(() => false));
      expect(navigable, `навигация доступна: ${role} ${path} @${width}`).toBe(true);
    }
  });
}
