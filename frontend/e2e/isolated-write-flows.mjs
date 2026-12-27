import fs from "node:fs";
import { chromium } from "playwright";

const BASE_URL = (process.env.WORKOS_BASE_URL || "http://127.0.0.1:18086").replace(/\/+$/, "");
const USERNAME = process.env.WORKOS_E2E_USERNAME || "jinfenghua";
const PASSWORD = process.env.WORKOS_E2E_PASSWORD || "WorkOS2026!";

// Safety check: NEVER allow this destructive write-flow test to target production!
if (!/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(BASE_URL)) {
  console.error(`Refusing to run isolated write-flow E2E against non-local URL: ${BASE_URL}`);
  process.exit(1);
}

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: { width: 1600, height: 960 } });
const page = await context.newPage();

const pageErrors = [];
const nativeDialogs = [];
const server500s = [];
const steps = [];

page.on("pageerror", (err) => pageErrors.push(err.message || String(err)));
page.on("dialog", async (dialog) => {
  nativeDialogs.push(`${dialog.type()}: ${dialog.message()}`);
  await dialog.dismiss().catch(() => {});
});
page.on("response", async (resp) => {
  const url = resp.url();
  if (url.includes("/api/") && resp.status() >= 500) {
    let body = "";
    try {
      body = (await resp.text()).slice(0, 200);
    } catch {
      // ignore
    }
    server500s.push(`${resp.status()} ${resp.request().method()} ${url.replace(BASE_URL, "")} :: ${body}`);
  }
});

