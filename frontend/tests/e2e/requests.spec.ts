import { expect, test } from "@playwright/test";
import { login } from "./helpers";

// Заявки на mock-API: проверяется интерфейс (формы, состояния, права на страницах), а не правила учёта.
const stamp = () => `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;

async function createRequest(page: import("@playwright/test").Page, purpose: string, amount: string) {
  await page.goto("/requests/new");
  await page.getByLabel("Назначение").fill(purpose);
  await page.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await page.getByLabel("Запрошено").fill(amount);
  await page.getByLabel("Сразу отправить генеральному директору").check();
  await page.getByRole("button", { name: "Сохранить и отправить директору" }).click();
  await expect(page.getByTestId("request-card")).toBeVisible();
  return page.url();
}

test("заявитель создаёт заявку с позициями: сумма считается без float; заявка отправлена; чужих разделов нет", async ({ page }) => {
  await login(page, "REQUESTER");
  await expect(page.getByTestId("dashboard-own")).toBeVisible();
  await page.goto("/requests/new");
  await page.getByLabel("Назначение").fill(`Бумага ${stamp()}`);
  await page.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await page.getByTestId("item-add").click();
  await page.getByLabel("Наименование").fill("Бумага А4");
  await page.getByLabel("Количество").fill("3");
  await page.getByLabel("Цена").fill("0,10");
  // 3 × 0,10 = 0,30 ровно (в двоичной арифметике было бы 0.30000000000000004)
  await expect(page.getByTestId("item-total-0")).toContainText("0,30");
  await page.getByLabel("Количество").fill("1,5");
  await page.getByLabel("Цена").fill("850,01");
  await expect(page.getByTestId("item-total-0")).toContainText("1 275,02");
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect(page.getByTestId("request-statuses")).toHaveAttribute("data-approval", "DRAFT");
  await page.getByTestId("cmd-submit").click();
  await expect(page.getByTestId("request-statuses")).toHaveAttribute("data-approval", "SUBMITTED");
  // Заявителю сервер не присылает показатели проверки документов и оплаты без документов — их нет на экране.
  await expect(page.getByTestId("metric-approved")).toBeVisible();
  await expect(page.getByTestId("metric-paid_without_verified_documents")).toHaveCount(0);
  await expect(page.getByTestId("decision-panel")).toHaveCount(0);
  for (const closed of ["/approvals", "/receipts", "/receivables", "/accountable", "/documents/verification"]) {
    expect((await page.request.get(closed)).status(), closed).toBe(404);
  }
  const html = await page.content();
  for (const word of ["Очередь решений", "Поступления", "Дебиторская", "Будущее финансирование", "Подотчётные средства"]) expect(html, word).not.toContain(word);
});

test("директор: очередь решений, предупреждения о бюджете и свободных средствах требуют явного разрешения", async ({ browser }) => {
  const requester = await (await browser.newContext()).newPage();
  await login(requester, "REQUESTER");
  const purpose = `Сервер ${stamp()}`;
  const url = await createRequest(requester, purpose, "60000");
  const ceo = await (await browser.newContext()).newPage();
  await login(ceo, "CEO");
  await expect(ceo.getByTestId("dashboard-ceo")).toBeVisible();
  await ceo.goto("/approvals");
  await expect(ceo.getByTestId("queue-approve").getByText(purpose)).toBeVisible();
  await ceo.goto(new URL(url).pathname);
  const approve = ceo.getByTestId("approve-form");
  await approve.getByRole("button", { name: "Утвердить заявку" }).click();
  await expect(ceo.getByTestId("warn-budget")).toBeVisible();
  await approve.getByLabel("Разрешаю превышение бюджета").check();
  await approve.getByLabel("Причина превышения бюджета").fill("Срочная замена");
  await approve.getByRole("button", { name: "Утвердить заявку" }).click();
  await expect(ceo.getByTestId("warn-funds")).toBeVisible();
  await approve.getByLabel(/будущим финансированием/).check();
  await approve.getByRole("button", { name: "Утвердить заявку" }).click();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-approval", "APPROVED");
  await expect(ceo.getByTestId("request-warnings")).toContainText("деньгами не обеспечено");
  await expect(ceo.getByText("Будущее финансирование")).toBeVisible();
  await expect(ceo.getByTestId("metric-approved")).toHaveAttribute("data-value", "60000.00");
});

test("частичная оплата, документ, проверка и закрытие директором; закрытие без документов недоступно", async ({ browser }) => {
  const requester = await (await browser.newContext()).newPage();
  await login(requester, "REQUESTER");
  const url = new URL(await createRequest(requester, `Картридж ${stamp()}`, "900")).pathname;
  const ceo = await (await browser.newContext()).newPage();
  await login(ceo, "CEO");
  await ceo.request.get("/api/v1/_mock/seed-treasury");
  await ceo.goto(url);
  await ceo.getByTestId("approve-form").getByRole("button", { name: "Утвердить заявку" }).click();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-approval", "APPROVED");
  await expect(ceo.getByTestId("close-panel")).toHaveAttribute("data-blockers", /nothing_paid/);
  await expect(ceo.getByTestId("close-request")).toHaveCount(0);
  const pay = ceo.getByTestId("pay-form");
  await pay.getByLabel("Оплатить со счёта").selectOption({ index: 3 });
  await pay.getByLabel("Получатель (поставщик)").selectOption({ index: 1 });
  await pay.getByLabel("Сумма").fill("400");
  await pay.getByRole("button", { name: "Зарегистрировать оплату" }).click();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-payment", "PARTIALLY_PAID");
  await expect(ceo.getByTestId("metric-paid_without_verified_documents")).toHaveAttribute("data-value", "400.00");
  await expect(ceo.getByTestId("metric-expense_recognized")).toHaveAttribute("data-value", "0.00");
  await expect(ceo.getByTestId("request-warnings")).toContainText("расходом она пока не является");
  // исправление оплаты — только запросом корректировки с причиной; сама оплата не меняется
  await ceo.getByTestId("correct-400.00").click();
  const fix = ceo.getByTestId("correct-400.00-form");
  const asked = ceo.waitForRequest((q) => q.method() === "POST" && q.url().endsWith("/corrections"));
  await fix.getByLabel("Причина").fill("Ошибочная сумма");
  await fix.getByRole("button", { name: "Создать запрос на корректировку" }).click();
  expect((await asked).postDataJSON()).toMatchObject({ kind: "PAYMENT", reason: "Ошибочная сумма" });
  await expect(ceo.getByTestId("correct-400.00-link")).toHaveAttribute("href", "/adjustments/60000000-0000-4000-8000-000000000001");
  await expect(ceo.getByTestId("metric-paid")).toHaveAttribute("data-value", "400.00");
  // сверх утверждённого — отказ сервера показан в форме
  await pay.getByLabel("Оплатить со счёта").selectOption({ index: 3 });
  await pay.getByLabel("Получатель (поставщик)").selectOption({ index: 1 });
  await pay.getByLabel("Сумма").fill("600");
  await pay.getByRole("button", { name: "Зарегистрировать оплату" }).click();
  await expect(pay.getByTestId("form-error")).toContainText("превышает утверждённую сумму");
  // D-32: устаревшая панель уже разрешает закрытие (так было бы при втором обновлении карточки), а перечитывание
  // close-check после проверки документа задержано. Нажатие в это время не теряется и даёт ровно одну команду,
  // даже двойное. Последний ответ до проверки подменён на «без препятствий», чтобы гонка воспроизводилась детерминированно.
  let releaseCheck: () => void = () => {};
  const held = new Promise<void>((res) => { releaseCheck = res; });
  let verified = false;
  await ceo.route(/\/close-check\?v=/, async (route) => {
    if (verified) { await held; return route.continue(); }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ blockers: [], requires_ceo: true }) });
  });
  const closes: string[] = [];
  ceo.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/close")) closes.push(r.url()); });
  const doc = ceo.getByTestId("document-form");
  await doc.getByLabel("Файл").setInputFiles({ name: "nakladnaya.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 test") });
  await doc.getByLabel("Номер документа").fill("Н-77");
  await doc.getByLabel("Дата документа").fill("2027-01-10");
  await doc.getByLabel("Сумма по этой заявке").fill("400");
  await doc.getByRole("button", { name: "Зарегистрировать документ" }).click();
  await expect(ceo.getByTestId("doc-status-Н-77")).toHaveAttribute("data-status", "PENDING_VERIFICATION");
  await expect(ceo.getByTestId("doc-file-Н-77")).toHaveAttribute("href", /\/api\/v1\/documents\/files\/f-[0-9a-f]+\/content$/);
  await expect(ceo.getByTestId("metric-expense_recognized")).toHaveAttribute("data-value", "0.00");
  await ceo.getByTestId("check-Н-77").click();
  await expect(ceo.getByTestId("close-request")).toBeVisible();
  verified = true;
  await ceo.getByTestId("verify-form").getByRole("button", { name: "Подтвердить и признать расход" }).click();
  await expect(ceo.getByTestId("doc-status-Н-77")).toHaveAttribute("data-status", "VERIFIED");
  await expect(ceo.getByTestId("metric-expense_recognized")).toHaveAttribute("data-value", "400.00");
  await expect(ceo.getByTestId("close-panel")).toHaveAttribute("data-refreshing", "true");
  await ceo.getByTestId("close-request").dblclick();
  await expect(ceo.getByTestId("close-request")).toHaveAttribute("data-pending", "true");
  await expect(ceo.getByTestId("close-request")).toBeDisabled();
  expect(closes).toHaveLength(0); // до ответа сервера команда не уходит
  releaseCheck();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-closed", "true");
  expect(closes).toHaveLength(1);
  await ceo.unroute(/\/close-check\?v=/);
  // повторное открытие — только с причиной
  const reopen = ceo.getByTestId("reopen-form");
  await reopen.getByRole("button", { name: "Открыть повторно" }).click();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-closed", "true");
  await reopen.getByLabel("Причина").fill("Найден ещё один документ");
  await reopen.getByRole("button", { name: "Открыть повторно" }).click();
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-closed", "false");
});

test("панели ролей: кассир и бухгалтер видят свои очереди; карточка заявки на 390 px без горизонтальной прокрутки", async ({ browser }) => {
  const cashier = await (await browser.newContext()).newPage();
  await login(cashier, "CASHIER");
  await expect(cashier.getByTestId("dashboard-cashier")).toBeVisible();
  await expect(cashier.getByTestId("dash-topay")).toBeVisible();
  expect((await cashier.request.get("/requests/new")).status()).toBe(404);
  const acc = await (await browser.newContext()).newPage();
  await login(acc, "ACCOUNTANT");
  await expect(acc.getByTestId("dashboard-accountant")).toBeVisible();
  const phone = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
  await login(phone, "REQUESTER");
  await createRequest(phone, `Телефон ${stamp()}`, "120");
  const overflow = await phone.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});
