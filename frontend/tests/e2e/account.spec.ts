import { expect, test } from "@playwright/test";
import { login } from "./helpers";

const PASSWORD = "demo-password";

test("клиент сам получает CSRF-токен перед входом", async ({ page }) => {
  await page.goto("/login");
  expect((await page.context().cookies()).some((c) => c.name === "csrftoken")).toBe(false);
  await page.getByLabel("Электронная почта").fill("ceo@demo.test");
  await page.getByLabel("Пароль").fill(PASSWORD);
  const csrf = page.waitForRequest((r) => r.url().endsWith("/api/v1/auth/csrf") && r.method() === "GET");
  await page.getByRole("button", { name: "Войти" }).click();
  await csrf;
  await expect(page).toHaveURL(/\/login\/2fa$/);
});

test("вход по резервному коду; код одноразовый по формату проверки", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Электронная почта").fill("cashier@demo.test");
  await page.getByLabel("Пароль").fill(PASSWORD);
  await page.getByRole("button", { name: "Войти" }).click();
  await page.getByRole("link", { name: "Войти по резервному коду" }).click();
  await expect(page).toHaveURL(/\/login\/2fa\/recovery$/);
  await page.getByLabel("Резервный код").fill("wrong-code-000");
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page.getByTestId("form-error")).toHaveText("Неверный или уже использованный код.");
  await page.getByLabel("Резервный код").fill("demo-recovery-0001");
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
});

test("первый вход: привязка 2FA, резервные коды показываются и требуют подтверждения", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Электронная почта").fill("new@demo.test");
  await page.getByLabel("Пароль").fill(PASSWORD);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/setup-2fa$/);
  await expect(page.getByRole("img", { name: "QR-код для приложения-аутентификатора" })).toBeVisible();
  await expect(page.getByTestId("setup-secret")).toHaveText("JBSWY3DPEHPK3PXP");
  await page.getByLabel("Код").fill("000000");
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page.getByTestId("form-error")).toBeVisible();
  await page.getByLabel("Код").fill("123456");
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page.getByTestId("recovery-codes").locator("li")).toHaveCount(4);
  const next = page.getByRole("button", { name: "Продолжить" });
  await expect(next).toBeDisabled();
  await page.getByLabel("Я сохранил резервные коды").check();
  await next.click();
  await expect(page).toHaveURL(/\/dashboard$/);
});

test("смена пароля: локальная проверка, ошибка поля с сервера, успех", async ({ page }) => {
  await login(page, "ACCOUNTANT");
  await page.goto("/change-password");
  await page.getByLabel("Текущий пароль").fill("wrong");
  await page.getByLabel("Новый пароль", { exact: true }).fill("short");
  await page.getByLabel("Новый пароль ещё раз").fill("other");
  await page.getByRole("button", { name: "Сменить пароль" }).click();
  await expect(page.getByText("Пароль короче 12 символов.")).toBeVisible();
  await expect(page.getByText("Пароли не совпадают.")).toBeVisible();
  await page.getByLabel("Новый пароль", { exact: true }).fill("new-long-password-1");
  await page.getByLabel("Новый пароль ещё раз").fill("new-long-password-1");
  await page.getByRole("button", { name: "Сменить пароль" }).click();
  await expect(page.getByTestId("form-error")).toContainText("Неверный текущий пароль");
  await page.getByLabel("Текущий пароль").fill(PASSWORD);
  await page.getByRole("button", { name: "Сменить пароль" }).click();
  await expect(page.getByTestId("form-success")).toHaveText("Пароль изменён.");
});

test("профиль: язык и тема", async ({ page }) => {
  await login(page, "REQUESTER");
  await page.getByTestId("profile-link").click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Профиль");
  await expect(page.getByTestId("profile-name")).toHaveText("Демо Заявитель");
  await page.getByTestId("profile-theme").selectOption("dark");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByTestId("profile-language").selectOption("tg");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Профил");
  await page.getByTestId("profile-language").selectOption("en");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Profile");
});

test("сессии: чужая сессия завершается, текущая — без кнопки", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/profile/security");
  const list = page.getByTestId("data-list");
  await expect(list.getByRole("row")).toHaveCount(3);
  await expect(page.getByTestId("revoke-s-1")).toHaveCount(0);
  await page.getByTestId("revoke-s-2").click();
  await expect(list.getByRole("row")).toHaveCount(2);
});

test("step-up: чувствительная команда требует свежий код 2FA, затем запрос повторяется", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/profile/security");
  await page.getByRole("button", { name: "Выпустить новые резервные коды" }).click();
  const dialog = page.getByTestId("step-up-dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Код").fill("111111");
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page.getByTestId("step-up-error")).toBeVisible();
  await dialog.getByLabel("Код").fill("123456");
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByTestId("recovery-codes").locator("li")).toHaveCount(2);
});

test("step-up: отмена не выполняет команду и показывает причину", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/profile/security");
  await page.getByRole("button", { name: "Выпустить новые резервные коды" }).click();
  await page.getByTestId("step-up-dialog").getByRole("button", { name: "Отмена" }).click();
  await expect(page.getByTestId("recovery-regenerate").getByRole("alert")).toHaveText("Действие не выполнено: нужен код подтверждения.");
  await expect(page.getByTestId("recovery-codes")).toHaveCount(0);
});

test("временный пароль: сначала смена пароля, затем привязка 2FA; приложение до этого закрыто", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Электронная почта").fill("temp@demo.test");
  await page.getByLabel("Пароль").fill(PASSWORD);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/login\/change-password$/);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login\/change-password$/);
  await page.getByLabel("Текущий пароль").fill(PASSWORD);
  await page.getByLabel("Новый пароль", { exact: true }).fill("new-long-password-1");
  await page.getByLabel("Новый пароль ещё раз").fill("new-long-password-1");
  await page.getByRole("button", { name: "Сменить пароль" }).click();
  await expect(page).toHaveURL(/\/setup-2fa$/);
});

test("закрытый и несуществующий адрес отвечают одинаково: HTTP 404", async ({ page }) => {
  await login(page, "CASHIER");
  const closed = await page.request.get("/money/home-cash");
  const missing = await page.request.get("/no-such-page-xyz");
  const open = await page.request.get("/dashboard");
  expect(open.status()).toBe(200);
  expect(closed.status()).toBe(404);
  expect(missing.status()).toBe(404);
  const strip = (html: string) => html.replace(/no-such-page-xyz|money\/home-cash|money%2Fhome-cash/g, "PATH").length;
  expect(Math.abs(strip(await closed.text()) - strip(await missing.text()))).toBeLessThan(200);
});
