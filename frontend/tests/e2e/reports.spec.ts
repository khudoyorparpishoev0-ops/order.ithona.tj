import { expect, test, type Page } from "@playwright/test";
import { login } from "./helpers";

async function stepUp(page: Page) {
  const dialog = page.getByTestId("step-up-dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Код").fill("123456");
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await expect(dialog).toBeHidden();
}

test("отчёты директора: каталог, периоды, раскрытие строки до операций, экспорт Excel и PDF с подтверждением кодом", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/reports");
  await expect(page.getByTestId("reports-list")).toHaveAttribute("data-count", "6");
  await page.getByTestId("report-link-cash-flow").click();
  await expect(page.getByTestId("report-screen")).toHaveAttribute("data-code", "cash-flow");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Движение денежных средств");
  await expect(page.getByTestId("report-table")).toHaveAttribute("data-reconciled", "1");
  await expect(page.getByTestId("report-cell-closing-total")).toHaveAttribute("data-value", "1500.00");
  // Периоды считаются от сегодняшнего дня учёта: год — с 1 января по 31 декабря.
  await page.getByLabel("Период").selectOption("year");
  await expect(page.getByTestId("report-period")).toHaveAttribute("data-from", /^\d{4}-01-01$/);
  await expect(page.getByTestId("report-period")).toHaveAttribute("data-to", /^\d{4}-12-31$/);
  await page.getByLabel("Период").selectOption("day");
  const day = await page.getByTestId("report-period").getAttribute("data-from");
  await expect(page.getByTestId("report-period")).toHaveAttribute("data-to", day!);
  // Раскрытие строки до операций.
  await page.getByTestId("report-drill-open-out:REQ_PAYMENT_CASH").click();
  await expect(page.getByTestId("report-drill-rows")).toHaveAttribute("data-count", "1");
  await expect(page.getByTestId("report-drill")).toContainText("ПР-0007");
  await page.getByTestId("report-drill-close").click();
  await expect(page.getByTestId("report-drill")).toHaveCount(0);
  // Экспорт конфиденциального отчёта: код подтверждения, затем файл.
  for (const [format, ext] of [["XLSX", "xlsx"], ["PDF", "pdf"]] as const) {
    const sent = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/reports/cash-flow/exports"));
    const download = page.waitForEvent("download");
    await page.getByTestId(`report-export-${format}`).click();
    expect((await sent).postDataJSON()).toMatchObject({ format, params: { date_from: day, date_to: day } });
    await stepUp(page);
    expect((await download).suggestedFilename()).toMatch(new RegExp(`^cash-flow_.*\\.${ext}$`));
    await expect(page.getByTestId("report-export-done")).toHaveAttribute("data-file", new RegExp(`\\.${ext}$`));
  }
});

test("несверенный отчёт помечен и не экспортируется; отказ от кода подтверждения файл не выдаёт", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/reports/cash-flow");
  await page.getByTestId("report-export-XLSX").click();
  await page.getByTestId("step-up-dialog").getByRole("button", { name: "Отмена" }).click();
  await expect(page.getByTestId("report-export-error")).toContainText(/подтвержд/);
  await expect(page.getByTestId("report-export-done")).toHaveCount(0);
  await page.getByLabel("Период").selectOption("custom");
  await page.getByLabel("С даты").fill("2026-01-01");
  await page.getByLabel("По дату").fill("2026-01-31");
  await page.getByTestId("report-apply").click();
  await expect(page.getByTestId("report-not-reconciled")).toBeVisible();
  await expect(page.getByTestId("report-table")).toHaveAttribute("data-reconciled", "0");
  await expect(page.getByTestId("report-export-XLSX")).toBeDisabled();
  await expect(page.getByTestId("report-export-PDF")).toBeDisabled();
  // Начало позже конца — кнопка «Показать» недоступна.
  await page.getByLabel("С даты").fill("2026-03-01");
  await expect(page.getByTestId("report-apply")).toBeDisabled();
  // Отчёт без периода: срез на текущий момент.
  await page.goto("/reports/expense-recognition");
  await expect(page.getByTestId("report-snapshot")).toBeVisible();
  await expect(page.getByTestId("report-period")).toHaveCount(0);
  await expect(page.getByTestId("report-cell-req-7-paid")).toHaveAttribute("data-value", "500.00");
});

