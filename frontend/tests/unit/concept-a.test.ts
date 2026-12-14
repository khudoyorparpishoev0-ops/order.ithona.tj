import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const styles = join(__dirname, "../../src/styles");
const tokenNames = (css: string) => new Set([...css.matchAll(/(--[a-z0-9-]+)\s*:/g)].map((m) => m[1]));

describe("Concept A token layer", () => {
  const contract = tokenNames(readFileSync(join(styles, "tokens.css"), "utf8"));
  const layer = readFileSync(join(styles, "concept-a.css"), "utf8");

  it("overrides only names from the tokens.css contract", () => {
    const extra = [...tokenNames(layer)].filter((n) => !contract.has(n));
    expect(extra).toEqual([]);
  });

  it("is scoped to the data-ui-concept flag and never applies by default", () => {
    const rules = layer.replace(/\/\*[\s\S]*?\*\//g, "").match(/[^{}]+\{/g) ?? [];
    for (const selector of rules) expect(selector).toContain('[data-ui-concept="a"]');
  });

  it("is enabled only by the UI_CONCEPT=a environment flag", () => {
    const layout = readFileSync(join(__dirname, "../../src/app/layout.tsx"), "utf8");
    expect(layout).toContain('process.env.UI_CONCEPT === "a" ? "a" : undefined');
    expect(layout).toContain("data-ui-concept={uiConcept()}");
  });
});
