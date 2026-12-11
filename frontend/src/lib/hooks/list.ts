// Разбор ответа списка (docs/API_SPECIFICATION.md §1.5): курсорная пагинация.
export interface ListPage<T> { rows: T[]; nextCursor: string | null; prevCursor: string | null }

/** Ответ сервера недоверенный: отсутствие полей не должно ронять экран. */
export function parseListResponse<T>(body: unknown): ListPage<T> {
  if (Array.isArray(body)) return { rows: body as T[], nextCursor: null, prevCursor: null };
  if (typeof body !== "object" || body === null) return { rows: [], nextCursor: null, prevCursor: null };
  const b = body as Record<string, unknown>;
  const str = (v: unknown) => (typeof v === "string" && v ? v : null);
  return { rows: Array.isArray(b.results) ? (b.results as T[]) : [], nextCursor: str(b.next_cursor), prevCursor: str(b.prev_cursor) };
}

/** Строка запроса: пустые фильтры не отправляются. */
export function buildListQuery(filters: Record<string, string>, limit: number, cursor: string | null): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(filters)) if (v.trim()) q.set(k, v.trim());
  q.set("limit", String(limit));
  if (cursor) q.set("cursor", cursor);
  return q.toString();
}
