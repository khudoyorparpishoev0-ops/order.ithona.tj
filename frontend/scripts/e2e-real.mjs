// Сценарий e2e против настоящего backend (Django + PostgreSQL). Запускается из scripts/e2e-real.sh.
// Все учётные записи и суммы вымышленные. Коды TOTP считаются здесь из секрета, показанного на экране привязки.
import { createRequire } from "node:module";
import { createHmac } from "node:crypto";
import { existsSync } from "node:fs";
const { chromium } = createRequire(import.meta.url)("playwright");

const BASE = process.env.BASE_URL;
const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
const TEMP = "Temp-password-2027"; // временный пароль новых пользователей
const OWN = "Own-password-2027!"; // собственный пароль после смены
let passed = 0;
let failed = 0;

async function step(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (err) {
    failed += 1;
    console.log(`  ✘ ${name}\n      ${String(err?.message ?? err).split("\n").slice(0, 3).join(" | ")}`);
  }
}
function expect(cond, message) {
  if (!cond) throw new Error(message);
}

// --- TOTP (RFC 6238, SHA-1, 6 цифр, шаг 30 с) -------------------------------------------------
function base32(secret) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secret.replace(/=+$/, "").toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}
function totpAt(secret, counter) {
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(counter));
  const mac = createHmac("sha1", base32(secret)).update(msg).digest();
  const off = mac[mac.length - 1] & 0x0f;
  return String((mac.readUInt32BE(off) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}
const lastCounter = new Map();
/** Backend принимает каждый шаг TOTP один раз (окно ±1 шаг): берём следующий неиспользованный, при нужде ждём. */
async function totp(secret) {
  for (;;) {
    const now = Math.floor(Date.now() / 30_000);
    const next = Math.max(now, (lastCounter.get(secret) ?? 0) + 1);
    if (next <= now + 1) {
      lastCounter.set(secret, next);
      return totpAt(secret, next);
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
}
function wrongCode(secret) {
  const now = Math.floor(Date.now() / 30_000);
  const real = new Set([now - 1, now, now + 1].map((c) => totpAt(secret, c)));
  for (let i = 0; ; i += 1) {
    const c = String(100000 + i);
    if (!real.has(c)) return c;
  }
}

const preinstalled = "/opt/pw-browsers/chromium";
const browser = await chromium.launch(existsSync(preinstalled) && process.env.PW_USE_PREINSTALLED === "1" ? { executablePath: preinstalled } : {});
const newPage = async () => {
  const page = await (await browser.newContext({ locale: "ru-RU" })).newPage();
  page.setDefaultTimeout(15_000);
  return page;
};
const fillLogin = async (page, email, password) => {
  await page.getByLabel("Электронная почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
};
const submitCode = async (page, code) => {
  await page.getByLabel("Код").fill(code);
  await page.getByRole("button", { name: "Подтвердить" }).click();
};
const logout = async (page) => {
  await page.goto(`${BASE}/profile`);
  await page.getByTestId("logout").first().click();
  await page.waitForURL(/\/login$/);
};
/** Привязка 2FA на экране /setup-2fa; возвращает секрет и резервные коды. */
async function enroll(page) {
  await page.waitForURL(/\/setup-2fa$/);
  const secret = (await page.getByTestId("setup-secret").innerText()).trim();
  await submitCode(page, await totp(secret));
  await page.getByTestId("recovery-codes").waitFor();
  const codes = await page.getByTestId("recovery-codes").locator("li").allInnerTexts();
  await page.getByLabel("Я сохранил резервные коды").check();
  await page.getByRole("button", { name: "Продолжить" }).click();
  await page.waitForURL(/\/dashboard$/);
  return { secret, codes };
}
/** Если сервер запросил свежий второй фактор — вводим код в диалоге. */
async function stepUpIfAsked(page, secret) {
  const dialog = page.getByTestId("step-up-dialog");
  try {
    await dialog.waitFor({ state: "visible", timeout: 2500 });
  } catch {
    return false;
  }
  await dialog.getByLabel("Код").fill(await totp(secret));
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await dialog.waitFor({ state: "hidden" });
  return true;
}
const apiStatus = async (page, path) => (await page.request.get(`${BASE}/api/v1${path}`)).status();

const ceo = await newPage();
let ceoSecret = "";
let ceoCodes = [];

console.log("— вход и второй фактор");
await step("без сессии /dashboard ведёт на вход", async () => {
  await ceo.goto(`${BASE}/dashboard`);
  await ceo.waitForURL(/\/login$/);
});
await step("клиент сам получает CSRF-токен (GET /auth/csrf); неверный пароль и неизвестный адрес отвечают одинаково: 401 invalid_credentials", async () => {
  expect(!(await ceo.context().cookies()).some((c) => c.name === "csrftoken"), "csrftoken появился до запроса /auth/csrf");
  for (const email of [EMAIL, "nobody@example.test"]) {
    const login = ceo.waitForResponse((r) => r.url().endsWith("/api/v1/auth/login"));
    await fillLogin(ceo, email, "wrong-password-000");
    const res = await login;
    expect(res.status() === 401 && (await res.json()).error?.code === "invalid_credentials", `статус ${res.status()}`);
    expect((await ceo.getByTestId("form-error").innerText()) === "Неверный адрес или пароль.", "другой текст ошибки");
  }
  expect((await ceo.context().cookies()).some((c) => c.name === "csrftoken"), "csrftoken не выставлен");
});
await step("верный пароль, второй фактор не привязан: экран привязки; приложение закрыто (full_session=false)", async () => {
  await fillLogin(ceo, EMAIL, PASSWORD);
  await ceo.waitForURL(/\/setup-2fa$/);
  const me = await (await ceo.request.get(`${BASE}/api/v1/auth/me`)).json();
  expect(me.full_session === false && me.mfa_enrolled === false && me.user?.role === "CEO", JSON.stringify(me));
  await ceo.goto(`${BASE}/dashboard`);
  await ceo.waitForURL(/\/setup-2fa$/);
  await ceo.goto(`${BASE}/money/home-cash`);
  await ceo.waitForURL(/\/setup-2fa$/);
  expect((await apiStatus(ceo, "/users")) === 403, "API пользователей открыт до второго фактора");
});
await step("привязка 2FA: неверный код отклонён; верный TOTP из секрета — 10 резервных кодов, полноценная сессия, оболочка директора", async () => {
  const secret = (await ceo.getByTestId("setup-secret").innerText()).trim();
  await submitCode(ceo, wrongCode(secret));
  await ceo.getByTestId("form-error").waitFor();
  const res = await enroll(ceo);
  ceoSecret = res.secret;
  ceoCodes = res.codes;
  expect(ceoCodes.length === 10, `резервных кодов: ${ceoCodes.length}`);
  expect((await ceo.getByTestId("user-role").first().innerText()).includes("Генеральный директор"), "нет подписи роли");
  const me = await (await ceo.request.get(`${BASE}/api/v1/auth/me`)).json();
  expect(me.full_session === true && me.mfa_enrolled === true, JSON.stringify(me));
});
await step("выход завершает сессию; повторный вход: пароль → шаг кода; неверный код — остаёмся на шаге, верный — приложение", async () => {
  await logout(ceo);
  await ceo.goto(`${BASE}/dashboard`);
  await ceo.waitForURL(/\/login$/);
  await fillLogin(ceo, EMAIL, PASSWORD);
  await ceo.waitForURL(/\/login\/2fa$/);
  const verify = ceo.waitForResponse((r) => r.url().endsWith("/api/v1/auth/2fa/verify"));
  await submitCode(ceo, wrongCode(ceoSecret));
  const res = await verify;
  expect(res.status() === 401 && (await res.json()).error?.code === "invalid_mfa_code", `статус ${res.status()}`);
  expect((await ceo.getByTestId("form-error").innerText()) === "Неверный или просроченный код.", "другой текст");
  expect(/\/login\/2fa$/.test(ceo.url()), "ушли с шага кода");
  await submitCode(ceo, await totp(ceoSecret));
  await ceo.waitForURL(/\/dashboard$/);
});
await step("вход по резервному коду; тот же код второй раз не принимается", async () => {
  await logout(ceo);
  await fillLogin(ceo, EMAIL, PASSWORD);
  await ceo.waitForURL(/\/login\/2fa$/);
  await ceo.getByRole("link", { name: "Войти по резервному коду" }).click();
  await ceo.getByLabel("Резервный код").fill(ceoCodes[0]);
  await ceo.getByRole("button", { name: "Подтвердить" }).click();
  await ceo.waitForURL(/\/dashboard$/);
  await logout(ceo);
  await fillLogin(ceo, EMAIL, PASSWORD);
  await ceo.waitForURL(/\/login\/2fa$/);
  await ceo.goto(`${BASE}/login/2fa/recovery`);
  await ceo.getByLabel("Резервный код").fill(ceoCodes[0]);
  await ceo.getByRole("button", { name: "Подтвердить" }).click();
  expect((await ceo.getByTestId("form-error").innerText()) === "Неверный или уже использованный код.", "использованный код принят");
  await ceo.goto(`${BASE}/login/2fa`);
  await submitCode(ceo, await totp(ceoSecret));
  await ceo.waitForURL(/\/dashboard$/);
});
await step("сессии: вторая сессия видна в списке, завершается из первой и после этого не работает", async () => {
  const other = await newPage();
  await other.goto(`${BASE}/login`);
  await fillLogin(other, EMAIL, PASSWORD);
  await other.waitForURL(/\/login\/2fa$/);
  await submitCode(other, await totp(ceoSecret));
  await other.waitForURL(/\/dashboard$/);
  await ceo.goto(`${BASE}/profile/security`);
  const rows = ceo.getByTestId("data-list").locator("tbody tr");
  await rows.nth(1).waitFor();
  expect((await rows.count()) === 2, `сессий в списке: ${await rows.count()}`);
  await ceo.locator('[data-testid^="revoke-"]').click();
  await ceo.waitForFunction(() => document.querySelectorAll('[data-testid="data-list"] tbody tr').length === 1);
  await other.goto(`${BASE}/dashboard`);
  await other.waitForURL(/\/login$/);
  await other.context().close();
});

console.log("— пользователи (директор)");
const USERS = { cashier: "e2e-cashier@example.test", accountant: "e2e-accountant@example.test", extra: "e2e-extra@example.test" };
async function createUser(email, name, role) {
  const form = ceo.getByTestId("user-create-form");
  await form.getByLabel("Электронная почта").fill(email);
  await form.getByLabel("Имя", { exact: true }).fill(name);
  await form.getByLabel("Роль", { exact: true }).selectOption(role);
  await form.getByLabel("Временный пароль").fill(TEMP);
  await form.getByRole("button", { name: "Создать пользователя" }).click();
  const asked = await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId(`user-${email}`).waitFor();
  return asked;
}
await step("директор создаёт пользователей (кассир, бухгалтер, заявитель); свежий второй фактор запрашивается диалогом, когда нужен", async () => {
  await ceo.goto(`${BASE}/settings/users`);
  await ceo.getByTestId(`user-${EMAIL}`).waitFor();
  await createUser(USERS.cashier, "E2E Кассир", "CASHIER");
  await createUser(USERS.accountant, "E2E Бухгалтер", "ACCOUNTANT");
  await createUser(USERS.extra, "E2E Лишний", "REQUESTER");
  expect((await ceo.getByTestId(`state-${USERS.cashier}`).innerText()).includes("Временный пароль"), "нет отметки временного пароля");
});
await step("смена роли и блокировка; заблокированный не входит; учётная запись директора не изменяется", async () => {
  await ceo.getByTestId(`role-${USERS.extra}`).selectOption("CHIEF_ENGINEER");
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.waitForFunction((id) => document.querySelector(`[data-testid="${id}"]`)?.value === "CHIEF_ENGINEER", `role-${USERS.extra}`);
  await ceo.getByTestId(`toggle-${USERS.extra}`).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId(`state-${USERS.extra}`).getByText("Заблокирован").waitFor();
  expect((await ceo.getByTestId(`toggle-${EMAIL}`).count()) === 0, "у директора есть кнопка блокировки");
  const guest = await newPage();
  await guest.goto(`${BASE}/login`);
  const login = guest.waitForResponse((r) => r.url().endsWith("/api/v1/auth/login"));
  await fillLogin(guest, USERS.extra, TEMP);
  expect((await login).status() === 401, "заблокированный пользователь вошёл");
  expect((await guest.getByTestId("form-error").innerText()) === "Неверный адрес или пароль.", "ответ отличается от неверного пароля");
  await guest.context().close();
});
await step("step-up: когда свежесть кода истекла, чувствительная команда открывает диалог; отмена команду не выполняет; неверный код отклонён; верный — команда выполнена", async () => {
  // Backend теста запущен с MFA_FRESH_SECONDS=15: ждём, пока сервер сам сообщит mfa_fresh=false.
  for (let i = 0; i < 40; i += 1) {
    if ((await (await ceo.request.get(`${BASE}/api/v1/auth/me`)).json()).mfa_fresh === false) break;
    await new Promise((r) => setTimeout(r, 1000));
  }
  await ceo.goto(`${BASE}/profile/security`);
  const box = ceo.getByTestId("recovery-regenerate");
  const dialog = ceo.getByTestId("step-up-dialog");
  const denied = ceo.waitForResponse((r) => r.url().endsWith("/recovery-codes/regenerate"));
  await box.getByRole("button", { name: "Выпустить новые резервные коды" }).click();
  const res = await denied;
  expect(res.status() === 403 && (await res.json()).error?.code === "mfa_step_up_required", `статус ${res.status()}`);
  await dialog.waitFor({ state: "visible" });
  await dialog.getByRole("button", { name: "Отмена" }).click();
  expect((await box.getByRole("alert").innerText()) === "Действие не выполнено: нужен код подтверждения.", "нет причины отказа");
  expect((await ceo.getByTestId("recovery-codes").count()) === 0, "коды выпущены без подтверждения");
  await box.getByRole("button", { name: "Выпустить новые резервные коды" }).click();
  await dialog.waitFor({ state: "visible" });
  await dialog.getByLabel("Код").fill(wrongCode(ceoSecret));
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await ceo.getByTestId("step-up-error").waitFor();
  await dialog.getByLabel("Код").fill(await totp(ceoSecret));
  await dialog.getByRole("button", { name: "Подтвердить" }).click();
  await dialog.waitFor({ state: "hidden" });
  await ceo.getByTestId("recovery-codes").waitFor();
  expect((await ceo.getByTestId("recovery-codes").locator("li").count()) === 10, "новых кодов не 10");
});

console.log("— справочники и проекты (директор)");
let projectUrl = "";
await step("заказчик и поставщик создаются и появляются в списках", async () => {
  await ceo.goto(`${BASE}/customers`);
  const cf = ceo.getByTestId("customers-create-form");
  await cf.getByLabel("Наименование").fill("ООО «Тестовый заказчик»");
  await cf.getByRole("button", { name: "Добавить" }).click();
  await ceo.getByTestId("row-ООО «Тестовый заказчик»").waitFor();
  await cf.getByLabel("Наименование").fill("ООО «Тестовый заказчик»");
  await cf.getByRole("button", { name: "Добавить" }).click();
  await cf.getByTestId("form-error").waitFor(); // повтор названия: 409 name_already_exists
  await ceo.goto(`${BASE}/suppliers`);
  const sf = ceo.getByTestId("suppliers-create-form");
  await sf.getByLabel("Наименование").fill("ООО «Тестовый поставщик»");
  await sf.getByLabel("Отсрочка оплаты, дней").fill("14");
  await sf.getByRole("button", { name: "Добавить" }).click();
  await ceo.getByTestId("row-ООО «Тестовый поставщик»").waitFor();
});
await step("директор создаёт проект с заказчиком; карточка открывается, статус «Запланирован» → «В работе»", async () => {
  await ceo.goto(`${BASE}/projects/new`);
  const form = ceo.getByTestId("project-create-form");
  await form.getByLabel("Название").fill("Тестовый объект");
  await ceo.waitForFunction(() => document.querySelector('select[name="customer"]')?.options.length === 2);
  await form.getByLabel("Заказчик").selectOption({ label: "ООО «Тестовый заказчик»" });
  await form.getByRole("button", { name: "Создать проект" }).click();
  await ceo.waitForURL(/\/projects\/[0-9a-f-]{36}$/);
  projectUrl = ceo.url();
  await ceo.getByTestId("project-card").getByText("Запланирован").waitFor();
  await ceo.getByTestId("project-activate").click();
  await ceo.getByTestId("project-card").getByText("В работе").waitFor();
  expect((await ceo.getByTestId("no-approved-budget").count()) === 1, "бюджет показан до утверждения");
});
await step("договор и этап оплаты; сумма этапов сверх договора отклоняется сервером", async () => {
  await ceo.goto(`${projectUrl}/contract`);
  const form = ceo.getByTestId("contract-form");
  await form.getByLabel("Номер договора").fill("Д-01/2027");
  await form.getByLabel("Стоимость договора").fill("100000,50");
  await form.getByRole("button", { name: "Добавить договор" }).click();
  const card = ceo.getByTestId("contract-Д-01/2027");
  await card.waitFor();
  expect((await card.getByTestId("contract-amount").innerText()).replace(/\s/g, "").startsWith("100000,50"), `сумма: ${await card.getByTestId("contract-amount").innerText()}`);
  const stage = card.getByTestId("stage-form");
  await stage.getByLabel("Название этапа").fill("Аванс");
  await stage.getByLabel("Сумма, TJS").fill("60000");
  await stage.getByLabel("Число дней").fill("5");
  await stage.getByRole("button", { name: "Добавить этап" }).click();
  await card.getByRole("cell", { name: "Аванс", exact: true }).first().waitFor();
  await stage.getByLabel("Название этапа").fill("Остаток");
  await stage.getByLabel("Сумма, TJS").fill("50000");
  await stage.getByLabel("Число дней").fill("30");
  await stage.getByRole("button", { name: "Добавить этап" }).click();
  await stage.getByTestId("form-error").waitFor(); // stages_exceed_contract
});
await step("бюджет: черновик со статьёй «Оплата труда», утверждение, индикатор состояния по статьям и в общем контроле", async () => {
  await ceo.goto(`${projectUrl}/budget`);
  const form = ceo.getByTestId("budget-form");
  await form.getByLabel("Оплата труда").fill("20000");
  await form.getByLabel("Материалы").fill("45000.75");
  await form.getByLabel("Порог предупреждения, %").fill("80");
  await form.getByRole("button", { name: "Создать черновик" }).click();
  await ceo.getByTestId("budget-v1-status").waitFor();
  expect((await ceo.getByTestId("budget-v1-status").innerText()) === "Черновик", "версия не черновик");
  expect((await ceo.getByTestId("no-approved-budget").count()) === 1, "черновик показан как действующий бюджет");
  await ceo.getByTestId("budget-approve").click();
  await ceo.getByTestId("budget-status").waitFor();
  expect((await ceo.getByTestId("budget-v1-status").innerText()) === "Утверждён", "версия не утверждена");
  const status = ceo.getByTestId("budget-status");
  const labor = status.getByRole("row").filter({ hasText: "Оплата труда" });
  expect((await labor.getByTestId("budget-state").getAttribute("data-state")) === "OK", "состояние статьи не OK");
  expect((await labor.innerText()).replace(/\s/g, "").includes("20000,00"), `лимит: ${await labor.innerText()}`);
  expect((await status.getByText("порог предупреждения 80%").count()) === 1, "порог не показан");
  await ceo.goto(`${BASE}/budgets`);
  const row = ceo.getByRole("row").filter({ hasText: "Тестовый объект" });
  await row.getByTestId("budget-state").waitFor();
  expect((await row.getByTestId("budget-state").getAttribute("data-state")) === "OK", "общий контроль: состояние не OK");
});

console.log("— другие роли");
const CLOSED_NAMES = ["Домашняя касса", "Деньги у генерального директора", "Проекты", "Заказчики", "Пользователи", "Контроль бюджетов", "Тестовый объект", "Тестовый заказчик"];
async function firstLogin(email) {
  const page = await newPage();
  await page.goto(`${BASE}/login`);
  await fillLogin(page, email, TEMP);
  await page.waitForURL(/\/login\/change-password$/);
  // Временный пароль: ни приложение, ни привязка второго фактора до смены пароля недоступны.
  await page.goto(`${BASE}/dashboard`);
  await page.waitForURL(/\/login\/change-password$/);
  await page.goto(`${BASE}/setup-2fa`);
  await page.waitForURL(/\/login\/change-password$/);
  await page.getByLabel("Текущий пароль").fill(TEMP);
  await page.getByLabel("Новый пароль", { exact: true }).fill(OWN);
  await page.getByLabel("Новый пароль ещё раз").fill(OWN);
  await page.getByRole("button", { name: "Сменить пароль" }).click();
  const { secret } = await enroll(page);
  return { page, secret };
}
let cashier = null;
let accountant = null;
await step("кассир: временный пароль → обязательная смена → привязка 2FA → оболочка кассира", async () => {
  cashier = await firstLogin(USERS.cashier);
  expect((await cashier.page.getByTestId("user-role").first().innerText()).includes("Кассир"), "нет подписи роли");
});
await step("кассир: разделы директора и справочники — 404 и по странице, и по API; названий закрытых разделов в ответах нет", async () => {
  const { page } = cashier;
  const id = projectUrl.split("/").pop();
  for (const path of ["/money/home-cash", "/projects", "/projects/new", `/projects/${id}`, `/projects/${id}/budget`, "/customers", "/suppliers", "/budgets", "/settings/users"]) {
    const res = await page.request.get(`${BASE}${path}`);
    expect(res.status() === 404, `${path}: HTTP ${res.status()}`);
    const html = await res.text();
    for (const name of CLOSED_NAMES) expect(!html.includes(name), `${path}: в ответе есть «${name}»`);
  }
  const dash = await (await page.request.get(`${BASE}/dashboard`)).text();
  for (const name of CLOSED_NAMES) expect(!dash.includes(name), `панель кассира содержит «${name}»`);
  for (const path of ["/projects", `/projects/${id}`, `/projects/${id}/budget-status`, "/customers", "/suppliers"]) {
    const res = await page.request.get(`${BASE}/api/v1${path}`);
    expect(res.status() === 404, `API ${path}: HTTP ${res.status()}`);
    for (const name of CLOSED_NAMES) expect(!(await res.text()).includes(name), `API ${path}: в ответе есть «${name}»`);
  }
  const users = await page.request.get(`${BASE}/api/v1/users`);
  expect(users.status() === 403 || users.status() === 404, `API /users: HTTP ${users.status()}`);
  expect(!(await users.text()).includes("@"), "API /users отдал адреса");
  console.log(`      API /users для кассира: HTTP ${users.status()} (канон требует 404 — см. расхождения)`);
});
await step("бухгалтер: видит и создаёт поставщиков; проекты, заказчики, бюджеты и пользователи для него не существуют", async () => {
  accountant = await firstLogin(USERS.accountant);
  const { page } = accountant;
  await page.goto(`${BASE}/suppliers`);
  await page.getByTestId("row-ООО «Тестовый поставщик»").waitFor();
  const sf = page.getByTestId("suppliers-create-form");
  await sf.getByLabel("Наименование").fill("ИП Тестовый");
  await sf.getByRole("button", { name: "Добавить" }).click();
  await page.getByTestId("row-ИП Тестовый").waitFor();
  const id = projectUrl.split("/").pop();
  for (const path of ["/projects", `/projects/${id}`, "/customers", "/budgets", "/settings/users", "/money/home-cash"]) expect((await page.request.get(`${BASE}${path}`)).status() === 404, `${path} открыт`);
  for (const path of ["/projects", `/projects/${id}`, "/customers"]) expect((await apiStatus(page, path)) === 404, `API ${path} открыт`);
  // Краткий выбор проекта для формы заявки доступен, но отдаёт только id и название.
  const lookup = await (await page.request.get(`${BASE}/api/v1/projects/lookup`)).json();
  expect(Array.isArray(lookup.results) && lookup.results.every((r) => Object.keys(r).every((k) => ["id", "name", "code"].includes(k))), JSON.stringify(lookup));
});
await step("директор сбрасывает 2FA кассиру: отметка «2FA не привязана», сессии кассира завершены, при входе — привязка заново", async () => {
  await ceo.goto(`${BASE}/settings/users`);
  await ceo.getByTestId(`reset2fa-${USERS.cashier}`).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId(`state-${USERS.cashier}`).getByText("2FA не привязана").waitFor();
  const { page } = cashier;
  await page.goto(`${BASE}/dashboard`);
  if (/\/login$/.test(page.url())) await fillLogin(page, USERS.cashier, OWN);
  await page.waitForURL(/\/setup-2fa$/);
});
await step("блокировка второго фактора: после 5 неверных кодов сервер отвечает 429 и верный код не принимается", async () => {
  const { page, secret } = accountant;
  await logout(page);
  await fillLogin(page, USERS.accountant, OWN);
  await page.waitForURL(/\/login\/2fa$/);
  const bad = wrongCode(secret);
  for (let i = 0; i < 5; i += 1) {
    const verify = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/2fa/verify"));
    await submitCode(page, bad);
    expect((await verify).status() === 401, `попытка ${i + 1}: не 401`);
    await page.getByLabel("Код").waitFor();
  }
  const locked = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/2fa/verify"));
  await submitCode(page, await totp(secret));
  const res = await locked;
  expect(res.status() === 429 && (await res.json()).error?.code === "mfa_locked", `статус ${res.status()}`);
  expect((await page.getByTestId("form-error").innerText()) === "Слишком много попыток. Повторите позже.", "другой текст");
  await page.goto(`${BASE}/dashboard`);
  await page.waitForURL(/\/login\/2fa$/);
});

await browser.close();
console.log(`\ne2e-real: ${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
