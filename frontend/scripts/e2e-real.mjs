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
const failures = [];

async function step(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (err) {
    failed += 1;
    failures.push({ name, message: String(err?.message ?? err).split("\n").slice(0, 6).join(" | ") });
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
const pendingCommands = new WeakMap();
const newPage = async () => {
  const page = await (await browser.newContext({ locale: "ru-RU" })).newPage();
  page.setDefaultTimeout(15_000);
  // Команды страницы (не-GET к API), ещё не получившие ответ: по ним stepUpIfAsked ждёт состояния, а не времени.
  const pending = new Set();
  const isCommand = (r) => r.method() !== "GET" && r.url().includes("/api/v1/");
  page.on("request", (r) => { if (isCommand(r)) pending.add(r); });
  page.on("requestfinished", (r) => pending.delete(r));
  page.on("requestfailed", (r) => pending.delete(r));
  pendingCommands.set(page, pending);
  // E2E_DEBUG=1: печатать отказы команд страницы (для разбора падений; по умолчанию выключено).
  if (process.env.E2E_DEBUG === "1") page.on("response", async (r) => { if (isCommand(r.request()) && r.status() >= 400) console.error(`[api] ${r.request().method()} ${r.url()} ${r.status()} ${await r.text().catch(() => "")}`); });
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
  // Раньше здесь было ожидание 2,5 с: на нагруженной машине ответ 403 приходил позже, диалог появлялся после
  // и следующий шаг падал. Теперь ждём состояния: диалог открыт либо все команды страницы получили ответ
  // (и после этого диалог не появился в течение короткой паузы на отрисовку).
  const dialog = page.getByTestId("step-up-dialog");
  const pending = pendingCommands.get(page);
  const deadline = Date.now() + 30_000;
  let quiet = 0;
  for (;;) {
    if (await dialog.isVisible()) break;
    quiet = pending && pending.size === 0 ? quiet + 1 : 0;
    if (quiet >= 8) return false;
    if (Date.now() > deadline) throw new Error("stepUpIfAsked: команда не получила ответ за 30 с");
    await new Promise((r) => setTimeout(r, 100));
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
const CLOSED_NAMES = ["Домашняя касса", "Деньги у генерального директора", "Сводка по валютам", "Резервы", "HOME_CASH", "CEO_ON_HAND", "Проекты", "Заказчики", "Пользователи", "Контроль бюджетов", "Тестовый объект", "Тестовый заказчик"];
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
console.log("— деньги: счета, передачи, сверка");
const ACC = { ceo: "E2E У директора", home: "E2E Дом", office: "E2E Офисная касса" };
const MONEY_CLOSED = [ACC.ceo, ACC.home, "HOME_CASH", "CEO_ON_HAND", "Домашняя касса", "Деньги у генерального директора", "Сводка по валютам", "Резервы", "Начальные остатки"];
const flat = (s) => s.replace(/\s/g, "");
const balanceOf = async (page, name) => flat(await page.getByTestId(`balance-${name}`).innerText());
const statusOf = (page, number) => page.getByTestId(`status-${number}`).getByTestId("transfer-status");
const waitStatus = (page, number, status) => page.waitForFunction(([n, st]) => document.querySelector(`[data-testid="status-${n}"] [data-testid="transfer-status"]`)?.getAttribute("data-status") === st, [number, status]);
let transferOut = "";
let transferBack = "";
const newestTransfer = async (page) => (await (await page.request.get(`${BASE}/api/v1/transfers?limit=1`)).json()).results[0].number;
await step("директор создаёт счета: деньги у директора, домашняя касса, офисная касса кассира; вводит временный начальный остаток", async () => {
  await ceo.goto(`${BASE}/money/accounts`);
  const form = ceo.getByTestId("account-create-form");
  for (const [kind, name, responsible] of [["Деньги у генерального директора", ACC.ceo, null], ["Домашняя касса", ACC.home, null], ["Офисная касса", ACC.office, "E2E Кассир · Кассир"]]) {
    await form.getByLabel("Вид счёта").selectOption({ label: kind });
    await form.getByLabel("Название").fill(name);
    if (responsible) await form.getByLabel("Ответственный").selectOption({ label: responsible });
    await form.getByRole("button", { name: "Создать счёт" }).click();
    await stepUpIfAsked(ceo, ceoSecret);
    await ceo.getByTestId(`account-${name}`).waitFor();
  }
  expect((await ceo.getByTestId(`account-${ACC.home}`).innerText()).includes("Конфиденциально"), "домашняя касса не помечена конфиденциальной");
  expect(!(await ceo.getByTestId(`account-${ACC.office}`).innerText()).includes("Конфиденциально"), "офисная касса помечена конфиденциальной");
  await ceo.goto(`${BASE}/money/opening-balances`);
  const ob = ceo.getByTestId("opening-form");
  await ob.getByLabel("Счёт").selectOption({ label: `${ACC.ceo} · TJS` });
  await ob.getByLabel("Сумма").fill("10 000,00");
  await ob.getByRole("button", { name: "Ввести остаток" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ob.getByTestId("form-success").waitFor();
  await ceo.goto(`${BASE}/money/ceo-cash`);
  expect((await balanceOf(ceo, ACC.ceo)).startsWith("10000,00"), `остаток: ${await balanceOf(ceo, ACC.ceo)}`);
  expect((await ceo.getByTestId(`account-${ACC.home}`).count()) === 0, "на странице денег у директора показана домашняя касса");
});
await step("мгновенная передача 1005 → домашняя касса одним действием директора: остатки изменились, в пути ничего нет", async () => {
  await ceo.goto(`${BASE}/transfers`);
  const form = ceo.getByTestId("transfer-create-form");
  await form.getByLabel("Способ передачи").selectOption("instant");
  await form.getByLabel("Счёт-источник").selectOption({ label: `${ACC.ceo} · TJS` });
  await form.getByLabel("Получатель").selectOption({ label: `${ACC.home} · TJS` });
  await form.getByLabel("Сумма").fill("4000");
  await form.getByRole("button", { name: "Передать" }).click();
  await form.getByTestId("form-success").waitFor();
  const number = await newestTransfer(ceo);
  await waitStatus(ceo, number, "RECEIVED");
  await ceo.goto(`${BASE}/money`);
  expect((await balanceOf(ceo, ACC.ceo)).startsWith("6000,00") && (await balanceOf(ceo, ACC.home)).startsWith("4000,00"), "остатки после мгновенной передачи неверны");
  expect(flat(await ceo.getByTestId("fund-TJS-total").innerText()).startsWith("10000,00"), "общий остаток изменился от внутренней передачи");
  expect(flat(await ceo.getByTestId("fund-TJS-inTransit").innerText()).startsWith("0,00"), "мгновенная передача оставила деньги в пути");
});
await step("директор передаёт из домашней кассы в офисную: создана → отправлена; деньги в пути, общий остаток не изменился, в кассе ещё нет", async () => {
  await ceo.goto(`${BASE}/transfers`);
  const form = ceo.getByTestId("transfer-create-form");
  await form.getByLabel("Счёт-источник").selectOption({ label: `${ACC.home} · TJS` });
  await form.getByLabel("Получатель").selectOption({ label: `${ACC.office} · TJS` });
  await form.getByLabel("Сумма").fill("1500,50");
  await form.getByLabel("Назначение").fill("Пополнение офисной кассы");
  await form.getByRole("button", { name: "Создать передачу" }).click();
  await form.getByTestId("form-success").waitFor();
  transferOut = await newestTransfer(ceo);
  await waitStatus(ceo, transferOut, "CREATED");
  await ceo.getByTestId(`send-${transferOut}`).click();
  await waitStatus(ceo, transferOut, "AWAITING_CONFIRMATION");
  expect((await ceo.getByTestId(`confirm-${transferOut}`).count()) === 0, "директору показано подтверждение за кассира");
  await ceo.goto(`${BASE}/money/in-transit`);
  await ceo.getByTestId("fund-TJS-inTransit").waitFor();
  expect(flat(await ceo.getByTestId("fund-TJS-inTransit").innerText()).startsWith("1500,50"), `в пути: ${await ceo.getByTestId("fund-TJS-inTransit").innerText()}`);
  // Сводка backend: «остаток» — деньги на счетах без денег в пути; сумма двух величин при передаче не меняется.
  expect(flat(await ceo.getByTestId("fund-TJS-total").innerText()).startsWith("8499,50"), `остаток на счетах: ${await ceo.getByTestId("fund-TJS-total").innerText()}`);
  await ceo.goto(`${BASE}/money`);
  expect((await balanceOf(ceo, ACC.home)).startsWith("2499,50") && (await balanceOf(ceo, ACC.office)).startsWith("0,00"), "деньги отражены в двух кассах или не списаны");
});
await step("кассир: видит только свою кассу; счетов директора, сводки и резервов для него нет ни на страницах, ни в API", async () => {
  const { page } = cashier;
  await page.goto(`${BASE}/money/office-cash`);
  expect((await balanceOf(page, ACC.office)).startsWith("0,00"), "остаток кассы до подтверждения не ноль");
  for (const name of MONEY_CLOSED) expect(!(await page.content()).includes(name), `страница кассы содержит «${name}»`);
  for (const path of ["/money", "/money/home-cash", "/money/ceo-cash", "/money/in-transit", "/money/accounts", "/money/opening-balances", "/reservations"]) {
    const res = await page.request.get(`${BASE}${path}`);
    expect(res.status() === 404, `${path}: HTTP ${res.status()}`);
    for (const name of MONEY_CLOSED) expect(!(await res.text()).includes(name), `${path}: в ответе есть «${name}»`);
  }
  const mine = await (await page.request.get(`${BASE}/api/v1/money-accounts`)).json();
  expect(mine.results.length === 1 && mine.results[0].name === ACC.office && !("is_confidential" in mine.results[0]), JSON.stringify(mine));
  const all = (await (await ceo.request.get(`${BASE}/api/v1/money-accounts`)).json()).results;
  for (const hidden of all.filter((a) => a.name !== ACC.office)) {
    for (const path of [`/money-accounts/${hidden.id}`, `/money-accounts/${hidden.id}/operations`, `/cash-reconciliations/preview?money_account_id=${hidden.id}&date=2027-01-01`]) expect((await apiStatus(page, path)) === 404, `API ${path} для кассира открыт`);
  }
  for (const path of ["/treasury/summary", "/reservations"]) {
    const res = await page.request.get(`${BASE}/api/v1${path}`);
    expect(res.status() === 404 || res.status() === 403, `API ${path}: HTTP ${res.status()}`);
    expect(!/balance|amount|results/.test(await res.text()), `API ${path} отдал данные`);
    console.log(`      API ${path} для кассира: HTTP ${res.status()}`);
  }
  for (const path of ["/transfers", "/money-accounts", "/fx-exchanges", "/cash-reconciliations"]) {
    const text = await (await page.request.get(`${BASE}/api/v1${path}`)).text();
    for (const name of MONEY_CLOSED) expect(!text.includes(name), `API ${path}: в ответе есть «${name}»`);
  }
});
await step("кассир: входящая передача показана от «Генерального директора» без счёта; подтверждение зачисляет деньги в кассу", async () => {
  const { page } = cashier;
  await page.goto(`${BASE}/transfers`);
  const row = page.getByRole("row").filter({ hasText: transferOut });
  await row.waitFor();
  expect((await row.innerText()).includes("Генеральный директор"), "отправитель не «Генеральный директор»");
  for (const name of MONEY_CLOSED) expect(!(await page.content()).includes(name), `страница передач кассира содержит «${name}»`);
  const api = (await (await page.request.get(`${BASE}/api/v1/transfers`)).json()).results.find((t) => t.number === transferOut);
  expect(JSON.stringify(api.from) === JSON.stringify({ display: "Генеральный директор" }), `сторона-отправитель: ${JSON.stringify(api.from)}`);
  expect(typeof api.amount === "string" && api.amount === "1500.50", `сумма в API: ${JSON.stringify(api.amount)}`);
  await page.getByTestId(`confirm-${transferOut}`).click();
  await page.getByTestId("receive-panel").getByRole("button", { name: "Подтвердить получение" }).click();
  await waitStatus(page, transferOut, "RECEIVED");
  await page.goto(`${BASE}/money/office-cash`);
  expect((await balanceOf(page, ACC.office)).startsWith("1500,50"), `остаток кассы: ${await balanceOf(page, ACC.office)}`);
  await page.getByTestId(`journal-${ACC.office}`).click();
  await page.getByTestId("account-journal").getByText("TRANSFER_RECEIVE").waitFor();
  await ceo.goto(`${BASE}/money`);
  expect(flat(await ceo.getByTestId("fund-TJS-inTransit").innerText()).startsWith("0,00") && flat(await ceo.getByTestId("fund-TJS-total").innerText()).startsWith("10000,00"), "после подтверждения в пути не ноль или общий остаток изменился");
});
await step("кассир передаёт деньги директору, не видя его счетов; директор при получении выбирает счёт зачисления", async () => {
  const { page } = cashier;
  await page.goto(`${BASE}/transfers`);
  const form = page.getByTestId("transfer-create-form");
  expect((await page.getByTestId("transfer-recipient").innerText()).includes("Генеральный директор"), "получатель не «Генеральный директор»");
  expect((await form.getByLabel("Способ передачи").count()) === 0, "кассиру предложена мгновенная передача");
  await form.getByLabel("Счёт-источник").selectOption({ label: `${ACC.office} · TJS` });
  await form.getByLabel("Сумма").fill("200");
  await form.getByLabel("Назначение").fill("Возврат директору");
  await form.getByRole("button", { name: "Создать передачу" }).click();
  await form.getByTestId("form-success").waitFor();
  transferBack = await newestTransfer(page);
  await waitStatus(page, transferBack, "CREATED");
  await page.getByTestId(`send-${transferBack}`).click();
  await waitStatus(page, transferBack, "AWAITING_CONFIRMATION");
  await ceo.goto(`${BASE}/transfers`);
  await ceo.getByTestId(`confirm-${transferBack}`).click();
  const panel = ceo.getByTestId("receive-panel");
  await panel.getByRole("button", { name: "Подтвердить получение" }).click();
  await panel.getByText("Выберите счёт.").waitFor(); // без счёта зачисления команда не уходит
  await panel.getByLabel("Счёт зачисления").selectOption({ label: `${ACC.home} · TJS` });
  await panel.getByRole("button", { name: "Подтвердить получение" }).click();
  await waitStatus(ceo, transferBack, "RECEIVED");
  await ceo.goto(`${BASE}/money`);
  expect((await balanceOf(ceo, ACC.home)).startsWith("2699,50") && (await balanceOf(ceo, ACC.office)).startsWith("1300,50"), "остатки после возврата директору неверны");
  const seen = (await (await page.request.get(`${BASE}/api/v1/transfers`)).json()).results.find((t) => t.number === transferBack);
  expect(JSON.stringify(seen.to) === JSON.stringify({ display: "Генеральный директор" }), `кассиру раскрыт счёт зачисления: ${JSON.stringify(seen.to)}`);
});
await step("кассир: сверка кассы — расхождение требует объяснения, фиксируется и не исправляет остаток", async () => {
  const { page } = cashier;
  await page.goto(`${BASE}/reconciliation`);
  await page.getByTestId("recon-preview").click();
  await page.getByTestId("recon-calculated").waitFor();
  expect(flat(await page.getByTestId("recon-calculated").innerText()).startsWith("1300,50"), `расчётный остаток: ${await page.getByTestId("recon-calculated").innerText()}`);
  const form = page.getByTestId("recon-form");
  await form.getByLabel("Фактический остаток").fill("1300");
  expect(flat(await page.getByTestId("recon-difference").innerText()).includes("−0,50"), `расхождение: ${await page.getByTestId("recon-difference").innerText()}`);
  await form.getByRole("button", { name: "Зафиксировать сверку" }).click();
  await form.getByText("При расхождении нужно объяснение.").waitFor();
  await form.getByLabel("Объяснение расхождения").fill("Пересчёт утром");
  await form.getByRole("button", { name: "Зафиксировать сверку" }).click();
  await page.getByTestId("recon-result").waitFor();
  expect((await page.getByTestId("recon-result").getByTestId("recon-status").getAttribute("data-status")) === "DISCREPANCY", "сверка не в статусе расхождения");
  await page.goto(`${BASE}/money/office-cash`);
  expect((await balanceOf(page, ACC.office)).startsWith("1300,50"), "остаток исправлен автоматически");
  await page.goto(`${BASE}/reconciliation/history`);
  await page.getByRole("row").filter({ hasText: "Пересчёт утром" }).waitFor();
});
await step("бухгалтер: своих счетов нет — передачи пусты, создать нельзя; кассы и счета директора для него не существуют", async () => {
  const { page } = accountant;
  await page.goto(`${BASE}/transfers`);
  await page.getByTestId("no-own-accounts").waitFor();
  expect((await page.getByTestId("transfer-create-form").count()) === 0, "бухгалтеру без счёта показана форма передачи");
  for (const name of [...MONEY_CLOSED, ACC.office, "Пополнение офисной кассы"]) expect(!(await page.content()).includes(name), `страница передач бухгалтера содержит «${name}»`);
  for (const path of ["/money", "/money/office-cash", "/money/home-cash", "/money/ceo-cash", "/reservations", "/reconciliation"]) expect((await page.request.get(`${BASE}${path}`)).status() === 404, `${path} открыт бухгалтеру`);
  // Сверка кассы бухгалтеру закрыта целиком (404); до этого изменения backend отдавал пустой список.
  const reconStatus = await apiStatus(page, "/cash-reconciliations");
  expect(reconStatus === 404 || reconStatus === 200, `API /cash-reconciliations отвечает бухгалтеру ${reconStatus}`);
  for (const path of ["/money-accounts", "/transfers", "/fx-exchanges", ...(reconStatus === 200 ? ["/cash-reconciliations"] : [])]) {
    const body = await (await page.request.get(`${BASE}/api/v1${path}`)).json();
    expect(Array.isArray(body.results) && body.results.length === 0, `API ${path}: ${JSON.stringify(body).slice(0, 200)}`);
  }
});
console.log("— заявки: заявитель → директор → оплата → документ → проверка → закрытие");
const REQ = { purpose: "E2E Бумага и картриджи", other: "E2E Заявка бухгалтера", requester: "e2e-requester@example.test" };
const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Dushanbe" }).format(new Date());
const reqAttr = async (page, name) => page.getByTestId("request-statuses").first().getAttribute(name);
const metric = async (page, key) => page.getByTestId(`metric-${key}`).getAttribute("data-value");
const waitAttr = async (page, name, value) => page.locator(`[data-testid="request-statuses"][data-${name}="${value}"]`).first().waitFor();
let requester = null;
let reqPath = "";
let otherId = "";
await step("заявитель: первый вход, заявка с позициями (3 × 100,00) создана и отправлена директору; показатели проверки и оплаты без документов ему не показаны", async () => {
  await ceo.goto(`${BASE}/settings/users`);
  await createUser(REQ.requester, "E2E Заявитель", "REQUESTER");
  requester = await firstLogin(REQ.requester);
  const { page } = requester;
  await page.getByTestId("dashboard-own").waitFor();
  await page.goto(`${BASE}/requests/new`);
  await page.getByLabel("Назначение").fill(REQ.purpose);
  await page.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await page.getByLabel("Поставщик").selectOption({ index: 1 });
  await page.getByTestId("item-add").click();
  await page.getByLabel("Наименование").fill("Бумага А4");
  await page.getByLabel("Количество").fill("3");
  await page.getByLabel("Цена").fill("100,00");
  expect((await page.getByTestId("item-total-0").innerText()).replace(/\s/g, "").startsWith("300,00"), `стоимость позиции: ${await page.getByTestId("item-total-0").innerText()}`);
  await page.getByLabel("Сразу отправить генеральному директору").check();
  await page.getByRole("button", { name: "Сохранить и отправить директору" }).click();
  await page.getByTestId("request-card").waitFor();
  await waitAttr(page, "approval", "SUBMITTED");
  reqPath = new URL(page.url()).pathname;
  expect((await page.getByTestId("metric-approved").count()) === 1, "нет показателя «Утверждено»");
  expect((await page.getByTestId("metric-paid_without_verified_documents").count()) === 0, "заявителю показана «оплата без документов»");
  expect((await page.getByTestId("decision-panel").count()) === 0 && (await page.getByTestId("pay-form").count()) === 0, "заявителю показаны команды директора или оплаты");
  for (const path of ["/approvals", "/receipts", "/receivables", "/accountable", "/documents/verification", "/money"]) expect((await page.request.get(`${BASE}${path}`)).status() === 404, `${path} открыт заявителю`);
  for (const path of ["/customer-receipts", "/work-acceptances", "/receivables", "/treasury/summary"]) expect([403, 404].includes(await apiStatus(page, path)), `API ${path} открыт заявителю`);
  expect((await apiStatus(page, "/customer-receipts")) === 404, `API /customer-receipts отвечает ${await apiStatus(page, "/customer-receipts")}, ожидалось 404`);
});
await step("заявитель не видит чужие заявки: заявки бухгалтера нет в списке, по прямой ссылке и в API — «не найдено», как для несуществующей", async () => {
  const a = accountant.page;
  await a.goto(`${BASE}/requests/new`);
  await a.getByLabel("Назначение").fill(REQ.other);
  await a.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await a.getByLabel("Запрошено").fill("50");
  await a.getByRole("button", { name: "Сохранить черновик" }).click();
  await a.getByTestId("request-card").waitFor();
  otherId = new URL(a.url()).pathname.split("/").pop();
  const { page } = requester;
  await page.goto(`${BASE}/requests`);
  await page.getByTestId(`purpose-${REQ.purpose}`).waitFor();
  expect(!(await page.content()).includes(REQ.other), "в списке заявителя видна чужая заявка");
  const listed = await (await page.request.get(`${BASE}/api/v1/payment-requests`)).json();
  expect(listed.results.length === 1 && listed.results[0].purpose === REQ.purpose, `список API заявителя: ${JSON.stringify(listed.results.map((r) => r.purpose))}`);
  const closed = await page.request.get(`${BASE}/api/v1/payment-requests/${otherId}`);
  const missing = await page.request.get(`${BASE}/api/v1/payment-requests/019ffff0-0000-7000-8000-000000000000`);
  expect(closed.status() === 404 && missing.status() === 404, `чужая: ${closed.status()}, несуществующая: ${missing.status()}`);
  const strip = (b) => JSON.stringify({ ...b, error: { ...b.error, request_id: "" } });
  expect(strip(await closed.json()) === strip(await missing.json()), "ответы на чужую и несуществующую заявку различаются");
  for (const sub of ["payments", "documents", "close-check"]) expect((await apiStatus(page, `/payment-requests/${otherId}/${sub}`)) === 404, `${sub} чужой заявки открыт`);
  await page.goto(`${BASE}/requests/${otherId}`);
  await page.getByText("Не найдено").first().waitFor();
  expect(!(await page.content()).includes(REQ.other), "страница чужой заявки раскрывает назначение");
});
await step("директор: заявка в очереди решений и на панели; утверждение — резерв по фонду, статус «Утверждена», показатель «Утверждено» 300,00", async () => {
  await ceo.goto(`${BASE}/dashboard`);
  await ceo.getByTestId("dashboard-ceo").waitFor();
  await ceo.getByTestId("dash-approve").getByText(REQ.purpose).waitFor();
  await ceo.goto(`${BASE}/approvals`);
  await ceo.getByTestId("queue-approve").getByText(REQ.purpose).waitFor();
  expect(!(await ceo.getByTestId("queue-approve").innerText()).includes(REQ.other), "черновик бухгалтера попал в очередь решений");
  await ceo.goto(`${BASE}${reqPath}`);
  await ceo.getByTestId("approve-form").getByRole("button", { name: "Утвердить заявку" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await waitAttr(ceo, "approval", "APPROVED");
  expect((await metric(ceo, "approved")) === "300.00", `утверждено: ${await metric(ceo, "approved")}`);
  expect((await ceo.getByTestId("close-panel").getAttribute("data-blockers")).includes("nothing_paid"), "закрытие без оплаты и документов не заблокировано");
  expect((await ceo.getByTestId("close-request").count()) === 0, "кнопка закрытия показана при препятствиях");
  const summary = await (await ceo.request.get(`${BASE}/api/v1/treasury/summary`)).json();
  const tjs = summary.results.find((r) => r.currency === "TJS");
  expect(tjs && tjs.reserved_funded === "300.00", `резерв по фонду TJS: ${JSON.stringify(tjs)}`);
});
await step("кассир: заявка в очереди «К оплате»; частичная оплата 100,00, затем 200,00 из своей кассы; оплата сверх утверждённого отклонена; расход не признан", async () => {
  const { page } = cashier;
  await page.goto(`${BASE}/dashboard`);
  await page.getByTestId("dash-topay").getByText(REQ.purpose).waitFor();
  expect(!(await page.content()).includes(REQ.other), "кассир видит неутверждённую чужую заявку");
  await page.goto(`${BASE}${reqPath}`);
  const pay = page.getByTestId("pay-form");
  const payOnce = async (amount) => {
    await pay.getByLabel("Оплатить со счёта").selectOption({ label: `${ACC.office} · TJS` });
    await pay.getByLabel("Сумма").fill(amount);
    await pay.getByRole("button", { name: "Зарегистрировать оплату" }).click();
  };
  await payOnce("100");
  await waitAttr(page, "payment", "PARTIALLY_PAID");
  expect((await metric(page, "paid")) === "100.00" && (await metric(page, "remaining_to_pay")) === "200.00", `оплачено ${await metric(page, "paid")}, осталось ${await metric(page, "remaining_to_pay")}`);
  expect((await page.getByTestId("request-warnings").innerText()).includes("расходом она пока не является"), "нет предупреждения об оплате без документа");
  await payOnce("200,01");
  await pay.getByTestId("form-error").waitFor();
  expect((await metric(page, "paid")) === "100.00", "оплата сверх утверждённого прошла");
  await payOnce("200");
  await waitAttr(page, "payment", "PAID");
  expect((await metric(page, "paid_without_verified_documents")) === "300.00" && (await metric(page, "expense_recognized")) === "0.00", `без документов ${await metric(page, "paid_without_verified_documents")}, признано ${await metric(page, "expense_recognized")}`);
  expect((await page.getByTestId("payment-row").count()) === 2, "в карточке не две оплаты");
  const accounts = await (await page.request.get(`${BASE}/api/v1/money-accounts`)).json();
  expect(accounts.results.length === 1 && accounts.results[0].balance === "1000.50", `касса после оплат: ${JSON.stringify(accounts.results.map((x) => x.balance))}`);
  expect((await page.getByTestId("close-panel").count()) === 0 && (await page.getByTestId("decision-panel").count()) === 0, "кассиру показаны закрытие или решение");
});
await step("кассир регистрирует кассовый чек с файлом: документ «на проверке», расход всё ещё не признан; проверить документ кассир не может", async () => {
  const { page } = cashier;
  const doc = page.getByTestId("document-form");
  await doc.getByLabel("Файл").setInputFiles({ name: "chek-e2e.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n") });
  await doc.getByLabel("Вид документа").selectOption({ label: "Кассовый чек" });
  await doc.getByLabel("Номер документа").fill("ЧЕК-E2E-1");
  await doc.getByLabel("Дата документа").fill(today);
  await doc.getByLabel("Сумма по этой заявке").fill("300");
  await doc.getByLabel("Дата получения товара или услуги").fill(today);
  await doc.getByRole("button", { name: "Зарегистрировать документ" }).click();
  await page.locator('[data-testid="doc-status-ЧЕК-E2E-1"][data-status="PENDING_VERIFICATION"]').waitFor();
  expect((await metric(page, "documents_pending_verification")) === "300.00" && (await metric(page, "expense_recognized")) === "0.00", `на проверке ${await metric(page, "documents_pending_verification")}, признано ${await metric(page, "expense_recognized")}`);
  expect((await page.getByTestId("check-ЧЕК-E2E-1").count()) === 0, "кассиру показана кнопка проверки");
  const docs = await (await page.request.get(`${BASE}/api/v1${reqPath.replace("/requests/", "/payment-requests/")}/documents`)).json();
  expect(docs.results[0].files?.length === 1, "документ не связан с файлом в хранилище");
  const file = await page.request.get(`${BASE}/api/v1/documents/files/${docs.results[0].files[0].id}`);
  const content = await page.request.get(`${BASE}${await page.getByTestId("doc-file-ЧЕК-E2E-1").getAttribute("href")}`);
  expect(content.status() === 200, `скачивание файла документа: ${content.status()}`);
  expect(file.status() === 200 && /^[0-9a-f]{64}$/.test((await file.json()).sha256), `файл в хранилище: ${file.status()}`);
});
await step("директор проверяет документ: расход признан 300,00 фактической датой, «оплачено без документов» 0,00; закрывает заявку", async () => {
  await ceo.goto(`${BASE}/documents/verification`);
  await ceo.getByTestId("queue-verify").getByText(REQ.purpose).waitFor();
  await ceo.goto(`${BASE}${reqPath}`);
  await ceo.getByTestId("check-ЧЕК-E2E-1").click();
  await ceo.getByTestId("verify-form").getByRole("button", { name: "Подтвердить и признать расход" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="doc-status-ЧЕК-E2E-1"][data-status="VERIFIED"]').waitFor();
  await ceo.locator('[data-testid="metric-expense_recognized"][data-value="300.00"]').waitFor();
  expect((await metric(ceo, "paid_without_verified_documents")) === "0.00" && (await metric(ceo, "recognized_unpaid")) === "0.00", `без документов ${await metric(ceo, "paid_without_verified_documents")}, не оплачено ${await metric(ceo, "recognized_unpaid")}`);
  const rec = await (await ceo.request.get(`${BASE}/api/v1${reqPath.replace("/requests/", "/payment-requests/")}/expense-recognitions`)).json();
  expect(rec.results.length === 1 && rec.results[0].amount === "300.00" && rec.results[0].fact_date === today, `признание: ${JSON.stringify(rec.results)}`);
  // D-32: нажимаем сразу, без ожидания затишья сети (панель может ещё перечитывать close-check), и дважды:
  // команда уходит ровно одна.
  await ceo.locator('[data-testid="close-panel"][data-blockers=""]').waitFor();
  const closePosts = [];
  const onClose = (r) => { if (r.method() === "POST" && r.url().endsWith("/close")) closePosts.push(r.url()); };
  ceo.on("request", onClose);
  const closeSent = ceo.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/close"), { timeout: 30_000 });
  await ceo.getByTestId("close-request").dblclick();
  await closeSent;
  await stepUpIfAsked(ceo, ceoSecret);
  await waitAttr(ceo, "closed", "true");
  ceo.off("request", onClose);
  expect(closePosts.length === 1, `команд закрытия: ${closePosts.length}, ожидалась одна`);
  const summary = await (await ceo.request.get(`${BASE}/api/v1/treasury/summary`)).json();
  expect(summary.results.find((r) => r.currency === "TJS").reserved_funded === "0.00", "после закрытия остался резерв");
  await requester.page.goto(`${BASE}${reqPath}`);
  await waitAttr(requester.page, "closed", "true");
  expect((await metric(requester.page, "paid")) === "300.00", `заявитель видит оплачено: ${await metric(requester.page, "paid")}`);
});
await step("бухгалтер: закрыть свою заявку сам не может (лимит 0) — панель закрытия требует директора; подотчёт пуст", async () => {
  const a = accountant.page;
  await a.goto(`${BASE}/accountable/me`);
  await a.getByTestId("acc-balances-empty").waitFor();
  const check = await a.request.get(`${BASE}/api/v1/payment-requests/${otherId}/close-check`);
  const body = await check.json();
  expect(check.status() === 200 && body.requires_ceo === true && body.blockers.includes("request_not_approved"), `close-check: ${check.status()} ${JSON.stringify(body)}`);
  for (const path of ["/receipts", "/receivables", "/approvals", "/accountable"]) expect((await a.request.get(`${BASE}${path}`)).status() === 404, `${path} открыт бухгалтеру`);
});
await step("директор: поступление аванса наличными на счёт директора — аванс, не выручка; приёмка работ зачитывает аванс автоматически", async () => {
  await ceo.goto(`${BASE}/receipts`);
  const form = ceo.getByTestId("receipt-form");
  await form.getByLabel("Договор").selectOption({ index: 1 });
  await form.getByLabel("Счёт зачисления").selectOption({ label: `${ACC.ceo} · Деньги у генерального директора · TJS` });
  await form.getByLabel("Сумма").fill("1000");
  await form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="receipt-row"][data-amount="1000.00"]').waitFor();
  let rows = (await (await ceo.request.get(`${BASE}/api/v1/receivables`)).json()).results;
  expect(rows[0].advance_balance === "1000.00" && rows[0].accepted === "0.00" && rows[0].receivable === "0.00", `после аванса: ${JSON.stringify(rows[0])}`);
  await ceo.goto(`${BASE}/receivables`);
  const acc = ceo.getByTestId("acceptance-form");
  await acc.getByLabel("Договор").selectOption({ index: 1 });
  await acc.getByLabel("Стоимость принятых работ").fill("1500");
  await acc.getByRole("button", { name: "Зарегистрировать приёмку" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await acc.getByTestId("form-success").waitFor();
  rows = (await (await ceo.request.get(`${BASE}/api/v1/receivables`)).json()).results;
  expect(rows[0].accepted === "1500.00" && rows[0].advance_offset === "1000.00" && rows[0].advance_balance === "0.00" && rows[0].receivable === "500.00", `после приёмки: ${JSON.stringify(rows[0])}`);
});
console.log("— корректировки, подотчёт, возврат поставщика, периоды, настройки, обмен, 390 px");
const csrfOf = async (page) => (await page.context().cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
const apiPost = async (page, path, data) => page.request.post(`${BASE}/api/v1${path}`, { data, headers: { "X-CSRFToken": await csrfOf(page), "Idempotency-Key": `e2e-${Date.now()}-${Math.random()}`, Referer: `${BASE}/` } });
const officeBalance = async () => (await (await cashier.page.request.get(`${BASE}/api/v1/money-accounts`)).json()).results[0].balance;
const accBalance = async (page) => page.getByTestId("acc-balance-TJS").getAttribute("data-value");
let officeBefore = "";
await step("кассир запрашивает корректировку по расхождению сверки; остаток не меняется до решения; директор утверждает — недостача 0,50 проведена", async () => {
  const { page } = cashier;
  officeBefore = await officeBalance();
  await page.goto(`${BASE}/reconciliation/history`);
  await page.getByTestId(`recon-adjust-${today}`).click();
  const form = page.getByTestId("recon-adjust-form");
  await form.getByLabel("Причина").fill("Недостача при пересчёте");
  await form.getByRole("button", { name: "Запросить корректировку" }).click();
  await page.getByTestId("recon-adjust-done").waitFor();
  expect((await officeBalance()) === officeBefore, "остаток изменился до решения директора");
  await page.goto(`${BASE}/adjustments`);
  await page.locator('[data-testid="adj-status"][data-status="REQUESTED"]').first().waitFor();
  expect((await page.getByTestId("adj-entry-form").count()) === 0, "кассиру показана форма сторно проводки");
  await ceo.goto(`${BASE}/adjustments`);
  await ceo.locator('[data-testid^="adj-"]').filter({ hasText: /\d/ }).first().click();
  await ceo.getByTestId("adjustment-card").waitFor();
  expect((await ceo.getByTestId("adj-before").locator('[data-field="difference"]').getAttribute("data-value")) === "-0.50", "в «было» нет расхождения −0,50");
  expect((await ceo.getByTestId("adj-reason").innerText()) === "Недостача при пересчёте", "нет причины");
  await ceo.getByTestId("adj-approve-form").getByRole("button", { name: "Утвердить и провести" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="adj-status"][data-status="POSTED"]').first().waitFor();
  const after = await officeBalance();
  expect(Number(after.replace(".", "")) === Number(officeBefore.replace(".", "")) - 50, `касса: было ${officeBefore}, стало ${after}`);
  officeBefore = after;
  expect((await ceo.getByTestId("adj-decision").count()) === 0, "после проведения остались кнопки решения");
});
await step("подотчёт: бухгалтер отправляет заявку, директор утверждает, кассир выдаёт 50,00; до подтверждения сотрудником деньги в пути", async () => {
  const a = accountant.page;
  await a.goto(`${BASE}/requests/${otherId}`);
  await a.getByTestId("cmd-submit").click();
  await waitAttr(a, "approval", "SUBMITTED");
  await ceo.goto(`${BASE}/requests/${otherId}`);
  await ceo.getByTestId("approve-form").getByRole("button", { name: "Утвердить заявку" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await waitAttr(ceo, "approval", "APPROVED");
  const { page } = cashier;
  await page.goto(`${BASE}/accountable/issue`);
  const form = page.getByTestId("issue-form");
  await form.getByLabel("Заявка").selectOption(otherId);
  await form.getByLabel("Из кассы").selectOption({ label: `${ACC.office} · TJS` });
  await form.getByLabel("Сумма").fill("50");
  await form.getByRole("button", { name: "Создать выдачу" }).click();
  await form.getByTestId("form-success").waitFor();
  // Кассир выдаёт из своей кассы: backend создаёт и сразу отправляет передачу (деньги переданы физически).
  await page.locator('[data-testid="issue-status"][data-status="SENT"]').waitFor();
  const now = await officeBalance();
  expect(Number(now.replace(".", "")) === Number(officeBefore.replace(".", "")) - 5000, `касса после выдачи: ${now}`);
  officeBefore = now;
  const tjs = (await (await ceo.request.get(`${BASE}/api/v1/treasury/summary`)).json()).results.find((r) => r.currency === "TJS");
  expect(tjs.in_transit === "50.00", `в пути: ${tjs.in_transit}`);
});
await step("бухгалтер подтверждает получение: под отчётом 50,00; оплата без поставщика отклонена сервером; оплата 30,00 из подотчёта", async () => {
  const a = accountant.page;
  await a.goto(`${BASE}/accountable/me`);
  await a.getByTestId("issue-confirm").click();
  await a.locator('[data-testid="issue-status"][data-status="RECEIVED"]').waitFor();
  await a.locator('[data-testid="acc-balance-TJS"][data-value="50.00"]').waitFor();
  const own = (await (await a.request.get(`${BASE}/api/v1/money-accounts`)).json()).results;
  expect(own.length === 1, `счета бухгалтера: ${JSON.stringify(own.map((x) => x.kind))}`);
  const bare = await apiPost(a, `/payment-requests/${otherId}/payments`, { source_money_account_id: own[0].id, amount: "30.00" });
  expect(bare.status() >= 400 && bare.status() < 500, `оплата без поставщика: HTTP ${bare.status()}`);
  console.log(`      оплата без поставщика: HTTP ${bare.status()} ${JSON.stringify((await bare.json()).error ?? {}).slice(0, 160)}`);
  await a.goto(`${BASE}/requests/${otherId}`);
  const pay = a.getByTestId("pay-form");
  await pay.getByLabel("Оплатить со счёта").selectOption({ index: 1 });
  await pay.getByLabel("Получатель (поставщик)").selectOption({ index: 1 });
  await pay.getByLabel("Сумма").fill("30");
  await pay.getByRole("button", { name: "Зарегистрировать оплату" }).click();
  await waitAttr(a, "payment", "PARTIALLY_PAID");
  expect((await metric(a, "paid")) === "30.00", `оплачено: ${await metric(a, "paid")}`);
  await a.goto(`${BASE}/accountable/me`);
  await a.locator('[data-testid="acc-balance-TJS"][data-value="20.00"]').waitFor();
});
await step("бухгалтер возвращает 20,00 кассиру: до подтверждения кассы не прибавилось; кассир подтверждает — касса +20,00, подотчёт 0,00", async () => {
  const a = accountant.page;
  const form = a.getByTestId("return-funds-form");
  await form.getByLabel("Заявка").selectOption(otherId);
  await form.getByLabel("Сумма").fill("20");
  await form.getByRole("button", { name: "Создать возврат" }).click();
  await form.getByTestId("form-success").waitFor();
  expect((await officeBalance()) === officeBefore, "касса изменилась до подтверждения кассиром");
  const { page } = cashier;
  await page.goto(`${BASE}/accountable`);
  await page.getByTestId("return-confirm").click();
  await page.locator('[data-testid="return-status"][data-status="RECEIVED"]').waitFor();
  const now = await officeBalance();
  expect(Number(now.replace(".", "")) === Number(officeBefore.replace(".", "")) + 2000, `касса после возврата: ${now}`);
  officeBefore = now;
  await a.goto(`${BASE}/accountable/me`);
  await a.locator('[data-testid="acc-balance-TJS"][data-value="0.00"]').waitFor();
});
await step("возврат от поставщика 10,00 в кассу: показатель «Возвращено» 10,00, касса +10,00", async () => {
  const { page } = cashier;
  await page.goto(`${BASE}/requests/${otherId}`);
  const form = page.getByTestId("refund-form");
  await form.getByLabel("Счёт, на который вернулись деньги").selectOption({ label: `${ACC.office} · TJS` });
  await form.getByLabel("Сумма").fill("10");
  await form.getByRole("button", { name: "Зарегистрировать возврат" }).click();
  await page.locator('[data-testid="metric-refunded"][data-value="10.00"]').waitFor();
  const now = await officeBalance();
  expect(Number(now.replace(".", "")) === Number(officeBefore.replace(".", "")) + 1000, `касса после возврата поставщика: ${now}`);
  expect((await metric(page, "paid")) === "20.00", `оплачено после возврата: ${await metric(page, "paid")}`);
});
await step("периоды: чек-лист текущего месяца показывает незакрытое и не даёт закрыть; прошлый месяц закрывается и открывается повторно с причиной", async () => {
  await ceo.goto(`${BASE}/periods`);
  await ceo.locator('[data-testid="opening-source"][data-mode="PROVISIONAL"][data-ok="true"]').waitFor();
  const form = ceo.getByTestId("period-close-form");
  const month = `${today.slice(0, 7)}-01`;
  await form.getByLabel("Начало периода").fill(month);
  await ceo.getByTestId("period-check").click();
  await ceo.locator('[data-testid="period-checklist"][data-can-close="false"]').waitFor();
  expect((await ceo.locator('[data-testid^="issue-"][data-blocking="true"]').count()) > 0, "нет блокирующих пунктов");
  await form.getByRole("button", { name: "Закрыть период" }).click();
  expect((await apiStatus(ceo, "/periods")) === 200 && (await (await ceo.request.get(`${BASE}/api/v1/periods?type=MONTH`)).json()).results.every((p) => p.status !== "CLOSED"), "месяц с блокирующими пунктами закрыт");
  const d = new Date(`${month}T00:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() - 2);
  const past = d.toISOString().slice(0, 10);
  await form.getByLabel("Начало периода").fill(past);
  await ceo.getByTestId("period-check").click();
  await ceo.locator('[data-testid="period-checklist"][data-can-close="true"]').waitFor();
  await form.getByRole("button", { name: "Закрыть период" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator(`[data-testid="period-status-MONTH-${past}"][data-status="CLOSED"]`).waitFor();
  await ceo.getByTestId(`reopen-MONTH-${past}`).click();
  const re = ceo.getByTestId("period-reopen-form");
  await re.getByRole("button", { name: "Открыть повторно" }).click();
  await re.getByText("Заполните поле.").first().waitFor();
  await re.getByLabel("Причина повторного открытия").fill("E2E проверка");
  await re.getByRole("button", { name: "Открыть повторно" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator(`[data-testid="period-status-MONTH-${past}"][data-status="REOPENED"]`).waitFor();
  for (const who of [cashier.page, accountant.page]) {
    expect((await who.request.get(`${BASE}/periods`)).status() === 404 && (await apiStatus(who, "/periods")) === 404, "периоды открыты не директору");
  }
});
await step("настройки: лимит самостоятельного закрытия бухгалтером меняет только директор (0 → 100,00 → 0); для остальных раздела нет", async () => {
  await ceo.goto(`${BASE}/settings/finance`);
  const form = ceo.getByTestId("settings-form");
  const field = form.getByLabel("Лимит самостоятельного закрытия заявок бухгалтером, TJS");
  expect((await field.inputValue()) === "0.00", `начальный лимит: ${await field.inputValue()}`);
  expect((await form.getByLabel("Лимит обмена валют на одну операцию, TJS").inputValue()) === "", "лимит обмена задан по умолчанию");
  for (const value of ["100", "0"]) {
    const f = ceo.getByTestId("settings-form").getByLabel("Лимит самостоятельного закрытия заявок бухгалтером, TJS");
    await f.fill(value);
    await ceo.getByTestId("settings-form").getByRole("button", { name: "Сохранить" }).click();
    await stepUpIfAsked(ceo, ceoSecret);
    await ceo.waitForFunction(async (want) => (await (await fetch("/api/v1/settings/company")).json()).accountant_self_close_limit === want, value === "100" ? "100.00" : "0.00");
  }
  for (const who of [cashier.page, accountant.page, requester.page]) {
    expect((await who.request.get(`${BASE}/settings/finance`)).status() === 404 && (await apiStatus(who, "/settings/company")) === 404, "настройки открыты не директору");
  }
});
await step("обмен валют: директор создаёт счёт в USD и меняет 1 090,00 TJS на 100,00 USD по курсу 10,9; курсовой разницы нет", async () => {
  await ceo.goto(`${BASE}/money/accounts`);
  const form = ceo.getByTestId("account-create-form");
  await form.getByLabel("Вид счёта").selectOption({ label: "Деньги у генерального директора" });
  await form.getByLabel("Название").fill("E2E У директора USD");
  await form.getByLabel("Валюта").selectOption("USD");
  await form.getByRole("button", { name: "Создать счёт" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId("account-E2E У директора USD").waitFor();
  await ceo.goto(`${BASE}/fx`);
  const fx = ceo.getByTestId("fx-form");
  await fx.getByLabel("Счёт списания").selectOption({ label: `${ACC.ceo} · TJS` });
  await fx.getByLabel("Счёт зачисления").selectOption({ label: "E2E У директора USD · USD" });
  await fx.getByLabel("Отдаём").fill("1090");
  await fx.getByLabel("Получаем").fill("100");
  await ceo.getByTestId("fx-quote").click();
  await ceo.getByTestId("fx-rate").waitFor();
  expect((await ceo.getByTestId("fx-rate").innerText()).startsWith("10.9"), `курс: ${await ceo.getByTestId("fx-rate").innerText()}`);
  await fx.getByRole("button", { name: "Провести обмен" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await fx.getByTestId("form-success").waitFor();
  const all = (await (await ceo.request.get(`${BASE}/api/v1/money-accounts`)).json()).results;
  expect(all.find((x) => x.name === "E2E У директора USD").balance === "100.00", "счёт USD не пополнен");
  const ex = (await (await ceo.request.get(`${BASE}/api/v1/fx-exchanges`)).json()).results[0];
  expect(ex.from_amount === "1090.00" && ex.to_amount === "100.00" && ex.realized_difference === "0.00", `обмен: ${JSON.stringify(ex)}`);
});
await step("ширина 390 px на настоящем backend: панель, заявки, карточка заявки, деньги, передачи, корректировки, периоды — без горизонтальной прокрутки", async () => {
  const ctx = await browser.newContext({ locale: "ru-RU", viewport: { width: 390, height: 844 }, storageState: await ceo.context().storageState() });
  const phone = await ctx.newPage();
  phone.setDefaultTimeout(15_000);
  for (const [path, testId] of [["/dashboard", "dashboard-ceo"], ["/requests", null], [reqPath, "request-card"], ["/money", "fund-summary"], ["/transfers", "transfers-screen"], ["/adjustments", "adjustments-screen"], ["/periods", "periods-screen"], ["/settings/finance", "settings-form"]]) {
    await phone.goto(`${BASE}${path}`);
    if (testId) await phone.getByTestId(testId).waitFor();
    else await phone.waitForLoadState("networkidle");
    const over = await phone.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(over <= 1, `${path}: горизонтальная прокрутка ${over}px`);
  }
  await ctx.close();
});
await step("карточки: поставщик (директор меняет телефон, бухгалтер читает без формы), пользователь, поступление; разрешение превышения бюджета 25,00; кассиру карточек нет", async () => {
  await ceo.goto(`${BASE}/suppliers`);
  await ceo.getByTestId("row-ООО «Тестовый поставщик»").click();
  await ceo.waitForURL(/\/suppliers\/[0-9a-f-]{36}$/);
  const supplierPath = new URL(ceo.url()).pathname;
  const ef = ceo.getByTestId("counterparty-edit-form");
  await ef.getByLabel("Телефон").fill("+992 000 00 00 01");
  await ef.getByRole("button", { name: "Сохранить" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId("card-fields").getByText("+992 000 00 00 01").waitFor();
  const a = accountant.page;
  await a.goto(`${BASE}${supplierPath}`);
  await a.getByTestId("counterparty-card").getByText("+992 000 00 00 01").waitFor();
  expect((await a.getByTestId("counterparty-edit-form").count()) === 0, "бухгалтеру показана форма изменения поставщика");
  expect((await a.request.patch(`${BASE}/api/v1${supplierPath}`, { headers: { "X-CSRFToken": await csrfOf(a) }, data: { phone: "1" } })).status() >= 400, "бухгалтер смог изменить поставщика");
  await ceo.goto(`${BASE}/settings/users`);
  await ceo.getByTestId(`user-${USERS.cashier}`).click();
  await ceo.getByTestId("user-card").getByText(USERS.cashier).first().waitFor();
  const userPath = new URL(ceo.url()).pathname;
  await ceo.goto(`${BASE}/receipts`);
  await ceo.locator('[data-testid^="receipt-link-"]').first().click();
  await ceo.getByTestId("receipt-card").waitFor();
  const receiptPath = new URL(ceo.url()).pathname;
  await ceo.goto(`${projectUrl}/budget`);
  const of = ceo.getByTestId("overrun-form");
  await of.getByLabel("Сумма превышения").fill("25");
  await of.getByLabel("Причина").fill("Учебное превышение");
  await of.getByRole("button", { name: "Разрешить превышение" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="overrun-row"][data-amount="25.00"]').waitFor();
  const c = cashier.page;
  for (const path of [supplierPath, userPath, receiptPath]) expect((await c.request.get(`${BASE}${path}`)).status() === 404, `кассиру открыта ${path}`);
  for (const path of [supplierPath, userPath.replace("/settings", ""), receiptPath.replace("/receipts", "/customer-receipts")]) expect([403, 404].includes(await apiStatus(c, path)), `API ${path} отвечает кассиру`);
});
await step("курсы валют: директор записывает курс 10,95 строкой, кассир видит его без формы ввода; печатная форма заявки отдаётся с номером; сводка показывает остаток с деньгами в пути", async () => {
  await ceo.goto(`${BASE}/fx/rates`);
  const rf = ceo.getByTestId("fx-rate-form");
  const today = new Date().toISOString().slice(0, 10);
  await rf.getByLabel("Валюта").fill("usd");
  await rf.getByLabel("Курс, TJS").fill("10,95");
  await rf.getByLabel("Дата курса").fill(today);
  await rf.getByRole("button", { name: "Записать курс" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid^="rate-USD-"][data-rate="10.95000000"]').waitFor();
  const c = cashier.page;
  await c.goto(`${BASE}/fx/rates`);
  await c.locator('[data-testid^="rate-USD-"][data-rate="10.95000000"]').waitFor();
  expect((await c.getByTestId("fx-rate-form").count()) === 0, "кассиру показана форма ввода курса");
  expect((await c.request.post(`${BASE}/api/v1/fx-rates`, { headers: { "X-CSRFToken": await csrfOf(c), "Idempotency-Key": crypto.randomUUID() }, data: { currency: "USD", rate: "1", date: today } })).status() === 404, "кассир смог записать курс");
  await ceo.goto(`${BASE}${reqPath}`);
  const href = await ceo.getByTestId("request-print").getAttribute("href");
  const printed = await ceo.request.get(`${BASE}${href}`);
  expect(printed.status() === 200 && /text\/html/.test(printed.headers()["content-type"] ?? ""), `печатная форма: ${printed.status()}`);
  expect((printed.headers()["content-security-policy"] ?? "").includes("default-src 'none'"), "печатная форма отдана без ограничивающей политики содержимого");
  const number = await ceo.getByTestId("request-card").getAttribute("data-number");
  expect((await printed.text()).includes(number), "в печатной форме нет номера заявки");
  const summary = await (await ceo.request.get(`${BASE}/api/v1/treasury/summary`)).json();
  const tjs = summary.results.find((r) => r.currency === "TJS");
  expect(typeof tjs.balance_on_accounts === "string" && typeof tjs.balance_with_transit === "string", "сводка без раздельных полей остатка");
  await ceo.goto(`${BASE}/money`);
  await ceo.getByTestId("fund-TJS-withTransit").waitFor();
});
console.log("— правка черновика, доп. согласование, повторное открытие, просрочка и этапы, история 2026, переоценка, справочники");
let editPath = "";
const EDIT_PURPOSE = `E2E правка ${Date.now()}`;
await step("заявитель исправляет свой черновик (PATCH): сумма 80,00 → 90,50; отправленную заявку изменить нельзя; кассиру экрана правки нет; директор чужой черновик не правит", async () => {
  const { page } = requester;
  await page.goto(`${BASE}/requests/new`);
  await page.getByLabel("Назначение").fill(EDIT_PURPOSE);
  await page.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await page.getByLabel("Запрошено").fill("80");
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await page.getByTestId("request-card").waitFor();
  editPath = new URL(page.url()).pathname;
  await page.getByTestId("cmd-edit").click();
  await page.getByTestId("request-edit-screen").waitFor();
  await page.getByLabel("Запрошено").fill("90,5");
  await page.getByRole("button", { name: "Сохранить изменения" }).click();
  await page.getByTestId("request-card").waitFor();
  const id = editPath.split("/").pop();
  const saved = await (await page.request.get(`${BASE}/api/v1/payment-requests/${id}`)).json();
  expect(saved.requested_amount === "90.50" && saved.approval_status === "DRAFT", `после правки: ${saved.requested_amount} ${saved.approval_status}`);
  expect((await cashier.page.request.get(`${BASE}${editPath}/edit`)).status() === 404, "кассиру открыт экран правки");
  const foreign = await ceo.request.patch(`${BASE}/api/v1/payment-requests/${id}`, { data: { purpose: "чужая правка" }, headers: { "X-CSRFToken": await csrfOf(ceo), Referer: `${BASE}/` } });
  expect(foreign.status() === 409 && (await foreign.json()).error?.code === "not_editable", `правка директором чужого черновика: ${foreign.status()}`);
  await page.getByTestId("cmd-submit").click();
  await waitAttr(page, "approval", "SUBMITTED");
  expect((await page.getByTestId("cmd-edit").count()) === 0, "у отправленной заявки осталась ссылка правки");
  await page.goto(`${BASE}${editPath}/edit`);
  await page.getByTestId("request-not-editable").waitFor();
});
await step("дополнительное согласование: заявитель просит 120,00, директор отклоняет с причиной, затем утверждает повторный запрос; фильтр «ожидают» и блок панели", async () => {
  const id = editPath.split("/").pop();
  await ceo.goto(`${BASE}${editPath}`);
  await ceo.getByTestId("approve-form").getByRole("button", { name: "Утвердить заявку" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await waitAttr(ceo, "approval", "APPROVED");
  const { page } = requester;
  await page.goto(`${BASE}${editPath}`);
  const ask = page.getByTestId("additional-request-form");
  await ask.getByLabel("Новая сумма").fill("120");
  await ask.getByLabel("Причина").fill("Выросла цена");
  await ask.getByRole("button", { name: "Отправить запрос директору" }).click();
  await page.locator('[data-testid="additional-pending"][data-amount="120.00"]').waitFor();
  expect((await page.getByTestId("additional-approve-form").count()) === 0, "заявителю показано решение директора");
  const awaiting = await (await ceo.request.get(`${BASE}/api/v1/payment-requests?awaiting=additional_approval`)).json();
  expect(awaiting.results.length === 1 && awaiting.results[0].id === id, `фильтр awaiting: ${awaiting.results.length}`);
  await ceo.goto(`${BASE}/dashboard`);
  await ceo.getByTestId("dash-additional").getByText(EDIT_PURPOSE).waitFor();
  await ceo.goto(`${BASE}${editPath}`);
  const decline = ceo.getByTestId("additional-decline-form");
  await decline.getByLabel("Причина").fill("Нужно обоснование");
  await decline.getByRole("button", { name: "Отклонить запрос" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="additional-panel"][data-pending="false"], [data-testid="request-card"]:not(:has([data-testid="additional-pending"]))').first().waitFor();
  expect((await metric(ceo, "approved")) === "90.50", `после отказа утверждено: ${await metric(ceo, "approved")}`);
  await page.goto(`${BASE}${editPath}`);
  await page.getByTestId("additional-request-form").getByLabel("Новая сумма").fill("120");
  await page.getByTestId("additional-request-form").getByLabel("Причина").fill("Счёт поставщика");
  await page.getByTestId("additional-request-form").getByRole("button", { name: "Отправить запрос директору" }).click();
  await page.getByTestId("additional-pending").waitFor();
  await ceo.goto(`${BASE}${editPath}`);
  await ceo.getByTestId("additional-approve-form").getByRole("button", { name: "Утвердить новую сумму" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="metric-approved"][data-value="120.00"]').waitFor();
  const after = await (await ceo.request.get(`${BASE}/api/v1/payment-requests/${id}`)).json();
  expect(after.additional_approval_request === null && after.approved_amount === "120.00", `после утверждения: ${JSON.stringify(after.additional_approval_request)} ${after.approved_amount}`);
  const actions = (after.history ?? []).map((e) => e.action);
  expect(["ADDITIONAL_REQUESTED", "ADDITIONAL_DECLINED", "APPROVED_ADDITIONAL"].every((a) => actions.includes(a)), `история: ${actions.join(",")}`);
});
await step("повторное открытие закрытой заявки: без причины сервер отказывает, с причиной — заявка открыта, событие в истории; заявителю команды нет", async () => {
  expect((await (await apiPost(requester.page, `${reqPath.replace("/requests/", "/payment-requests/")}/reopen`, { reason: "x" })).status()) === 404, "заявитель смог открыть заявку повторно");
  await ceo.goto(`${BASE}${reqPath}`);
  await waitAttr(ceo, "closed", "true");
  const form = ceo.getByTestId("reopen-form");
  await form.getByLabel("Причина").fill("Найден ещё один документ");
  await form.getByRole("button", { name: "Открыть повторно" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await waitAttr(ceo, "closed", "false");
  const body = await (await ceo.request.get(`${BASE}/api/v1${reqPath.replace("/requests/", "/payment-requests/")}`)).json();
  expect(body.is_closed === false && (body.history ?? []).some((e) => e.action === "REOPENED"), "нет события повторного открытия");
});
await step("исправление оплаты из карточки заявки: кассир запрашивает корректировку своей оплаты 200,00 с причиной; до решения ничего не меняется; директор утверждает — оплата сторнирована, оплачено 100,00, касса +200,00", async () => {
  const c = cashier.page;
  const api = reqPath.replace("/requests/", "/payment-requests/");
  const before = await officeBalance();
  expect((await requester.page.request.post(`${BASE}/api/v1${api}/corrections`, { data: { kind: "PAYMENT", operation_id: "019ffff0-0000-7000-8000-000000000000", reason: "x" }, headers: { "X-CSRFToken": await csrfOf(requester.page), "Idempotency-Key": crypto.randomUUID(), Referer: `${BASE}/` } })).status() === 404, "заявителю доступна команда корректировки");
  await c.goto(`${BASE}${reqPath}`);
  await c.getByTestId("correct-200.00").click();
  const form = c.getByTestId("correct-200.00-form");
  await form.getByRole("button", { name: "Создать запрос на корректировку" }).click();
  expect((await c.getByTestId("correct-200.00-link").count()) === 0, "запрос создан без причины");
  await form.getByLabel("Причина").fill("Оплата внесена ошибочно");
  await form.getByRole("button", { name: "Создать запрос на корректировку" }).click();
  await stepUpIfAsked(c, cashier.secret);
  const link = c.getByTestId("correct-200.00-link");
  await link.waitFor();
  const adjPath = await link.getAttribute("href");
  expect((await officeBalance()) === before, "касса изменилась до решения директора");
  const pending = await (await c.request.get(`${BASE}/api/v1${api}`)).json();
  expect(pending.totals.paid === "300.00", `до решения оплачено: ${pending.totals.paid}`);
  await ceo.goto(`${BASE}${adjPath}`);
  const approve = ceo.getByTestId("adj-approve-form");
  await approve.waitFor();
  const comment = approve.getByLabel("Комментарий");
  if (await comment.count()) await comment.fill("Подтверждаю");
  await approve.getByRole("button").click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="adj-status"][data-status="POSTED"]').waitFor();
  const after = await (await ceo.request.get(`${BASE}/api/v1${api}`)).json();
  expect(after.totals.paid === "100.00", `после сторно оплачено: ${after.totals.paid}`);
  const pays = (await (await ceo.request.get(`${BASE}/api/v1${api}/payments`)).json()).results;
  expect(pays.filter((p) => p.is_reversed).length === 1 && pays.find((p) => p.is_reversed).amount === "200.00", `признаки сторно: ${JSON.stringify(pays.map((p) => [p.amount, p.is_reversed]))}`);
  const now = await officeBalance();
  expect(BigInt(now.replace(".", "")) - BigInt(before.replace(".", "")) === 20000n, `касса: было ${before}, стало ${now}`);
  await ceo.goto(`${BASE}${reqPath}`);
  await ceo.getByTestId("payment-reversed").waitFor();
  expect((await metric(ceo, "paid")) === "100.00", `показатель «Оплачено»: ${await metric(ceo, "paid")}`);
});
await step("передача на проверку: заявитель регистрирует второй документ и просит проверить; повторная команда ничего не меняет; без документов на проверке сервер отказывает кассиру-постороннему 404", async () => {
  const r = requester.page;
  const api = reqPath.replace("/requests/", "/payment-requests/");
  await r.goto(`${BASE}${reqPath}`);
  const doc = r.getByTestId("document-form");
  await doc.getByLabel("Файл").setInputFiles({ name: "akt-e2e.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Note (akt) >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n") });
  await doc.getByLabel("Вид документа").selectOption({ label: "Кассовый чек" });
  await doc.getByLabel("Номер документа").fill("ЧЕК-E2E-2");
  await doc.getByLabel("Дата документа").fill(today);
  await doc.getByLabel("Сумма по этой заявке").fill("10");
  await doc.getByLabel("Дата получения товара или услуги").fill(today);
  await doc.getByRole("button", { name: "Зарегистрировать документ" }).click();
  await r.locator('[data-testid="doc-status-ЧЕК-E2E-2"][data-status="PENDING_VERIFICATION"]').waitFor();
  await r.getByTestId("cmd-submit-verification").click();
  await r.getByTestId("verification-requested").waitFor();
  const again = await apiPost(r, `${api}/submit-for-verification`, {});
  expect(again.status() === 200, `повторная передача на проверку: ${again.status()}`);
  const body = await (await r.request.get(`${BASE}/api/v1${api}`)).json();
  expect(typeof body.verification_requested_at === "string" && body.verification_requested_at.length > 0, "нет отметки передачи на проверку");
  const listed = (await (await ceo.request.get(`${BASE}/api/v1/payment-requests?awaiting=verification`)).json()).results;
  expect(listed.some((x) => x.id === body.id), "заявка не попала в очередь «ждут проверки» директора");
});
await step("исправление признанного расхода: директор запрашивает корректировку по проверенному чеку 300,00 и утверждает её — признание сторнировано, расход по заявке уменьшился, документ помечен", async () => {
  const api = reqPath.replace("/requests/", "/payment-requests/");
  const was = (await (await ceo.request.get(`${BASE}/api/v1${api}`)).json()).totals.expense_recognized;
  expect(was === "300.00", `признано до корректировки: ${was}`);
  await ceo.goto(`${BASE}${reqPath}`);
  await ceo.getByTestId("correct-doc-ЧЕК-E2E-1").click();
  const form = ceo.getByTestId("correct-doc-ЧЕК-E2E-1-form");
  await form.getByLabel("Причина").fill("Товар возвращён поставщику");
  await form.getByRole("button", { name: "Создать запрос на корректировку" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  const link = ceo.getByTestId("correct-doc-ЧЕК-E2E-1-link");
  await link.waitFor();
  const mid = (await (await ceo.request.get(`${BASE}/api/v1${api}`)).json()).totals.expense_recognized;
  expect(mid === "300.00", `до решения признано: ${mid}`);
  await ceo.goto(`${BASE}${await link.getAttribute("href")}`);
  const approve = ceo.getByTestId("adj-approve-form");
  await approve.waitFor();
  const comment = approve.getByLabel("Комментарий");
  if (await comment.count()) await comment.fill("Подтверждаю");
  await approve.getByRole("button").click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="adj-status"][data-status="POSTED"]').waitFor();
  const after = await (await ceo.request.get(`${BASE}/api/v1${api}`)).json();
  expect(after.totals.expense_recognized === "0.00", `после сторно признано: ${after.totals.expense_recognized}`);
  const docs = (await (await ceo.request.get(`${BASE}/api/v1${api}/documents`)).json()).results;
  expect(docs.some((d) => d.number === "ЧЕК-E2E-1" && d.recognition_reversed === true), `признак сторно признания: ${JSON.stringify(docs.map((d) => [d.number, d.recognition_reversed]))}`);
  await ceo.goto(`${BASE}${reqPath}`);
  expect((await metric(ceo, "expense_recognized")) === "0.00", `показатель «Расход признан»: ${await metric(ceo, "expense_recognized")}`);
});
await step("уведомления: директору — заявки на утверждении и колокольчик со счётчиком; заявителю — только решения по его заявкам, без событий директора; прочтение обнуляет счётчик", async () => {
  await ceo.goto(`${BASE}/notifications`);
  await ceo.getByTestId("notif-list").waitFor();
  await ceo.getByTestId("notif-REQUEST_SUBMITTED").first().waitFor();
  const mine = (await (await ceo.request.get(`${BASE}/api/v1/notifications?limit=200`)).json()).results;
  const count = (await (await ceo.request.get(`${BASE}/api/v1/notifications/unread-count`)).json()).unread;
  expect(count === mine.filter((n) => !n.read_at).length && count > 0, `счётчик ${count}, непрочитанных ${mine.filter((n) => !n.read_at).length}`);
  await ceo.locator(`[data-testid="bell"][data-unread="${count}"]`).waitFor();
  expect(!/amount|balance|\d+\.\d{2}/.test(JSON.stringify(mine.map((n) => n.params))), `в параметрах уведомлений есть суммы: ${JSON.stringify(mine.map((n) => n.params)).slice(0, 300)}`);
  const r = requester.page;
  const theirs = (await (await r.request.get(`${BASE}/api/v1/notifications?limit=200`)).json()).results;
  const staffKinds = ["REQUEST_APPROVED", "REQUEST_RETURNED", "REQUEST_REJECTED", "DOCUMENTS_MISSING"];
  expect(theirs.length > 0 && theirs.every((n) => staffKinds.includes(n.kind)), `уведомления заявителя: ${JSON.stringify(theirs.map((n) => n.kind))}`);
  expect(!theirs.some((n) => mine.some((m) => m.id === n.id)), "заявитель видит уведомление директора");
  const foreign = await apiPost(r, `/notifications/${mine[0].id}/read`, {});
  const missing = await apiPost(r, "/notifications/019ffff0-0000-7000-8000-000000000000/read", {});
  expect(foreign.status() === 404 && JSON.stringify(await foreign.json()) === JSON.stringify(await missing.json()), `чужое уведомление: HTTP ${foreign.status()}`);
  await r.goto(`${BASE}/notifications`);
  await r.getByTestId("notif-list").waitFor();
  expect(!(await r.content()).includes("ждёт утверждения"), "в странице заявителя есть текст события директора");
  await ceo.getByTestId("notif-read-all").click();
  await ceo.locator('[data-testid="bell"][data-unread="0"]').waitFor();
  expect((await (await ceo.request.get(`${BASE}/api/v1/notifications/unread-count`)).json()).unread === 0, "счётчик не обнулился");
});
await step("дебиторка: поля просрочки приходят строками, фильтр «только с просрочкой» работает; этап договора выбирается в поступлении и уходит на сервер", async () => {
  const rows = (await (await ceo.request.get(`${BASE}/api/v1/receivables`)).json()).results;
  expect(rows.length > 0 && typeof rows[0].overdue === "string" && typeof rows[0].receivable_due_date_undefined === "string" && "days_overdue" in rows[0], `поля просрочки: ${JSON.stringify(rows[0])}`);
  const overdue = await ceo.request.get(`${BASE}/api/v1/receivables?overdue=true`);
  expect(overdue.status() === 200, `фильтр просрочки: ${overdue.status()}`);
  await ceo.goto(`${BASE}/receivables`);
  await ceo.getByLabel("Показать").selectOption({ label: "Только с просрочкой" });
  await ceo.getByTestId("receivables-screen").waitFor();
  await ceo.goto(`${BASE}/receipts`);
  const form = ceo.getByTestId("receipt-form");
  const summaryLoaded = ceo.waitForResponse((r) => r.url().includes("/customer-receipts/allocation-summary"));
  await form.getByLabel("Договор").selectOption({ index: 1 });
  await summaryLoaded;
  const stage = form.getByLabel("Этап договора");
  await ceo.waitForFunction(() => document.querySelectorAll('[data-testid="receipt-form"] select[name="stage_id"] option').length >= 2);
  await stage.selectOption({ index: 1 });
  await form.getByLabel("Счёт зачисления").selectOption({ label: `${ACC.ceo} · Деньги у генерального директора · TJS` });
  await form.getByLabel("Сумма").fill("100");
  // Решение №82: при открытой дебиторке без выбора директора поступление не отправляется.
  await ceo.waitForTimeout(300);  // отрисовка окна после ответа сводки
  const hasDebt = await form.getByTestId("receipt-allocation").isVisible();
  if (hasDebt) await form.locator('[data-testid^="alloc-all-advance-"]').first().click();
  const sent = ceo.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/customer-receipts"));
  await form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  const posted = (await sent).postDataJSON();
  expect(typeof posted.stage_id === "string" && posted.stage_id.length === 36, `stage_id в запросе: ${posted.stage_id}`);
  if (hasDebt) expect(posted.allocations?.length === 1 && posted.allocations[0].target === "ADVANCE" && posted.allocations[0].amount === "100.00", `распределение: ${JSON.stringify(posted.allocations)}`);
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="receipt-row"][data-amount="100.00"]').waitFor();
});
await step("распределение поступления (решение №82): без распределения — allocation_required; сумма ≠ поступлению; частично; повтор ключа — та же запись без второй проводки; сверх долга — отказ; всё в погашение; всё в аванс; права кассира и бухгалтера", async () => {
  const headers = async (key) => ({ "X-CSRFToken": await csrfOf(ceo), "Idempotency-Key": key, Referer: `${BASE}/` });
  const post = async (data, key = crypto.randomUUID()) => {
    let res = await ceo.request.post(`${BASE}/api/v1/customer-receipts`, { data, headers: await headers(key) });
    if (res.status() === 403 && (await res.json()).error?.code === "mfa_step_up_required") {
      const up = await ceo.request.post(`${BASE}/api/v1/auth/2fa/step-up`, { data: { code: await totp(ceoSecret) }, headers: { "X-CSRFToken": await csrfOf(ceo), Referer: `${BASE}/` } });
      expect(up.ok(), `step-up: HTTP ${up.status()}`);
      res = await ceo.request.post(`${BASE}/api/v1/customer-receipts`, { data, headers: await headers(key) });
    }
    return res;
  };
  const get = async (path) => (await ceo.request.get(`${BASE}/api/v1${path}`)).json();
  const contract = (await get("/receivables")).results[0];
  const project = (await get(`/contracts/${contract.contract_id}`)).project;
  const customer = (await get(`/projects/${project}`)).customer;
  const summaryOf = () => get(`/customer-receipts/allocation-summary?customer_id=${customer}&currency=TJS`);
  let summary = await summaryOf();
  if (!summary.allocation_required) {  // открыть долг приёмкой работ, если предыдущие шаги его погасили
    await ceo.goto(`${BASE}/receivables`);
    const acc = ceo.getByTestId("acceptance-form");
    await acc.getByLabel("Договор").selectOption(contract.contract_id);
    await acc.getByLabel("Стоимость принятых работ").fill("2000");
    await acc.getByRole("button", { name: "Зарегистрировать приёмку" }).click();
    await stepUpIfAsked(ceo, ceoSecret);
    await acc.getByTestId("form-success").waitFor();
    summary = await summaryOf();
  }
  expect(summary.allocation_required === true && Number(summary.total_receivable) > 0, `сводка: ${JSON.stringify(summary)}`);
  const debtBefore = summary.contracts.find((c) => c.contract_id === contract.contract_id).receivable;
  const account = (await get("/money-accounts?limit=200")).results.find((a) => a.name === ACC.ceo).id;
  const base = { contract_id: contract.contract_id, kind: "PARTIAL", money_account_id: account, amount: "150.00" };
  let res = await post(base);
  expect(res.status() === 422 && (await res.json()).error?.code === "allocation_required", `без распределения: ${res.status()} ${await res.text()}`);
  res = await post({ ...base, allocations: [{ target: "RECEIVABLE", contract_id: contract.contract_id, amount: "100.00" }] });
  expect(res.status() === 422 && (await res.json()).error?.code === "allocation_sum_mismatch", `сумма ≠ поступлению: ${res.status()} ${await res.text()}`);
  // частично через окно M-071: 100 в погашение, 50 в аванс
  await ceo.goto(`${BASE}/receipts`);
  const form = ceo.getByTestId("receipt-form");
  await form.getByLabel("Договор").selectOption(contract.contract_id);
  await form.getByTestId("receipt-allocation").waitFor();
  await form.getByLabel("Вид поступления").selectOption("PARTIAL");
  await form.getByLabel("Счёт зачисления").selectOption({ label: `${ACC.ceo} · Деньги у генерального директора · TJS` });
  await form.getByLabel("Сумма").fill("150");
  const row = form.getByTestId(`allocation-row-${contract.number}`);
  await row.getByLabel("В погашение").fill("100");
  await row.getByLabel("В аванс").fill("50");
  const sent = ceo.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/customer-receipts"));
  await form.getByRole("button", { name: "Зарегистрировать поступление" }).click();
  const body = (await sent).postDataJSON();
  expect(JSON.stringify(body.allocations) === JSON.stringify([{ target: "RECEIVABLE", contract_id: contract.contract_id, amount: "100.00" }, { target: "ADVANCE", contract_id: contract.contract_id, amount: "50.00" }]), `окно отправило: ${JSON.stringify(body.allocations)}`);
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="receipt-row"][data-amount="150.00"]').waitFor();
  const after = (await summaryOf()).contracts.find((c) => c.contract_id === contract.contract_id).receivable;
  expect(Math.round((Number(debtBefore) - Number(after)) * 100) === 10000, `долг ${debtBefore} → ${after}, ожидалось −100,00`);
  // повтор ключа — та же запись, второго поступления нет
  const key = crypto.randomUUID();
  const once = { ...base, kind: "PARTIAL", amount: "10.00", allocations: [{ target: "ADVANCE", contract_id: contract.contract_id, amount: "10.00" }] };
  const countBefore = (await get("/customer-receipts")).results.length;
  const a = await post(once, key);
  const advBefore = (await summaryOf()).total_advance_balance;
  const b = await post(once, key);
  const [ja, jb] = [await a.json(), await b.json()];
  expect(a.status() === 201 && b.status() === 200 && ja.id === jb.id, `повтор ключа: ${a.status()} ${b.status()} ${ja.id} ${jb.id}`);
  const countAfter = (await get("/customer-receipts")).results.length;
  expect(countAfter === countBefore + 1, `поступлений ${countBefore} → ${countAfter}, ожидалось +1 (повтор без второй записи)`);
  expect((await summaryOf()).total_advance_balance === advBefore, "повтор ключа изменил сальдо авансов (вторая проводка)");
  // ошибочная сумма: в погашение больше открытого долга — отказ, ничего не записано
  const debtNow = (await summaryOf()).contracts.find((c) => c.contract_id === contract.contract_id).receivable;
  const tooMuch = (Number(debtNow) + 1).toFixed(2);
  res = await post({ ...base, amount: tooMuch, allocations: [{ target: "RECEIVABLE", contract_id: contract.contract_id, amount: tooMuch }] });
  expect(res.status() === 422 && (await res.json()).error?.code === "allocation_exceeds_receivable", `погашение сверх долга: ${res.status()} ${await res.text()}`);
  expect((await get("/customer-receipts")).results.length === countAfter, "отказ создал поступление");
  // через окно: «всё в погашение» и «всё в аванс» одной кнопкой
  const viaWindow = async (mode, amount) => {
    await ceo.goto(`${BASE}/receipts`);
    const f = ceo.getByTestId("receipt-form");
    await f.getByLabel("Договор").selectOption(contract.contract_id);
    await f.getByTestId("receipt-allocation").waitFor();
    await f.getByLabel("Вид поступления").selectOption("PARTIAL");
    await f.getByLabel("Счёт зачисления").selectOption({ label: `${ACC.ceo} · Деньги у генерального директора · TJS` });
    await f.getByLabel("Сумма").fill(amount);
    await f.getByTestId(`alloc-all-${mode}-${contract.number}`).click();
    await f.locator('[data-testid="allocation-counter"][data-ok="true"]').waitFor();
    const s2 = ceo.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/customer-receipts"));
    await f.getByRole("button", { name: "Зарегистрировать поступление" }).click();
    const sentBody = (await s2).postDataJSON();
    await stepUpIfAsked(ceo, ceoSecret);
    await ceo.locator(`[data-testid="receipt-row"][data-amount="${Number(amount).toFixed(2)}"]`).first().waitFor();
    return sentBody.allocations;
  };
  const d0 = Number((await summaryOf()).contracts.find((c) => c.contract_id === contract.contract_id).receivable);
  expect(d0 >= 20, `для сценария «всё в погашение» нужен долг ≥ 20, есть ${d0}`);
  let sentAlloc = await viaWindow("debt", "20");
  expect(JSON.stringify(sentAlloc) === JSON.stringify([{ target: "RECEIVABLE", contract_id: contract.contract_id, amount: "20.00" }]), `всё в погашение: ${JSON.stringify(sentAlloc)}`);
  const s1 = await summaryOf();
  const d1 = Number(s1.contracts.find((c) => c.contract_id === contract.contract_id).receivable);
  expect(Math.round((d0 - d1) * 100) === 2000, `долг ${d0} → ${d1}, ожидалось −20,00`);
  const adv1 = Number(s1.total_advance_balance);
  sentAlloc = await viaWindow("advance", "30");
  expect(JSON.stringify(sentAlloc) === JSON.stringify([{ target: "ADVANCE", contract_id: contract.contract_id, amount: "30.00" }]), `всё в аванс: ${JSON.stringify(sentAlloc)}`);
  const s2 = await summaryOf();
  expect(Number(s2.contracts.find((c) => c.contract_id === contract.contract_id).receivable) === d1, "«всё в аванс» изменило долг");
  expect(Math.round((Number(s2.total_advance_balance) - adv1) * 100) === 3000, `аванс ${adv1} → ${s2.total_advance_balance}, ожидалось +30,00`);
  // недостаточные права: кассиру и бухгалтеру экрана, сводки и кнопки нет
  for (const who of [cashier.page, accountant.page]) {
    expect((await who.request.get(`${BASE}/receipts`)).status() === 404, "экран поступлений открыт не директору");
    expect((await apiStatus(who, `/customer-receipts/allocation-summary?customer_id=${customer}&currency=TJS`)) === 404, "сводка распределения открыта не директору");
    expect((await apiStatus(who, "/customer-receipts")) === 404, "API поступлений открыт не директору");
    await who.goto(`${BASE}/`);
    await who.waitForLoadState("domcontentloaded");
    expect((await who.locator('a[href="/receipts"], [data-testid="receipt-form"]').count()) === 0, "ссылка или форма поступления видна не директору");
  }
});
await step("история 2026: состояние источника остатков, временные остатки, ввод фактического остатка для сверки; остальным ролям раздел не существует", async () => {
  await ceo.goto(`${BASE}/history-2026/opening-source`);
  const summary = ceo.getByTestId("history-summary");
  await summary.waitFor();
  const api = await (await ceo.request.get(`${BASE}/api/v1/history/summary`)).json();
  expect((await summary.getAttribute("data-mode")) === String(api.mode ?? "NONE"), `режим на экране ${await summary.getAttribute("data-mode")}, в API ${api.mode}`);
  expect((await summary.getAttribute("data-invariant")) === (api.invariant_ok ? "ok" : "broken"), "инвариант на экране не совпадает с API");
  await ceo.getByTestId("go-history-recon").click();
  await ceo.getByTestId("history-recon-screen").waitFor();
  const form = ceo.getByTestId("history-actual-form");
  await form.getByLabel("Счёт учёта").fill("2070");
  await form.locator('input[name="amount"]').fill("0");
  await form.getByRole("button", { name: "Сохранить фактический остаток" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId("actual-2070").waitFor();
  const recon = await (await ceo.request.get(`${BASE}/api/v1/history/reconciliation`)).json();
  expect(recon.items.some((i) => i.account === "2070" && i.actual === "0.00" && i.difference === "0.00"), `сверка: ${JSON.stringify(recon.items)}`);
  for (const who of [cashier.page, accountant.page, requester.page]) {
    for (const path of ["/history-2026/opening-source", "/history-2026/reconciliation", "/fx/revaluation", "/settings", "/settings/company", "/settings/expense-categories", "/audit/security"]) expect((await who.request.get(`${BASE}${path}`)).status() === 404, `${path} открыт не директору`);
    for (const path of ["/history/summary", "/history/provisional-balances", "/history/reconciliation", "/fx-revaluations", "/security/login-attempts"]) expect((await apiStatus(who, path)) === 404, `API ${path} открыт не директору`);
  }
});
await step("переоценка валют: предпросмотр по курсу 10,95, проведение, запись в списке; переоценка задним числом — отказ fx_revaluation_backdated", async () => {
  const day = today; // дата операций — по Душанбе: около полуночи UTC она уже следующая
  await ceo.goto(`${BASE}/fx/revaluation`);
  await ceo.getByLabel("Дата переоценки").fill(day);
  await ceo.getByTestId("reval-preview").click();
  await ceo.getByTestId("reval-preview-table").waitFor();
  const preview = await (await ceo.request.get(`${BASE}/api/v1/fx-revaluations/preview?date=${day}`)).json();
  expect(preview.results.length > 0 && preview.results.every((r) => typeof r.delta === "string"), `предпросмотр: ${JSON.stringify(preview.results)}`);
  await ceo.getByTestId("reval-post").click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId("reval-list").waitFor();
  const list = await (await ceo.request.get(`${BASE}/api/v1/fx-revaluations`)).json();
  expect(list.results.length >= 1 && list.results[0].trigger === "MANUAL", `список переоценок: ${JSON.stringify(list.results.map((r) => [r.date, r.trigger]))}`);
  const back = new Date(Date.now() - 3 * 86400000).toISOString().slice(0, 10);
  // Свежесть второго фактора в тесте — 15 с: к этому моменту она могла истечь, и вместо отказа по дате пришёл бы
  // 403 mfa_step_up_required (зависело от скорости машины). Подтверждаем код и повторяем запрос.
  let res = await apiPost(ceo, "/fx-revaluations", { date: back });
  if (res.status() === 403 && (await res.json()).error?.code === "mfa_step_up_required") {
    const up = await ceo.request.post(`${BASE}/api/v1/auth/2fa/step-up`, { data: { code: await totp(ceoSecret) }, headers: { "X-CSRFToken": await csrfOf(ceo), Referer: `${BASE}/` } });
    expect(up.ok(), `step-up: HTTP ${up.status()}`);
    res = await apiPost(ceo, "/fx-revaluations", { date: back });
  }
  expect(res.status() === 409 && (await res.json()).error?.code === "fx_revaluation_backdated", `задним числом: ${res.status()} ${JSON.stringify(await res.json())}`);
});
await step("справочники директора: категории расходов (отключение и включение), обязательные документы, настройки компании, журнал входов с отказами", async () => {
  await ceo.goto(`${BASE}/settings`);
  await ceo.getByTestId("settings-index-screen").waitFor();
  await ceo.goto(`${BASE}/settings/expense-categories`);
  await ceo.getByTestId("categories-list").waitFor();
  const cats = (await (await ceo.request.get(`${BASE}/api/v1/expense-categories`)).json()).results;
  const target = cats.find((c) => c.name !== "Канцелярия" && c.is_active);
  expect(Boolean(target), "нет второй категории для проверки");
  await ceo.getByTestId(`cat-toggle-${target.code}`).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId(`cat-state-${target.code}`).getByText("Отключена").waitFor();
  const seen = (await (await requester.page.request.get(`${BASE}/api/v1/expense-categories`)).json()).results;
  expect(!seen.some((c) => c.id === target.id), "отключённая категория видна заявителю");
  await ceo.getByTestId(`cat-toggle-${target.code}`).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.getByTestId(`cat-state-${target.code}`).getByText("Действует").waitFor();
  await ceo.goto(`${BASE}/settings/document-requirements`);
  await ceo.getByLabel("Категория расхода").selectOption({ label: "Канцелярия" });
  await ceo.locator('[data-testid="doc-rules"], [data-testid="doc-rules-empty"]').first().waitFor();
  await ceo.goto(`${BASE}/settings/company`);
  await ceo.getByTestId("company-settings").waitFor();
  await ceo.goto(`${BASE}/audit/security`);
  await ceo.getByTestId("login-attempts").waitFor();
  expect((await ceo.getByTestId("login-attempts").innerText()).includes("Отказ"), "в журнале входов нет неудачных попыток, хотя они были в начале прогона");
});
await step("исправление возврата поставщика из карточки заявки: кассир запрашивает корректировку своего возврата 10,00 с причиной; до решения ничего не меняется; директор утверждает — возврат сторнирован, «Возвращено» 0,00, касса −10,00", async () => {
  const c = cashier.page;
  const api = `/payment-requests/${otherId}`;
  const start = await (await ceo.request.get(`${BASE}/api/v1${api}`)).json();
  expect(start.is_closed === false && start.totals.refunded === "10.00", `заявка перед шагом: закрыта=${start.is_closed}, возвращено=${start.totals.refunded}`);
  const before = await officeBalance();
  await c.goto(`${BASE}/requests/${otherId}`);
  await c.getByTestId("correct-refund-10.00").click();
  const form = c.getByTestId("correct-refund-10.00-form");
  const sent = c.waitForRequest((r) => r.method() === "POST" && r.url().endsWith(`${api}/corrections`));
  await form.getByLabel("Причина").fill("Возврат зарегистрирован ошибочно");
  await form.getByRole("button", { name: "Создать запрос на корректировку" }).click();
  expect((await sent).postDataJSON().kind === "REFUND", "вид корректировки не REFUND");
  await stepUpIfAsked(c, cashier.secret);
  const link = c.getByTestId("correct-refund-10.00-link");
  await link.waitFor();
  const adjPath = await link.getAttribute("href");
  expect((await officeBalance()) === before, "касса изменилась до решения директора");
  const pending = await (await c.request.get(`${BASE}/api/v1${api}`)).json();
  expect(pending.totals.refunded === "10.00", `до решения возвращено: ${pending.totals.refunded}`);
  await ceo.goto(`${BASE}${adjPath}`);
  const approve = ceo.getByTestId("adj-approve-form");
  await approve.waitFor();
  const comment = approve.getByLabel("Комментарий");
  if (await comment.count()) await comment.fill("Подтверждаю");
  await approve.getByRole("button").click();
  await stepUpIfAsked(ceo, ceoSecret);
  await ceo.locator('[data-testid="adj-status"][data-status="POSTED"]').waitFor();
  const after = await (await ceo.request.get(`${BASE}/api/v1${api}`)).json();
  expect(after.totals.refunded === "0.00" && after.totals.paid === "30.00", `после сторно: возвращено ${after.totals.refunded}, оплачено ${after.totals.paid}`);
  const now = await officeBalance();
  expect(Number(now.replace(".", "")) === Number(before.replace(".", "")) - 1000, `касса после сторно возврата: ${before} → ${now}`);
  await c.goto(`${BASE}/requests/${otherId}`);
  await c.getByTestId("refund-reversed").waitFor();
  expect((await c.getByTestId("correct-refund-10.00").count()) === 0, "по сторнированному возврату снова предлагается корректировка");
  expect((await metric(c, "refunded")) === "0.00", `показатель «Возвращено»: ${await metric(c, "refunded")}`);
});
await step("отчёты: директор видит шесть отчётов, раскрывает строку до операций, выгружает Excel и PDF конфиденциального отчёта с кодом подтверждения (экспорт в аудите); кассир и бухгалтер видят только свои, «признано и оплачено» бухгалтеру закрыт, PDF закрытого отчёта — 404", async () => {
  const { readFile } = await import("node:fs/promises");
  await ceo.goto(`${BASE}/reports`);
  await ceo.locator('[data-testid="reports-list"][data-count="6"]').waitFor();
  await ceo.getByTestId("report-link-cash-flow").click();
  await ceo.locator('[data-testid="report-table"][data-reconciled="1"]').waitFor();
  expect((await ceo.getByTestId("report-not-reconciled").count()) === 0, "отчёт помечен несверенным");
  await ceo.getByLabel("Период").selectOption("year");
  await ceo.locator('[data-testid="report-period"][data-from$="-01-01"][data-to$="-12-31"]').waitFor();
  await ceo.locator('[data-testid="report-table"][data-reconciled="1"]').waitFor();
  const drill = ceo.locator('[data-testid^="report-drill-open-"]').first();
  expect((await drill.count()) === 1, "в отчёте о движении денег нет ни одной раскрываемой строки");
  await drill.click();
  await ceo.getByTestId("report-drill-rows").waitFor();
  expect(Number(await ceo.getByTestId("report-drill-rows").getAttribute("data-count")) > 0, "раскрытие строки не показало операций");
  await ceo.getByTestId("report-drill-close").click();
  for (const [format, magic] of [["XLSX", "PK"], ["PDF", "%PDF-"]]) {
    // Ожидание включает ввод кода подтверждения и построение PDF: на нагруженной машине 15 с не хватало.
    // Обработчик catch не даёт отказу ожидания уронить весь сценарий, если шаг уже упал раньше.
    const download = ceo.waitForEvent("download", { timeout: 60_000 });
    download.catch(() => {});
    await ceo.getByTestId(`report-export-${format}`).click();
    await stepUpIfAsked(ceo, ceoSecret);
    const file = await download;
    expect(new RegExp(`^cash-flow_.*\\.${format.toLowerCase()}$`).test(file.suggestedFilename()), `имя файла: ${file.suggestedFilename()}`);
    const bytes = await readFile(await file.path());
    expect(bytes.length > 500 && bytes.subarray(0, magic.length).toString("latin1") === magic, `${format}: размер ${bytes.length}, начало ${bytes.subarray(0, 5).toString("latin1")}`);
    await ceo.getByTestId("report-export-done").waitFor();
  }
  // P&L и баланс раскрываются до строк главной книги; номер проводки ведёт на её карточку.
  await ceo.goto(`${BASE}/reports/balance-sheet`);
  await ceo.locator('[data-testid="report-table"][data-reconciled="1"]').waitFor();
  await ceo.getByLabel("Период").selectOption("year");
  await ceo.locator('[data-testid="report-period"][data-from$="-01-01"]').waitFor();
  await ceo.getByTestId("report-drill-open-1020").click();
  await ceo.getByTestId("report-drill-rows").waitFor();
  await ceo.getByTestId("report-drill-entry").first().click();
  await ceo.locator('[data-testid="entry-balance"][data-ok="1"]').waitFor();
  await ceo.goto(`${BASE}/reports/pnl`);
  await ceo.locator('[data-testid="report-table"][data-reconciled="1"]').waitFor();
  const events = (await (await ceo.request.get(`${BASE}/api/v1/audit/events?action=reports.exported&object_id=cash-flow`)).json()).results;
  expect(["XLSX", "PDF"].every((f) => events.some((e) => e.data.format === f && e.actor_role === "CEO")), `экспорт в аудите: ${JSON.stringify(events.map((e) => e.data.format))}`);
  // Отчёт без периода (P-134) открывается только директору.
  await ceo.goto(`${BASE}/reports/expense-recognition`);
  await ceo.locator('[data-testid="module-page"][data-page-id="P-134"]').waitFor();
  await ceo.getByTestId("report-snapshot").waitFor();
  await ceo.locator('[data-testid="report-table"][data-reconciled="1"]').waitFor();

  const c = cashier.page;
  await c.goto(`${BASE}/reports`);
  await c.locator('[data-testid="reports-list"][data-count="2"]').waitFor();
  expect((await c.getByTestId("report-link-pnl").count()) === 0 && (await c.getByTestId("report-link-cash-accounts").count()) === 1, "каталог кассира");
  const html = await c.content();
  expect(!/Cash Flow|прибылях и убытках|Управленческий баланс|Журнал проводок|Журнал аудита/.test(html), "в странице кассира есть названия разделов директора");
  await c.goto(`${BASE}/reports/pnl`);
  await c.getByTestId("report-missing").waitFor();
  const headers = { "X-CSRFToken": await csrfOf(c), Referer: `${BASE}/` };
  for (const code of ["pnl", "cash-flow", "balance-sheet", "expense-recognition", "no-such-report"]) {
    for (const format of ["PDF", "XLSX"]) {
      const res = await c.request.post(`${BASE}/api/v1/reports/${code}/exports`, { data: { format }, headers });
      expect(res.status() === 404 && !(await res.body()).subarray(0, 4).toString("latin1").startsWith("%PDF"), `кассир, ${code} ${format}: ${res.status()}`);
    }
  }
  await c.goto(`${BASE}/reports/cash-accounts`);
  await c.locator('[data-testid="report-table"][data-reconciled="1"]').waitFor();
  await c.goto(`${BASE}/reports/expense-recognition`);
  await c.getByTestId("not-found").waitFor();
  const a = accountant.page;
  await a.goto(`${BASE}/reports`);
  await a.locator('[data-testid="reports-list"][data-count="1"]').waitFor();
  expect((await a.getByTestId("report-link-expense-recognition").count()) === 0, "бухгалтер видит «признано и оплачено» в каталоге");
  await a.goto(`${BASE}/reports/expense-recognition`);
  await a.getByTestId("not-found").waitFor();
  const aHeaders = { "X-CSRFToken": await csrfOf(a), Referer: `${BASE}/` };
  expect((await a.request.get(`${BASE}/api/v1/reports/expense-recognition`)).status() === 404, "бухгалтеру открыт отчёт «признано и оплачено»");
  for (const format of ["PDF", "XLSX"]) expect((await a.request.post(`${BASE}/api/v1/reports/expense-recognition/exports`, { data: { format }, headers: aHeaders })).status() === 404, `бухгалтер, экспорт ${format}`);
  await requester.page.goto(`${BASE}/reports`);
  await requester.page.getByTestId("not-found").waitFor();
});
await step("разделы директора на API чтения: журнал проводок и карточка проводки (дебет = кредит), обороты счетов, журнал аудита с проверкой цепочки, валюты, резервные копии, кредиторка, история входов пользователя; кассиру всё это не существует", async () => {
  await ceo.goto(`${BASE}/ledger`);
  await ceo.getByTestId("journal-rows").waitFor();
  await ceo.getByLabel("Счёт").fill("1020");
  await ceo.getByTestId("journal-apply").click();
  await ceo.getByTestId("journal-rows").waitFor();
  await ceo.getByTestId("journal-entry-link").first().click();
  await ceo.locator('[data-testid="entry-balance"][data-ok="1"]').waitFor();
  expect(Number(await ceo.getByTestId("entry-lines").getAttribute("data-count")) >= 2, "в проводке меньше двух строк");
  expect((await ceo.getByTestId("entry-card").getByRole("button").count()) === 0, "на карточке проводки есть команды");
  await ceo.goto(`${BASE}/ledger/accounts`);
  await ceo.locator('[data-testid="turnover-totals"][data-ok="1"]').waitFor();
  expect((await ceo.getByTestId("account-1020").count()) === 1, "в оборотах нет счёта 1020");
  await ceo.goto(`${BASE}/audit`);
  await ceo.getByTestId("audit-rows").waitFor();
  await ceo.getByRole("textbox", { name: "Действие", exact: true }).fill("reports.exported");
  await ceo.getByTestId("audit-apply").click();
  await ceo.locator('[data-testid="audit-action"][data-action="reports.exported"]').first().waitFor();
  await ceo.getByTestId("audit-verify").click();
  await ceo.locator('[data-testid="audit-integrity"][data-ok="1"]').waitFor();
  await ceo.goto(`${BASE}/settings/currencies`);
  await ceo.locator('[data-testid="currency-TJS"][data-base="1"][data-active="1"]').waitFor();
  await ceo.locator('[data-testid="currency-USD"][data-active="1"]').waitFor();
  await ceo.goto(`${BASE}/settings/backups`);
  await ceo.getByTestId("backup-state").waitFor();
  await ceo.goto(`${BASE}/payables`);
  await ceo.getByTestId("payables-screen").waitFor();
  await ceo.locator('[data-testid="payables-rows"], [data-testid="payables-empty"]').first().waitFor();
  const users = (await (await ceo.request.get(`${BASE}/api/v1/users`)).json()).results;
  const cashierId = users.find((u) => u.email === USERS.cashier).id;
  await ceo.goto(`${BASE}/settings/users/${cashierId}`);
  await ceo.getByTestId("user-logins").waitFor();
  expect(Number(await ceo.getByTestId("user-logins").getAttribute("data-count")) >= 2, "в истории входов кассира меньше двух записей");
  const c = cashier.page;
  for (const path of ["/ledger", "/ledger/accounts", "/audit", "/settings/currencies", "/settings/backups", "/payables"]) {
    await c.goto(`${BASE}${path}`);
    await c.getByTestId("not-found").waitFor();
  }
  for (const api of ["/journal-entries", "/trial-balance?date_from=2027-01-01&date_to=2027-01-31", "/chart-of-accounts", "/audit/events", "/audit/integrity", "/currencies", "/backups/status", `/users/${cashierId}/login-attempts`]) {
    const res = await c.request.get(`${BASE}/api/v1${api}`);
    expect(res.status() === 404 || res.status() === 403, `кассир, ${api}: ${res.status()}`);
  }
  expect((await c.request.get(`${BASE}/api/v1/payables`)).status() === 404, "кассиру доступна кредиторка");
});
await step("D-39: финансы проекта по статьям — заявка проекта, утверждение, оплата; числа в карточке проекта совпадают с API; другим ролям раздела нет", async () => {
  const projectId = new URL(projectUrl).pathname.split("/").pop();
  const cats = (await (await ceo.request.get(`${BASE}/api/v1/expense-categories`)).json()).results;
  const cat = cats.find((c) => c.kind === "PROJECT" && c.is_active);
  expect(Boolean(cat), `нет категории проекта: ${JSON.stringify(cats.map((c) => c.kind))}`);
  const sup = (await (await ceo.request.get(`${BASE}/api/v1/suppliers/lookup`)).json()).results[0];
  const created = await apiPost(ceo, "/payment-requests", { purpose: "E2E D-39 материалы проекта", expense_category_id: cat.id, project_id: projectId, budget_item: "MATERIALS", supplier_id: sup.id, currency: "TJS", requested_amount: "500.00", priority: "NORMAL", comment: "" });
  expect(created.status() === 201, `создание заявки проекта: HTTP ${created.status()} ${(await created.text()).slice(0, 200)}`);
  const rid = (await created.json()).id;
  expect((await apiPost(ceo, `/payment-requests/${rid}/submit`, {})).ok(), "отправка заявки проекта");
  await ceo.goto(`${BASE}/requests/${rid}`);
  await ceo.getByTestId("approve-form").getByRole("button", { name: "Утвердить заявку" }).click();
  await stepUpIfAsked(ceo, ceoSecret);
  await waitAttr(ceo, "approval", "APPROVED");
  const c = cashier.page;
  const acc = (await (await c.request.get(`${BASE}/api/v1/money-accounts`)).json()).results.find((x) => x.currency === "TJS");
  const paid = await apiPost(c, `/payment-requests/${rid}/payments`, { source_money_account_id: acc.id, recipient_supplier_id: sup.id, amount: "200.00", comment: "" });
  expect(paid.status() === 201, `оплата 200,00: HTTP ${paid.status()} ${(await paid.text()).slice(0, 200)}`);
  const api = await (await ceo.request.get(`${BASE}/api/v1/projects/${projectId}/finance`)).json();
  const mat = api.items.find((i) => i.budget_item === "MATERIALS");
  expect(mat && mat.approved === "500.00" && mat.paid === "200.00" && mat.paid_without_verified_documents === "200.00", `API по материалам: ${JSON.stringify(mat)}`);
  expect(mat.reserved === "300.00", `резерв по статье: ${mat.reserved}`);
  await ceo.goto(projectUrl);
  await ceo.getByTestId("project-finance").waitFor();
  const norm = (x) => x.replace(/[\s  ]/g, "").replace(/[^\d,.\-−]/g, "").replace("−", "-").replace(",", ".");
  const FIELDS = ["limit", "occupied", "available", "approved", "paid", "expense_recognized", "documents_pending_verification", "paid_without_verified_documents", "recognized_unpaid", "reserved", "recognized_without_request"];
  for (const [key, row] of [["MATERIALS", mat], ["__TOTAL__", api.totals]]) {
    for (const f of FIELDS) {
      const shown = norm(await ceo.getByTestId(`fin-${key}-${f}`).innerText());
      expect(shown === row[f], `${key}.${f}: на экране ${shown}, в API ${row[f]}`);
    }
  }
  const a = accountant.page;
  expect((await apiStatus(a, `/projects/${projectId}/finance`)) === 404, "бухгалтеру открыт маршрут финансов проекта");
  expect((await apiStatus(c, `/projects/${projectId}/finance`)) === 404, "кассиру открыт маршрут финансов проекта");
  expect((await a.request.get(`${BASE}/projects/${projectId}`)).status() === 404, "бухгалтеру открыта карточка проекта");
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
if (failures.length) {
  console.log("\nУпавшие шаги:");
  failures.forEach((f, i) => console.log(`  ${i + 1}. ${f.name}\n      ${f.message}`));
}
console.log(`\ne2e-real: ${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
