import { expect, test } from "@playwright/test";
import { login } from "./helpers";

// M-071, решение директора №82: при открытой дебиторке распределение выбирает директор, без автоматики.
test("поступление при открытой дебиторке: без выбора директора не отправляется, сумма частей = поступлению", async ({ page }) => {
  await login(page, "CEO");
  expect((await page.request.get("/api/v1/_mock/seed-treasury")).status()).toBe(200);
  await page.goto("/receipts");
  const form = page.getByTestId("receipt-form");
  await form.getByLabel("Договор").selectOption("30000000-0000-4000-8000-000000000001");
  await expect(form.getByTestId("receipt-allocation")).toBeVisible();
  await expect(form.getByTestId("allocation-open-debt")).toContainText("30 000");
  await form.getByLabel("Счёт зачисления").selectOption({ index: 1 });
  await form.getByLabel("Сумма").fill("10000");
  const posted: unknown[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/customer-receipts")) posted.push(r.postDataJSON()); });
  await form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  await expect(form.getByText("Заполните поле.").first()).toBeVisible();
  expect(posted).toHaveLength(0);

  await form.getByLabel("Как зачесть поступление").selectOption("SPLIT");
  await form.getByLabel("В погашение задолженности").fill("10000");
  await form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  await expect(form.getByText("Часть в погашение должна быть больше нуля и меньше суммы поступления").first()).toBeVisible();
  await form.getByLabel("В погашение задолженности").fill("40000");
  await form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  await expect(form.getByText("Часть в погашение должна быть больше нуля и меньше суммы поступления").first()).toBeVisible();
  expect(posted).toHaveLength(0);

  await form.getByLabel("Как зачесть поступление").selectOption("ADVANCE");
  await form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  await expect(page.locator('[data-testid="receipt-row"][data-amount="10000.00"]').first()).toBeVisible();
  expect(posted).toHaveLength(1);
  expect(posted[0]).toMatchObject({ amount: "10000.00", allocation: { to_receivable: "0.00", to_advance: "10000.00" } });
});
