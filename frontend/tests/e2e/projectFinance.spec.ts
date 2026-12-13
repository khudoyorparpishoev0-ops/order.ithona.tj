import { expect, test } from "@playwright/test";
import { login as loginAs } from "./helpers";

// D-39 (канон §9.5): карточка проекта показывает по статьям раздельно расходы, оплаты, 1210, 2010 и резервы.
const PROJECT = "/projects/40000000-0000-4000-8000-000000000001";

test("CEO: финансы проекта по статьям и итог — суммы ответа сервера, состояния предупреждения и превышения", async ({ page }) => {
  await loginAs(page, "CEO");
  await page.goto(PROJECT);
  const fin = page.getByTestId("project-finance");
  await expect(fin).toBeVisible();
  await expect(page.getByTestId("fin-MATERIALS-paid_without_verified_documents")).toContainText("200");
  await expect(page.getByTestId("fin-TRANSPORT-recognized_unpaid")).toContainText("120");
  await expect(page.getByTestId("fin-MATERIALS-reserved")).toContainText("250");
  await expect(page.getByTestId("fin-__TOTAL__-expense_recognized")).toContainText("520");
  await expect(fin.locator('[data-state="WARN"]')).toHaveCount(1);
  await expect(fin.locator('[data-state="EXCEEDED"]')).toHaveCount(1);
});

for (const role of ["ACCOUNTANT", "CASHIER", "CHIEF_ENGINEER", "REQUESTER"] as const) {
  test(`${role}: финансов проекта нет — ни раздела, ни сообщения об ошибке; API 404`, async ({ page }) => {
    await loginAs(page, role);
    expect((await page.request.get(`/api/v1${PROJECT}/finance`)).status()).toBe(404);
    await page.goto(PROJECT);
    await expect(page.getByTestId("project-finance")).toHaveCount(0);
    await expect(page.getByText(/1210|2010/)).toHaveCount(0);
  });
}
