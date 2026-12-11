import type { NextRequest } from "next/server";

// Прокси /api/v1 → backend. Адрес читается при запуске (а не при сборке), поэтому один образ
// работает в любой среде. На рабочем сервере Nginx направляет /api/ прямо в backend, минуя этот код.
export const dynamic = "force-dynamic";

const FORWARD_REQUEST = ["accept", "accept-language", "content-type", "cookie", "x-csrftoken", "idempotency-key", "x-otp-code", "if-match", "user-agent"];
const FORWARD_RESPONSE = ["content-type", "content-disposition", "content-security-policy", "x-content-type-options", "etag", "retry-after", "x-request-id"];

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }): Promise<Response> {
  const base = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
  const { path } = await ctx.params;
  const target = `${base}/api/v1/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers = new Headers();
  for (const name of FORWARD_REQUEST) {
    const value = req.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  let upstream: Response;
  try {
    upstream = await fetch(target, { method: req.method, headers, body: hasBody ? await req.arrayBuffer() : undefined, redirect: "manual", cache: "no-store" });
  } catch {
    return Response.json({ error: { code: "service_unavailable", message: "", details: [], request_id: null } }, { status: 503, headers: { "Cache-Control": "no-store" } });
  }
  const out = new Headers({ "Cache-Control": "no-store" });
  for (const name of FORWARD_RESPONSE) {
    const value = upstream.headers.get(name);
    if (value !== null) out.set(name, value);
  }
  for (const cookie of upstream.headers.getSetCookie()) out.append("Set-Cookie", cookie);
  const noBody = upstream.status === 204 || upstream.status === 304;
  return new Response(noBody ? null : upstream.body, { status: upstream.status, headers: out });
}

export { proxy as GET, proxy as POST, proxy as PUT, proxy as PATCH, proxy as DELETE };
