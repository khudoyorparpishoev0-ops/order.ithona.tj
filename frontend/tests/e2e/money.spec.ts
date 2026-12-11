import { expect, test, type Page } from "@playwright/test";
import { login } from "./helpers";

// Данные казначейства mock-сервер создаёт для сессии теста (mock/server.mjs: /_mock/seed-treasury).
async function seed(page: Page) {
  expect((await page.request.get("/api/v1/_mock/seed-treasury")).status()).toBe(200);
}
const CEO_ONLY = /Домашняя касса|Деньги у генерального директора|У директора TJS|Дом TJS|HOME_CASH|CEO_ON_HAND|Сводка по валютам|Резервы/;

test("директор: все счета с остатками, сводка, журнал операций счёта", async ({ page }) => {
  await login(page, "CEO");
  await seed(page);
  await page.goto("/money");
  await expect(page.getByTestId("account-У директора TJS")).toContainText("Конфиденциально");
  await expect(page.getByTestId("balance-Дом TJS")).toHaveText(/20\s000,00\sTJS/);
  await expect(page.getByTestId("fund-TJS-total")).toHaveText(/26\s000,00\sTJS/);
  await page.getByTestId("journal-Офисная касса TJS").click();
  await expect(page.getByTestId("account-journal")).toContainText("TRANSFER_RECEIVE");
  await expect(page.getByTestId("account-journal")).toContainText(/1\s000,00\sTJS/);
  await page.goto("/money/home-cash");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Домашняя касса");
  await expect(page.getByTestId("account-Дом TJS")).toBeVisible();
  await expect(page.getByTestId("account-Офисная касса TJS")).toHaveCount(0);
});

test("директор: передача в офисную кассу — создана → отправлена, деньги в пути; мгновенная передача между своими счетами", async ({ page }) => {
  await login(page, "CEO");
  await seed(page);
  await page.goto("/transfers");
  const form = page.getByTestId("transfer-create-form");
  await form.getByRole("button", { name: "Создать передачу" }).click();
  await expect(form.getByText("Выберите счёт.").first()).toBeVisible(); // пустая форма на сервер не уходит
  await form.getByLabel("Счёт-источник").selectOption({ label: "Дом TJS · TJS" });
  await form.getByLabel("Получатель").selectOption({ label: "Офисная касса TJS · TJS" });
  await form.getByLabel("Сумма").fill("1 500,50");
  await form.getByLabel("Назначение").fill("Пополнение кассы");
  await form.getByRole("button", { name: "Создать передачу" }).click();
  await expect(page.getByTestId("status-ПД-0001").getByTestId("transfer-status")).toHaveAttribute("data-status", "CREATED");
  await page.getByTestId("send-ПД-0001").click();
  await expect(page.getByTestId("status-ПД-0001").getByTestId("transfer-status")).toHaveAttribute("data-status", "AWAITING_CONFIRMATION");
  // Получатель — кассир: директору кнопка подтверждения не показывается.
  await expect(page.getByTestId("confirm-ПД-0001")).toHaveCount(0);
  await page.goto("/money/in-transit");
  await expect(page.getByTestId("fund-TJS-inTransit")).toHaveText(/1\s500,50\sTJS/);
  await expect(page.getByRole("link", { name: "ПД-0001" })).toBeVisible();

  await page.goto("/transfers");
  const again = page.getByTestId("transfer-create-form");
  await again.getByLabel("Способ передачи").selectOption("instant");
  await again.getByLabel("Счёт-источник").selectOption({ label: "У директора TJS · TJS" });
  await again.getByLabel("Получатель").selectOption({ label: "Дом TJS · TJS" });
  await again.getByLabel("Сумма").fill("2000");
  await again.getByRole("button", { name: "Передать" }).click();
  await expect(page.getByTestId("status-ПД-0002").getByTestId("transfer-status")).toHaveAttribute("data-status", "RECEIVED");
  await page.goto("/money/ceo-cash");
  await expect(page.getByTestId("balance-У директора TJS")).toHaveText(/3\s000,00\sTJS/);
});

