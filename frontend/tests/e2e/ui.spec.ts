import { expect, test } from "@playwright/test";
import { login } from "./helpers";

test("переключение языка: ru → en → tg, выбор сохраняется", async ({ page }) => {
  await login(page, "CASHIER");
  await expect(page.locator("html")).toHaveAttribute("lang", "ru");
  await page.getByTestId("language-switcher").selectOption("en");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Cashier dashboard");
  await expect(page.getByTestId("logout")).toHaveText("Sign out");
  await page.getByTestId("language-switcher").selectOption("tg");
  await expect(page.locator("html")).toHaveAttribute("lang", "tg");
  await expect(page.getByTestId("user-role")).toContainText("Хазинадор");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("lang", "tg");
  await expect(page.getByTestId("language-switcher").locator("option")).toHaveCount(3);
});

test("язык переключается и на экране входа", async ({ page }) => {
  await page.goto("/login");
  await page.getByTestId("language-switcher").selectOption("en");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
});

test("переключение темы меняет цвета и сохраняется", async ({ page }) => {
  await login(page, "ACCOUNTANT");
  const htmlBg = () => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  const light = await htmlBg();
  await page.getByTestId("theme-switcher").selectOption("dark");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const dark = await htmlBg();
  expect(dark).not.toBe(light);
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(await htmlBg()).toBe(dark);
});

test("«скрыть суммы» переключается", async ({ page }) => {
  await login(page, "CEO");
  const toggle = page.getByTestId("hide-amounts");
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(toggle).toHaveText("Показать суммы");
});

test.describe("телефон 390px", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("нижняя панель, «Ещё» и отсутствие горизонтальной прокрутки", async ({ page }) => {
    await login(page, "ACCOUNTANT");
    await expect(page.getByTestId("sidebar")).toBeHidden();
    const bottom = page.getByTestId("bottom-nav");
    await expect(bottom).toBeVisible();
    await expect(bottom.getByRole("link")).toHaveCount(4);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    await page.getByTestId("more").click();
    const drawer = page.getByTestId("drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer.getByRole("link")).toHaveCount(9);
    await drawer.getByRole("link", { name: "Мой подотчёт" }).click();
    await expect(page).toHaveURL(/\/accountable\/me$/);
    await expect(drawer).toBeHidden();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Мой подотчёт");

    await page.getByTestId("more").click();
    await page.getByTestId("drawer").getByTestId("language-switcher").selectOption("en");
    await expect(page.locator("html")).toHaveAttribute("lang", "en");
  });

  test("вход помещается в экран телефона", async ({ page }) => {
    await page.goto("/login");
    await expect(page.getByRole("button", { name: "Войти" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
});
