import { describe, expect, it } from "vitest";
import { allocate } from "@/components/screens/requests/ReceivableScreens";

// Решение директора №82: распределение только явным выбором, сумма частей = поступлению, не больше долга.
describe("allocate", () => {
  it("без выбора — отказ", () => expect(allocate("", 1000n, 500n, null)).toEqual({ ok: false, code: "mode_required" }));
  it("всё в погашение — не больше долга", () => {
    expect(allocate("RECEIVABLE", 500n, 500n, null)).toEqual({ ok: true, to_receivable: 500n, to_advance: 0n });
    expect(allocate("RECEIVABLE", 600n, 500n, null)).toEqual({ ok: false, code: "exceeds_receivable" });
  });
  it("всё как аванс", () => expect(allocate("ADVANCE", 600n, 500n, null)).toEqual({ ok: true, to_receivable: 0n, to_advance: 600n }));
  it("частично: части в сумме дают поступление", () => {
    const r = allocate("SPLIT", 1000n, 700n, 300n);
    expect(r).toEqual({ ok: true, to_receivable: 300n, to_advance: 700n });
    if (r.ok) expect(r.to_receivable + r.to_advance).toBe(1000n);
  });
  it("частично: граничные значения", () => {
    expect(allocate("SPLIT", 1000n, 700n, 0n)).toEqual({ ok: false, code: "split_invalid" });
    expect(allocate("SPLIT", 1000n, 2000n, 1000n)).toEqual({ ok: false, code: "split_invalid" });
    expect(allocate("SPLIT", 1000n, 200n, 300n)).toEqual({ ok: false, code: "exceeds_receivable" });
    expect(allocate("SPLIT", 1000n, 700n, null)).toEqual({ ok: false, code: "split_invalid" });
  });
});
