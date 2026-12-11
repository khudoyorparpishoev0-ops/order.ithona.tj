import { expect, type Page } from "@playwright/test";

export const USERS = {
  CEO: "ceo",
  CASHIER: "cashier",
  ACCOUNTANT: "accountant",
  CHIEF_ENGINEER: "engineer",
  REQUESTER: "requester",
} as const;
export type RoleName = keyof typeof USERS;

// Вымышленные учётные данные mock-сервера (mock/server.mjs).
const PASSWORD = "demo-password";
const OTP = "123456";

export async function login(page: Page, role: RoleName) {
  await page.goto("/login");
  await page.getByLabel("Логин").fill(USERS[role]);
  await page.getByLabel("Пароль").fill(PASSWORD);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page).toHaveURL(/\/login\/2fa$/);
  await page.getByLabel("Код").fill(OTP);
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
}
