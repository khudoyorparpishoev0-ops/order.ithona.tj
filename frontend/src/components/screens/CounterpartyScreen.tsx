"use client";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api/client";
import { DataList } from "@/components/data/DataList";
import { ServerForm } from "@/components/data/ServerForm";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import type { Column } from "@/components/ui/Table";
import { useServerForm } from "@/lib/hooks/useServerForm";
import { PageTitle } from "./common";

// GET /suppliers, /customers: {results: [{id, name, short_name, tax_id, contact_person, phone, email, address, notes,
// is_active, created_at, (поставщик) default_currency, payment_terms_days}]}.
interface Row { id: string; name: string; tax_id?: string; contact_person?: string; phone?: string; is_active: boolean; default_currency?: string; payment_terms_days?: number | null }

const CURRENCIES = ["TJS", "USD"] as const; // активные валюты (канон); сервер отклонит неактивную

/**
 * P-085 «Поставщики» (директор и бухгалтер: чтение и создание) и P-075 «Заказчики» (только директор).
 * Права проверяет backend: для остальных ролей эти адреса API отвечают 404, а страница не существует.
 */
export function CounterpartyScreen({ kind }: { kind: "suppliers" | "customers" }) {
  const t = useTranslations();
  const supplier = kind === "suppliers";
  const [reload, setReload] = useState(0);
  const [name, setName] = useState("");
  const [taxId, setTaxId] = useState("");
  const [contact, setContact] = useState("");
  const [phone, setPhone] = useState("");
  const [currency, setCurrency] = useState<string>("TJS");
  const [terms, setTerms] = useState("");
  const [local, setLocal] = useState<Record<string, string>>({});

  const submit = useCallback(
    (key: string) =>
      apiFetch<Row>(`/${kind}`, {
        method: "POST",
        idempotencyKey: key,
        body: { name: name.trim(), tax_id: taxId.trim(), contact_person: contact.trim(), phone: phone.trim(), ...(supplier ? { default_currency: currency, ...(terms ? { payment_terms_days: Number.parseInt(terms, 10) } : {}) } : {}) },
      }),
    [kind, supplier, name, taxId, contact, phone, currency, terms],
  );
  const created = useCallback(() => {
    setName("");
    setTaxId("");
    setContact("");
    setPhone("");
    setTerms("");
    setReload((n) => n + 1);
  }, []);
  const form = useServerForm(submit, created);
  function onSubmit() {
    const errors: Record<string, string> = {};
    if (!name.trim()) errors.name = t("auth.required");
    if (terms && !/^\d{1,3}$/.test(terms)) errors.payment_terms_days = t("dir.termsInvalid");
    setLocal(errors);
    if (Object.keys(errors).length === 0) void form.run();
  }
  const err = (field: string) => local[field] ?? form.fieldErrors[field];

  const columns = useMemo<Column<Row>[]>(
    () => [
      { key: "name", header: t("dir.name"), cell: (r) => <Link className="underline" data-testid={`row-${r.name}`} href={`/${kind}/${r.id}`}>{r.name}</Link> },
      { key: "tax", header: t("dir.taxId"), cell: (r) => <span className="num">{r.tax_id || "—"}</span> },
      { key: "contact", header: t("dir.contact"), cell: (r) => r.contact_person || "—" },
      { key: "phone", header: t("dir.phone"), cell: (r) => <span className="num">{r.phone || "—"}</span> },
      ...(supplier ? [{ key: "cur", header: t("dir.currency"), cell: (r: Row) => r.default_currency || "—" }, { key: "terms", header: t("dir.terms"), numeric: true, cell: (r: Row) => (r.payment_terms_days ?? "—") }] : []),
      { key: "state", header: t("dir.state"), cell: (r) => <Badge tone={r.is_active ? "success" : "neutral"}>{t(r.is_active ? "dir.active" : "dir.inactive")}</Badge> },
    ],
    [t, supplier, kind],
  );

  return (
    <div className="flex flex-col gap-4" data-testid={`${kind}-screen`}>
      <PageTitle>{t(`dir.${kind}.title`)}</PageTitle>
      <DataList<Row> path={`/${kind}`} caption={t(`dir.${kind}.title`)} columns={columns} rowKey={(r) => r.id} reloadToken={reload} />
      <Card title={t(`dir.${kind}.create`)}>
        <ServerForm state={form} onSubmit={onSubmit} submitLabel={t("dir.createSubmit")} successText={t("dir.created")} testId={`${kind}-create-form`}>
          <Input label={t("dir.name")} name="name" value={name} onChange={(e) => setName(e.target.value)} error={err("name")} />
          <Input label={t("dir.taxId")} name="tax_id" value={taxId} onChange={(e) => setTaxId(e.target.value)} error={err("tax_id")} />
          <Input label={t("dir.contact")} name="contact_person" value={contact} onChange={(e) => setContact(e.target.value)} error={err("contact_person")} />
          <Input label={t("dir.phone")} name="phone" inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} error={err("phone")} />
          {supplier ? (
            <>
              <Select label={t("dir.currency")} name="default_currency" value={currency} options={CURRENCIES.map((c) => ({ value: c, label: c }))} onChange={(e) => setCurrency(e.target.value)} />
              <Input label={t("dir.terms")} name="payment_terms_days" inputMode="numeric" numeric value={terms} onChange={(e) => setTerms(e.target.value.replace(/\D/g, ""))} error={err("payment_terms_days")} />
            </>
          ) : null}
        </ServerForm>
      </Card>
    </div>
  );
}
