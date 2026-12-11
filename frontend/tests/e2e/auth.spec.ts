import { expect, test } from "@playwright/test";
import { login } from "./helpers";

test("без сессии любой адрес ведёт на вход", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/money/home-cash");
  await expect(page).toHaveURL(/\/login$/);
});

test("неверный пароль: общее сообщение, без входа", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Электронная почта").fill("ceo@demo.test");
  await page.getByLabel("Пароль").fill("wrong");
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByTestId("form-error")).toHaveText("Неверный адрес или пароль.");
  await expect(page).toHaveURL(/\/login$/);
});

test("пустые поля не отправляются", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByText("Заполните поле.")).toHaveCount(2);
});

test("после пароля без второго фактора приложение недоступно", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Электронная почта").fill("ceo@demo.test");
  await page.getByLabel("Пароль").fill("demo-password");
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/login\/2fa$/);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login\/2fa$/);
  await page.getByLabel("Код").fill("000000");
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page.getByTestId("form-error")).toHaveText("Неверный или просроченный код.");
});

test("вход с 2FA и выход", async ({ page }) => {
  await login(page, "CEO");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Панель директора");
  await expect(page.getByTestId("user-role")).toContainText("Генеральный директор");
  await page.getByTestId("logout").click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login$/);
});
