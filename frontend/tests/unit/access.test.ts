import { describe, expect, it } from "vitest";
import { EARLY_RELEASED, MENU_IDS, RELEASED_WAVES, menuFor, resolvePage } from "@/lib/nav/access";
import { PAGES } from "@/lib/nav/routes.generated";
import { ROLES, type Role } from "@/lib/nav/types";

const NON_CEO = ROLES.filter((r) => r !== "CEO");
const CONFIDENTIAL = ["/money", "/money/home-cash", "/money/ceo-cash", "/money/in-transit", "/reservations", "/ledger", "/receipts", "/receivables", "/projects", "/budgets", "/periods", "/audit", "/settings", "/settings/users", "/approvals", "/money/opening-balances"];

describe("таблица страниц", () => {
  it("130 страниц без повторов идентификаторов; волны T1 79 / T2 43 / T3 8", () => {
    expect(PAGES.length).toBe(130);
    expect(new Set(PAGES.map((p) => p.id)).size).toBe(130);
    const by = (w: string) => PAGES.filter((p) => p.wave === w).length;
    expect([by("T1"), by("T2"), by("T3")]).toEqual([79, 43, 8]);
  });
  it("выпущена только волна T1", () => {
    expect([...RELEASED_WAVES]).toEqual(["T1"]);
  });
});

describe("resolvePage — серверная проверка доступа по роли", () => {
  it.each(NON_CEO)("%s не открывает конфиденциальные разделы директора", (role) => {
    for (const path of CONFIDENTIAL) expect(resolvePage(path, role), `${role} ${path}`).toBeNull();
  });
  it("директор открывает домашнюю кассу и счёт 1005", () => {
    expect(resolvePage("/money/home-cash", "CEO")?.id).toBe("P-022");
    expect(resolvePage("/money/ceo-cash", "CEO")?.id).toBe("P-021");
  });
  it("/dashboard ведёт каждую роль на собственную панель", () => {
    const ids = Object.fromEntries(ROLES.map((r) => [r, resolvePage("/dashboard", r)?.id]));
    expect(ids).toEqual({ CEO: "P-010", CASHIER: "P-011", ACCOUNTANT: "P-012", CHIEF_ENGINEER: "P-013", REQUESTER: "P-014" });
  });
  it("параметры маршрута сопоставляются, точный путь имеет приоритет", () => {
    expect(resolvePage("/requests/42", "REQUESTER")?.id).toBe("P-043");
    expect(resolvePage("/requests/new", "REQUESTER")?.id).toBe("P-041");
    expect(resolvePage("/requests/new", "CASHIER")).toBeNull();
    expect(resolvePage("/transfers/42", "CASHIER")).toBeNull();
  });
  it("страницы будущих волн не существуют даже для директора", () => {
    const future = PAGES.filter((p) => p.wave !== "T1" && !p.route.includes(":") && !EARLY_RELEASED.includes(p.id));
    expect(future.length).toBeGreaterThan(0);
    for (const p of future) {
      const hit = resolvePage(p.route, "CEO");
      expect(hit === null || hit.wave === "T1", p.route).toBe(true);
    }
  });
  it("несуществующий адрес и анонимные страницы не разрешаются", () => {
    expect(resolvePage("/nope", "CEO")).toBeNull();
    expect(resolvePage("/login", "CEO")).toBeNull();
  });
});

