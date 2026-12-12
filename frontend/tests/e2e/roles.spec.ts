import { expect, test } from "@playwright/test";
import { login, type RoleName } from "./helpers";

const MENUS: Record<RoleName, { first: string; count: number; heading: string }> = {
  CEO: { first: "Панель директора", count: 27, heading: "Панель директора" },
  CASHIER: { first: "Панель кассира", count: 7, heading: "Панель кассира" },
  ACCOUNTANT: { first: "Панель бухгалтера", count: 8, heading: "Панель бухгалтера" },
  CHIEF_ENGINEER: { first: "Панель главного инженера", count: 2, heading: "Панель главного инженера" },
  REQUESTER: { first: "Мои заявки", count: 2, heading: "Мои заявки" },
};
const SECRET = /home-cash|ceo-cash|Домашняя касса|Деньги у генерального директора/;
// На странице отказа сам набранный адрес присутствует (его ввёл пользователь) — проверяются названия разделов.
const SECRET_TITLES = /Домашняя касса|Деньги у генерального директора|Home cash|Cash held by/i;

for (const role of Object.keys(MENUS) as RoleName[]) {
  test(`${role}: меню роли и переход по каждому пункту`, async ({ page }) => {
    await login(page, role);
    const expected = MENUS[role];
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(expected.heading);
    const links = page.getByTestId("sidebar").getByRole("link");
    await expect(links).toHaveCount(expected.count);
    await expect(links.first()).toHaveText(expected.first);
    const hrefs = await links.evaluateAll((els) => els.map((el) => el.getAttribute("href") ?? ""));
    for (const href of hrefs) {
      await page.goto(href);
      await expect(page.getByTestId("module-page"), href).toBeVisible();
      // Рабочий экран либо заглушка модуля; ошибки загрузки быть не должно.
      await expect(page.getByText("Не удалось загрузить данные"), href).toHaveCount(0);
    }
  });
}

for (const role of ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"] as RoleName[]) {
  test(`${role}: закрытые разделы недоступны по прямой ссылке и не упоминаются в ответе`, async ({ page }) => {
    await login(page, role);
    expect(await page.content()).not.toMatch(SECRET);
    for (const path of ["/money/home-cash", "/money/ceo-cash", "/money", "/ledger", "/settings/users", "/receipts"]) {
      await page.goto(path);
      await expect(page.getByTestId("not-found"), path).toBeVisible();
      await expect(page.getByTestId("module-page")).toHaveCount(0);
      expect(await page.content(), path).not.toMatch(SECRET_TITLES);
    }
  });
}

test("закрытый раздел и несуществующий адрес выглядят одинаково", async ({ page }) => {
  await login(page, "CASHIER");
  await page.goto("/money/home-cash");
  const forbidden = await page.locator("main").innerText();
  await page.goto("/no-such-page");
  const missing = await page.locator("main").innerText();
  expect(forbidden).toBe(missing);
});

test("директор открывает домашнюю кассу и счёт 1005; страницы будущих волн не существуют", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/money/home-cash");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Домашняя касса");
  await page.goto("/money/ceo-cash");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Деньги у генерального директора");
  await page.goto("/payroll");
  await expect(page.getByTestId("not-found")).toBeVisible();
});

test("справочники по ролям: поставщики — директор и бухгалтер; проекты, заказчики, пользователи — только директор", async ({ page }) => {
  await login(page, "ACCOUNTANT");
  expect((await page.request.get("/suppliers")).status()).toBe(200);
  for (const closed of ["/projects", "/projects/new", "/customers", "/budgets", "/settings/users"]) expect((await page.request.get(closed)).status(), closed).toBe(404);
  await page.goto("/suppliers");
  await expect(page.getByTestId("suppliers-screen")).toBeVisible();
  await page.context().clearCookies();
  await login(page, "CASHIER");
  for (const closed of ["/suppliers", "/projects", "/customers", "/settings/users"]) expect((await page.request.get(closed)).status(), closed).toBe(404);
  await page.context().clearCookies();
  await login(page, "CEO");
  await page.goto("/settings/users");
  await expect(page.getByTestId("user-cashier@demo.test")).toBeVisible();
  // Учётная запись директора через интерфейс не изменяется.
  await expect(page.getByTestId("toggle-ceo@demo.test")).toHaveCount(0);
  await expect(page.getByTestId("toggle-cashier@demo.test")).toBeVisible();
});
