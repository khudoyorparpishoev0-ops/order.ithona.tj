import { expect, test } from "@playwright/test";
import { login } from "./helpers";

// M-071, решение директора №82: при открытой дебиторке распределение allocations[] задаёт директор, без автоматики.
const CONTRACT = "30000000-0000-4000-8000-000000000001";

test("распределение поступления: ошибки до отправки, всё в долг, всё в аванс, частично; повтор ключа", async ({ page }) => {
  await login(page, "CEO");
  expect((await page.request.get("/api/v1/_mock/seed-treasury")).status()).toBe(200);
  await page.goto("/receipts");
  const form = page.getByTestId("receipt-form");
  const posted: Record<string, unknown>[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/customer-receipts")) posted.push(r.postDataJSON()); });
  const fill = async (amount: string, kind = "PARTIAL") => {
    await form.getByLabel("Договор").selectOption(CONTRACT);
    await expect(form.getByTestId("receipt-allocation")).toBeVisible();
    await form.getByLabel("Вид поступления").selectOption(kind);
    await form.getByLabel("Счёт зачисления").selectOption({ index: 1 });
    await form.getByLabel("Сумма").fill(amount);
  };
  const submit = () => form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  const row = form.getByTestId("allocation-row-Д-УЧ-1");

  await fill("1500");
  await expect(form.getByTestId("allocation-open-debt")).toContainText("30 000");
  await submit();
  await expect(form.getByText("У заказчика открытая задолженность: укажите распределение поступления")).toBeVisible();
  await row.getByLabel("В погашение").fill("1000");
  await submit();
  await expect(form.getByText("Сумма распределения должна быть равна сумме поступления")).toBeVisible();
  await row.getByLabel("В погашение").fill("40000");
  await row.getByLabel("В аванс").fill("");
  await submit();
  await expect(form.getByText("В погашение нельзя направить больше задолженности по договору")).toBeVisible();
  expect(posted).toHaveLength(0);

  // частично: 1000 в погашение, 500 в аванс
  await row.getByLabel("В погашение").fill("1000");
  await row.getByLabel("В аванс").fill("500");
  await expect(form.getByTestId("allocation-counter")).toHaveAttribute("data-ok", "true");
  await submit();
  await expect(page.locator('[data-testid="receipt-row"][data-amount="1500.00"]').first()).toBeVisible();
  expect(posted[0]).toMatchObject({ amount: "1500.00", allocations: [{ target: "RECEIVABLE", contract_id: CONTRACT, amount: "1000.00" }, { target: "ADVANCE", contract_id: CONTRACT, amount: "500.00" }] });

  // всё в долг — кнопкой, выбор директора
  await fill("700");
  await form.getByTestId("alloc-all-debt-Д-УЧ-1").click();
  await submit();
  await expect(page.locator('[data-testid="receipt-row"][data-amount="700.00"]').first()).toBeVisible();
  expect(posted[1]).toMatchObject({ allocations: [{ target: "RECEIVABLE", amount: "700.00" }] });

  // всё в аванс
  await fill("300", "ADVANCE");
  await form.getByTestId("alloc-all-advance-Д-УЧ-1").click();
  await submit();
  await expect(page.locator('[data-testid="receipt-row"][data-amount="300.00"]').first()).toBeVisible();
  expect(posted[2]).toMatchObject({ kind: "ADVANCE", allocations: [{ target: "ADVANCE", amount: "300.00" }] });

  // повтор того же ключа не создаёт второе поступление
  await page.request.get("/api/v1/auth/csrf");
  const csrf = (await page.context().cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
  const body = { contract_id: CONTRACT, kind: "ADVANCE", amount: "10.00", money_account_id: "x", allocations: [{ target: "ADVANCE", contract_id: CONTRACT, amount: "10.00" }] };
  const a = await page.request.post("/api/v1/customer-receipts", { data: body, headers: { "Idempotency-Key": "receipt-repeat-1", "X-CSRFToken": csrf } });
  const b = await page.request.post("/api/v1/customer-receipts", { data: body, headers: { "Idempotency-Key": "receipt-repeat-1", "X-CSRFToken": csrf } });
  expect([a.status(), b.status()]).toEqual([201, 200]);
  expect((await b.json()).id).toBe((await a.json()).id);
});