describe("меню ролей", () => {
  it.each(ROLES)("%s: каждый пункт — выпущенная страница, доступная этой роли", (role: Role) => {
    const menu = menuFor(role, "ru");
    expect(menu.length).toBe(MENU_IDS[role].length);
    for (const item of menu) {
      const page = resolvePage(item.href, role);
      expect(page?.id, item.href).toBe(item.id);
      expect(page?.wave === "T1" || EARLY_RELEASED.includes(item.id), item.href).toBe(true);
    }
  });
  it("досрочно выпущенные страницы истории, переоценки и кредиторки существуют только для директора", () => {
    const shared = ["P-130", "P-131", "P-134"];
    for (const id of EARLY_RELEASED.filter((x) => !shared.includes(x))) {
      const pg = PAGES.find((p) => p.id === id)!;
      expect(resolvePage(pg.route, "CEO")?.id, id).toBe(id);
      for (const role of NON_CEO) expect(resolvePage(pg.route, role), `${id} ${role}`).toBeNull();
    }
  });
  it("отчёты: каталог и шаблон — директору, кассиру и бухгалтеру; «признано и оплачено» — только директору; остальным не существуют", () => {
    for (const role of ["CEO", "CASHIER", "ACCOUNTANT"] as const) {
      expect(resolvePage("/reports", role)?.id).toBe("P-130");
      expect(resolvePage("/reports/accountable", role)?.id).toBe("P-131");
    }
    // «Признано и оплачено» — только директору (RBAC_MATRIX; расширение бухгалтеру ждёт решения директора).
    expect(resolvePage("/reports/expense-recognition", "CEO")?.id).toBe("P-134");
    for (const role of ["CASHIER", "ACCOUNTANT"] as const) expect(resolvePage("/reports/expense-recognition", role), role).toBeNull();
    for (const role of ["CHIEF_ENGINEER", "REQUESTER"] as const) {
      for (const path of ["/reports", "/reports/accountable", "/reports/pnl", "/reports/expense-recognition"]) expect(resolvePage(path, role), `${role} ${path}`).toBeNull();
    }
    // «Мои экспорты» (P-132) не выпущены: точный маршрут не подставляется в шаблон отчёта.
    for (const role of ROLES) expect(resolvePage("/reports/exports", role), role).toBeNull();
  });
  it("разделы директора на API чтения (главная книга, аудит, валюты, копии, кредиторка) закрыты остальным ролям", () => {
    for (const path of ["/ledger", "/ledger/accounts", "/ledger/entries/019f0000-0000-7000-8000-000000000001", "/audit", "/settings/currencies", "/settings/backups", "/payables"]) {
      expect(resolvePage(path, "CEO"), path).not.toBeNull();
      for (const role of NON_CEO) expect(resolvePage(path, role), `${role} ${path}`).toBeNull();
    }
  });
  it("правка заявки доступна ролям-инициаторам, но не кассиру", () => {
    for (const role of ["CEO", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER"] as const) expect(resolvePage("/requests/42/edit", role)?.id).toBe("P-042");
    expect(resolvePage("/requests/42/edit", "CASHIER")).toBeNull();
  });
  it.each(NON_CEO)("%s: в меню нет домашней кассы и денег у директора", (role) => {
    for (const locale of ["ru", "en", "tg"] as const) {
      const text = JSON.stringify(menuFor(role, locale));
      expect(text).not.toMatch(/home-cash|ceo-cash|Домашняя касса|Home cash|у генерального директора/i);
    }
  });
  it("названия меню переведены", () => {
    expect(menuFor("REQUESTER", "en").map((m) => m.label)).not.toEqual(menuFor("REQUESTER", "ru").map((m) => m.label));
    expect(menuFor("REQUESTER", "tg").map((m) => m.label)).not.toEqual(menuFor("REQUESTER", "ru").map((m) => m.label));
  });
});


describe("точный маршрут чужой страницы не подставляется в шаблон с параметром", () => {
  it("/documents/verification для заявителя не существует, хотя /documents/:id ему доступен", () => {
    expect(resolvePage("/documents/verification", "REQUESTER", PAGES)).toBeNull();
    expect(resolvePage("/documents/verification", "ACCOUNTANT", PAGES)?.id).toBe("P-049");
    expect(resolvePage("/accountable/issue", "ACCOUNTANT", PAGES)).toBeNull();
    expect(resolvePage("/requests/new", "CASHIER", PAGES)).toBeNull();
  });
});