test("отчёты по ролям: кассир видит только свои; отчёты директора для него не существуют ни в странице, ни в API, ни в экспорте", async ({ browser }) => {
  const cashier = await (await browser.newContext()).newPage();
  await login(cashier, "CASHIER");
  await cashier.goto("/reports");
  await expect(cashier.getByTestId("reports-list")).toHaveAttribute("data-count", "2");
  await expect(cashier.getByTestId("report-link-cash-accounts")).toBeVisible();
  await expect(cashier.getByTestId("report-link-pnl")).toHaveCount(0);
  const html = await cashier.content();
  for (const closed of ["Cash Flow", "прибылях и убытках", "Управленческий баланс", "признано и оплачено", "Журнал проводок", "Журнал аудита"]) expect(html, closed).not.toContain(closed);
  await cashier.goto("/reports/pnl");
  await expect(cashier.getByTestId("report-missing")).toBeVisible();
  await expect(cashier.getByTestId("report-table")).toHaveCount(0);
  await cashier.goto("/reports/expense-recognition");
  await expect(cashier.getByTestId("not-found")).toBeVisible();
  await cashier.request.get("/api/v1/auth/csrf");
  const csrf = (await cashier.context().cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
  for (const code of ["pnl", "cash-flow", "balance-sheet", "expense-recognition"]) {
    expect((await cashier.request.get(`/api/v1/reports/${code}`)).status(), code).toBe(404);
    for (const format of ["XLSX", "PDF"]) expect((await cashier.request.post(`/api/v1/reports/${code}/exports`, { data: { format }, headers: { "X-CSRFToken": csrf } })).status(), `${code} ${format}`).toBe(404);
  }
  // Свой неконфиденциальный отчёт кассир экспортирует без кода подтверждения.
  await cashier.goto("/reports/cash-accounts");
  await cashier.getByTestId("report-drill-open-acc-office").click();
  await expect(cashier.getByTestId("report-drill-rows")).toBeVisible();
  await expect(cashier.getByTestId("report-drill-entry")).toHaveCount(0);
  await cashier.goto("/reports/accountable");
  await expect(cashier.getByTestId("report-empty")).toBeVisible();
  const download = cashier.waitForEvent("download");
  await cashier.getByTestId("report-export-PDF").click();
  expect((await download).suggestedFilename()).toMatch(/^accountable_.*\.pdf$/);

  const accountant = await (await browser.newContext()).newPage();
  await login(accountant, "ACCOUNTANT");
  await accountant.goto("/reports");
  // Бухгалтеру «признано и оплачено» закрыт: нет в каталоге, страница и API — «не найдено».
  await expect(accountant.getByTestId("reports-list")).toHaveAttribute("data-count", "1");
  await expect(accountant.getByTestId("report-link-expense-recognition")).toHaveCount(0);
  expect(await accountant.content()).not.toMatch(/Отчёт по кассам|признано и оплачено/);
  await accountant.goto("/reports/expense-recognition");
  await expect(accountant.getByTestId("not-found")).toBeVisible();
  expect((await accountant.request.get("/api/v1/reports/expense-recognition")).status()).toBe(404);
  await accountant.request.get("/api/v1/auth/csrf");
  const token = (await accountant.context().cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
  for (const format of ["XLSX", "PDF"]) expect((await accountant.request.post("/api/v1/reports/expense-recognition/exports", { data: { format }, headers: { "X-CSRFToken": token } })).status(), format).toBe(404);

  const requester = await (await browser.newContext()).newPage();
  await login(requester, "REQUESTER");
  for (const path of ["/reports", "/reports/accountable", "/reports/pnl"]) {
    await requester.goto(path);
    await expect(requester.getByTestId("not-found"), path).toBeVisible();
  }
  expect((await (await requester.request.get("/api/v1/reports")).json()).results).toEqual([]);
});

test("разделы директора: журнал проводок и карточка проводки, обороты счетов, журнал аудита, валюты, резервные копии, кредиторка", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/ledger");
  await expect(page.getByTestId("journal-rows")).toHaveAttribute("data-count", "1");
  await page.getByLabel("Статус").selectOption("REVERSED");
  await page.getByTestId("journal-apply").click();
  await expect(page.getByTestId("journal-empty")).toBeVisible();
  await page.getByLabel("Статус").selectOption("");
  await page.getByLabel("Счёт").fill("1020");
  await page.getByTestId("journal-apply").click();
  await page.getByTestId("journal-entry-link").click();
  await expect(page.getByTestId("entry-card")).toBeVisible();
  await expect(page.getByTestId("entry-lines")).toHaveAttribute("data-count", "2");
  await expect(page.getByTestId("entry-balance")).toHaveAttribute("data-ok", "1");
  // Проводка только читается: команд изменения на странице нет.
  await expect(page.getByTestId("entry-card").getByRole("button")).toHaveCount(0);
  // Раскрытие строки P&L ведёт к карточке проводки.
  await page.goto("/reports/pnl");
  await page.getByTestId("report-drill-open-6010").click();
  await page.getByTestId("report-drill-entry").click();
  await expect(page.getByTestId("entry-card")).toBeVisible();
  await page.goto("/ledger/accounts");
  await expect(page.getByTestId("turnover-rows")).toHaveAttribute("data-count", "2");
  await expect(page.getByTestId("turnover-totals")).toHaveAttribute("data-ok", "1");

  await page.goto("/audit");
  await expect(page.getByTestId("audit-rows")).toHaveAttribute("data-count", "2");
  await page.getByTestId("audit-details-2").click();
  await expect(page.getByTestId("audit-data")).toContainText("***");
  await page.getByRole("textbox", { name: "Действие", exact: true }).fill("request.");
  await page.getByTestId("audit-apply").click();
  await expect(page.getByTestId("audit-rows")).toHaveAttribute("data-count", "1");
  await page.getByTestId("audit-verify").click();
  await expect(page.getByTestId("audit-integrity")).toHaveAttribute("data-ok", "1");

  await page.goto("/settings/currencies");
  await expect(page.getByTestId("currency-TJS")).toHaveAttribute("data-base", "1");
  await expect(page.getByTestId("currency-EUR")).toHaveAttribute("data-active", "0");
  await page.goto("/settings/backups");
  await expect(page.getByTestId("backup-latest")).toHaveText("backup-20270110-030000");
  await expect(page.getByTestId("backup-verified")).toHaveAttribute("data-verified", "");
  await page.getByTestId("backup-verify").click();
  await expect(page.getByTestId("backup-verified")).toHaveAttribute("data-verified", "1");
  await page.goto("/payables");
  await expect(page.getByTestId("payable-debt")).toHaveAttribute("data-value", "400.00");
  await page.getByLabel("Показать").selectOption("1");
  await expect(page.getByTestId("payables-empty")).toBeVisible();
});

test("главная книга, аудит, валюты, копии и кредиторка для остальных ролей не существуют", async ({ browser }) => {
  for (const role of ["CASHIER", "ACCOUNTANT", "REQUESTER"] as const) {
    const page = await (await browser.newContext()).newPage();
    await login(page, role);
    for (const path of ["/ledger", "/ledger/accounts", "/ledger/entries/00000000-0000-7000-8000-0000000000e1", "/audit", "/settings/currencies", "/settings/backups", "/payables"]) {
      await page.goto(path);
      await expect(page.getByTestId("not-found"), `${role} ${path}`).toBeVisible();
    }
    for (const api of ["/journal-entries", "/journal-entries/00000000-0000-7000-8000-0000000000e1", "/trial-balance?date_from=2027-01-01&date_to=2027-01-31", "/audit/events", "/audit/integrity", "/currencies", "/backups/status", "/payables", "/users/u-2/login-attempts"]) {
      expect((await page.request.get(`/api/v1${api}`)).status(), `${role} ${api}`).toBe(404);
    }
    await page.context().close();
  }
});
