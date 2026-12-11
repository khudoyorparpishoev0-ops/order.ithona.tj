// MOCK-API-DEV-ONLY — отдельный процесс для разработки и e2e-тестов.
// В сборку Next не входит (tests/unit/build-output.test.ts это проверяет).
// Пользователи и пароли вымышленные; реальных данных здесь нет и быть не должно.
import { createServer } from "node:http";
import { randomBytes } from "node:crypto";

const PORT = Number(process.env.MOCK_API_PORT ?? 8787);
const OTP = "123456";
const PASSWORD = "demo-password";
const RECOVERY = "demo-recovery-0001";
const SETUP_SECRET = "JBSWY3DPEHPK3PXP"; // общеизвестный учебный секрет из документации TOTP, не настоящий
const USERS = {
  "ceo@demo.test": { id: "u-1", full_name: "Демо Директор", role: "CEO", enrolled: true },
  "cashier@demo.test": { id: "u-2", full_name: "Демо Кассир", role: "CASHIER", enrolled: true },
  "accountant@demo.test": { id: "u-3", full_name: "Демо Бухгалтер", role: "ACCOUNTANT", enrolled: true },
  "engineer@demo.test": { id: "u-4", full_name: "Демо Инженер", role: "CHIEF_ENGINEER", enrolled: true },
  "requester@demo.test": { id: "u-5", full_name: "Демо Заявитель", role: "REQUESTER", enrolled: true },
  "new@demo.test": { id: "u-6", full_name: "Демо Новый", role: "REQUESTER", enrolled: false },
};
/** Счётчик обращений за CSRF-токеном — тесты проверяют, что клиент получает токен сам. */
let csrfCalls = 0;
/** token -> { username, verified } */
const sessions = new Map();

function cookiesOf(req) {
  const out = {};
  for (const part of (req.headers.cookie ?? "").split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k) out[k] = decodeURIComponent(v.join("="));
  }
  return out;
}

function send(res, status, body, setCookies = []) {
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Request-Id": randomBytes(6).toString("hex"), ...(setCookies.length ? { "Set-Cookie": setCookies } : {}) });
  res.end(body === null ? "" : JSON.stringify(body));
}

function fail(res, status, code, message, setCookies) {
  send(res, status, { error: { code, message, details: [], request_id: randomBytes(6).toString("hex") } }, setCookies);
}

