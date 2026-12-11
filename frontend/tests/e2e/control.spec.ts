import { expect, test } from "@playwright/test";
import { login } from "./helpers";

test("директор: финансовые правила — лимит закрытия бухгалтером меняется строкой Decimal и возвращается к нулю", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/settings/finance");
  const form = page.getByTestId("settings-form");
  const limit = form.locator('input[name="accountant_self_close_limit"]');
  await expect(limit).toHaveValue("0.00");
  await form.getByRole("button", { name: "Сохранить" }).click();
  await expect(page.getByTestId("settings-nochanges")).toBeVisible();
  const sent = page.waitForRequest((r) => r.method() === "PATCH" && r.url().endsWith("/settings/company"));
  await limit.fill("250,5");
  await form.getByRole("button", { name: "Сохранить" }).click();
  expect((await sent).postDataJSON()).toEqual({ accountant_self_close_limit: "250.50" });
  await expect(page.getByTestId("settings-form").locator('input[name="accountant_self_close_limit"]')).toHaveValue("250.50");
  await page.getByTestId("settings-form").locator('input[name="accountant_self_close_limit"]').fill("0");
  await page.getByTestId("settings-form").getByRole("button", { name: "Сохранить" }).click();
  await expect(page.getByTestId("settings-form").locator('input[name="accountant_self_close_limit"]')).toHaveValue("0.00");
});

test("директор: периоды — источник остатков и чек-лист закрытия с блокирующим замечанием", async ({ page }) => {
  await login(page, "CEO");
  await page.goto("/periods");
  await expect(page.getByTestId("opening-source")).toHaveAttribute("data-mode", "PROVISIONAL");
  await page.getByTestId("period-close-form").locator('input[name="start"]').fill("2027-01-01");
  await page.getByTestId("period-check").click();
  await expect(page.getByTestId("period-checklist")).toHaveAttribute("data-can-close", "false");
  await expect(page.getByTestId("issue-adjustments_pending")).toHaveAttribute("data-blocking", "true");
});

test("кассир и бухгалтер: корректировки открыты, периоды и финансовые правила не существуют", async ({ page }) => {
  for (const role of ["CASHIER", "ACCOUNTANT"] as const) {
    await page.context().clearCookies();
    await login(page, role);
    await page.goto("/adjustments");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Корректировки");
    await expect(page.getByText("Не удалось загрузить данные")).toHaveCount(0);
    for (const closed of ["/periods", "/settings/finance"]) {
      await page.goto(closed);
      await expect(page.getByText("Страница не существует или недоступна.")).toBeVisible();
    }
    for (const api of ["/api/v1/settings/company", "/api/v1/periods", "/api/v1/history/opening-source"]) expect((await page.request.get(api)).status(), `${role} ${api}`).toBe(404);
    const html = await page.content();
    expect(html).not.toMatch(/Финансовые правила|Лимит самостоятельного закрытия/);
  }
});

test("курсы валют: кассир видит список без формы ввода, директор — с формой", async ({ page }) => {
  await login(page, "CASHIER");
  await page.goto("/fx/rates");
  await expect(page.getByTestId("rate-USD-2027-01-09")).toHaveText("10.90000000");
  await expect(page.getByTestId("fx-rate-form")).toHaveCount(0);
  await page.context().clearCookies();
  await login(page, "CEO");
  await page.goto("/fx/rates");
  await expect(page.getByTestId("fx-rate-form")).toBeVisible();
});
