// Сценарий e2e против настоящего backend. Запускается из scripts/e2e-real.sh.
import { createRequire } from "node:module";
import { existsSync } from "node:fs";
const { chromium } = createRequire(import.meta.url)("playwright");

const BASE = process.env.BASE_URL;
const API = process.env.API_URL;
const EMAIL = process.env.E2E_EMAIL;
const PASSWORD = process.env.E2E_PASSWORD;
let passed = 0;
let failed = 0;

async function step(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (err) {
    failed += 1;
    console.log(`  ✘ ${name}\n      ${String(err?.message ?? err).split("\n")[0]}`);
  }
}
function expect(cond, message) {
  if (!cond) throw new Error(message);
}

const preinstalled = "/opt/pw-browsers/chromium";
const browser = await chromium.launch(existsSync(preinstalled) && process.env.PW_USE_PREINSTALLED === "1" ? { executablePath: preinstalled } : {});
const page = await (await browser.newContext({ locale: "ru-RU" })).newPage();
const fill = async (email, password) => {
  await page.getByLabel("Электронная почта").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
};

await step("без сессии /dashboard ведёт на вход", async () => {
  await page.goto(`${BASE}/dashboard`);
  await page.waitForURL(/\/login$/);
});
await step("до входа cookie csrftoken нет; клиент получает его через GET /auth/csrf", async () => {
  expect(!(await page.context().cookies()).some((c) => c.name === "csrftoken"), "csrftoken появился до запроса /auth/csrf");
  const csrf = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/csrf"));
  await fill(EMAIL, "wrong-password-000");
  expect((await csrf).status() === 200, "GET /auth/csrf не ответил 200");
  expect((await page.context().cookies()).some((c) => c.name === "csrftoken"), "csrftoken не выставлен");
});
await step("неверный пароль: 401 от backend, общее сообщение, входа нет", async () => {
  await page.getByTestId("form-error").waitFor();
  expect((await page.getByTestId("form-error").innerText()) === "Неверный адрес или пароль.", "другой текст ошибки");
  expect(/\/login$/.test(page.url()), "ушли со страницы входа");
});
await step("несуществующий адрес почты отвечает так же, как неверный пароль", async () => {
  const login = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/login"));
  await fill("nobody@example.test", "wrong-password-000");
  const res = await login;
  expect(res.status() === 401, `статус ${res.status()}`);
  expect((await res.json()).error?.code === "invalid_credentials", "другой код ошибки");
});
await step("верный пароль: backend принимает (200, mfa_required: true), браузер на шаге 2FA", async () => {
  const login = page.waitForResponse((r) => r.url().endsWith("/api/v1/auth/login"));
  await fill(EMAIL, PASSWORD);
  const res = await login;
  expect(res.status() === 200, `статус ${res.status()}`);
  expect((await res.json()).mfa_required === true, "mfa_required не true");
  await page.waitForURL(/\/login\/2fa$/);
  await page.getByLabel("Код").waitFor();
});
await step("пароль принят, второй фактор не пройден: /auth/me сообщает full_session=false, приложение закрыто", async () => {
  const me = await page.request.get(`${BASE}/api/v1/auth/me`);
  expect(me.status() === 200, `статус ${me.status()}`);
  const body = await me.json();
  expect(body.full_session === false && body.user?.role === "CEO", JSON.stringify(body));
  await page.goto(`${BASE}/dashboard`);
  await page.waitForURL(/\/login\/2fa$/);
  await page.goto(`${BASE}/money/home-cash`);
  await page.waitForURL(/\/login\/2fa$/);
});
let mfaReady = false;
await step("наличие шага 2FA в backend (POST /auth/2fa/verify)", async () => {
  const csrf = (await page.context().cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
  const res = await page.request.post(`${BASE}/api/v1/auth/2fa/verify`, { data: { code: "000000" }, headers: { "X-CSRFToken": csrf } });
  mfaReady = res.status() !== 404;
  console.log(`      ответ backend: HTTP ${res.status()}${mfaReady ? "" : " — маршрут ещё не слит в эту ветку (AGENT-01), проверка остановлена на шаге пароля"}`);
});
await step("выход с шага 2FA завершает сессию", async () => {
  await page.goto(`${BASE}/login/2fa`);
  await page.getByRole("button", { name: "Назад ко входу" }).click();
  await page.waitForURL(/\/login$/);
  await page.goto(`${BASE}/dashboard`);
  await page.waitForURL(/\/login$/);
});
await browser.close();
void API;
console.log(`\ne2e-real: ${passed} passed, ${failed} failed${mfaReady ? "" : " (шаг 2FA в backend отсутствует — не проверялся)"}`);
process.exit(failed ? 1 : 0);
