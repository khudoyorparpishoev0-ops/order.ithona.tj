// MOCK-API-DEV-ONLY — отдельный процесс для разработки и e2e-тестов.
// В сборку Next не входит (tests/unit/build-output.test.ts это проверяет).
// Пользователи и пароли вымышленные; реальных данных здесь нет и быть не должно.
import { createServer } from "node:http";
import { randomBytes } from "node:crypto";

const PORT = Number(process.env.MOCK_API_PORT ?? 8787);
const OTP = "123456";
const PASSWORD = "demo-password";
const USERS = {
  ceo: { id: "u-1", full_name: "Демо Директор", role: "CEO" },
  cashier: { id: "u-2", full_name: "Демо Кассир", role: "CASHIER" },
  accountant: { id: "u-3", full_name: "Демо Бухгалтер", role: "ACCOUNTANT" },
  engineer: { id: "u-4", full_name: "Демо Инженер", role: "CHIEF_ENGINEER" },
  requester: { id: "u-5", full_name: "Демо Заявитель", role: "REQUESTER" },
};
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
  if (!jar.csrftoken) setCookies.push(`csrftoken=${randomBytes(16).toString("hex")}; Path=/; SameSite=Lax`);
  const session = jar.sessionid ? sessions.get(jar.sessionid) : undefined;

  if (req.method !== "GET" && (!jar.csrftoken || req.headers["x-csrftoken"] !== jar.csrftoken)) {
    return fail(res, 403, "csrf_failed", "CSRF", setCookies);
  }

  if (req.method === "GET" && path === "/api/v1/auth/me") {
    if (!session) return fail(res, 401, "not_authenticated", "", setCookies);
    if (!session.verified) return fail(res, 401, "two_factor_required", "", setCookies);
    const u = USERS[session.username];
    return send(res, 200, { ...u, permissions: [], language: "ru", theme: "light", two_factor_enabled: true, company: { id: "c-1", name: "ООО «Демо»" } }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/login") {
    const body = await readJson(req);
    if (!Object.hasOwn(USERS, body.username) || body.password !== PASSWORD) return fail(res, 401, "invalid_credentials", "", setCookies);
    const token = randomBytes(24).toString("hex");
    sessions.set(token, { username: body.username, verified: false });
    setCookies.push(`sessionid=${token}; Path=/; HttpOnly; SameSite=Lax`);
    return send(res, 200, { two_factor_required: true }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/2fa/verify") {
    if (!session) return fail(res, 401, "not_authenticated", "", setCookies);
    const body = await readJson(req);
    if (body.code !== OTP) return fail(res, 400, "invalid_otp", "", setCookies);
    session.verified = true;
    return send(res, 200, { ok: true }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/logout") {
    if (jar.sessionid) sessions.delete(jar.sessionid);
    setCookies.push("sessionid=; Path=/; HttpOnly; Max-Age=0; SameSite=Lax");
    return send(res, 204, null, setCookies);
  }
  return fail(res, 404, "not_found", "", setCookies);
});

server.listen(PORT, "127.0.0.1", () => console.log(`mock api: http://127.0.0.1:${PORT}`));