async function apiJson(path, { method = "GET", body } = {}) {
  const res = await page.evaluate(
    async ({ path, method, body }) => {
      const r = await fetch(path, {
        method,
        credentials: "include",
        headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
      const text = await r.text();
      let data = null;
      try {
        data = JSON.parse(text);
      } catch {
        data = text;
      }
      return { ok: r.ok, status: r.status, data };
    },
    { path, method, body },
  );
  if (!res.ok) {
    throw new Error(`API ${method} ${path} failed (${res.status}): ${JSON.stringify(res.data).slice(0, 240)}`);
  }
  return res.data;
}

async function waitPageSettled() {
  await page
    .waitForFunction(() => !document.body.innerText.includes("正在加载页面…"), undefined, { timeout: 15000 })
    .catch(() => {});
  await page.waitForTimeout(300);
}

async function runStep(name, fn) {
  console.log(`\n▶ [STEP] ${name}`);
  try {
    await fn();
  } catch (err) {
    const visibleModalText = await page
      .locator(".ant-modal-wrap:visible .ant-modal-content")
      .allInnerTexts()
      .catch(() => []);
    if (visibleModalText.length > 0) {
      console.error(`[MODAL DOM SNAPSHOT on failure in "${name}"]:\n${visibleModalText.join("\n---\n").slice(0, 1500)}`);
    }
    throw err;
  }
  console.log(`✔ [PASS] ${name}`);
  steps.push({ name, ok: true });
}

try {
  // 1. Login via real UI
  await runStep("UI 登录鉴权", async () => {
    await page.goto(`${BASE_URL}/`, { waitUntil: "domcontentloaded", timeout: 30000 });
    await page.waitForSelector("#studio-username", { timeout: 20000 });
    await page.fill("#studio-username", USERNAME);
    await page.fill("#studio-password", PASSWORD);
    await page.click('button.enter-button[type="submit"]');
    await page.waitForSelector("nav.wos-l1-nav", { timeout: 20000 });
  });

  // 2. System Master Data: Create Entity + Create Employee Party + Bind via new AntD Modal (zero window.prompt)
  let entityId;
  await runStep("主数据新增主体、客商并通过 AntD 弹窗绑定员工账号（无原生 prompt）", async () => {
    await page.goto(`${BASE_URL}/foundation/master-data`, { waitUntil: "domcontentloaded" });
    await waitPageSettled();

    // Create entity via UI modal
    await page.getByRole("button", { name: /新增主体/ }).click();
    const entModal = page.locator(".ant-modal-wrap:visible .ant-modal-content").last();
    await entModal.waitFor({ state: "visible", timeout: 10000 });
    const entInputs = entModal.locator("input");
    await entInputs.nth(0).fill("测试咖啡有限公司");
    await entInputs.nth(1).fill("91330100MA2E2ETEST");
    await entModal.getByRole("button", { name: /创建|确认|保存|提交/ }).click();
    await page.waitForFunction(
      () => document.body.innerText.includes("测试咖啡有限公司"),
      undefined,
      { timeout: 10000 },
    );

    const entities = await apiJson("/api/v1/foundation/entities");
    const ent = entities.find((e) => e.name === "测试咖啡有限公司");
    if (!ent) throw new Error("Created entity not found via API");
    entityId = ent.id;

    // Switch to parties tab and create employee party via UI modal
    await page.locator("button.segmented-btn", { hasText: "往来客商" }).click();
    await page.waitForTimeout(200);
    await page.getByRole("button", { name: /新增客商/ }).click();
    const pModal = page.locator(".ant-modal-wrap:visible .ant-modal-content").last();
    await pModal.waitFor({ state: "visible", timeout: 10000 });
    const pInputs = pModal.locator("input");
    await pInputs.nth(0).fill("EMP-E2E-01");
    await pInputs.nth(1).fill("林悦测试员工");
    await pModal.locator("select").first().selectOption("employee");
    await pModal.getByRole("button", { name: /创建|确认|保存|提交/ }).click();
    await page.waitForFunction(
      () => document.body.innerText.includes("林悦测试员工"),
      undefined,
      { timeout: 10000 },
    );

    // Click 绑定账号 -> must open Ant Design Modal (NOT native window.prompt)
    const empRow = page.locator("tr", { hasText: "林悦测试员工" }).first();
    await empRow.getByRole("button", { name: "绑定账号" }).click();
    const bindModal = page.locator(".ant-modal-wrap:visible .ant-modal-content", { hasText: "绑定员工账号" }).last();
    await bindModal.waitFor({ state: "visible", timeout: 10000 });
    await bindModal.locator("input").fill("linyue");
    await bindModal.getByRole("button", { name: "确认绑定" }).click();
    await page.waitForFunction(
      () => document.body.innerText.includes("账号 #"),
      undefined,
      { timeout: 10000 },
    );
  });

  // 3. Coffee Warehouse create via UI + Seed BOM/Receipts + Confirm Inbound via UI
  let sellWhId;
  let factoryWhId;
  let consItem;
  let finItem;
  let consReceipt;
  let finReceipt;
  await runStep("咖啡仓库建档 + 耗材入库确认 + 正品入库确认（自动扣减 BOM 耗材）", async () => {
    // Open period 2026-08 for our fresh entity
    await apiJson("/api/v1/ledger/periods", {
      method: "POST",
      body: { entity_id: entityId, period_ym: "2026-08" },
    });

    // Create sellable warehouse via UI
    await page.goto(`${BASE_URL}/coffee/warehouses`, { waitUntil: "domcontentloaded" });
    await waitPageSettled();
    await page.getByRole("button", { name: /新增仓库|新建仓库/ }).click();
    const wModal = page.locator(".ant-modal-wrap:visible .ant-modal-content").last();
    await wModal.waitFor({ state: "visible", timeout: 10000 });
    await wModal.locator("input").nth(0).fill("WH-E2E-SELL");
    await wModal.locator("input").nth(1).fill("E2E 常州发货仓");
    await wModal.getByRole("button", { name: /确认新建|确认新增|创建|保存/ }).click();
    await page.waitForFunction(
      () => document.body.innerText.includes("E2E 常州发货仓"),
      undefined,
      { timeout: 10000 },
    );

    const whs = await apiJson(`/api/v1/coffee/warehouses?entity_id=${entityId}`);
    sellWhId = whs.find((w) => w.code === "WH-E2E-SELL")?.id;
    if (!sellWhId) throw new Error("Sellable warehouse not created");

    // Create factory warehouse for consumables
    const facWh = await apiJson("/api/v1/coffee/warehouses", {
      method: "POST",
      body: {
        entity_id: entityId,
        code: "WH-E2E-FAC",
        name: "E2E 河北工厂仓",
        warehouse_type: "factory",
        is_sellable: false,
      },
    });
    factoryWhId = facWh.id;

    // Seed consumable item + finished item + BOM (1 finished = 1 consumable)
    consItem = await apiJson("/api/v1/coffee/items", {
      method: "POST",
      body: {
        entity_id: entityId,
        sku_code: "HC-E2E-BOX",
        name: "E2E 包装盒",
        item_type: "consumable",
        uom_code: "pcs",
        packaging_mode: "none",
        logical_warehouse_id: factoryWhId,
      },
    });
    finItem = await apiJson("/api/v1/coffee/items", {
      method: "POST",
      body: {
        entity_id: entityId,
        sku_code: "FG-E2E-BEAN",
        name: "E2E 意式咖啡豆",
        item_type: "finished",
        uom_code: "pcs",
        packaging_mode: "bom",
        logical_warehouse_id: sellWhId,
      },
    });
    await apiJson("/api/v1/coffee/packaging-boms", {
      method: "POST",
      body: {
        entity_id: entityId,
        finished_item_id: finItem.id,
        consumable_item_id: consItem.id,
        qty_per_unit: "1",
        note: "E2E BOM",
      },
    });

    // Create draft consumable receipt (qty=50, unit_cost=2.00)
    consReceipt = await apiJson("/api/v1/coffee/direct-goods-receipts", {
      method: "POST",
      body: {
        entity_id: entityId,
        warehouse_id: factoryWhId,
        receipt_date: "2026-08-01",
        source: {
          platform_code: "1688",
          platform_order_no: "PO-HC-E2E-001",
          supplier_name: "E2E 包装供应商",
          paid_amount: "100.00",
        },
        lines: [{ item_id: consItem.id, qty_received: "50", unit_cost: "2.00" }],
      },
    });

    // Confirm consumable receipt via UI button + Popconfirm
    await page.goto(`${BASE_URL}/coffee/purchase/consumable`, { waitUntil: "domcontentloaded" });
    await waitPageSettled();
    const consRow = page.locator("tr", { hasText: consReceipt.receipt_no }).first();
    await consRow.waitFor({ state: "visible", timeout: 15000 });
    await consRow.getByRole("button", { name: "确认入库" }).click();
    const popOk1 = page.locator(".ant-popconfirm:visible .ant-btn-primary").last();
    await popOk1.waitFor({ state: "visible", timeout: 8000 });
    await popOk1.click();
    await page.waitForFunction(
      (rno) => {
        const rows = Array.from(document.querySelectorAll("tr"));
        const target = rows.find((tr) => tr.innerText.includes(rno));
        return Boolean(target && target.innerText.includes("已入库"));
      },
      consReceipt.receipt_no,
      { timeout: 15000 },
    );

    // Create draft finished receipt (qty=20, unit_cost=50.00 -> total 1000.00; requires 20 consumables!)
    finReceipt = await apiJson("/api/v1/coffee/direct-goods-receipts", {
      method: "POST",
      body: {
        entity_id: entityId,
        warehouse_id: sellWhId,
        receipt_date: "2026-08-02",
        source: {
          platform_code: "1688",
          platform_order_no: "PO-FG-E2E-001",
          supplier_name: "E2E 咖啡工厂",
          paid_amount: "1000.00",
        },
        lines: [{ item_id: finItem.id, qty_received: "20", unit_cost: "50.00" }],
      },
    });

    // Confirm finished receipt via UI button + Popconfirm -> triggers BOM consumable auto-deduction
    await page.goto(`${BASE_URL}/coffee/purchase/finished`, { waitUntil: "domcontentloaded" });
    await waitPageSettled();
    const finRow = page.locator("tr", { hasText: finReceipt.receipt_no }).first();
    await finRow.waitFor({ state: "visible", timeout: 15000 });
    await finRow.getByRole("button", { name: "确认入库" }).click();
    const popOk2 = page.locator(".ant-popconfirm:visible .ant-btn-primary").last();
    await popOk2.waitFor({ state: "visible", timeout: 8000 });
    await popOk2.click();
    await page.waitForFunction(
      (rno) => {
        const rows = Array.from(document.querySelectorAll("tr"));
        const target = rows.find((tr) => tr.innerText.includes(rno));
        return Boolean(target && target.innerText.includes("已入库"));
      },
      finReceipt.receipt_no,
      { timeout: 15000 },
    );

    // Verify consumable stock dropped from 50 -> 30 automatically!
    const consLots = await apiJson(`/api/v1/coffee/lots?entity_id=${entityId}`);
    const consLot = consLots.find((l) => l.item_id === consItem.id);
    if (!consLot || Number(consLot.remaining_qty) !== 30) {
      throw new Error(`Expected consumable remaining_qty=30 after BOM deduction, got ${JSON.stringify(consLot)}`);
    }
  });

  // 4. Multi-Invoice Auto-Allocation Claim via UI Modal (关联发票)
  await runStep("采购入库多张进项发票一键分摊关联（UI 多选提交）", async () => {
    const lines = await apiJson("/api/v1/foundation/business-lines");
    const coffeeLineId = lines.find((x) => x.code === "coffee")?.id;
    if (!coffeeLineId) throw new Error("Coffee business line not found");

    // Seed 2 input invoices (600 + 400 = 1000) and allocate both to coffee
    for (const [no, amt] of [
      ["INV-E2E-001", "600.00"],
      ["INV-E2E-002", "400.00"],
    ]) {
      const inv = await apiJson("/api/v1/treasury/invoices/input", {
        method: "POST",
        body: {
          entity_id: entityId,
          invoice_no: no,
          invoice_type: "数电普通发票",
          issue_date: "2026-08-03",
          counterparty_name: "E2E 咖啡工厂",
          currency_code: "CNY",
          exchange_rate: "1",
          lines: [{ item_name: "咖啡豆", tax_rate: "0", amount_excl_tax: amt, tax_amount: "0" }],
        },
      });
      await apiJson(`/api/v1/business-bridge/finance/invoices/${inv.id}/allocations`, {
        method: "PUT",
        body: {
          version: 0,
          reason: "E2E 分配至咖啡项目",
          splits: [{ business_line_id: coffeeLineId, net: amt, tax: "0" }],
        },
      });
    }

    // Open 关联发票 modal on our posted finished receipt
    const finRow = page.locator("tr", { hasText: finReceipt.receipt_no }).first();
    await finRow.getByRole("button", { name: "关联发票" }).click();
    const claimModal = page.locator(".ant-modal-wrap:visible .ant-modal-content", { hasText: "关联取得发票" }).last();
    await claimModal.waitFor({ state: "visible", timeout: 10000 });
    await claimModal.locator("tr", { hasText: "INV-E2E-001" }).first().waitFor({ state: "visible", timeout: 10000 });

    // Select BOTH invoices by clicking their rows
    await claimModal.locator("tr", { hasText: "INV-E2E-001" }).first().click();
    await claimModal.locator("tr", { hasText: "INV-E2E-002" }).first().click();

    // Verify multi-invoice auto-allocation preview appeared
    await claimModal.locator(".ant-alert", { hasText: "多票自动分摊预览" }).waitFor({ state: "visible", timeout: 5000 });

    // Submit one-click claim: verify both explicit result receipt AND full-match banner remain visible
    await claimModal.getByRole("button", { name: /确认关联/ }).click();
    await claimModal.locator(".ant-alert", { hasText: /已完成 2 笔关联|所选采购单金额已全部匹配/ }).first().waitFor({ state: "visible", timeout: 15000 });
    await claimModal.locator(".ant-alert", { hasText: "已完成 2 笔关联" }).waitFor({ state: "visible", timeout: 5000 });
    await claimModal.locator(".ant-alert", { hasText: "所选采购单金额已全部匹配" }).waitFor({ state: "visible", timeout: 5000 });

    // Close modal and verify row shows 已到票
    await claimModal.locator(".ant-modal-close").click();
    await page.waitForFunction(
      (rno) => {
        const rows = Array.from(document.querySelectorAll("tr"));
        const target = rows.find((tr) => tr.innerText.includes(rno));
        return Boolean(target && target.innerText.includes("已到票"));
      },
      finReceipt.receipt_no,
      { timeout: 15000 },
    );
  });

  // 5. Sales Order Batch Selection & Batch Dispatch via UI (批量出库) + Verify Auto-Posted Journals
  await runStep("销售单批量勾选出库（批量 FIFO + O(1) 自动过账凭证）", async () => {
    for (const no of ["SO-E2E-001", "SO-E2E-002"]) {
      await apiJson("/api/v1/coffee/sales-orders", {
        method: "POST",
        body: {
          entity_id: entityId,
          order_no: no,
          order_date: "2026-08-05",
          ship_date: "2026-08-05",
          lines: [
            {
              sku_code: finItem.sku_code,
              qty: "2",
              actual_outbound_qty: "0",
              unit_price: "80",
              line_amount: "160",
            },
          ],
        },
      });
    }

    await page.goto(`${BASE_URL}/coffee/sales`, { waitUntil: "domcontentloaded" });
    await waitPageSettled();
    const salesEntitySelect = page.locator('select[aria-label="经营主体"]');
    if (await salesEntitySelect.count()) {
      await salesEntitySelect.selectOption(String(entityId));
      await waitPageSettled();
    }
    await page.locator("tr", { hasText: "SO-E2E-001" }).first().waitFor({ state: "visible", timeout: 15000 });

    // Select both sales order checkboxes
    await page.locator("tr", { hasText: "SO-E2E-001" }).first().locator('input[type="checkbox"]').check();
    await page.locator("tr", { hasText: "SO-E2E-002" }).first().locator('input[type="checkbox"]').check();

    // Click 批量出库 (2)
    await page.getByRole("button", { name: /批量出库 \(2\)/ }).click();
    const dModal = page.locator(".ant-modal-wrap:visible .ant-modal-content", { hasText: "批量销售出库" }).last();
    await dModal.waitFor({ state: "visible", timeout: 10000 });

    // Pick our sellable warehouse
    await dModal.locator(".ant-select").click();
    await page.locator(".ant-select-dropdown:visible .ant-select-item-option", { hasText: "E2E 常州发货仓" }).click();

    // Confirm batch dispatch
    await dModal.getByRole("button", { name: /确认批量出库/ }).click();
    await page.waitForFunction(
      () => {
        const rows = Array.from(document.querySelectorAll("tr"));
        const r1 = rows.find((tr) => tr.innerText.includes("SO-E2E-001"));
        const r2 = rows.find((tr) => tr.innerText.includes("SO-E2E-002"));
        return Boolean(r1?.innerText.includes("出库完成") && r2?.innerText.includes("出库完成"));
      },
      undefined,
      { timeout: 15000 },
    );

    // Verify 2 balanced auto-posted COGS journal entries exist in ledger
    const journals = await apiJson(`/api/v1/ledger/journals?entity_id=${entityId}`);
    const sdJes = journals.filter((j) => j.source_type === "sales_dispatch" && j.status === "posted");
    if (sdJes.length !== 2) {
      throw new Error(`Expected 2 posted sales_dispatch journal entries, got ${sdJes.length}`);
    }

    // Also render /ledger/journals UI and confirm vouchers display cleanly
    await page.goto(`${BASE_URL}/ledger/journals`, { waitUntil: "domcontentloaded" });
    await waitPageSettled();
    await page.waitForFunction(
      () => document.body.innerText.includes("SO-E2E-001") && document.body.innerText.includes("SO-E2E-002"),
      undefined,
      { timeout: 15000 },
    );
  });

  // 6. Sales Dispatch Reversal via UI Modal (冲销出库 -> 恢复库存 + 红冲凭证 -> 恢复待出库)
  await runStep("销售出库冲销（恢复 FIFO 库存并红冲 5401/1405 成本凭证）", async () => {
    await page.goto(`${BASE_URL}/coffee/sales`, { waitUntil: "domcontentloaded" });
    await waitPageSettled();
    const salesEntitySelect = page.locator('select[aria-label="经营主体"]');
    if (await salesEntitySelect.count()) {
      await salesEntitySelect.selectOption(String(entityId));
      await waitPageSettled();
    }
    const orderRow = page.locator("tr", { hasText: "SO-E2E-001" }).first();
    await orderRow.waitFor({ state: "visible", timeout: 15000 });
    await orderRow.click();

    const reverseBtn = page.getByRole("button", { name: "冲销出库" });
    await reverseBtn.waitFor({ state: "visible", timeout: 10000 });
    await reverseBtn.click();

    const rModal = page.locator(".ant-modal-wrap:visible .ant-modal-content", { hasText: "冲销销售出库" }).last();
    await rModal.waitFor({ state: "visible", timeout: 10000 });
    await rModal.locator("textarea").fill("E2E 冲销出库回归验证");
    await rModal.getByRole("button", { name: "确认冲销出库" }).click();

    await page.waitForFunction(
      () => {
        const rows = Array.from(document.querySelectorAll("tr"));
        const r1 = rows.find((tr) => tr.innerText.includes("SO-E2E-001"));
        return Boolean(r1 && r1.innerText.includes("待出库"));
      },
      undefined,
      { timeout: 15000 },
    );

    // Verify 1 sales_dispatch journal is reversed and 1 remains posted
    const journalsAfter = await apiJson(`/api/v1/ledger/journals?entity_id=${entityId}`);
    const postedSd = journalsAfter.filter((j) => j.source_type === "sales_dispatch" && j.status === "posted");
    const reversedSd = journalsAfter.filter((j) => j.source_type === "sales_dispatch" && j.status === "reversed");
    if (postedSd.length !== 1 || reversedSd.length !== 1) {
      throw new Error(`Expected 1 posted and 1 reversed sales_dispatch JE after reversal, got posted=${postedSd.length}, reversed=${reversedSd.length}`);
    }
  });

  // Assert zero errors / zero native browser dialogs across the entire write-flow run
  if (nativeDialogs.length > 0) {
    throw new Error(`Unexpected native browser alert/prompt/confirm detected: ${nativeDialogs.join(" | ")}`);
  }
  if (pageErrors.length > 0) {
    throw new Error(`Uncaught JS pageerror(s): ${pageErrors.join(" | ")}`);
  }
  if (server500s.length > 0) {
    throw new Error(`Server 5xx response(s): ${server500s.join(" | ")}`);
  }

  console.log(`\n=== ISOLATED WRITE-FLOW E2E SUMMARY: ${steps.length}/${steps.length} PASSED, 0 ERRORS ===`);
  if (process.env.GITHUB_STEP_SUMMARY) {
    fs.appendFileSync(
      process.env.GITHUB_STEP_SUMMARY,
      [
        `## WORK-OS Isolated-DB Write-Flow Browser E2E`,
        `- **Flows Passed**: ${steps.length}/${steps.length}`,
        `- **Native Browser Dialogs**: 0`,
        `- **JS Errors / API 5xx**: 0`,
        "",
        ...steps.map((s) => `- ✅ ${s.name}`),
      ].join("\n") + "\n",
    );
  }
} finally {
  await browser.close();
}
