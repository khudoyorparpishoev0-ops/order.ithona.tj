import type { Role } from "./types";

type Tree = { [key: string]: string | Tree };

/**
 * Разделы словаря интерфейса, которые существуют только для перечисленных ролей.
 * Словарь целиком уходит в браузер, поэтому названия закрытых разделов («Проекты», «Заказчики», «Пользователи»,
 * статьи бюджета) не должны попадать в страницу роли, для которой этих разделов нет. Путь — через точку.
 */
export const RESTRICTED_MESSAGES: Record<string, readonly Role[]> = {
  users: ["CEO"],
  projects: ["CEO"],
  budget: ["CEO"],
  dir: ["CEO", "ACCOUNTANT"],
  "dir.customers": ["CEO"],
  // Деньги: общие строки — только ролям, у которых есть денежные разделы; сверка — директору и кассиру;
  // всё о деньгах директора, домашней кассе, резервах и сводке компании — только директору.
  money: ["CEO", "CASHIER", "ACCOUNTANT"],
  recon: ["CEO", "CASHIER"],
  moneyCeo: ["CEO"],
  // Заявки: решения директора, операции оплаты и проверки, подотчёт, поступления заказчиков — по ролям.
  reqCeo: ["CEO"],
  // Статьи бюджета — только тем, кто работает с бюджетом; заявителю статью определяет сервер по категории расхода.
  reqBudget: ["CEO", "ACCOUNTANT"],
  reqOps: ["CEO", "CASHIER", "ACCOUNTANT"],
  acc: ["CEO", "CASHIER", "ACCOUNTANT"],
  recv: ["CEO"],
  dashCeo: ["CEO"],
  // История 2026, переоценка валют, справочники и журнал входов — только директору.
  hist: ["CEO"],
  fxReval: ["CEO"],
  refCeo: ["CEO"],
  docReq: ["CEO", "ACCOUNTANT"],
  // Корректировки: запрос — директору, кассиру и бухгалтеру; решения, периоды и настройки — только директору.
  cards: ["CEO", "ACCOUNTANT"],
  cardsCeo: ["CEO"],
  adj: ["CEO", "CASHIER", "ACCOUNTANT"],
  adjCeo: ["CEO"],
  periods: ["CEO"],
  settings: ["CEO"],
  // Уведомления: тексты событий директора (решения, расхождения, безопасность) — только директору;
  // решение по корректировке — тем, кто может её запросить.
  notifCeo: ["CEO"],
  // Отчёты: общий шаблон — ролям, у которых есть отчёты; названия отчётов бухгалтера и директора — отдельно.
  reports: ["CEO", "CASHIER", "ACCOUNTANT"],
  reportsCash: ["CEO", "CASHIER"],
  reportsAcc: ["CEO", "ACCOUNTANT"],
  reportsCeo: ["CEO"],
  // Главная книга, журнал аудита, валюты, резервные копии, кредиторка — только директору.
  ledger: ["CEO"],
  audit: ["CEO"],
  adminCeo: ["CEO"],
  payables: ["CEO"],
  adjNotif: ["CEO", "CASHIER", "ACCOUNTANT"],
};

/** Словарь для роли; role=null — пользователь без полноценной сессии (страницы входа). */
export function messagesForRole<T extends Tree>(messages: T, role: Role | null): T {
  const prune = (tree: Tree, prefix: string): Tree =>
    Object.fromEntries(
      Object.entries(tree).flatMap(([key, value]) => {
        const path = prefix ? `${prefix}.${key}` : key;
        const roles = RESTRICTED_MESSAGES[path];
        if (roles && (role === null || !roles.includes(role))) return [];
        return [[key, typeof value === "string" ? value : prune(value, path)]];
      }),
    );
  return prune(messages, "") as T;
}
