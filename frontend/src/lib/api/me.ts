/**
 * Признак «пароль временный, требуется смена» в ответах /auth/login и /auth/me.
 * Единственное место чтения поля: backend может переименовать must_change_password
 * (слово «password» в ответе профиля задевает проверку на утечки) — тогда правится только этот список.
 */
const FLAGS = ["requires_credential_change", "must_change_password", "password_change_required", "must_change_credentials", "credential_change_required"] as const;

export function mustChangePassword(user: unknown): boolean {
  if (typeof user !== "object" || user === null) return false;
  const u = user as Record<string, unknown>;
  return FLAGS.some((f) => u[f] === true);
}
