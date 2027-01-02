import test from "node:test";
import assert from "node:assert/strict";

import {
  baseCentsToOrigCents,
  centsToNumber,
  formatCents,
  lineBaseCents,
  sumCents,
  toCents,
} from "../src/shared/utils/money.ts";

test("toCents and sumCents eliminate floating-point drift", () => {
  assert.equal(sumCents(["0.1", "0.2"]), 30n);
  assert.equal(sumCents(["19.99", "0.01", "-5.50"]), 1450n);
  assert.equal(toCents("1,234.565"), 123457n);
  assert.equal(toCents("-1,234.565"), -123457n);
  assert.equal(toCents(""), 0n);
  assert.equal(toCents(null), 0n);
  assert.equal(toCents("invalid"), 0n);
});

test("formatCents and centsToNumber format grouped and ungrouped values accurately", () => {
  assert.equal(formatCents(123456789n), "1,234,567.89");
  assert.equal(formatCents(123456789n, { grouped: false }), "1234567.89");
  assert.equal(formatCents(-5n), "-0.05");
  assert.equal(centsToNumber(sumCents(["0.10", "0.20"])), 0.3);
});

test("lineBaseCents and baseCentsToOrigCents handle foreign exchange rates without float drift", () => {
  assert.equal(lineBaseCents("100.00", "7.2345"), 72345n);
  assert.equal(lineBaseCents("0.10", "1") + lineBaseCents("0.20", "1"), 30n);
  assert.equal(lineBaseCents("100.00", ""), 10000n);
  assert.equal(baseCentsToOrigCents(72345n, "7.2345"), 10000n);
});
