import "server-only";
import { PAGES } from "./routes.generated";
import type { Locale, PageDef, Role, Wave } from "./types";

// Модуль серверный: полная таблица страниц (включая названия конфиденциальных разделов)
// не должна попадать в клиентский код роли, которой эти разделы недоступны.

/** Волны, страницы которых уже выпущены. Страницы будущих волн не существуют ни в меню, ни по прямой ссылке. */
export const RELEASED_WAVES: readonly Wave[] = ["T1"];

/**
 * Уточнение ролей поверх карты страниц. P-085 «Поставщики»: backend (строгий вариант открытого вопроса 35)
 * отдаёт справочник только директору и бухгалтеру; остальным доступен лишь выбор поставщика в форме заявки.
 */
const ROLE_OVERRIDES: Record<string, readonly Role[]> = {
  "P-085": ["CEO", "ACCOUNTANT"], "P-086": ["CEO", "ACCOUNTANT"],
  // Отчёты: роли — по серверной матрице (backend/apps/reports/policies.py). Каталог и шаблон отчёта открыты тем, у кого
  // есть хотя бы один отчёт; какой именно отчёт доступен, решает сервер (закрытый — 404, как несуществующий).
  "P-130": ["CEO", "CASHIER", "ACCOUNTANT"], "P-131": ["CEO", "CASHIER", "ACCOUNTANT"], "P-134": ["CEO", "ACCOUNTANT"],
};
/**
 * Страницы, чья волна в карте — T2, но серверная часть уже входит в T1 (замена временных остатков историей — §9.3 канона,
 * переоценка валюты при закрытии месяца) либо готова раньше волны (отчёты P-130/P-131/P-134 и кредиторка P-089 — решение
 * координатора, ждёт подтверждения директора). Роли — по карте и ROLE_OVERRIDES; состав и волны карты страниц не меняются.
 */
export const EARLY_RELEASED: readonly string[] = ["P-033", "P-163", "P-164", "P-089", "P-130", "P-131", "P-134"];
function isReleased(pg: PageDef, released: readonly string[]): boolean {
  return released.includes(pg.wave) || (released === RELEASED_WAVES && EARLY_RELEASED.includes(pg.id));
}
function allowed(pg: PageDef, role: Role): boolean {
  return (ROLE_OVERRIDES[pg.id] ?? pg.roles).includes(role);
}

function matches(pattern: string, pathname: string): boolean {
  const p = pattern.split("/").filter(Boolean);
  const a = pathname.split("/").filter(Boolean);
  if (p.length !== a.length) return false;
  return p.every((seg, i) => (seg.startsWith(":") ? a[i] !== undefined && a[i] !== "" && a[i] !== "new" : seg === a[i]));
}

/** Страница, доступная роли по этому пути, либо null. Для вызывающего null означает «не найдено» — без различия причин. */
export function resolvePage(pathname: string, role: Role, pages: readonly PageDef[] = PAGES, released: readonly string[] = RELEASED_WAVES): PageDef | null {
  const candidates = pages.filter((pg) => !pg.anonymous && isReleased(pg, released) && allowed(pg, role));
  const exact = candidates.find((pg) => pg.route === pathname);
  // Адрес, совпадающий с точным маршрутом какой-либо страницы (в том числе закрытой этой роли или ещё не выпущенной),
  // не подставляется в шаблон с параметром: иначе /documents/verification открывался бы как «документ с id verification».
  if (exact || pages.some((pg) => pg.route === pathname)) return exact ?? null;
  return candidates.find((pg) => matches(pg.route, pathname)) ?? null;
}

// Пункты главного меню ролей (docs/UI_PAGE_MAP.md §18), только выпущенные волны.
const MENU: Record<Role, readonly string[]> = {
  CEO: ["P-010", "P-044", "P-020", "P-021", "P-022", "P-023", "P-024", "P-027", "P-029", "P-031", "P-034", "P-040", "P-047", "P-049", "P-055", "P-058", "P-065", "P-069", "P-075", "P-077", "P-079", "P-085", "P-089", "P-130", "P-140", "P-164", "P-143", "P-186", "P-180"],
  CASHIER: ["P-011", "P-023", "P-027", "P-040", "P-060", "P-029", "P-031", "P-130"],
  ACCOUNTANT: ["P-012", "P-040", "P-056", "P-047", "P-049", "P-027", "P-085", "P-031", "P-130"],
  CHIEF_ENGINEER: ["P-013", "P-040"],
  REQUESTER: ["P-014", "P-041"],
};

export interface MenuItem { id: string; href: string; label: string }

export function menuFor(role: Role, locale: Locale, pages: readonly PageDef[] = PAGES, released: readonly string[] = RELEASED_WAVES): MenuItem[] {
  return MENU[role].flatMap((id) => {
    const pg = pages.find((x) => x.id === id);
    if (!pg || !allowed(pg, role) || !isReleased(pg, released)) return [];
    return [{ id: pg.id, href: pg.route, label: pg.title[locale] }];
  });
}

export const MENU_IDS = MENU;
