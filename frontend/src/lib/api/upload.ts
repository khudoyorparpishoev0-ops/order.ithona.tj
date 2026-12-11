"use client";
import { API_PREFIX, apiFetch, ensureCsrf } from "@/lib/api/client";
import { parseApiError, networkError } from "@/lib/api/errors";

// GET/POST /documents/files (backend/apps/documents/api/views.py): файл хранится на сервере, sha256 считает сервер.
export interface StoredFile { id: string; original_name: string; mime: string; size: number; sha256: string; av_status: string; duplicates?: { id: string; original_name: string }[] }

/** Загрузка файла в защищённое хранилище (multipart). Тип и содержимое проверяет сервер. */
export async function uploadFile(file: File): Promise<StoredFile> {
  const csrf = await ensureCsrf();
  const body = new FormData();
  body.append("file", file, file.name);
  let res: Response;
  try {
    res = await fetch(`${API_PREFIX}/documents/files`, { method: "POST", body, credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json", ...(csrf ? { "X-CSRFToken": csrf } : {}) } });
  } catch {
    throw networkError();
  }
  let json: unknown = null;
  try {
    json = await res.json();
  } catch {
    json = null;
  }
  if (!res.ok) throw parseApiError(res.status, json, res.headers);
  return json as StoredFile;
}

export interface DocumentFields { doc_type: string; number: string; document_date: string; amount: string; received_on: string | null }

/**
 * Единственная точка привязки документа к заявке: сначала файл уходит в хранилище documents, затем документ
 * регистрируется в заявке со ссылкой на сохранённый файл (`file_ids`; контрольную сумму считает сервер).
 * Без файла сервер документ не принимает. Если backend изменит маршрут или состав полей, меняется только эта функция.
 */
export async function registerRequestDocument<T>(requestId: string, file: File | null, fields: DocumentFields, idempotencyKey: string): Promise<T> {
  const stored = file ? await uploadFile(file) : null;
  return apiFetch<T>(`/payment-requests/${encodeURIComponent(requestId)}/documents`, {
    method: "POST",
    idempotencyKey,
    body: { ...fields, ...(stored ? { file_ids: [stored.id] } : {}) },
  });
}