test("кассир: только своя касса; входящая передача от «Генерального директора» — подтверждение и расхождение", async ({ page }) => {
  await login(page, "CASHIER");
  await seed(page);
  await page.goto("/money/office-cash");
  await expect(page.getByTestId("balance-Офисная касса TJS")).toHaveText(/1\s000,00\sTJS/);
  expect(await page.content()).not.toMatch(CEO_ONLY);
  await page.goto("/transfers");
  const row = page.getByRole("row").filter({ hasText: "ПД-0001" });
  await expect(row).toContainText("Генеральный директор");
  await expect(page.getByTestId("transfer-recipient")).toContainText("Генеральный директор");
  expect(await page.content()).not.toMatch(CEO_ONLY);
  // Расхождение: сумма не меньше отправленной не принимается ещё в форме.
  await page.getByTestId("discrepancy-ПД-0001").click();
  const panel = page.getByTestId("receive-panel");
  await panel.getByLabel("Фактически получено").fill("700");
  await panel.getByRole("button", { name: "Сообщить о расхождении" }).click();
  await expect(panel.getByText("Сумма должна быть меньше отправленной.")).toBeVisible();
  await panel.getByRole("button", { name: "Закрыть" }).click();
  await page.getByTestId("confirm-ПД-0001").click();
  await page.getByTestId("receive-panel").getByRole("button", { name: "Подтвердить получение" }).click();
  await expect(page.getByTestId("status-ПД-0001").getByTestId("transfer-status")).toHaveAttribute("data-status", "RECEIVED");
  await page.goto("/money/office-cash");
  await expect(page.getByTestId("balance-Офисная касса TJS")).toHaveText(/1\s700,00\sTJS/);
});

test("кассир: сверка кассы — расхождение требует объяснения и не меняет остаток; совпадение фиксируется", async ({ page }) => {
  await login(page, "CASHIER");
  await seed(page);
  await page.goto("/reconciliation");
  await page.getByTestId("recon-preview").click();
  await expect(page.getByTestId("recon-calculated")).toHaveText(/1\s000,00\sTJS/);
  const form = page.getByTestId("recon-form");
  await form.getByLabel("Фактический остаток").fill("990,50");
  await expect(page.getByTestId("recon-difference")).toHaveText(/−9,50\sTJS/);
  await form.getByRole("button", { name: "Зафиксировать сверку" }).click();
  await expect(form.getByText("При расхождении нужно объяснение.")).toBeVisible();
  await form.getByLabel("Объяснение расхождения").fill("Пересчёт завтра утром");
  await form.getByRole("button", { name: "Зафиксировать сверку" }).click();
  await expect(page.getByTestId("recon-result").getByTestId("recon-status")).toHaveAttribute("data-status", "DISCREPANCY");
  await page.goto("/money/office-cash");
  await expect(page.getByTestId("balance-Офисная касса TJS")).toHaveText(/1\s000,00\sTJS/);
  await page.goto("/reconciliation/history");
  await expect(page.getByRole("row").filter({ hasText: "Пересчёт завтра утром" })).toContainText(/−9,50\sTJS/);
});

for (const role of ["CHIEF_ENGINEER", "REQUESTER"] as const) {
  test(`${role}: денежных разделов не существует, названий в ответах нет`, async ({ page }) => {
    await login(page, role);
    for (const path of ["/money", "/money/office-cash", "/transfers", "/reconciliation", "/fx", "/reservations", "/money/accounts"]) {
      const res = await page.request.get(path);
      expect(res.status(), path).toBe(404);
      expect(await res.text(), path).not.toMatch(/Передачи денег|Сверка кассы|Обмен валют|Офисная касса|Деньги компании|Резервы/);
    }
  });
}
