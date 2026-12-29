import test from "node:test";
import assert from "node:assert/strict";

import {
  applyTaxResolveResults,
  collectTaxResolveTargets,
  listLinesMissingTaxFields,
} from "../src/modules/treasury/lemonInvoiceResolve.ts";

const baseLines = [
  {
    id: "a",
    itemName: " *饮料*咖啡 ",
    spec: " 250g ",
    unit: " 袋 ",
    taxClassificationCode: "",
    taxClassificationShortName: "",
    taxRateType: 3,
  },
  {
    id: "b",
    itemName: "*现代服务*服务费",
    spec: "",
    unit: "项",
    taxClassificationCode: "3040201000000000000",
    taxClassificationShortName: "服务费",
    taxRateType: 3,
  },
  {
    id: "c",
    itemName: "",
    spec: "",
    unit: "",
    taxClassificationCode: "",
    taxClassificationShortName: "",
    taxRateType: 3,
  },
];

test("collectTaxResolveTargets onlyMissing skips filled lines and empty lines", () => {
  const targets = collectTaxResolveTargets(baseLines, true);
  assert.equal(targets.length, 1);
  assert.deepEqual(targets[0], {
    idx: 0,
    itemName: "*饮料*咖啡",
    spec: "250g",
    unit: "袋",
    taxRateType: 3,
  });
});

test("collectTaxResolveTargets onlyMissing=false includes all named lines", () => {
  const targets = collectTaxResolveTargets(baseLines, false);
  assert.deepEqual(
    targets.map((t) => t.idx),
    [0, 1],
  );
});

test("applyTaxResolveResults updates codes, short names, rate type and messages by target index", () => {
  const targets = collectTaxResolveTargets(baseLines, true);
  const resolved = applyTaxResolveResults(baseLines, targets, [
    {
      index: 0,
      tax_classification_code: "1010101010000000000",
      tax_classification_short_name: "*饮料*咖啡",
      tax_rate_type: 1,
      messages: ["已按商品名称匹配"],
      ok: true,
    },
  ]);
  assert.equal(resolved[0].taxClassificationCode, "1010101010000000000");
  assert.equal(resolved[0].taxClassificationShortName, "*饮料*咖啡");
  assert.equal(resolved[0].taxRateType, 1);
  assert.deepEqual(resolved[0].resolveMessages, ["已按商品名称匹配"]);
  assert.equal(resolved[1].taxClassificationCode, "3040201000000000000");
  assert.deepEqual(listLinesMissingTaxFields(resolved), []);
});

test("listLinesMissingTaxFields reports named lines missing code or short name", () => {
  const partial = [
    { ...baseLines[0], taxClassificationCode: "1010101010000000000", taxClassificationShortName: "" },
    baseLines[1],
    baseLines[2],
  ];
  const missing = listLinesMissingTaxFields(partial);
  assert.equal(missing.length, 1);
  assert.equal(missing[0].id, "a");
});
