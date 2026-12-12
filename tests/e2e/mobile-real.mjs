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

const DEVICES = [["iPhone 13", "phone"], ["Pixel 7", "phone"], ["iPad (gen 7)", "tablet"]];
const ROLES = [["CEO", "m-ceo", "dashboard-ceo"], ["CASHIER", "m-cash", "dashboard-cashier"],
  ["ACCOUNTANT", "m-acc", "dashboard-accountant"], ["REQUESTER", "m-req", "dashboard-own"]];
const SECRETS = ["777123.45", "777 123,45", "888234.56", "888 234,56", "Деньги у директора", "Домашняя касса"];
const browser = await chromium.launch();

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
          expect(role === "CASHIER" && api === "/reservations" ? true : st === 404, `${role} ${api}: ${st}`);
        }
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
  await ctx.close();
});

await browser.close();
console.log(`mobile-real: ${passed} passed, ${failed} failed${fails.length ? "\n  упали: " + fails.join("; ") : ""}`);
process.exit(failed ? 1 : 0);
