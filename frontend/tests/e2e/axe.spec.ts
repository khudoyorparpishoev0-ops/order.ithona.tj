import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { login, type RoleName } from "./helpers";

// Автоматическая проверка доступности (axe-core, WCAG 2.1 A/AA) главных страниц каждой роли в обеих темах.
// Тест падает на нарушениях уровня critical и serious; остальные выводятся в журнал.
const PAGES: Partial<Record<RoleName, string[]>> = {
  CEO: ["/dashboard", "/money", "/requests", "/approvals", "/receipts", "/receivables", "/projects", "/projects/40000000-0000-4000-8000-000000000001", "/reports", "/adjustments"],
  ACCOUNTANT: ["/dashboard", "/requests", "/accountable", "/documents/verification"],
  CASHIER: ["/dashboard", "/money/office-cash", "/transfers", "/reconciliation"],
  CHIEF_ENGINEER: ["/dashboard", "/requests"],
  REQUESTER: ["/dashboard", "/requests", "/requests/new"],
};

for (const [role, paths] of Object.entries(PAGES) as [RoleName, string[]][]) {
  for (const scheme of ["light", "dark"] as const) {
    test(`axe: ${role}, тема ${scheme} — нет нарушений critical/serious`, async ({ browser }) => {
      const page = await (await browser.newContext({ colorScheme: scheme })).newPage();
      await login(page, role);
      const found: string[] = [];
      for (const path of paths) {
        await page.goto(path);
        await page.waitForLoadState("networkidle");
        const res = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
        for (const v of res.violations) {
          const line = `${path} [${v.impact}] ${v.id}: ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join(" | ")}`;
          if (v.impact === "critical" || v.impact === "serious") found.push(line);
          else console.log(`axe minor: ${line}`);
        }
      }
      expect(found, found.join("\n")).toEqual([]);
    });
  }
}
