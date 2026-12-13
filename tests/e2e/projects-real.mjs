// AGENT-05 (A4-06a): независимый e2e проектов и бюджетов против настоящего backend. Сценарий написан проверяющим,
// а не владельцем модуля: проект → бюджет по статьям → утверждение → заявка сверх лимита блокируется при
// утверждении → разрешение директора с причиной → карточка проекта показывает превышение; бухгалтер, инженер,
// кассир и заявитель бюджета проекта не видят. Данные вымышленные; база fin_e2e_a05p пересоздаётся скриптом.
import { createRequire } from "node:module";
import { createHmac, randomUUID } from "node:crypto";
const require = createRequire(import.meta.url + "/../../frontend/");
const { chromium } = require("playwright");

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

const browser = await chromium.launch();
const sessions = {};
async function login(email) {
  const ctx = await browser.newContext({ locale: "ru-RU" });
  const page = await ctx.newPage(); page.setDefaultTimeout(20000);
  await page.goto(`${BASE}/login`);
  await page.getByLabel("Электронная почта").fill(`${email}@example.test`);
  await page.getByLabel("Пароль").fill(PW);
  await page.getByRole("button", { name: "Войти" }).click();
  await page.getByLabel("Код").fill(await totp(email));
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await page.waitForURL(/\/dashboard$/);
  sessions[email] = page;
  return page;
}
const csrf = async (page) => (await page.context().cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
async function api(page, method, path, data) {
  const headers = { "X-CSRFToken": await csrf(page), "Idempotency-Key": randomUUID(), Referer: `${BASE}/` };
  const r = await page.request.fetch(`${BASE}/api/v1${path}`, { method, data, headers });
  let body = null; try { body = await r.json(); } catch { /* пусто */ }
  return { status: r.status(), body };
}
async function stepUp(page, email) { // свежий второй фактор для команд директора, если сервер его потребует
  const r = await api(page, "POST", "/auth/2fa/step-up", { code: await totp(email) });
  expect(r.status < 300, `step-up: ${r.status} ${JSON.stringify(r.body)}`);
}
// Команда директора: при требовании свежего второго фактора — подтвердить и повторить ровно один раз.
async function ceoApi(method, path, data) {
  const page = sessions["p-ceo"];
  let r = await api(page, method, path, data);
  if (r.status === 403 && /mfa|step/i.test(JSON.stringify(r.body))) { await stepUp(page, "p-ceo"); r = await api(page, method, path, data); }
  return r;
}

let projectId = "", requestId = "";
const LIMIT = "100.00", REQUEST = "150.00";

await step("директор: проект создаётся в интерфейсе, карточка открывается, статус «Запланирован» → «В работе», бюджета нет", async () => {
  const ceo = await login("p-ceo");
  await ceo.goto(`${BASE}/projects/new`);
  const form = ceo.getByTestId("project-create-form");
  await form.getByLabel("Название").fill("QA-объект независимой проверки");
  await ceo.waitForFunction(() => (document.querySelector('select[name="customer"]')?.options.length ?? 0) >= 2);
  await form.getByLabel("Заказчик").selectOption({ label: "ООО «QA Заказчик»" });
  await form.getByRole("button", { name: "Создать проект" }).click();
  await ceo.waitForURL(/\/projects\/[0-9a-f-]{36}$/);
  projectId = ceo.url().split("/").pop();
  await ceo.getByTestId("project-card").getByText("Запланирован").waitFor();
  await ceo.getByTestId("project-activate").click();
  await ceo.getByTestId("project-card").getByText("В работе").waitFor();
  expect((await ceo.getByTestId("no-approved-budget").count()) === 1, "до утверждения показан действующий бюджет");
  const p = await ceoApi("GET", `/projects/${projectId}`);
  expect(p.status === 200 && p.body.status === "ACTIVE", `проект в API: ${JSON.stringify(p.body)}`);
});

await step("директор: бюджет по статьям — черновик не действует, утверждение делает его действующим; лимит статьи «Материалы» 100,00", async () => {
  const ceo = sessions["p-ceo"];
  await ceo.goto(`${BASE}/projects/${projectId}/budget`);
  const form = ceo.getByTestId("budget-form");
  await form.getByLabel("Материалы").fill("100");
  await form.getByLabel("Оплата труда").fill("50");
  await form.getByLabel("Порог предупреждения, %").fill("80");
  await form.getByRole("button", { name: "Создать черновик" }).click();
  await ceo.getByTestId("budget-v1-status").waitFor();
  expect((await ceo.getByTestId("budget-v1-status").innerText()) === "Черновик", "версия не черновик");
  const draft = await ceoApi("GET", `/projects/${projectId}/budget-status`);
  expect(draft.body.budget_id === null, `черновик учтён как действующий: ${JSON.stringify(draft.body)}`);
  await ceo.getByTestId("budget-approve").click();
  await ceo.getByTestId("budget-status").waitFor();
  const st = await ceoApi("GET", `/projects/${projectId}/budget-status`);
  const mat = st.body.items.find((i) => i.budget_item === "MATERIALS");
  expect(mat && mat.limit === LIMIT && mat.occupied === "0.00" && mat.state === "OK", `статья: ${JSON.stringify(mat)}`);
  expect(st.body.warn_threshold_pct === 80, `порог: ${st.body.warn_threshold_pct}`);
});

await step("заявитель: заявка 150,00 по статье «Материалы» проекта; ответ заявителю не содержит лимита и занятости бюджета", async () => {
  const req = await login("p-req");
  const r = await api(req, "POST", "/payment-requests", {
    purpose: "QA: материалы сверх бюджета", expense_category_id: SEED.category, requested_amount: REQUEST,
    supplier_id: SEED.supplier, project_id: projectId,
    items: [{ name: "Кабель", quantity: "1", unit: "бухта", price: REQUEST }],
  });
  expect(r.status === 201, `создание: ${r.status} ${JSON.stringify(r.body)}`);
  requestId = r.body.id;
  const s = await api(req, "POST", `/payment-requests/${requestId}/submit`);
  expect(s.status === 200, `отправка: ${s.status} ${JSON.stringify(s.body)}`);
  const card = JSON.stringify((await api(req, "GET", `/payment-requests/${requestId}`)).body);
  for (const k of ["\"limit\"", "\"occupied\"", "\"available\"", "warn_threshold"]) expect(!card.includes(k), `заявителю видно ${k}`);
  for (const path of [`/projects/${projectId}`, `/projects/${projectId}/budget-status`, `/projects/${projectId}/budgets`]) {
    expect((await api(req, "GET", path)).status === 404, `заявителю открыт ${path}`);
  }
});

await step("директор: утверждение сверх лимита блокируется (422 budget_exceeded), без причины разрешение не принимается, заявка остаётся на согласовании", async () => {
  const r = await ceoApi("POST", `/payment-requests/${requestId}/approve`, {});
  expect(r.status === 422 && r.body?.error?.code === "budget_exceeded", `без разрешения: ${r.status} ${JSON.stringify(r.body)}`);
  const noReason = await ceoApi("POST", `/payment-requests/${requestId}/approve`, { allow_budget_overrun: true, overrun_reason: "" });
  expect(noReason.status === 422 && noReason.body?.error?.code === "reason_required", `без причины: ${noReason.status} ${JSON.stringify(noReason.body)}`);
  const card = await ceoApi("GET", `/payment-requests/${requestId}`);
  expect(card.body.approval_status === "SUBMITTED", `статус после отказов: ${card.body.approval_status}`);
  const ov = await ceoApi("GET", `/projects/${projectId}/budget-overruns`);
  expect(ov.body.results.length === 0, `после отказов записано разрешение: ${JSON.stringify(ov.body)}`);
  const st = await ceoApi("GET", `/projects/${projectId}/budget-status`);
  expect(st.body.items.find((i) => i.budget_item === "MATERIALS").occupied === "0.00", "отклонённая попытка заняла бюджет");
});

await step("директор: разрешение с причиной — заявка утверждена, превышение 50,00 записано, статья «Превышено», занято 150,00; повтор утверждения не создаёт второго разрешения", async () => {
  const r = await ceoApi("POST", `/payment-requests/${requestId}/approve`, { allow_budget_overrun: true, overrun_reason: "QA: учебное превышение" });
  expect(r.status === 200, `утверждение: ${r.status} ${JSON.stringify(r.body)}`);
  const card = await ceoApi("GET", `/payment-requests/${requestId}`);
  expect(card.body.approval_status === "APPROVED" && card.body.budget_overrun === true, `карточка: ${JSON.stringify({ a: card.body.approval_status, o: card.body.budget_overrun })}`);
  const ov = await ceoApi("GET", `/projects/${projectId}/budget-overruns`);
  expect(ov.body.results.length === 1 && ov.body.results[0].amount === "50.00", `разрешения: ${JSON.stringify(ov.body)}`);
  // Повтор утверждения утверждённой заявки — идемпотентен по состоянию (200 без изменений): проверяем отсутствие побочных эффектов.
  const reservedBefore = JSON.stringify((await ceoApi("GET", `/payment-requests/${requestId}`)).body.totals ?? null);
  const again = await ceoApi("POST", `/payment-requests/${requestId}/approve`, { allow_budget_overrun: true, overrun_reason: "повтор", approved_amount: "999.00" });
  expect(again.status < 500, `повтор: ${again.status}`);
  const after = (await ceoApi("GET", `/payment-requests/${requestId}`)).body;
  expect(after.approved_amount === REQUEST, `повтор изменил утверждённую сумму: ${after.approved_amount}`);
  expect(JSON.stringify(after.totals ?? null) === reservedBefore, "повтор изменил показатели заявки");
  expect((await ceoApi("GET", `/projects/${projectId}/budget-overruns`)).body.results.length === 1, "повтор создал второе разрешение");
  const st = await ceoApi("GET", `/projects/${projectId}/budget-status`);
  const mat = st.body.items.find((i) => i.budget_item === "MATERIALS");
  expect(mat.occupied === "150.00" && mat.available === "-50.00" && mat.state === "EXCEEDED", `статья: ${JSON.stringify(mat)}`);
});

await step("директор: карточка проекта в интерфейсе показывает статью «Материалы» в состоянии «Превышено»; общий контроль бюджетов — тоже", async () => {
  const ceo = sessions["p-ceo"];
  await ceo.goto(`${BASE}/projects/${projectId}/budget`);
  const row = ceo.getByTestId("budget-status").getByRole("row").filter({ hasText: "Материалы" });
  await row.getByTestId("budget-state").waitFor();
  expect((await row.getByTestId("budget-state").getAttribute("data-state")) === "EXCEEDED", "статья не «Превышено» в интерфейсе");
  expect((await row.innerText()).replace(/\s/g, "").includes("150,00"), `занятость в интерфейсе: ${await row.innerText()}`);
  await ceo.goto(`${BASE}/budgets`);
  const r2 = ceo.getByRole("row").filter({ hasText: "QA-объект независимой проверки" });
  await r2.getByTestId("budget-state").waitFor();
  expect((await r2.getByTestId("budget-state").getAttribute("data-state")) === "EXCEEDED", "общий контроль не показывает превышение");
});

for (const [email, role] of [["p-acc", "бухгалтер"], ["p-eng", "главный инженер"], ["p-cash", "кассир"]]) {
  await step(`${role}: проект, бюджет, разрешения превышения и общий контроль — 404 по странице и API; краткий справочник — только id и название`, async () => {
    const page = await login(email);
    for (const path of ["/projects", `/projects/${projectId}`, `/projects/${projectId}/budget`, "/budgets"]) {
      const res = await page.request.get(`${BASE}${path}`);
      expect(res.status() === 404, `${path}: HTTP ${res.status()}`);
      const html = await res.text();
      for (const s of ["QA-объект независимой проверки", "budget-state", "Превышено"]) expect(!html.includes(s), `${path}: в ответе «${s}»`);
    }
    for (const path of [`/projects/${projectId}`, `/projects/${projectId}/budget-status`, `/projects/${projectId}/budgets`, `/projects/${projectId}/budget-overruns`]) {
      expect((await api(page, "GET", path)).status === 404, `API ${path} открыт`);
    }
    expect((await api(page, "POST", `/projects/${projectId}/budget-overruns`, { budget_item: "MATERIALS", amount: "1.00", reason: "x" })).status === 404, "разрешение превышения доступно");
    const lk = await api(page, "GET", "/projects/lookup");
    if (lk.status === 200) {
      const extra = lk.body.results.flatMap((r) => Object.keys(r)).filter((k) => !["id", "name"].includes(k));
      expect(extra.length === 0, `краткий справочник отдаёт лишние поля сверх матрицы G-03 (id, name): ${[...new Set(extra)].join(", ")}`);
    }
    await page.context().close();
  });
}

await browser.close();
console.log(`projects-real: ${passed} passed, ${failed} failed${fails.length ? "\n  упали: " + fails.join("; ") : ""}`);
process.exit(failed ? 1 : 0);
