import { expect, test, type Page } from "@playwright/test";
import { login } from "./helpers";

const stamp = () => `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;

/** Элементы управления без доступного имени и видимые поля без подписи. */
async function unnamed(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const out: string[] = [];
    const visible = (el: Element) => { const r = (el as HTMLElement).getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    for (const el of Array.from(document.querySelectorAll("button, a[href], input:not([type=hidden]), select, textarea"))) {
      if (!visible(el)) continue;
      const labelled = el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.getAttribute("title") || (el.textContent ?? "").trim() || ((el as HTMLInputElement).labels?.length ? "label" : "");
      if (!labelled) out.push(`${el.tagName.toLowerCase()}[name=${el.getAttribute("name") ?? ""}] ${el.outerHTML.slice(0, 120)}`);
    }
    return out;
  });
}
const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

async function tabTo(page: Page, matches: (info: { tag: string; text: string; name: string; testid: string }) => boolean, limit = 80) {
  for (let i = 0; i < limit; i += 1) {
    await page.keyboard.press("Tab");
    const info = await page.evaluate(() => { const el = document.activeElement as HTMLElement | null; return { tag: el?.tagName ?? "", text: (el?.textContent ?? "").trim(), name: el?.getAttribute("name") ?? "", testid: el?.getAttribute("data-testid") ?? "" }; });
    if (matches(info)) return;
  }
  throw new Error("элемент недостижим с клавиатуры");
}

test("клавиатура: вход, заявка, утверждение, оплата и сверка проходят без мыши; фокус виден", async ({ browser }) => {
  const requester = await (await browser.newContext()).newPage();
  await requester.goto("/login");
  await tabTo(requester, (i) => i.name === "email");
  await requester.keyboard.type("requester@demo.test");
  await requester.keyboard.press("Tab");
  await requester.keyboard.type("demo-password");
  await requester.keyboard.press("Enter");
  await expect(requester).toHaveURL(/\/login\/2fa$/);
  await tabTo(requester, (i) => i.tag === "INPUT");
  await requester.keyboard.type("123456");
  await requester.keyboard.press("Enter");
  await expect(requester).toHaveURL(/\/dashboard$/);
  // ссылка «Перейти к содержимому» — первый элемент по Tab и переносит фокус в основную область
  await requester.keyboard.press("Tab");
  await expect(requester.locator(":focus")).toHaveText("Перейти к содержимому");
  const ring = await requester.evaluate(() => { const s = getComputedStyle(document.activeElement as Element); return `${s.outlineStyle}|${s.outlineWidth}|${s.boxShadow}`; });
  expect(ring === "none|0px|none", `у элемента в фокусе нет видимого контура: ${ring}`).toBe(false);
  await requester.keyboard.press("Enter");
  await requester.goto("/requests/new");
  const purpose = `Клавиатура ${stamp()}`;
  await tabTo(requester, (i) => i.name === "purpose");
  await requester.keyboard.type(purpose);
  await requester.getByLabel("Категория расхода").focus();
  await requester.keyboard.press("ArrowDown");
  await requester.getByLabel("Запрошено").focus();
  await requester.keyboard.type("700");
  await requester.getByLabel("Сразу отправить генеральному директору").focus();
  await requester.keyboard.press("Space");
  await requester.keyboard.press("Enter");
  await expect(requester.getByTestId("request-card")).toBeVisible();
  await expect(requester.getByTestId("request-statuses")).toHaveAttribute("data-approval", "SUBMITTED");
  const path = new URL(requester.url()).pathname;

  const ceo = await (await browser.newContext()).newPage();
  await login(ceo, "CEO");
  await ceo.request.get("/api/v1/_mock/seed-treasury");
  await ceo.goto(path);
  await tabTo(ceo, (i) => i.tag === "BUTTON" && i.text === "Утвердить заявку", 200);
  await ceo.keyboard.press("Enter");
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-approval", "APPROVED");
  const pay = ceo.getByTestId("pay-form");
  await pay.getByLabel("Оплатить со счёта").focus();
  await pay.getByLabel("Оплатить со счёта").selectOption({ index: 3 });
  await pay.getByLabel("Получатель (поставщик)").selectOption({ index: 1 });
  await pay.getByLabel("Сумма").focus();
  await ceo.keyboard.type("700");
  await ceo.keyboard.press("Enter");
  await expect(ceo.getByTestId("request-statuses")).toHaveAttribute("data-payment", "PAID");

  const cashier = await (await browser.newContext()).newPage();
  await login(cashier, "CASHIER");
  await cashier.goto("/reconciliation");
  await tabTo(cashier, (i) => i.tag === "INPUT" || i.tag === "SELECT", 120);
  expect(await unnamed(cashier)).toEqual([]);
});

test("доступные имена: у всех элементов управления ключевых экранов есть подпись", async ({ browser }) => {
  const ceo = await (await browser.newContext()).newPage();
  await ceo.goto("/login");
  expect(await unnamed(ceo)).toEqual([]);
  await login(ceo, "CEO");
  await ceo.request.get("/api/v1/_mock/seed-treasury");
  for (const path of ["/dashboard", "/requests", "/requests/new", "/approvals", "/reconciliation", "/transfers", "/receivables", "/receipts", "/history-2026/opening-source", "/history-2026/reconciliation", "/fx/revaluation", "/settings", "/settings/company", "/settings/expense-categories", "/settings/document-requirements", "/audit/security"]) {
    await ceo.goto(path);
    await ceo.locator("main h1").first().waitFor();
    await ceo.waitForLoadState("networkidle");
    expect(await unnamed(ceo), path).toEqual([]);
    expect(await ceo.locator("main h1").count(), `${path}: один заголовок первого уровня`).toBe(1);
  }
});

test("390 px: новые и ключевые экраны директора без горизонтальной прокрутки; цели касания не меньше 40 px", async ({ browser }) => {
  const phone = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
  await login(phone, "CEO");
  await phone.request.get("/api/v1/_mock/seed-treasury");
  for (const path of ["/dashboard", "/requests", "/requests/new", "/approvals", "/reconciliation", "/receivables", "/receipts", "/history-2026/opening-source", "/history-2026/reconciliation", "/fx/revaluation", "/settings", "/settings/company", "/settings/expense-categories", "/settings/document-requirements", "/audit/security"]) {
    await phone.goto(path);
    await phone.locator("main h1").first().waitFor();
    await phone.waitForLoadState("networkidle");
    expect(await overflow(phone), path).toBeLessThanOrEqual(1);
    const small = await phone.evaluate(() => Array.from(document.querySelectorAll("main button, main select, main input:not([type=checkbox]):not([type=file])")).filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.height < 40; }).map((el) => `${el.tagName} ${Math.round(el.getBoundingClientRect().height)} ${(el.textContent ?? "").trim().slice(0, 30)}`));
    expect(small, path).toEqual([]);
  }
});
