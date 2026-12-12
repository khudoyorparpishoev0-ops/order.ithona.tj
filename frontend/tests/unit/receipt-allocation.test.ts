import { describe, expect, it } from "vitest";
import { buildAllocations } from "@/components/screens/requests/ReceivableScreens";

// Решение директора №82: распределение только явным вводом директора, сумма строк = поступлению, не больше долга.
const C = [{ contract_id: "c1", receivable: "300.00" }, { contract_id: "c2", receivable: "100.00" }];
describe("buildAllocations", () => {
  it("без ввода — allocation_required (автоматики нет)", () => expect(buildAllocations(1000n, C, {})).toEqual({ ok: false, code: "allocation_required" }));
  it("всё в погашение по договору", () =>
    expect(buildAllocations(30000n, C, { c1: { receivable: "300", advance: "" } })).toEqual({ ok: true, lines: [{ target: "RECEIVABLE", contract_id: "c1", amount: "300.00" }] }));
  it("всё в аванс", () =>
    expect(buildAllocations(50000n, C, { c2: { receivable: "", advance: "500" } })).toEqual({ ok: true, lines: [{ target: "ADVANCE", contract_id: "c2", amount: "500.00" }] }));
  it("частично по двум договорам", () => {
    const r = buildAllocations(50000n, C, { c1: { receivable: "300", advance: "" }, c2: { receivable: "100", advance: "100" } });
    expect(r).toEqual({ ok: true, lines: [{ target: "RECEIVABLE", contract_id: "c1", amount: "300.00" }, { target: "RECEIVABLE", contract_id: "c2", amount: "100.00" }, { target: "ADVANCE", contract_id: "c2", amount: "100.00" }] });
  });
  it("сумма ≠ поступлению", () => expect(buildAllocations(50000n, C, { c1: { receivable: "300", advance: "" } })).toEqual({ ok: false, code: "allocation_sum_mismatch" }));
  it("погашение больше долга по договору", () => expect(buildAllocations(20000n, C, { c2: { receivable: "200", advance: "" } })).toEqual({ ok: false, code: "allocation_exceeds_receivable" }));
  it("неверная сумма", () => expect(buildAllocations(100n, C, { c1: { receivable: "abc", advance: "" } })).toEqual({ ok: false, code: "invalid_amount" }));
});
