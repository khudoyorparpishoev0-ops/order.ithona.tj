"use client";
import Link from "next/link";
import { mustChangePassword } from "@/lib/api/me";
import { useLocale, useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { DataList } from "@/components/data/DataList";
import { ServerForm } from "@/components/data/ServerForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import type { Column } from "@/components/ui/Table";
import { formatDateTime } from "@/lib/format";
import { useCommand } from "@/lib/hooks/useResource";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { DEFAULT_LOCALE, isLocale } from "@/lib/nav/types";
import { CommandError, PageTitle } from "./common";

// GET /users: {results: [{id, email, full_name, role, language, is_active, requires_credential_change, mfa_enrolled, last_login, created_at}]}.
interface UserRow { id: string; email: string; full_name: string; role: string; is_active: boolean; requires_credential_change: boolean; mfa_enrolled: boolean; last_login: string | null }

// Роль генерального директора не назначается (backend: ceo_role_not_assignable).
const ASSIGNABLE = ["CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"] as const;
const MIN_PASSWORD = 12;

/** P-183: пользователи. Каждое изменение — чувствительная команда: сервер требует свежий код второго фактора. */
export function UsersScreen() {
  const t = useTranslations();
  const raw = useLocale();
  const locale = isLocale(raw) ? raw : DEFAULT_LOCALE;
  const [reload, setReload] = useState(0);
  const refresh = useCallback(() => setReload((n) => n + 1), []);
  const cmd = useCommand(refresh);

  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [role, setRole] = useState<string>("REQUESTER");
  const [password, setPassword] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});
  const submit = useCallback(() => apiFetch<UserRow>("/users", { method: "POST", body: { email: email.trim().toLowerCase(), full_name: fullName.trim(), role, password } }), [email, fullName, role, password]);
  const created = useCallback(() => {
    setEmail("");
    setFullName("");
    setPassword("");
    refresh();
  }, [refresh]);
  const form = useServerForm(submit, created);
  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!/^\S+@\S+\.\S+$/.test(email.trim())) errors.email = t("users.emailInvalid");
    if (password.length < MIN_PASSWORD) errors.password = t("account.password.tooShort", { min: MIN_PASSWORD });
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  const err = (name: string) => local[name] ?? form.fieldErrors[name];
  const roleOptions = useMemo(() => ASSIGNABLE.map((r) => ({ value: r, label: t(`shell.role.${r}`) })), [t]);

  const columns = useMemo<Column<UserRow>[]>(() => {
    const act = (u: UserRow, action: string, body?: unknown) => void cmd.run(`${action}:${u.id}`, `/users/${encodeURIComponent(u.id)}/${action}`, body);
    return [
      { key: "email", header: t("users.email"), cell: (u) => <Link className="underline" data-testid={`user-${u.email}`} href={`/settings/users/${u.id}`}>{u.email}</Link> },
      { key: "name", header: t("users.fullName"), cell: (u) => u.full_name || "—" },
      {
        key: "role", header: t("users.role"),
        cell: (u) => u.role === "CEO" ? t("shell.role.CEO") : (
          <Select label={t("users.role")} labelHidden data-testid={`role-${u.email}`} value={u.role} options={roleOptions} disabled={cmd.busy !== null} onChange={(e) => act(u, "change-role", { role: e.target.value })} />
        ),
      },
      {
        key: "state", header: t("users.state"),
        cell: (u) => (
          <span className="flex flex-wrap gap-1" data-testid={`state-${u.email}`}>
            <Badge tone={u.is_active ? "success" : "danger"}>{t(u.is_active ? "users.active" : "users.blocked")}</Badge>
            <Badge tone={u.mfa_enrolled ? "success" : "warning"}>{t(u.mfa_enrolled ? "users.mfaOn" : "users.mfaOff")}</Badge>
            {mustChangePassword(u) ? <Badge tone="info">{t("users.tempPassword")}</Badge> : null}
          </span>
        ),
      },
      { key: "last", header: t("users.lastLogin"), cell: (u) => (u.last_login ? formatDateTime(u.last_login, locale) : "—") },
      {
        key: "actions", header: t("users.actions"),
        // Учётная запись директора через API не изменяется (backend: ceo_account_protected).
        cell: (u) => u.role === "CEO" ? null : (
          <span className="flex flex-wrap gap-2">
            <Button variant="secondary" busy={cmd.busy === `${u.is_active ? "block" : "unblock"}:${u.id}`} data-testid={`toggle-${u.email}`} onClick={() => act(u, u.is_active ? "block" : "unblock")}>{t(u.is_active ? "users.block" : "users.unblock")}</Button>
            <Button variant="secondary" busy={cmd.busy === `reset-2fa:${u.id}`} disabled={!u.mfa_enrolled} data-testid={`reset2fa-${u.email}`} onClick={() => act(u, "reset-2fa")}>{t("users.reset2fa")}</Button>
            <Button variant="ghost" busy={cmd.busy === `terminate-sessions:${u.id}`} onClick={() => act(u, "terminate-sessions")}>{t("users.terminate")}</Button>
          </span>
        ),
      },
    ];
  }, [t, locale, cmd, roleOptions]);

  return (
    <div className="flex flex-col gap-4" data-testid="users-screen">
      <PageTitle>{t("users.title")}</PageTitle>
      <CommandError error={cmd.error} />
      <DataList<UserRow> path="/users" caption={t("users.title")} columns={columns} rowKey={(u) => u.id} reloadToken={reload} />
      <Card title={t("users.create")}>
        <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("users.createSubmit")} successText={t("users.created")} testId="user-create-form">
          <Input label={t("users.email")} name="email" type="email" autoComplete="off" autoCapitalize="none" value={email} onChange={(e) => setEmail(e.target.value)} error={err("email")} />
          <Input label={t("users.fullName")} name="full_name" autoComplete="off" value={fullName} onChange={(e) => setFullName(e.target.value)} error={err("full_name")} />
          <Select label={t("users.role")} name="role" value={role} options={roleOptions} onChange={(e) => setRole(e.target.value)} />
          <Input label={t("users.password")} name="password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} error={err("password")} hint={t("users.passwordHint", { min: MIN_PASSWORD })} />
        </ServerForm>
      </Card>
    </div>
  );
}
