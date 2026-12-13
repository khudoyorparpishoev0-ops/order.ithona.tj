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
  "temp@demo.test": { id: "u-7", full_name: "Демо Временный", role: "REQUESTER", enrolled: false, mustChange: true },
};
/** Заявки — общие для всех сессий: заявитель создаёт, директор утверждает. */
const REQUESTS = [];
const HISTORY_ACTUALS = new Map();
const REVALUATIONS = [];
const CATEGORIES = [{ id: "cat-1", code: "OFFICE", name: "Канцелярия", kind: "ADMINISTRATIVE", budget_item: "", is_capital_asset: false, is_active: true, sort_order: 1 }, { id: "cat-2", code: "RENT", name: "Аренда", kind: "ADMINISTRATIVE", budget_item: "", is_capital_asset: false, is_active: true, sort_order: 2 }];
// Отчёты: коды, названия и роли — как в backend/apps/reports/policies.py; цифры учебные.
const moneyCol = (key, title) => ({ key, title, type: "money" });
const REPORTS = [
  { code: "cash-flow", title: "Движение денежных средств (Cash Flow, прямой метод)", roles: ["CEO"], confidential: true, uses_period: true, notes: ["BASE_CURRENCY"], columns: [moneyCol("office_cash", "Офисная касса"), moneyCol("total", "Итого")], rows: [{ key: "opening", label: "Остаток на начало", kind: "SECTION", cells: { office_cash: "2000.00", total: "2000.00" }, drill: false }, { key: "out:REQ_PAYMENT_CASH", label: "Оплата по заявкам", kind: "LINE", cells: { office_cash: "-500.00", total: "-500.00" }, drill: true }, { key: "closing", label: "Остаток на конец", kind: "TOTAL", cells: { office_cash: "1500.00", total: "1500.00" }, drill: false }] },
  { code: "pnl", title: "Управленческий отчёт о прибылях и убытках", roles: ["CEO"], confidential: true, uses_period: true, notes: ["BASE_CURRENCY", "YEAR_CLOSE"], columns: [moneyCol("amount", "Сумма, TJS")], rows: [{ key: "6010", label: "Административные расходы", kind: "LINE", cells: { amount: "500.00" }, drill: true }, { key: "result", label: "Финансовый результат", kind: "TOTAL", cells: { amount: "-500.00" }, drill: false }] },
  { code: "balance-sheet", title: "Управленческий баланс", roles: ["CEO"], confidential: true, uses_period: true, notes: ["BASE_CURRENCY"], columns: [moneyCol("end", "На конец периода")], rows: [{ key: "assets", label: "Активы", kind: "TOTAL", cells: { end: "2000.00" }, drill: false }] },
  { code: "cash-accounts", title: "Отчёт по кассам", roles: ["CEO", "CASHIER"], confidential: true, uses_period: true, notes: ["OPERATION_CURRENCY"], columns: [{ key: "currency", title: "Валюта", type: "text" }, moneyCol("opening", "Остаток на начало"), moneyCol("closing", "Остаток на конец")], rows: [{ key: "acc-office", label: "Офисная касса", kind: "LINE", cells: { currency: "TJS", opening: "2000.00", closing: "1500.00" }, drill: true }] },
  { code: "accountable", title: "Отчёт по подотчётным средствам", roles: ["CEO", "CASHIER", "ACCOUNTANT"], confidential: false, uses_period: false, notes: ["SNAPSHOT_NOW"], columns: [{ key: "currency", title: "Валюта", type: "text" }, moneyCol("balance", "Остаток на руках")], rows: [] },
  { code: "expense-recognition", title: "Расходы: признано и оплачено", roles: ["CEO"], confidential: true, uses_period: false, notes: ["SNAPSHOT_NOW"], columns: [{ key: "currency", title: "Валюта", type: "text" }, moneyCol("approved", "Утверждено"), moneyCol("paid", "Оплачено"), moneyCol("expense_recognized", "Расход признан")], rows: [{ key: "req-7", label: "Заявка № 7", kind: "LINE", cells: { currency: "TJS", approved: "900.00", paid: "500.00", expense_recognized: "0.00" }, drill: true }] },
];
const EXPORTS = [];
const AUDIT_EVENTS = [
  { id: "ev-2", seq: 2, created_at: "2027-01-09T09:31:00+05:00", actor_id: "u-1", actor_role: "CEO", action: "reports.exported", object_type: "report", object_id: "pnl", data: { format: "XLSX", rows: 12, token: "***" }, ip: "192.0.2.10" },
  { id: "ev-1", seq: 1, created_at: "2027-01-09T09:30:00+05:00", actor_id: "u-2", actor_role: "CASHIER", action: "request.paid", object_type: "payment_request", object_id: "00000000-0000-7000-8000-000000000007", data: { amount: "500.00" }, ip: "192.0.2.11" },
];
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

// ---- вспомогательное для казначейства: суммы — в копейках (BigInt), наружу — строкой Decimal.
const RECEIPTS = [];
const MOCK_CONTRACT = "30000000-0000-4000-8000-000000000001";
const MOCK_RECEIVABLE = { value: 3000000n };
const MOCK_ADVANCE = { value: 0n };
const MOCK_CUSTOMER = "70000000-0000-4000-8000-000000000001";
function money(cents) {
  const neg = cents < 0n;
  const abs = neg ? -cents : cents;
  return `${neg ? "-" : ""}${abs / 100n}.${(abs % 100n).toString().padStart(2, "0")}`;
}
function reconPreview(a) {
  return { opening: money(a.cents), received: "0.00", issued: "0.00", paid: "0.00", returned: "0.00", fx_in: "0.00", fx_out: "0.00", other_in: "0.00", other_out: "0.00", calculated: money(a.cents) };
}
const NOTIFICATIONS = [
  { id: "n-1", role: "CEO", kind: "REQUEST_SUBMITTED", severity: "INFO", params: { number: 7 }, object_type: "payment_request", object_id: "00000000-0000-7000-8000-000000000007", created_at: "2027-01-09T09:00:00+05:00", read_at: null },
  { id: "n-2", role: "CEO", kind: "SECURITY_ACCESS_DENIED", severity: "CRITICAL", params: { actor_role: "CASHIER", event: "security.access_denied" }, object_type: "user", object_id: "u-2", created_at: "2027-01-09T09:05:00+05:00", read_at: null },
  { id: "n-3", role: "REQUESTER", kind: "REQUEST_RETURNED", severity: "INFO", params: { number: 5 }, object_type: "payment_request", object_id: "00000000-0000-7000-8000-000000000005", created_at: "2027-01-09T09:10:00+05:00", read_at: null },
];
function seedTreasury(role, uid) {
  const office = { id: "a-office", name: "Офисная касса TJS", kind: "OFFICE_CASH", currency: "TJS", responsible: "u-2", confidential: false, cents: 100000n, ops: [{ entry_id: "e-1", number: "JE-0001", date: "2027-01-09", operation_type: "TRANSFER_RECEIVE", side: "DEBIT", amount: "1000.00", currency: "TJS", description: "Передача в офисную кассу", status: "POSTED" }] };
  if (role === "CEO") {
    return { seq: 0, recons: [], transfers: [], accounts: [
      { id: "a-ceo", name: "У директора TJS", kind: "CEO_ON_HAND", currency: "TJS", responsible: uid, confidential: true, cents: 500000n, ops: [] },
      { id: "a-home", name: "Дом TJS", kind: "HOME_CASH", currency: "TJS", responsible: uid, confidential: true, cents: 2000000n, ops: [] },
      office,
    ] };
  }
  if (role === "CASHIER") {
    return { seq: 1, recons: [], accounts: [office], transfers: [{ id: "t-in", number: "ПД-0001", kind: "REGULAR", status: "AWAITING_CONFIRMATION", from: "hidden", to: office.id, currency: "TJS", cents: 70000n, received: null, purpose: "Пополнение кассы", comment: "", sender: "u-1", receiver: uid }] };
  }
  return { seq: 0, recons: [], accounts: [], transfers: [] };
}

