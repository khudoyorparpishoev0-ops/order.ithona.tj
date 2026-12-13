// AGENT-05: независимые мобильные e2e против настоящего backend. Устройства: iPhone 13, Pixel 7, iPad (gen 7).
// Данные вымышленные; база fin_e2e_a05 создаётся заново скриптом mobile-real.sh.
import { createRequire } from "node:module";
import { createHmac } from "node:crypto";
const require = createRequire(import.meta.url + "/../../frontend/");
const { chromium, webkit, devices } = require("playwright");

const BASE = process.env.BASE_URL, PW = process.env.E2E_PASSWORD, SEED = JSON.parse(process.env.SEED);
let passed = 0, failed = 0;
const fails = [];
async function step(name, fn) {
  try { await fn(); passed++; console.log(`  ✓ ${name}`); }
  catch (e) { failed++; fails.push(name); console.log(`  ✘ ${name}\n      ${String(e?.message ?? e).split("\n").slice(0, 3).join(" | ")}`); }
}
const expect = (c, m) => { if (!c) throw new Error(m); };

function b32(s) { const a = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = ""; for (const ch of s) bits += a.indexOf(ch).toString(2).padStart(5, "0");
  const out = []; for (let i = 0; i + 8 <= bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8), 2)); return Buffer.from(out); }
