import { expect, test, type Page } from "@playwright/test";
import { login } from "./helpers";

const stamp = () => `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;

async function createRequest(page: Page, purpose: string, amount: string) {
  await page.goto("/requests/new");
  await page.getByLabel("Назначение").fill(purpose);
  await page.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await page.getByLabel("Запрошено").fill(amount);
  await page.getByLabel("Сразу отправить генеральному директору").check();
  await page.getByRole("button", { name: "Сохранить и отправить директору" }).click();
  await expect(page.getByTestId("request-card")).toBeVisible();
  return new URL(page.url()).pathname;
}

test("возвращённую заявку исправляет её автор; отправленную изменить нельзя; кассиру экран правки не существует", async ({ browser }) => {
  const requester = await (await browser.newContext()).newPage();
  await login(requester, "REQUESTER");
  const path = await createRequest(requester, `Бумага ${stamp()}`, "300");
  await expect(requester.getByTestId("cmd-edit")).toHaveCount(0);
  const ceo = await (await browser.newContext()).newPage();
  await login(ceo, "CEO");
  await ceo.goto(path);
  await expect(ceo.getByTestId("cmd-edit")).toHaveCount(0);
  await ceo.getByTestId("return-form").getByLabel("Комментарий").fill("Уточните количество");
  await ceo.getByTestId("return-form").getByRole("button").click();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-approval", "RETURNED");
  await requester.goto(path);
  await expect(requester.getByTestId("return-note")).toContainText("Уточните количество");
  await requester.getByTestId("cmd-edit").click();
  await expect(requester.getByTestId("request-edit-screen")).toBeVisible();
  await expect(requester.getByLabel("Запрошено")).toHaveValue(/^300/);
  const sent = requester.waitForRequest((r) => r.method() === "PATCH" && r.url().includes("/payment-requests/"));
  await requester.getByLabel("Запрошено").fill("450,5");
  await requester.getByRole("button", { name: "Сохранить изменения" }).click();
  expect((await sent).postDataJSON().requested_amount).toBe("450.50");
  await expect(requester.getByTestId("request-card")).toBeVisible();
  await requester.getByTestId("cmd-submit").click();
  await expect(requester.getByTestId("request-statuses")).toHaveAttribute("data-approval", "SUBMITTED");
  await requester.goto(`${path}/edit`);
  await expect(requester.getByTestId("request-not-editable")).toBeVisible();
  const cashier = await (await browser.newContext()).newPage();
  await login(cashier, "CASHIER");
  expect((await cashier.request.get(`${path}/edit`)).status()).toBe(404);
});

test("увеличение утверждённой суммы: запрос заявителя, отказ и утверждение директора; фильтр и блок панели", async ({ browser }) => {
  const requester = await (await browser.newContext()).newPage();
  await login(requester, "REQUESTER");
  const purpose = `Кабель ${stamp()}`;
  const path = await createRequest(requester, purpose, "900");
  const ceo = await (await browser.newContext()).newPage();
  await login(ceo, "CEO");
  await ceo.goto(path);
  await ceo.getByTestId("approve-form").getByRole("button", { name: "Утвердить заявку" }).click();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-approval", "APPROVED");
  await requester.goto(path);
  const ask = requester.getByTestId("additional-request-form");
  await ask.getByLabel("Новая сумма").fill("1200");
  await ask.getByLabel("Причина").fill("Выросла цена");
  await ask.getByRole("button", { name: "Отправить запрос директору" }).click();
  await expect(requester.getByTestId("additional-pending")).toHaveAttribute("data-amount", "1200.00");
  await expect(requester.getByTestId("additional-approve-form")).toHaveCount(0);
  await ceo.goto("/dashboard");
  await expect(ceo.getByTestId("dash-additional").getByText(purpose)).toBeVisible();
  await ceo.goto("/requests");
  await ceo.getByLabel("Ожидают").selectOption("additional_approval");
  await expect(ceo.getByText(purpose)).toBeVisible();
  await ceo.goto(path);
  const decline = ceo.getByTestId("additional-decline-form");
  await decline.getByLabel("Причина").fill("Нужно обоснование");
  await decline.getByRole("button", { name: "Отклонить запрос" }).click();
  await expect(ceo.getByTestId("additional-pending")).toHaveCount(0);
  await expect(ceo.getByTestId("metric-approved")).toHaveAttribute("data-value", "900.00");
  await requester.goto(path);
  await requester.getByTestId("additional-request-form").getByLabel("Новая сумма").fill("1200");
  await requester.getByTestId("additional-request-form").getByLabel("Причина").fill("Счёт поставщика приложен");
  await requester.getByTestId("additional-request-form").getByRole("button", { name: "Отправить запрос директору" }).click();
  await expect(requester.getByTestId("additional-pending")).toBeVisible();
  await ceo.goto(path);
  const approve = ceo.getByTestId("additional-approve-form");
  await expect(approve.locator('input[name="new_amount"]')).toHaveValue(/^1200/);
  await approve.getByRole("button", { name: "Утвердить новую сумму" }).click();
  await expect(ceo.getByTestId("metric-approved")).toHaveAttribute("data-value", "1200.00");
  await expect(ceo.getByTestId("additional-pending")).toHaveCount(0);
});

test("директор: дебиторка с просрочкой и этапами, история 2026, переоценка, справочники, журнал входов", async ({ page }) => {
  await login(page, "CEO");
  await expect(page.getByTestId("dash-overdue")).toHaveAttribute("data-count", "1");
  await expect(page.getByTestId("dash-adjustments")).toBeVisible();
  await expect(page.getByTestId("dash-transfer-disc")).toBeVisible();
  await expect(page.getByTestId("dash-recon-disc")).toBeVisible();
  await page.goto("/receivables");
  await expect(page.getByTestId("overdue-Д-УЧ-1")).toContainText("12 000");
  await expect(page.getByTestId("overdue-Д-УЧ-1")).toContainText("9 дн.");
  await expect(page.getByTestId("undefined-Д-УЧ-1")).toContainText("10 000");
  await page.goto("/receipts");
  await page.getByLabel("Договор").first().selectOption("30000000-0000-4000-8000-000000000001");
  await expect(page.getByLabel("Этап договора").first().locator("option")).toContainText(["Без этапа", "Монтаж", "Пусконаладка"]);

  await page.goto("/history-2026/opening-source");
  await expect(page.getByTestId("history-summary")).toHaveAttribute("data-mode", "PROVISIONAL");
  await expect(page.getByTestId("history-summary")).toHaveAttribute("data-invariant", "ok");
  await expect(page.getByTestId("provisional-list")).toContainText("1020");
  await page.getByTestId("go-history-recon").click();
  await expect(page.getByTestId("history-recon-screen")).toBeVisible();
  const form = page.getByTestId("history-actual-form");
  await form.getByLabel("Счёт учёта").fill("1020");
  await form.locator('input[name="amount"]').fill("14900");
  const put = page.waitForRequest((r) => r.method() === "PUT" && r.url().endsWith("/history/reconciliation"));
  await form.getByRole("button", { name: "Сохранить фактический остаток" }).click();
  expect((await put).postDataJSON().items[0]).toMatchObject({ account: "1020", currency: "TJS", amount: "14900.00" });
  await expect(page.getByTestId("diff-1020")).toContainText("100");
  await expect(page.getByTestId("history-recon")).toHaveAttribute("data-open", "1");

  await page.goto("/fx/revaluation");
  await expect(page.getByTestId("reval-list-empty")).toBeVisible();
  await page.getByLabel("Дата переоценки").fill("2027-01-31");
  await page.getByTestId("reval-preview").click();
  await expect(page.getByTestId("reval-preview-table")).toHaveAttribute("data-count", "1");
  await page.getByTestId("reval-post").click();
  await expect(page.getByTestId("reval-list")).toContainText("50");
  await page.getByLabel("Дата переоценки").fill("2027-01-15");
  await page.getByTestId("reval-preview").click();
  await page.getByTestId("reval-post").click();
  await expect(page.getByTestId("reval-backdated")).toBeVisible();

  await page.goto("/settings");
  await page.getByTestId("settings-link-/settings/expense-categories").click();
  await expect(page.getByTestId("cat-state-RENT")).toContainText("Действует");
  await page.getByTestId("cat-toggle-RENT").click();
  await expect(page.getByTestId("cat-state-RENT")).toContainText("Отключена");
  await page.getByTestId("cat-toggle-RENT").click();
  await expect(page.getByTestId("cat-state-RENT")).toContainText("Действует");
  await page.goto("/settings/document-requirements");
  await page.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await expect(page.getByTestId("doc-rules")).toContainText("Обязателен");
  await page.goto("/settings/company");
  await expect(page.getByTestId("company-settings")).toContainText("18:00");
  await page.goto("/audit/security");
  await expect(page.getByTestId("login-attempts")).toContainText("Отказ");
});

test("история, переоценка, настройки и журнал входов для остальных ролей не существуют; словари их не содержат", async ({ browser }) => {
  for (const role of ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"] as const) {
    const page = await (await browser.newContext()).newPage();
    await login(page, role);
    for (const path of ["/history-2026/opening-source", "/history-2026/reconciliation", "/fx/revaluation", "/settings", "/settings/company", "/settings/expense-categories", "/audit/security"]) {
      expect((await page.request.get(path)).status(), `${role} ${path}`).toBe(404);
    }
    for (const api of ["/api/v1/history/summary", "/api/v1/fx-revaluations", "/api/v1/security/login-attempts"]) {
      expect((await page.request.get(api)).status(), `${role} ${api}`).toBe(404);
    }
    const html = await page.content();
    for (const closed of ["Источник остатков", "Переоценка валютных остатков", "Журнал входов", "Просроченная дебиторская"]) expect(html, `${role}: ${closed}`).not.toContain(closed);
    await page.context().close();
  }
});