const COMPANY_SETTINGS = { accountant_self_close_limit: "0.00", cash_day_close_time: "18:00:00", transfer_confirm_hours: 24, accountable_report_days: 10, budget_warn_threshold_pct: "80.00", fx_exchange_limit_per_operation: null, fx_exchange_limit_per_day: null };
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
    return send(res, 200, { user: { id: u.id, email: session.email, full_name: u.full_name, role: u.role, language: "ru", requires_credential_change: session.mustChange }, full_session: session.verified && !session.mustChange, mfa_enrolled: session.enrolled, mfa_fresh: session.fresh }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/login") {
    const body = await readJson(req);
    if (typeof body.email !== "string" || !Object.hasOwn(USERS, body.email) || body.password !== PASSWORD) return fail(res, 401, "invalid_credentials", "", setCookies);
    const token = randomBytes(24).toString("hex");
    const u = USERS[body.email];
    sessions.set(token, { email: body.email, verified: false, fresh: false, enrolled: u.enrolled, mustChange: u.mustChange === true, others: [{ id: "s-2", user_agent: "Firefox, Windows", ip: "203.0.113.7", created_at: "2027-01-09T08:15:00+05:00", last_seen_at: "2027-01-10T08:15:00+05:00", mfa_passed_at: "2027-01-09T08:16:00+05:00", current: false }] });
    setCookies.push(`sessionid=${token}; Path=/; HttpOnly; SameSite=Lax`);
    return send(res, 200, { user: { id: u.id, email: body.email, full_name: u.full_name, role: u.role, language: "ru", requires_credential_change: u.mustChange === true }, mfa_required: true, mfa_enrolled: u.enrolled }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/logout") {
    if (jar.sessionid) sessions.delete(jar.sessionid);
    setCookies.push("sessionid=; Path=/; HttpOnly; Max-Age=0; SameSite=Lax");
    return send(res, 204, null, setCookies);
  }
  if (!session) return fail(res, 403, "not_authenticated", "", setCookies);

  if (req.method === "POST" && path === "/api/v1/auth/2fa/verify") {
    const body = await readJson(req);
    if (!session.enrolled) return fail(res, 409, "mfa_not_enrolled", "Второй фактор не привязан", setCookies);
    const ok = (body.code === OTP || (body.recovery_code === RECOVERY && !session.recoveryUsed));
    if (!ok) return fail(res, 401, "invalid_mfa_code", "", setCookies);
    if (body.recovery_code) session.recoveryUsed = true;
    session.verified = true;
    return send(res, 200, { full_session: !session.mustChange, recovery_codes_left: 9 }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/change-password") {
    const body = await readJson(req);
    if (body.current_password !== PASSWORD) return fail(res, 401, "invalid_credentials", "Неверный текущий пароль", setCookies);
    // Как backend: требования к паролю — ошибка проверки без имени поля (список строк).
    if (typeof body.new_password !== "string" || /^\d+$/.test(body.new_password)) return send(res, 400, { error: { code: "validation_error", message: "Ошибка проверки данных", details: ["Пароль не может состоять только из цифр."] } }, setCookies);
    session.mustChange = false;
    return send(res, 204, null, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/2fa/setup") {
    if (session.enrolled) return fail(res, 409, "mfa_already_enrolled", "Второй фактор уже привязан", setCookies);
    return send(res, 200, { secret: SETUP_SECRET, otpauth_uri: `otpauth://totp/Demo:${encodeURIComponent(session.email)}?secret=${SETUP_SECRET}&issuer=Demo` }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/2fa/confirm") {
    const body = await readJson(req);
    if (body.code !== OTP) return fail(res, 401, "invalid_mfa_code", "", setCookies);
    session.enrolled = true;
    session.verified = true;
    return send(res, 200, { recovery_codes: ["demo-recovery-0001", "demo-recovery-0002", "demo-recovery-0003", "demo-recovery-0004"], full_session: !session.mustChange }, setCookies);
  }
  // Всё ниже — только для полной сессии.
  if (!session.verified || session.mustChange) return fail(res, 403, "permission_denied", "", setCookies);

  if (req.method === "POST" && path === "/api/v1/auth/2fa/step-up") {
    const body = await readJson(req);
    if (body.code !== OTP) return fail(res, 401, "invalid_mfa_code", "Неверный код", setCookies);
    session.fresh = true;
    return send(res, 200, { mfa_fresh: true, valid_seconds: 300 }, setCookies);
  }
  if (req.method === "POST" && path === "/api/v1/auth/2fa/recovery-codes/regenerate") {
    // Чувствительная команда: нужен свежий второй фактор (как RequiresFreshMFA в backend).
    if (!session.fresh) return fail(res, 403, "mfa_step_up_required", "Требуется повторное подтверждение вторым фактором", setCookies);
    session.fresh = false;
    return send(res, 200, { recovery_codes: ["demo-new-0001", "demo-new-0002"] }, setCookies);
  }
  if (req.method === "GET" && path === "/api/v1/auth/sessions") {
    return send(res, 200, { results: [{ id: "s-1", user_agent: "Chromium, Linux", ip: "198.51.100.4", created_at: "2027-01-10T08:00:00+05:00", last_seen_at: "2027-01-10T09:00:00+05:00", mfa_passed_at: "2027-01-10T08:01:00+05:00", current: true }, ...session.others] }, setCookies);
  }
  const terminate = /^\/api\/v1\/auth\/sessions\/([^/]+)\/terminate$/.exec(path);
  if (req.method === "POST" && terminate) {
    if (!session.others.some((s) => s.id === terminate[1])) return fail(res, 404, "not_found", "", setCookies);
    session.others = session.others.filter((s) => s.id !== terminate[1]);
    return send(res, 204, null, setCookies);
  }
  // Справочники: только чтение пустых списков с теми же правами по ролям, что в backend (закрытое — 404).
  const role = USERS[session.email].role;
  const LISTS = { "/api/v1/suppliers": ["CEO", "ACCOUNTANT"], "/api/v1/customers": ["CEO"], "/api/v1/projects": ["CEO"] };
  if (req.method === "GET" && Object.hasOwn(LISTS, path) && LISTS[path].includes(role)) return send(res, 200, { results: [] }, setCookies);
  if (req.method === "GET" && path === "/api/v1/users" && role === "CEO") {
    return send(res, 200, { results: Object.entries(USERS).map(([email, u]) => ({ id: u.id, email, full_name: u.full_name, role: u.role, language: "ru", is_active: true, requires_credential_change: u.mustChange === true, mfa_enrolled: u.enrolled, last_login: null, created_at: "2027-01-01T09:00:00+05:00" })) }, setCookies);
  }

  // ---- казначейство (форма ответов — как backend/apps/treasury/api). По умолчанию данных нет; тест наполняет
  // СВОЮ сессию через /_mock/seed-treasury, чтобы параллельные тесты не влияли друг на друга.
  const uid = USERS[session.email].id;
  const isCeo = role === "CEO";
  if (req.method === "GET" && path === "/api/v1/_mock/seed-treasury") {
    session.treasury = seedTreasury(role, uid);
    return send(res, 200, { ok: true }, setCookies);
  }
  const tr = session.treasury ?? { accounts: [], transfers: [], recons: [], seq: 0 };
  const accOut = (a) => ({ id: a.id, name: a.name, kind: a.kind, currency: a.currency, responsible_user_id: a.responsible, employee_id: null, is_active: true, last_reconciled_at: null, ...(isCeo ? { is_confidential: a.confidential } : {}), balance: money(a.cents) });
  const party = (id) => {
    const a = tr.accounts.find((x) => x.id === id);
    return a ? { id: a.id, display: a.name, kind: a.kind } : { display: "Генеральный директор" };
  };
  const trOut = (x) => ({ id: x.id, number: x.number, kind: x.kind, status: x.status, from: party(x.from), to: party(x.to), currency: x.currency, amount: money(x.cents), received_amount: x.received === null ? null : money(x.received), purpose: x.purpose, comment: x.comment, sender_id: x.sender, receiver_id: x.receiver, payment_request_id: null, created_at: "2027-01-10T09:00:00+05:00", sent_at: x.status === "CREATED" || x.status === "CANCELLED" ? null : "2027-01-10T09:05:00+05:00", confirmed_at: x.status === "RECEIVED" ? "2027-01-10T09:10:00+05:00" : null, discrepancy_resolution: null });

  // ---- заявки (упрощённая модель для e2e интерфейса; правила — только те, что нужны экранам) ----
  {
    const rpath = path.replace("/api/v1", "");
    const q = url.searchParams;
    const ops = role === "CEO" || role === "ACCOUNTANT";
    const body = req.method !== "GET" && (rpath.startsWith("/payment-requests") || rpath === "/customer-receipts") ? await readJson(req) : {};
    const c = (v) => (typeof v === "string" && /^\d+(\.\d{1,2})?$/.test(v) ? BigInt(v.split(".")[0]) * 100n + BigInt(((v.split(".")[1] ?? "") + "00").slice(0, 2)) : null);
    const visible = (r) => role === "CEO" || r.initiator_id === uid || (role === "CASHIER" && r.approval_status === "APPROVED" && !r.is_closed);
    const pendingDocs = (r) => r.docs.filter((d) => d.verification_status === "PENDING_VERIFICATION").reduce((a, d) => a + d.cents, 0n);
    const out = (r, detail) => {
      const approved = r.approved ?? 0n;
      const totals = { approved: money(approved), paid: money(r.paid), remaining_to_pay: money(approved > r.paid ? approved - r.paid : 0n) };
      if (role !== "REQUESTER" && role !== "CHIEF_ENGINEER") Object.assign(totals, { expense_recognized: money(r.recognized), documents_pending_verification: money(pendingDocs(r)), paid_without_verified_documents: money(r.paid > r.recognized ? r.paid - r.recognized : 0n), recognized_unpaid: money(r.recognized > r.paid ? r.recognized - r.paid : 0n), refunded: "0.00", over_limit: "0.00" });
      return { additional_approval_request: r.additional ?? null, verification_requested_at: r.verification_at ?? null, id: r.id, number: r.number, created_at: r.created_at, purpose: r.purpose, initiator_id: r.initiator_id, responsible_id: r.initiator_id, project_id: null, budget_item: "", expense_category_id: "cat-1", supplier_id: null, currency: "TJS", requested_amount: money(r.requested), approved_amount: r.approved === null ? null : money(r.approved), due_date: null, priority: "NORMAL", comment: "", approval_status: r.approval_status, payment_status: r.paid === 0n ? "UNPAID" : r.paid < approved ? "PARTIALLY_PAID" : "PAID", document_status: r.docs.length === 0 ? "NONE" : pendingDocs(r) > 0n ? "COMPLETE" : "VERIFIED", is_closed: r.is_closed, totals, ...(role === "CEO" ? { funding_mode: r.funding_mode, budget_overrun: r.overrun } : {}), ...(detail ? { items: r.items, history: r.history } : {}) };
    };
    const docOut = (d) => ({ id: d.id, source_document_id: d.id, document_id: d.document_id, files: (d.file_ids ?? []).map((id) => ({ id, name: "doc.pdf", size: 1, mime: "application/pdf" })), doc_type: d.doc_type, number: d.number, document_date: d.document_date, document_amount: money(d.cents), amount: money(d.cents), currency: "TJS", received_on: d.received_on, fact_date: d.verification_status === "VERIFIED" ? d.received_on : null, confirms_receipt: true, verification_status: d.verification_status, registered_by: d.registered_by, comment: "" });
    if (req.method === "GET") {
      if (rpath === "/expense-categories") return send(res, 200, { results: CATEGORIES.filter((x) => role === "CEO" || x.is_active) }, setCookies);
      if (rpath === "/projects/lookup") return send(res, 200, { results: [] }, setCookies);
      if (rpath === "/suppliers/lookup") return send(res, 200, { results: [{ id: "019a0000-0000-7000-8000-0000000000s1", name: "ООО «Учебный поставщик»" }] }, setCookies);
      if (rpath === "/payment-requests") {
        const rows = REQUESTS.filter(visible).filter((r) => (!q.get("approval_status") || r.approval_status === q.get("approval_status")) && (!q.get("is_closed") || String(r.is_closed) === q.get("is_closed")) && (!q.get("awaiting") || (q.get("awaiting") === "additional_approval" ? Boolean(r.additional) : Boolean(r.verification_at))));
        return send(res, 200, { results: rows.map((r) => out(r, false)).reverse() }, setCookies);
      }
      if (rpath === "/accountable/issues" || rpath === "/accountable/returns") return send(res, 200, { results: [] }, setCookies);
      if (rpath === "/accountable/balances") return send(res, 200, { results: [] }, setCookies);
      if (rpath === "/customer-receipts" && role === "CEO") return send(res, 200, { results: [...RECEIPTS].reverse() }, setCookies);
      if (rpath === "/work-acceptances" && role === "CEO") return send(res, 200, { results: [] }, setCookies);
      // Учебный договор: часть долга просрочена, часть без срока — чтобы экран показывал их раздельно.
      if (rpath === "/receivables" && role === "CEO") return send(res, 200, { results: [{ contract_id: "30000000-0000-4000-8000-000000000001", project_id: "40000000-0000-4000-8000-000000000001", number: "Д-УЧ-1", currency: "TJS", contract_amount: "100000.00", advances_received: "20000.00", accepted: "50000.00", advance_offset: "20000.00", paid_for_accepted_work: "0.00", advance_balance: "0.00", receivable: money(MOCK_RECEIVABLE.value), remaining_contract_value: "50000.00", overdue: "12000.00", receivable_not_due: "8000.00", receivable_due_date_undefined: "10000.00", oldest_overdue_due_date: "2027-01-01", days_overdue: 9 }] }, setCookies);
      if (rpath === "/projects/40000000-0000-4000-8000-000000000001" && role === "CEO") return send(res, 200, { id: "40000000-0000-4000-8000-000000000001", code: "П-2027-001", name: "Учебный проект", customer: MOCK_CUSTOMER, status: "ACTIVE", status_reason: "", description: "", created_at: "2027-01-05T05:00:00Z" }, setCookies);
      // D-39: финансы проекта по статьям (контракт GET /projects/{id}/finance). Только CEO; остальным — 404.
      if (rpath === "/projects/40000000-0000-4000-8000-000000000001/budget-status" && role === "CEO") return send(res, 200, { budget_id: "41000000-0000-4000-8000-000000000001", version: 1, warn_threshold_pct: 80, items: [{ budget_item: "MATERIALS", limit: "1000.00", occupied: "850.00", available: "150.00", state: "WARN" }, { budget_item: "TRANSPORT", limit: "100.00", occupied: "120.00", available: "-20.00", state: "EXCEEDED" }] }, setCookies);
      if (rpath === "/projects/40000000-0000-4000-8000-000000000001/finance" && role === "CEO") {
        const z = { approved: "0.00", paid: "0.00", expense_recognized: "0.00", documents_pending_verification: "0.00", paid_without_verified_documents: "0.00", recognized_unpaid: "0.00", reserved: "0.00", recognized_without_request: "0.00" };
        const mat = { ...z, budget_item: "MATERIALS", has_budget_line: true, limit: "1000.00", occupied: "850.00", available: "150.00", overrun: "0.00", state: "WARN", approved: "850.00", paid: "600.00", expense_recognized: "400.00", documents_pending_verification: "100.00", paid_without_verified_documents: "200.00", reserved: "250.00", requests_count: 1, breakdown: { expense_recognized: "400.00", paid_without_verified_documents: "200.00", approved_not_executed: "250.00" } };
        const tr = { ...z, budget_item: "TRANSPORT", has_budget_line: true, limit: "100.00", occupied: "120.00", available: "-20.00", overrun: "20.00", state: "EXCEEDED", approved: "120.00", paid: "0.00", expense_recognized: "120.00", recognized_unpaid: "120.00", requests_count: 1, breakdown: { expense_recognized: "120.00", paid_without_verified_documents: "0.00", approved_not_executed: "0.00" } };
        return send(res, 200, { project_id: "40000000-0000-4000-8000-000000000001", currency: "TJS", budget_id: "41000000-0000-4000-8000-000000000001", budget_version: 1, warn_threshold_pct: 80, items: [mat, tr], totals: { ...z, limit: "1100.00", occupied: "970.00", available: "130.00", approved: "970.00", paid: "600.00", expense_recognized: "520.00", documents_pending_verification: "100.00", paid_without_verified_documents: "200.00", recognized_unpaid: "120.00", reserved: "250.00" } }, setCookies);
      }
      if (rpath === "/contracts/30000000-0000-4000-8000-000000000001" && role === "CEO") return send(res, 200, { id: "30000000-0000-4000-8000-000000000001", number: "Д-УЧ-1", project: "40000000-0000-4000-8000-000000000001", currency: "TJS", stages: [{ id: "50000000-0000-4000-8000-000000000001", name: "Монтаж", amount: "50000.00" }, { id: "50000000-0000-4000-8000-000000000002", name: "Пусконаладка", amount: "50000.00" }] }, setCookies);
    }
    if (req.method === "POST" && rpath === "/documents/files") {
      for await (const _ of req) void _;
      return send(res, 201, { id: `f-${randomBytes(4).toString("hex")}`, original_name: "doc.pdf", mime: "application/pdf", size: 1, sha256: randomBytes(32).toString("hex"), av_status: "CLEAN", duplicates: [] }, setCookies);
    }
    // Решение №82 (M-071), контракт docs/API_SPECIFICATION.md «Контракт распределения поступления»:
    // при открытой дебиторке распределение allocations[] задаёт директор; сумма строк = поступлению.
    if (req.method === "GET" && rpath === "/customer-receipts/allocation-summary") {
      if (role !== "CEO") return fail(res, 404, "not_found", "", setCookies);
      const open = MOCK_RECEIVABLE.value;
      return send(res, 200, { customer_id: MOCK_CUSTOMER, currency: "TJS", total_receivable: money(open), total_advance_balance: money(MOCK_ADVANCE.value), allocation_required: open > 0n, contracts: [{ contract_id: MOCK_CONTRACT, number: "Д-УЧ-1", project_id: "40000000-0000-4000-8000-000000000001", project_name: "Учебный проект", currency: "TJS", contract_amount: "100000.00", receivable: money(open), advance_balance: money(MOCK_ADVANCE.value), open_acceptances: [] }] }, setCookies);
    }
    if (req.method === "POST" && rpath === "/customer-receipts") {
      if (role !== "CEO") return fail(res, 404, "not_found", "", setCookies);
      const key = req.headers["idempotency-key"];
      if (!key) return fail(res, 400, "idempotency_key_required", "Требуется заголовок Idempotency-Key", setCookies);
      const seen = RECEIPTS.find((r) => r.key === key);
      if (seen) return send(res, 200, seen, setCookies);
      const amount = c(body.amount);
      if (!body.contract_id && !body.allocations) return fail(res, 400, "validation_error", "Нужен договор или распределение", setCookies);
      if (amount === null || amount <= 0n) return fail(res, 422, "validation_error", "Проверьте поступление", setCookies);
      const open = MOCK_RECEIVABLE.value;
      let toRecv = 0n, toAdv = amount;
      const lines = body.allocations ?? [];
      if (open > 0n && lines.length === 0) return fail(res, 422, "allocation_required", "У заказчика есть открытая задолженность: укажите распределение", setCookies);
      if (lines.length) {
        if (lines.some((l) => l.contract_id !== MOCK_CONTRACT || !["RECEIVABLE", "ADVANCE"].includes(l.target) || c(l.amount) === null)) return fail(res, 422, "invalid_allocation", "Неверная строка распределения", setCookies);
        toRecv = lines.filter((l) => l.target === "RECEIVABLE").reduce((a, l) => a + c(l.amount), 0n);
        toAdv = lines.filter((l) => l.target === "ADVANCE").reduce((a, l) => a + c(l.amount), 0n);
        if (toRecv + toAdv !== amount) return fail(res, 422, "allocation_sum_mismatch", "Сумма распределения не равна сумме поступления", setCookies);
        if (toRecv > open) return fail(res, 422, "allocation_exceeds_receivable", "Погашение больше задолженности по договору", setCookies);
        if (body.kind === "ADVANCE" && toRecv > 0n) return fail(res, 422, "kind_mismatch", "Вид «Аванс» не гасит задолженность", setCookies);
      }
      MOCK_RECEIVABLE.value = open - toRecv;
      MOCK_ADVANCE.value += toAdv;
      const r = { id: `60000000-0000-4000-8000-${String(RECEIPTS.length + 1).padStart(12, "0")}`, number: `П-${String(RECEIPTS.length + 1).padStart(4, "0")}`, kind: body.kind ?? "ADVANCE", method: "CASH", received_on: body.received_on ?? new Date().toISOString().slice(0, 10), amount: money(amount), currency: "TJS", contract_id: body.contract_id ?? MOCK_CONTRACT, paid_for_accepted_work: money(toRecv), advance: money(toAdv), comment: body.comment ?? "", allocations: lines.map((l) => ({ target: l.target, contract_id: l.contract_id, project_id: "40000000-0000-4000-8000-000000000001", work_acceptance_id: null, amount: money(c(l.amount)) })), key };
      RECEIPTS.push(r);
      return send(res, 201, r, setCookies);
    }
    if (req.method === "POST" && rpath === "/payment-requests") {
      if (role === "CASHIER") return fail(res, 404, "not_found", "", setCookies);
      const amount = c(body.requested_amount);
      if (!body.purpose || amount === null || amount <= 0n) return fail(res, 422, "validation_error", "Проверьте заявку", setCookies);
      const r = { id: `10000000-0000-4000-8000-${String(REQUESTS.length + 1).padStart(12, "0")}`, number: `З-${String(REQUESTS.length + 1).padStart(4, "0")}`, created_at: new Date().toISOString(), purpose: body.purpose, initiator_id: uid, requested: amount, approved: null, paid: 0n, recognized: 0n, approval_status: "DRAFT", is_closed: false, funding_mode: "FUNDED", overrun: false, docs: [], pays: [], items: (body.items ?? []).map((i) => ({ ...i, manufacturer: i.manufacturer ?? "", model: i.model ?? "", unit: i.unit ?? "", quantity: `${i.quantity}`, total: i.price })), history: [{ action: "CREATED", actor_id: uid, comment: "", at: new Date().toISOString(), amount_before: null, amount_after: money(amount) }] };
      REQUESTS.push(r);
      return send(res, 201, out(r, true), setCookies);
    }
    const m = /^\/payment-requests\/([^/]+)(?:\/([a-z-]+))?(?:\/([^/]+)\/([a-z]+))?$/.exec(rpath);
    if (m) {
      const r = REQUESTS.find((x) => x.id === m[1] && visible(x));
      if (!r) return fail(res, 404, "not_found", "", setCookies);
      const ev = (action, comment = "") => r.history.push({ action, actor_id: uid, comment, at: new Date().toISOString(), amount_before: null, amount_after: r.approved === null ? null : money(r.approved) });
      const bad = (code, message, status = 422) => fail(res, status, code, message, setCookies);
      if (req.method === "GET") {
        if (!m[2]) return send(res, 200, out(r, true), setCookies);
        if (m[2] === "payments") return send(res, 200, { results: r.pays }, setCookies);
        if (m[2] === "documents") return send(res, 200, { results: r.docs.map(docOut) }, setCookies);
        if (m[2] === "expense-recognitions" && ops) return send(res, 200, { results: [] }, setCookies);
        if (m[2] === "close-check" && ops) {
          const blockers = [r.paid === 0n ? "nothing_paid" : null, pendingDocs(r) > 0n ? "documents_pending_verification" : null, r.paid > r.recognized ? "paid_without_verified_documents_outstanding" : null].filter(Boolean);
          return send(res, 200, { blockers, requires_ceo: true }, setCookies);
        }
        return fail(res, 404, "not_found", "", setCookies);
      }
      if (req.method === "PATCH" && !m[2]) {
        if (r.initiator_id !== uid || !["DRAFT", "RETURNED"].includes(r.approval_status)) return bad("not_editable", "Изменить можно только свой черновик", 409);
        if (body.purpose !== undefined) r.purpose = body.purpose;
        if (body.requested_amount !== undefined) { const a = c(body.requested_amount); if (a === null || a <= 0n) return bad("validation_error", "Проверьте сумму"); r.requested = a; }
        return send(res, 200, out(r, true), setCookies);
      }
      if (m[2] === "documents" && m[3] && m[4] === "verify") {
        const d = r.docs.find((x) => x.id === m[3]);
        if (!d || !ops) return fail(res, 404, "not_found", "", setCookies);
        d.verification_status = body.result;
        if (body.result === "VERIFIED") r.recognized += d.cents;
        return send(res, 200, { document: docOut(d), request: out(r, false), warnings: [] }, setCookies);
      }
      switch (m[2]) {
        case "submit":
          if (r.initiator_id !== uid || !["DRAFT", "RETURNED"].includes(r.approval_status)) return bad("invalid_state", "Отправить можно только черновик", 409);
          r.approval_status = "SUBMITTED";
          ev("SUBMITTED");
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        case "approve": {
          if (role !== "CEO") return fail(res, 404, "not_found", "", setCookies);
          const amount = body.approved_amount ? c(body.approved_amount) : r.requested;
          // Учебные пороги: свыше 50 000 — превышение бюджета, свыше 20 000 — нехватка свободных средств.
          if (amount > 5000000n && body.allow_budget_overrun !== true) return bad("budget_exceeded", "Превышение бюджета требует разрешения генерального директора");
          if (body.allow_budget_overrun === true && !body.overrun_reason) return bad("reason_required", "Укажите причину превышения");
          if (amount > 2000000n && body.allow_unfunded !== true) return bad("insufficient_free_funds", "Свободных средств недостаточно");
          Object.assign(r, { approved: amount, approval_status: "APPROVED", funding_mode: amount > 2000000n ? "FUTURE_FUNDING" : "FUNDED", overrun: amount > 5000000n });
          ev("APPROVED", body.comment ?? "");
          return send(res, 200, { ...out(r, true), warnings: [amount > 5000000n ? "budget_exceeded_approved" : null, amount > 2000000n ? "free_funds_insufficient_future_funding" : null].filter(Boolean) }, setCookies);
        }
        case "return": case "reject":
          if (role !== "CEO") return fail(res, 404, "not_found", "", setCookies);
          r.approval_status = m[2] === "return" ? "RETURNED" : "REJECTED";
          ev(r.approval_status, body.comment ?? body.reason ?? "");
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        case "cancel":
          r.approval_status = "CANCELLED";
          ev("CANCELLED");
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        case "payments": {
          const amount = c(body.amount);
          const a = tr.accounts.find((x) => x.id === body.source_money_account_id);
          if (!a || role === "REQUESTER" || role === "CHIEF_ENGINEER") return fail(res, 404, "not_found", "", setCookies);
          if (amount === null || amount <= 0n || r.approval_status !== "APPROVED") return bad("validation_error", "Неверная оплата");
          if (r.paid + amount > r.approved && body.performed_outside_platform !== true) return bad("exceeds_approved_amount", "Оплата превышает утверждённую сумму");
          if (a.cents < amount) return bad("insufficient_funds", "Недостаточно средств");
          a.cents -= amount;
          r.paid += amount;
          const pay = { id: `p-${r.pays.length + 1}`, amount: money(amount), currency: "TJS", paid_on: new Date().toISOString().slice(0, 10), paid_by: uid, over_limit: r.paid > r.approved, comment: body.comment ?? "" };
          r.pays.push(pay);
          return send(res, 201, { payment: pay, request: out(r, false), warnings: ["paid_without_document"] }, setCookies);
        }
        case "documents": {
          const amount = c(body.amount);
          if (amount === null || !body.doc_type || !body.document_date) return bad("validation_error", "Проверьте документ");
          if (!Array.isArray(body.file_ids) || body.file_ids.length === 0) return bad("validation_error", "Прикрепите файл документа");
          const d = { id: `20000000-0000-4000-8000-${String(r.docs.length + 1).padStart(12, "0")}`, document_id: `d-${r.docs.length + 1}`, file_ids: body.file_ids, doc_type: body.doc_type, number: body.number ?? "", document_date: body.document_date, cents: amount, received_on: body.received_on ?? body.document_date, verification_status: "PENDING_VERIFICATION", registered_by: uid };
          r.docs.push(d);
          return send(res, 201, { document: docOut(d), request: out(r, false) }, setCookies);
        }
        case "corrections": {
          const p = r.pays.find((x) => x.id === body.operation_id);
          if (!["CEO", "CASHIER", "ACCOUNTANT"].includes(role) || body.kind !== "PAYMENT" || !p || (role !== "CEO" && p.paid_by !== uid)) return fail(res, 404, "not_found", "", setCookies);
          if (!body.reason) return bad("reason_required", "Укажите причину");
          if (r.is_closed) return bad("request_closed", "Заявка закрыта", 409);
          return send(res, 201, { adjustment_id: "60000000-0000-4000-8000-000000000001", number: "К-0001", status: "REQUESTED" }, setCookies);
        }
        case "request-additional-approval": {
          const a = c(body.new_amount);
          if (role === "CEO" || role === "CASHIER") return fail(res, 404, "not_found", "", setCookies);
          if (r.approval_status !== "APPROVED" || r.is_closed) return bad("invalid_state", "Заявка не утверждена", 409);
          if (a === null || a <= r.approved || !body.reason) return bad("validation_error", "Новая сумма должна быть больше утверждённой, причина обязательна");
          r.additional = { new_amount: money(a), reason: body.reason, requested_by: uid, requested_at: new Date().toISOString() };
          ev("ADDITIONAL_REQUESTED", body.reason);
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        }
        case "decline-additional":
          if (role !== "CEO") return fail(res, 404, "not_found", "", setCookies);
          if (!r.additional) return bad("invalid_state", "Запроса нет", 409);
          if (!body.reason) return bad("reason_required", "Укажите причину");
          r.additional = null;
          ev("ADDITIONAL_DECLINED", body.reason);
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        case "approve-additional": {
          const a = c(body.new_amount);
          if (role !== "CEO") return fail(res, 404, "not_found", "", setCookies);
          if (a === null || a <= (r.approved ?? 0n)) return bad("validation_error", "Новая сумма должна быть больше утверждённой");
          r.approved = a;
          r.additional = null;
          ev("APPROVED_ADDITIONAL", body.comment ?? "");
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        }
        case "submit-for-verification":
          if (r.initiator_id !== uid && role !== "ACCOUNTANT") return fail(res, 404, "not_found", "", setCookies);
          if (r.docs.length === 0) return bad("no_documents", "Сначала прикрепите документы", 409);
          r.verification_at = new Date().toISOString();
          ev("SUBMITTED_FOR_VERIFICATION");
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        case "reopen":
          if (role !== "CEO") return fail(res, 404, "not_found", "", setCookies);
          if (!r.is_closed) return bad("invalid_state", "Заявка не закрыта", 409);
          if (!body.reason) return bad("reason_required", "Укажите причину");
          r.is_closed = false;
          ev("REOPENED", body.reason);
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
        case "close":
          if (role !== "CEO") return bad("self_close_limit_exceeded", "Заявку закрывает генеральный директор");
          r.is_closed = true;
          ev("CLOSED");
          return send(res, 200, { ...out(r, true), warnings: [] }, setCookies);
      }
    }
  }
  const tpath = path.replace("/api/v1", "");
  // Контроль: корректировки, периоды, финансовые правила. Закрытое роли — 404, как несуществующее.
  // Уведомления: у каждого пользователя свои; события директора (безопасность, расхождения) другим ролям не выдаются.
  if (tpath.startsWith("/notifications")) {
    const mine = NOTIFICATIONS.filter((n) => n.role === role);
    const view = (n) => ({ id: n.id, kind: n.kind, severity: n.severity, params: n.params, object_type: n.object_type, object_id: n.object_id, created_at: n.created_at, read_at: n.read_at });
    if (req.method === "GET" && tpath === "/notifications") return send(res, 200, { results: mine.filter((n) => url.searchParams.get("unread") !== "true" || !n.read_at).map(view), limit: 100, offset: 0 }, setCookies);
    if (req.method === "GET" && tpath === "/notifications/unread-count") return send(res, 200, { unread: mine.filter((n) => !n.read_at).length }, setCookies);
    if (req.method === "POST" && tpath === "/notifications/read-all") {
      const fresh = mine.filter((n) => !n.read_at);
      for (const n of fresh) n.read_at = new Date().toISOString();
      return send(res, 200, { marked: fresh.length }, setCookies);
    }
    const one = /^\/notifications\/([^/]+)\/read$/.exec(tpath);
    if (req.method === "POST" && one) {
      const n = mine.find((x) => x.id === one[1]);
      if (!n) return fail(res, 404, "not_found", "Не найдено", setCookies);
      n.read_at ??= new Date().toISOString();
      return send(res, 200, view(n), setCookies);
    }
  }
  // ---- отчёты (форма — backend/apps/reports). Закрытый роли отчёт не существует: 404 с тем же телом, что неизвестный.
  if (tpath.startsWith("/reports")) {
    const mine = REPORTS.filter((r) => r.roles.includes(role));
    if (req.method === "GET" && tpath === "/reports") return send(res, 200, { results: mine.map((r) => ({ code: r.code, title: r.title, confidential: r.confidential, uses_period: r.uses_period, export_formats: ["XLSX", "PDF"] })) }, setCookies);
    const m = /^\/reports\/([a-z-]+)(\/drilldown|\/exports)?$/.exec(tpath);
    const rep = m && mine.find((r) => r.code === m[1]);
    if (!rep) return fail(res, 404, "not_found", "Не найдено", setCookies);
    const q = url.searchParams;
    const params = rep.uses_period ? { date_from: q.get("date_from") ?? "2027-01-01", date_to: q.get("date_to") ?? "2027-01-31" } : {};
    if (req.method === "GET" && !m[2]) {
      if (rep.uses_period && params.date_from > params.date_to) return fail(res, 400, "validation_error", "Неверный период", setCookies);
      const broken = q.get("date_from") === "2026-01-01"; // учебный период «не сверено»
      return send(res, 200, { code: rep.code, title: rep.title, confidential: rep.confidential, params, columns: rep.columns, rows: rep.rows, control: { reconciled: !broken, checks: [{ name: "Остаток", report: "1500.00", ledger: broken ? "1400.00" : "1500.00", ok: !broken }] }, notes: rep.notes, generated_at: "2027-01-10T10:00:00+05:00" }, setCookies);
    }
    if (req.method === "GET" && m[2] === "/drilldown") {
      const row = rep.rows.find((r) => r.key === q.get("line") && r.drill);
      if (!row) return fail(res, 404, "not_found", "Не найдено", setCookies);
      return send(res, 200, { code: rep.code, line: row.key, operations: [{ date: "2027-01-09", number: "ПР-0007", operation_type: "REQ_PAYMENT_CASH", side: "CREDIT", amount: "500.00", currency: "TJS", amount_base: "500.00", description: "Оплата по заявке № 7", status: "POSTED", payment_request_id: "00000000-0000-7000-8000-000000000007", ...(isCeo ? { entry_id: "00000000-0000-7000-8000-0000000000e1" } : {}) }] }, setCookies);
    }
    if (req.method === "POST" && m[2] === "/exports") {
      const b = await readJson(req);
      const fmt = String(b.format ?? "XLSX").toUpperCase();
      if (!["XLSX", "PDF"].includes(fmt)) return fail(res, 400, "format_not_supported", "Формат экспорта не поддерживается", setCookies);
      if (rep.confidential) {
        if (!session.fresh) return fail(res, 403, "mfa_step_up_required", "Требуется повторное подтверждение вторым фактором", setCookies);
        session.fresh = false;
      }
      if (b.params?.date_from === "2026-01-01") return fail(res, 409, "report_not_reconciled", "Отчёт не сверен с главной книгой и не экспортируется", setCookies);
      EXPORTS.push({ role, code: rep.code, format: fmt });
      res.writeHead(200, { "Content-Type": fmt === "PDF" ? "application/pdf" : "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "Content-Disposition": `attachment; filename="${rep.code}_${b.params?.date_from ?? "now"}.${fmt.toLowerCase()}"`, "Cache-Control": "no-store", ...(setCookies.length ? { "Set-Cookie": setCookies } : {}) });
      return res.end(fmt === "PDF" ? "%PDF-1.7 mock" : "PK mock");
    }
    return fail(res, 404, "not_found", "Не найдено", setCookies);
  }
  // ---- разделы директора на API чтения: главная книга, аудит, валюты, резервные копии, кредиторка, история входов.
  if (role === "CEO" && req.method === "GET") {
    const entry = { id: "00000000-0000-7000-8000-0000000000e1", number: "ПР-0007", fiscal_year: 2027, date: "2027-01-09", fact_date: null, posted_at: "2027-01-09T09:30:00+05:00", operation_type: "REQ_PAYMENT_CASH", status: "POSTED", description: "Оплата по заявке № 7", source_type: "payment", source_id: null, reversal_of_id: null, reversed_by_id: null, adjustment_id: null, created_by_id: "u-2", approved_by_id: null, is_confidential: false, is_historical: false, doc_confirmation: "NOT_APPLICABLE" };
    if (tpath === "/journal-entries") {
      const st = url.searchParams.get("status");
      const acct = url.searchParams.get("account");
      const rows = (!st || st === entry.status) && (!acct || ["1020", "1210"].includes(acct)) && Number(url.searchParams.get("offset") ?? 0) === 0 ? [entry] : [];
      return send(res, 200, { results: rows, limit: 50, offset: 0 }, setCookies);
    }
    if (tpath === `/journal-entries/${entry.id}`) {
      const line = (n, account, side) => ({ line_no: n, account, side, currency: "TJS", amount: "500.00", fx_rate: "1.00000000", fx_rate_source: "CARRYING", fx_rate_date: "2027-01-09", amount_base: "500.00", budget_item: null, money_account_id: null, employee_id: null, counterparty_id: null, project_id: null, expense_category_id: null, payment_request_id: "00000000-0000-7000-8000-000000000007", loan_id: null });
      return send(res, 200, { ...entry, lines: [line(1, "1210", "DEBIT"), line(2, "1020", "CREDIT")], total_debit_base: "500.00", total_credit_base: "500.00" }, setCookies);
    }
    if (tpath === "/trial-balance") {
      if (!url.searchParams.get("date_from") || !url.searchParams.get("date_to")) return fail(res, 400, "validation_error", "Укажите период", setCookies);
      return send(res, 200, { date_from: url.searchParams.get("date_from"), date_to: url.searchParams.get("date_to"), results: [{ code: "1020", name: "Офисная касса", type: "ASSET", is_confidential: false, opening: "2000.00", debit: "0.00", credit: "500.00", closing: "1500.00" }, { code: "1210", name: "Авансы, выданные поставщикам", type: "ASSET", is_confidential: false, opening: "0.00", debit: "500.00", credit: "0.00", closing: "500.00" }], total_debit: "500.00", total_credit: "500.00" }, setCookies);
    }
    if (tpath === "/audit/events") {
      const action = url.searchParams.get("action") ?? "";
      const rows = AUDIT_EVENTS.filter((e) => e.action.startsWith(action));
      return send(res, 200, { count: rows.length, limit: 50, offset: 0, results: rows }, setCookies);
    }
    if (tpath === "/audit/integrity") return send(res, 200, { ok: true, checked: AUDIT_EVENTS.length, broken_seq: null, checked_at: "2027-01-10T10:00:00+05:00" }, setCookies);
    if (tpath === "/currencies") return send(res, 200, { results: [{ code: "EUR", name: "Евро", is_active: false, is_base: false }, { code: "TJS", name: "Сомони", is_active: true, is_base: true }, { code: "USD", name: "Доллар США", is_active: true, is_base: false }] }, setCookies);
    if (tpath === "/backups/status") return send(res, 200, { configured: true, count: 3, latest: { name: "backup-20270110-030000", created_at: "2027-01-10T03:00:00+05:00", age_hours: 7, database: "fin", documents_count: 12, files: [{ name: "db.dump.enc", size: 1048576 }], verified: url.searchParams.get("verify") === "1" ? true : null, problems: [] } }, setCookies);
    if (tpath === "/payables") return send(res, 200, { results: url.searchParams.get("overdue") === "true" ? [] : [{ supplier_id: "00000000-0000-7000-8000-0000000000a1", supplier_name: "Демо Поставщик", totals: [{ currency: "TJS", invoiced: "900.00", paid: "500.00", advances: "0.00", debt: "400.00", overdue: "0.00", debt_not_due: "400.00", debt_due_date_undefined: "0.00", advances_base: "0.00", debt_base: "400.00" }] }] }, setCookies);
    const la = /^\/users\/([^/]+)\/login-attempts$/.exec(tpath);
    if (la) return send(res, 200, { results: [{ id: "la-9", user: la[1], email: "cashier@demo.test", stage: "MFA", success: true, reason: "", ip: "192.0.2.11", user_agent: "Firefox", created_at: "2027-01-09T08:00:00+05:00" }] }, setCookies);
  }
  if (req.method === "GET" && tpath === "/adjustments" && ["CEO", "CASHIER", "ACCOUNTANT"].includes(role)) return send(res, 200, { results: [], limit: 200, offset: 0 }, setCookies);
  if (req.method === "GET" && tpath === "/fx-rates" && ["CEO", "CASHIER", "ACCOUNTANT"].includes(role)) return send(res, 200, { results: [{ id: "fx-1", currency: "USD", rate: "10.90000000", date: "2027-01-09", source: "MANUAL", created_at: "2027-01-09T09:00:00+05:00" }], limit: 200, offset: 0 }, setCookies);
  {
    const rd = /^\/expense-categories\/([^/]+)\/required-documents$/.exec(tpath);
    if (req.method === "GET" && rd) return send(res, 200, { category_id: rd[1], rules: [{ doc_type: "INVOICE", requirement: "REQUIRED", payment_form: "ANY", min_amount: null, max_amount: null }, { doc_type: "CASH_RECEIPT", requirement: "ALTERNATIVE", payment_form: "CASH", min_amount: null, max_amount: "5000.00" }] }, setCookies);
  }
  if (role === "CEO" && req.method === "PATCH" && /^\/expense-categories\/[^/]+$/.test(tpath)) {
    const cat = CATEGORIES.find((x) => x.id === tpath.split("/")[2]);
    if (!cat) return fail(res, 404, "not_found", "", setCookies);
    const b = await readJson(req);
    if (typeof b.is_active === "boolean") cat.is_active = b.is_active;
    return send(res, 200, cat, setCookies);
  }
  if (role === "CEO") {
    // История 2026, переоценка валют, журнал входов — учебные данные; остальным ролям ниже отвечает 404.
    if (req.method === "GET" && tpath === "/history/summary") return send(res, 200, { mode: "PROVISIONAL", provisional_entries: 1, historical_entries: 0, invariant_ok: true, year: 2026, confirmed_entries: 0, unconfirmed_entries: 0, not_applicable_entries: 0, import_batches: 0, reconciliation_entries: 0, year_closed: false }, setCookies);
    if (req.method === "GET" && tpath === "/history/provisional-balances") return send(res, 200, { results: [{ entry_id: "e-1", number: "ПР-0001", date: "2026-12-31", scope_id: null, account: "1020", side: "DEBIT", currency: "TJS", amount: "15000.00", amount_base: "15000.00", money_account_id: null, counterparty_id: null, employee_id: null }] }, setCookies);
    if (tpath === "/history/reconciliation") {
      if (req.method === "PUT") {
        const b = await readJson(req);
        for (const it of b.items ?? []) {
          if (!/^\d{4}$/.test(it.account ?? "") || !/^-?\d+(\.\d{1,2})?$/.test(it.amount ?? "")) return fail(res, 422, "validation_error", "Проверьте счёт и сумму", setCookies);
          const actual = Number(it.amount).toFixed(2);
          HISTORY_ACTUALS.set(`${it.account}:${it.currency}`, { id: `h-${it.account}`, account: it.account, currency: it.currency, money_account_id: null, counterparty_id: null, employee_id: null, calculated: "15000.00", actual, difference: (Number(it.amount) - 15000).toFixed(2), note: it.note ?? "" });
        }
      }
      const items = [...HISTORY_ACTUALS.values()];
      return send(res, 200, { as_of: "2026-12-31", items, open_differences: items.filter((i) => i.difference !== "0.00").length, reconciliation_entries: 0, mode: "PROVISIONAL" }, setCookies);
    }
    if (req.method === "GET" && tpath === "/fx-revaluations/preview") return send(res, 200, { results: url.searchParams.get("date") < "2027-01-01" ? [] : [{ account: "1030", currency: "USD", amount: "1000.00", base_before: "10900.00", base_after: "10950.00", delta: "50.00", rate: "10.95000000", rate_date: url.searchParams.get("date"), rate_source: "MANUAL" }] }, setCookies);
    if (tpath === "/fx-revaluations") {
      if (req.method === "POST") {
        const b = await readJson(req);
        if (REVALUATIONS.some((x) => x.date > b.date)) return fail(res, 409, "fx_revaluation_backdated", "Уже есть переоценка на более позднюю дату", setCookies);
        const row = { id: `rv-${REVALUATIONS.length + 1}`, date: b.date, currency: "USD", rate: "10.95000000", rate_source: "MANUAL", rate_date: b.date, trigger: "MANUAL", gain_total: "50.00", loss_total: "0.00", items: [], created_by: uid, created_at: new Date().toISOString() };
        REVALUATIONS.push(row);
        return send(res, 201, { results: [row] }, setCookies);
      }
      return send(res, 200, { results: REVALUATIONS, limit: 200, offset: 0 }, setCookies);
    }
    if (req.method === "GET" && tpath === "/security/login-attempts") return send(res, 200, { results: [{ id: "la-1", user: null, email: "ceo@demo.test", stage: "PASSWORD", success: false, reason: "bad_password", ip: "192.0.2.10", user_agent: "test", created_at: "2027-01-09T09:00:00+05:00" }, { id: "la-2", user: "u-1", email: "ceo@demo.test", stage: "MFA", success: true, reason: "", ip: "192.0.2.10", user_agent: "test", created_at: "2027-01-09T09:01:00+05:00" }], limit: 200, offset: 0 }, setCookies);
    if (req.method === "GET" && tpath === "/periods") return send(res, 200, { results: [], limit: 200, offset: 0 }, setCookies);
    if (req.method === "GET" && tpath === "/history/opening-source") return send(res, 200, { mode: "PROVISIONAL", provisional_entries: 0, historical_entries: 0, invariant_ok: true }, setCookies);
    if (req.method === "GET" && tpath === "/periods/close-check") return send(res, 200, { can_close: false, issues: [{ code: "adjustments_pending", title: "Есть нерассмотренные корректировки", count: 1, blocking: true, items: [] }] }, setCookies);
    if (tpath === "/settings/company" && req.method === "GET") return send(res, 200, COMPANY_SETTINGS, setCookies);
    if (tpath === "/settings/company" && req.method === "PATCH") {
      const body = await readJson(req);
      for (const [k, v] of Object.entries(body)) {
        if (!Object.hasOwn(COMPANY_SETTINGS, k)) return fail(res, 422, "validation_error", "Неизвестное поле", setCookies);
        if (typeof v === "number") return fail(res, 422, "validation_error", "Сумма передаётся строкой", setCookies);
        COMPANY_SETTINGS[k] = v;
      }
      return send(res, 200, COMPANY_SETTINGS, setCookies);
    }
  }
  if (req.method === "GET") {
    if (tpath === "/money-accounts") return send(res, 200, { results: tr.accounts.map(accOut), limit: 200, offset: 0 }, setCookies);
    const one = /^\/money-accounts\/([^/]+)(\/operations)?$/.exec(tpath);
    if (one) {
      const a = tr.accounts.find((x) => x.id === one[1]);
      if (!a) return fail(res, 404, "not_found", "Счёт не найден", setCookies);
      return send(res, 200, one[2] ? { results: a.ops, limit: 200, offset: 0 } : accOut(a), setCookies);
    }
    if (tpath === "/treasury/summary" && isCeo) {
      const total = tr.accounts.filter((a) => a.kind !== "TRANSIT").reduce((n, a) => n + a.cents, 0n);
      const transit = tr.transfers.filter((x) => x.status === "AWAITING_CONFIRMATION").reduce((n, x) => n + x.cents, 0n);
      return send(res, 200, { results: tr.accounts.length ? [{ currency: "TJS", by_kind: {}, balance_total: money(total), in_transit: money(transit), accountable: "0.00", reserved_funded: "0.00", reserved_future_funding: "0.00", free: money(total) }] : [] }, setCookies);
    }
    if (tpath === "/reservations" && isCeo) return send(res, 200, { results: [], limit: 200, offset: 0 }, setCookies);
    if (tpath === "/transfers") return send(res, 200, { results: tr.transfers.filter((x) => !url.searchParams.get("status") || x.status === url.searchParams.get("status")).map(trOut).reverse(), limit: 200, offset: 0 }, setCookies);
    const t1 = /^\/transfers\/([^/]+)$/.exec(tpath);
    if (t1) {
      const x = tr.transfers.find((y) => y.id === t1[1]);
      return x ? send(res, 200, trOut(x), setCookies) : fail(res, 404, "not_found", "Передача не найдена", setCookies);
    }
    if (tpath === "/cash-reconciliations") return send(res, 200, { results: tr.recons, limit: 200, offset: 0 }, setCookies);
    if (tpath === "/cash-reconciliations/preview") {
      const a = tr.accounts.find((x) => x.id === url.searchParams.get("money_account_id"));
      if (!a) return fail(res, 404, "not_found", "Счёт не найден", setCookies);
      return send(res, 200, { ...reconPreview(a), currency: a.currency }, setCookies);
    }
    if (tpath === "/fx-exchanges") return send(res, 200, { results: [], limit: 200, offset: 0 }, setCookies);
  }
  if (req.method === "POST" && /^\/(transfers|cash-reconciliations|money-accounts)/.test(tpath)) {
    if (!req.headers["idempotency-key"]) return fail(res, 400, "idempotency_key_required", "Требуется заголовок Idempotency-Key", setCookies);
    const body = await readJson(req);
    const cents = (v) => (typeof v === "string" && /^\d+(\.\d{1,2})?$/.test(v) ? BigInt(v.split(".")[0]) * 100n + BigInt(((v.split(".")[1] ?? "") + "00").slice(0, 2)) : null);
    const acc = (id) => tr.accounts.find((a) => a.id === id);
    const bad = (code, message) => fail(res, 422, code, message, setCookies);
    if (tpath === "/transfers" || tpath === "/transfers/instant") {
      const instant = tpath.endsWith("/instant");
      const src = acc(body.from_money_account_id);
      const dst = body.to_money_account_id ? acc(body.to_money_account_id) : null;
      const amount = cents(body.amount);
      if (!src || amount === null || amount <= 0n) return bad("validation_error", "Неверные данные передачи");
      if (!dst && !(body.to_ceo === true && !isCeo)) return bad("validation_error", "Не указан счёт-получатель");
      if (instant && (!isCeo || !dst || !(src.confidential || dst.confidential))) return fail(res, 404, "not_found", "Не найдено", setCookies);
      if (instant && src.cents < amount) return bad("insufficient_funds", "Недостаточно средств на счёте");
      tr.seq += 1;
      const x = { id: `t-${randomBytes(4).toString("hex")}`, number: `ПД-${String(tr.seq).padStart(4, "0")}`, kind: instant ? "INSTANT" : "REGULAR", status: instant ? "RECEIVED" : "CREATED", from: src.id, to: dst ? dst.id : null, currency: src.currency, cents: amount, received: instant ? amount : null, purpose: String(body.purpose ?? ""), comment: String(body.comment ?? ""), sender: src.responsible, receiver: dst ? dst.responsible : "u-1" };
      if (instant) { src.cents -= amount; dst.cents += amount; }
      tr.transfers.push(x);
      return send(res, 201, trOut(x), setCookies);
    }
    const cmd = /^\/transfers\/([^/]+)\/(send|confirm-receipt|report-discrepancy|cancel)$/.exec(tpath);
    if (cmd) {
      const x = tr.transfers.find((y) => y.id === cmd[1]);
      if (!x) return fail(res, 404, "not_found", "Передача не найдена", setCookies);
      if (cmd[2] === "send") {
        if (x.status !== "CREATED" || x.sender !== uid) return fail(res, 409, "invalid_state", "Передача уже отправлена или отменена", setCookies);
        if (acc(x.from).cents < x.cents) return bad("insufficient_funds", "Недостаточно средств на счёте");
        acc(x.from).cents -= x.cents;
        x.status = "AWAITING_CONFIRMATION";
      } else if (cmd[2] === "cancel") {
        if (x.status !== "CREATED") return fail(res, 409, "invalid_state", "Отменить можно только неотправленную передачу", setCookies);
        x.status = "CANCELLED";
      } else {
        if (x.status !== "AWAITING_CONFIRMATION" || x.receiver !== uid) return fail(res, 409, "invalid_state", "Передача не ожидает подтверждения", setCookies);
        const received = cmd[2] === "confirm-receipt" ? x.cents : cents(body.received_amount);
        if (received === null || (cmd[2] === "report-discrepancy" && received >= x.cents)) return bad("amount_mismatch", "Расхождение — это сумма меньше отправленной");
        const dst = acc(x.to ?? body.to_money_account_id);
        if (!dst) return bad("validation_error", "Укажите счёт зачисления");
        x.to = dst.id;
        dst.cents += received;
        x.received = received;
        x.status = received === x.cents ? "RECEIVED" : "DISCREPANCY";
      }
      return send(res, 200, trOut(x), setCookies);
    }
    if (tpath === "/cash-reconciliations") {
      const a = acc(body.money_account_id);
      const actual = cents(body.actual_balance);
      if (!a || actual === null) return bad("validation_error", "Неверные данные сверки");
      const rec = { id: `r-${randomBytes(4).toString("hex")}`, money_account_id: a.id, date: body.date, status: actual === a.cents ? "MATCHED" : "DISCREPANCY", explanation: String(body.explanation ?? ""), confirmed_by: uid, created_at: "2027-01-10T18:00:00+05:00", ...reconPreview(a), actual: money(actual), difference: money(actual - a.cents) };
      tr.recons.unshift(rec);
      return send(res, 201, rec, setCookies);
    }
  }
  return fail(res, 404, "not_found", "", setCookies);
});

server.listen(PORT, "127.0.0.1", () => console.log(`mock api: http://127.0.0.1:${PORT}`));