function totpAt(c) { const m = Buffer.alloc(8); m.writeBigUInt64BE(BigInt(c)); const h = createHmac("sha1", b32(SEED.secret)).update(m).digest();
  const o = h[h.length - 1] & 15; return String((h.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, "0"); }
const used = new Map();
async function totp(email) { // каждый шаг кода принимается сервером один раз на пользователя
  for (;;) { const now = Math.floor(Date.now() / 30000); const next = Math.max(now - 1, (used.get(email) ?? -1) + 1);
    if (next <= now + 1) { used.set(email, next); return totpAt(next); } await new Promise((r) => setTimeout(r, 1000)); }
}

// Только движок Chromium с профилями устройств: это ЭМУЛЯЦИЯ размеров, касаний и user-agent, не Safari и не реальные устройства.
const DEVICES = [["iPhone 13", "phone"], ["Pixel 7", "phone"], ["iPad (gen 7)", "tablet"], ["Galaxy Tab S4", "tablet"],
  ["Desktop Chrome", "desktop"]];
const ROLES = [["CEO", "m-ceo", "dashboard-ceo"], ["CASHIER", "m-cash", "dashboard-cashier"],
  ["ACCOUNTANT", "m-acc", "dashboard-accountant"], ["REQUESTER", "m-req", "dashboard-own"],
  ["CHIEF_ENGINEER", "m-eng", "dashboard-own"]];  // INDEPENDENT_REVIEW_A5_09a №2: инженер тоже проверяется
const SECRETS = ["777123.45", "777 123,45", "888234.56", "888 234,56", "Деньги у директора", "Домашняя касса"];
const browser = await chromium.launch();
let created = null;

async function login(dev, email) {
  const ctx = await browser.newContext({ ...devices[dev], locale: "ru-RU" });
  const page = await ctx.newPage(); page.setDefaultTimeout(20000);
  await page.goto(`${BASE}/login`);
  await page.getByLabel("Электронная почта").fill(`${email}@example.test`);
  await page.getByLabel("Пароль").fill(PW);
  await page.getByRole("button", { name: "Войти" }).click();
  await page.getByLabel("Код").fill(await totp(email));
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await page.waitForURL(/\/dashboard$/);
  return { ctx, page };
}
const overflow = (p) => p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

for (const [dev, kind] of DEVICES) {
  for (const [role, email, dash] of ROLES) {
    await step(`${dev}: ${role} — вход паролем и TOTP, своя панель, без горизонтальной прокрутки`, async () => {
      const { ctx, page } = await login(dev, email);
      // №3: тайны ищутся и в ответах API, которые получает страница, а не только в разметке.
      const apiLeaks = [];
      page.on("response", async (r) => {
        if (role === "CEO" || !r.url().includes("/api/v1/")) return;
        const body = await r.text().catch(() => "");
        for (const s of SECRETS) if (body.includes(s)) apiLeaks.push(`${r.url()}: «${s}»`);
      });
      await page.getByTestId(dash).waitFor();
      for (const path of ["/dashboard", "/requests", "/profile"]) {
        await page.goto(`${BASE}${path}`); await page.waitForLoadState("networkidle");
        const o = await overflow(page); expect(o <= 1, `${path}: прокрутка ${o}px`);
      }
      if (kind === "phone") {
        const nav = page.locator("nav").last(); expect(await nav.isVisible(), "нет навигации на телефоне");
      }
      if (role !== "CEO") {
        for (const path of ["/dashboard", "/money", "/requests"]) {
          await page.goto(`${BASE}${path}`); await page.waitForLoadState("networkidle");
          const html = await page.content();
          for (const s of SECRETS) expect(!html.includes(s), `${role} ${path}: видна тайна «${s}»`);
        }
        for (const api of ["/treasury/summary", "/journal-entries", "/loans", "/reservations"]) {
          const st = (await page.request.get(`${BASE}/api/v1${api}`)).status();
          expect(st === 404, `${role} ${api}: ${st}`);  // №1: по матрице прав резервы — только CEO, кассиру 404
        }
        expect(apiLeaks.length === 0, `${role}: тайны в ответах API: ${apiLeaks.join("; ")}`);
      }
      await ctx.close();
    });
  }
}

await step("iPhone 13: кассир оплачивает утверждённую заявку с телефона; сверх утверждённого — отказ", async () => {
  const { ctx, page } = await login("iPhone 13", "m-cash");
  await page.goto(`${BASE}/requests/${SEED.request}`);
  const pay = page.getByTestId("pay-form");
  const once = async (a) => { await pay.getByLabel("Оплатить со счёта").selectOption({ index: 1 });
    await pay.getByLabel("Сумма").fill(a); await pay.getByRole("button", { name: "Зарегистрировать оплату" }).click(); };
  await once("100");
  await page.locator('[data-payment="PARTIALLY_PAID"]').first().waitFor();
  await once("200,01");
  await pay.getByTestId("form-error").waitFor();
  const card = await (await page.request.get(`${BASE}/api/v1/payment-requests/${SEED.request}`)).json();
  expect(card.totals.paid === "100.00", `оплачено ${card.totals.paid}`);
  const o = await overflow(page); expect(o <= 1, `карточка: прокрутка ${o}px`);
  await ctx.close();
});

await step("Pixel 7: заявитель создаёт заявку с телефона", async () => {
  const { ctx, page } = await login("Pixel 7", "m-req");
  await page.goto(`${BASE}/requests/new`);
  await page.waitForLoadState("networkidle");
  const o = await overflow(page); expect(o <= 1, `форма: прокрутка ${o}px`);
  const before = (await (await page.request.get(`${BASE}/api/v1/payment-requests`)).json()).results.length;
  await page.getByLabel("Назначение").fill("QA заявка с телефона");
  await page.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await page.getByLabel("Поставщик").selectOption({ index: 1 });
  await page.getByTestId("item-add").click();
  await page.getByLabel("Наименование").fill("Ручки");
  await page.getByLabel("Количество").fill("5");
  await page.getByLabel("Цена").fill("10,00");
  await page.getByLabel("Сразу отправить генеральному директору").check();
  const o2 = await overflow(page); expect(o2 <= 1, `форма с позицией: прокрутка ${o2}px`);
  await page.getByRole("button", { name: "Сохранить и отправить директору" }).click();
  await page.getByTestId("request-card").waitFor();
  await page.waitForURL(/\/requests\/[0-9a-f-]{36}/);
  const after = (await (await page.request.get(`${BASE}/api/v1/payment-requests`)).json()).results.length;
  expect(after === before + 1, `заявок было ${before}, стало ${after}`);
  created = page.url().match(/[0-9a-f-]{36}/)[0];
  await ctx.close();
});

await step("iPhone 13: директор утверждает заявку с телефона", async () => {
  expect(created, "нет заявки из предыдущего шага");
  const { ctx, page } = await login("iPhone 13", "m-ceo");
  await page.goto(`${BASE}/requests/${created}`);
  const form = page.getByTestId("approve-form");
  await form.waitFor();
  const o = await overflow(page); expect(o <= 1, `утверждение: прокрутка ${o}px`);
  await form.getByRole("button", { name: "Утвердить заявку" }).click();
  for (let i = 0; i < 40; i++) {
    const c = await (await page.request.get(`${BASE}/api/v1/payment-requests/${created}`)).json();
    if (c.approval_status === "APPROVED") break;
    await page.waitForTimeout(250);
  }
  const card = await (await page.request.get(`${BASE}/api/v1/payment-requests/${created}`)).json();
  expect(card.approval_status === "APPROVED", `статус ${card.approval_status}`);
  await ctx.close();
});

await step("Pixel 7: бухгалтер загружает документ к заявке с телефона", async () => {
  const { ctx, page } = await login("Pixel 7", "m-acc");
  await page.goto(`${BASE}/requests/${SEED.request}`);
  const form = page.getByTestId("document-form");
  await form.waitFor();
  const pdf = Buffer.from("%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");
  await form.getByLabel("Файл").setInputFiles({ name: "nakl.pdf", mimeType: "application/pdf", buffer: pdf });
  await form.getByLabel("Номер документа").fill("QA-1");
  const today = new Date().toISOString().slice(0, 10);
  await form.getByLabel("Дата документа").fill(today);
  await form.getByLabel("Сумма по этой заявке").fill("100,00");
  await form.getByRole("button", { name: "Зарегистрировать документ" }).click();
  let docs = [];
  for (let i = 0; i < 40 && !docs.length; i++) {
    const c = await (await page.request.get(`${BASE}/api/v1/payment-requests/${SEED.request}/documents`)).json();
    docs = c.results ?? [];
    if (!docs.length) await page.waitForTimeout(250);
  }
  expect(docs.length >= 1, "документ не зарегистрирован");
  const o = await overflow(page); expect(o <= 1, `документ: прокрутка ${o}px`);
  await ctx.close();
});

await step("Galaxy Tab S4: бухгалтер — отчёты, уведомления, документы, фильтр заявок без тайн директора", async () => {
  const { ctx, page } = await login("Galaxy Tab S4", "m-acc");
  for (const path of ["/reports", "/notifications", "/documents", "/requests?approval_status=APPROVED"]) {
    const resp = await page.goto(`${BASE}${path}`);
    await page.waitForLoadState("networkidle");
    expect(resp.status() < 400, `${path}: ${resp.status()}`);
    const html = await page.content();
    for (const s of SECRETS) expect(!html.includes(s), `${path}: видна тайна «${s}»`);
    const o = await overflow(page); expect(o <= 1, `${path}: прокрутка ${o}px`);
  }
  const list = await (await page.request.get(`${BASE}/api/v1/payment-requests?approval_status=APPROVED`)).json();
  expect(list.results.every((r) => r.approval_status === "APPROVED"), "фильтр списка заявок не работает");
  await ctx.close();
});

await browser.close();
console.log(`mobile-real: ${passed} passed, ${failed} failed${fails.length ? "\n  упали: " + fails.join("; ") : ""}`);
process.exit(failed ? 1 : 0);