async function readJson(req) {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  try {
    return JSON.parse(raw || "{}");
  } catch {
    return {};
  }
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", "http://mock");
  const path = url.pathname.replace(/\/$/, "");
  const jar = cookiesOf(req);
  const setCookies = [];
  const session = jar.sessionid ? sessions.get(jar.sessionid) : undefined;

  // Как в настоящем backend: cookie csrftoken выдаёт только GET /auth/csrf.
  if (req.method === "GET" && path === "/api/v1/auth/csrf") {
    csrfCalls += 1;
    if (!jar.csrftoken) setCookies.push(`csrftoken=${randomBytes(16).toString("hex")}; Path=/; SameSite=Lax`);
    return send(res, 200, { detail: "ok" }, setCookies);
  }
  if (req.method === "GET" && path === "/api/v1/_mock/csrf-calls") return send(res, 200, { count: csrfCalls });
  if (req.method !== "GET" && (!jar.csrftoken || req.headers["x-csrftoken"] !== jar.csrftoken)) {
    return fail(res, 403, "csrf_failed", "CSRF", setCookies);
  }

  if (req.method === "GET" && path === "/api/v1/auth/me") {
    if (!session) return fail(res, 403, "not_authenticated", "", setCookies);
    const u = USERS[session.email];
    // Форма ответа — как у backend/apps/identity/api: {"user": {...}, "full_session": bool}.
    return send(res, 200, { user: { id: u.id, email: session.email, full_name: u.full_name, role: u.role, language: session.language ?? "ru" }, full_session: session.verified }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/login") {
    const body = await readJson(req);
    if (typeof body.email !== "string" || !Object.hasOwn(USERS, body.email) || body.password !== PASSWORD) return fail(res, 401, "invalid_credentials", "", setCookies);
    const token = randomBytes(24).toString("hex");
    const u = USERS[body.email];
    sessions.set(token, { email: body.email, verified: false, fresh: false, enrolled: u.enrolled, others: [{ id: "s-2", device: "Firefox, Windows", ip: "203.0.113.7", last_seen_at: "2027-01-10T08:15:00+05:00", is_current: false }] });
    setCookies.push(`sessionid=${token}; Path=/; HttpOnly; SameSite=Lax`);
    return send(res, 200, { user: { id: u.id, email: body.email, full_name: u.full_name, role: u.role, language: "ru" }, mfa_required: true, mfa_enrolled: u.enrolled }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/logout") {
    if (jar.sessionid) sessions.delete(jar.sessionid);
    setCookies.push("sessionid=; Path=/; HttpOnly; Max-Age=0; SameSite=Lax");
    return send(res, 204, null, setCookies);
  }
  if (!session) return fail(res, 403, "not_authenticated", "", setCookies);

  if (req.method === "POST" && path === "/api/v1/auth/2fa/verify") {
    const body = await readJson(req);
    const ok = session.enrolled && (body.code === OTP || (body.recovery_code === RECOVERY && !session.recoveryUsed));
    if (!ok) return fail(res, 401, "invalid_mfa_code", "", setCookies);
    if (body.recovery_code) session.recoveryUsed = true;
    session.verified = true;
    return send(res, 200, { ok: true }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/2fa/setup") {
    return send(res, 200, { secret: SETUP_SECRET, otpauth_uri: `otpauth://totp/Demo:${encodeURIComponent(session.email)}?secret=${SETUP_SECRET}&issuer=Demo` }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/2fa/confirm") {
    const body = await readJson(req);
    if (body.code !== OTP) return fail(res, 401, "invalid_mfa_code", "", setCookies);
    session.enrolled = true;
    session.verified = true;
    return send(res, 200, { recovery_codes: ["demo-recovery-0001", "demo-recovery-0002", "demo-recovery-0003", "demo-recovery-0004"] }, setCookies);
  }
  // Всё ниже — только для полной сессии.
  if (!session.verified) return fail(res, 403, "mfa_required", "", setCookies);

  if (req.method === "POST" && path === "/api/v1/auth/step-up") {
    const body = await readJson(req);
    if (body.code !== OTP) return fail(res, 401, "invalid_mfa_code", "", setCookies);
    session.fresh = true;
    return send(res, 200, { ok: true }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/password/change") {
    const body = await readJson(req);
    if (body.current_password !== PASSWORD) return send(res, 400, { error: { code: "validation_error", message: "Ошибка проверки данных", details: { current_password: ["Неверный текущий пароль."] } } }, setCookies);
    if (typeof body.new_password !== "string" || /^\d+$/.test(body.new_password)) return send(res, 400, { error: { code: "validation_error", message: "Ошибка проверки данных", details: { new_password: ["Пароль не может состоять только из цифр."] } } }, setCookies);
    return send(res, 204, null, setCookies);
  }
  if (req.method === "PATCH" && path === "/api/v1/auth/me/preferences") {
    const body = await readJson(req);
    if (["ru", "en", "tg"].includes(body.language)) session.language = body.language;
    return send(res, 200, { ok: true }, setCookies);
  }
  if (req.method === "GET" && path === "/api/v1/auth/sessions") {
    return send(res, 200, { results: [{ id: "s-1", device: "Chromium, Linux", ip: "198.51.100.4", last_seen_at: "2027-01-10T09:00:00+05:00", is_current: true }, ...session.others], next_cursor: null, prev_cursor: null, has_more: false }, setCookies);
  }
  const revoke = /^\/api\/v1\/auth\/sessions\/([^/]+)\/revoke$/.exec(path);
  if (req.method === "POST" && revoke) {
    // Чувствительное действие: нужен свежий второй фактор.
    if (!session.fresh) return fail(res, 403, "fresh_mfa_required", "", setCookies);
    session.fresh = false;
    session.others = session.others.filter((s) => s.id !== revoke[1]);
    return send(res, 204, null, setCookies);
  }
  return fail(res, 404, "not_found", "", setCookies);
});

server.listen(PORT, "127.0.0.1", () => console.log(`mock api: http://127.0.0.1:${PORT}`));
