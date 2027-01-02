import fs from "node:fs";
import { chromium } from "playwright";

const BASE_URL = (process.env.WORKOS_BASE_URL || "https://work-os.alsvidbike.com").replace(/\/+$/, "");
const ALLOWED_ORIGINS = new Set([
  "https://work-os.alsvidbike.com",
  "http://127.0.0.1:8086",
  "http://127.0.0.1:18086",
  "http://localhost:8086",
  "http://localhost:18086",
]);
let parsedOrigin = "";
try {
  parsedOrigin = new URL(BASE_URL).origin;
} catch {
  console.error(`Invalid WORKOS_BASE_URL: ${BASE_URL}`);
  process.exit(1);
}
if (!ALLOWED_ORIGINS.has(parsedOrigin)) {
  console.error(`Refusing to send E2E credentials to untrusted origin: ${parsedOrigin}`);
  process.exit(1);
}
const USERNAME = process.env.WORKOS_E2E_USERNAME || "";
const PASSWORD = process.env.WORKOS_E2E_PASSWORD || "";

if (!USERNAME || !PASSWORD) {
  console.error("Missing WORKOS_E2E_USERNAME or WORKOS_E2E_PASSWORD in environment.");
  process.exit(1);
}

// Strict safety filters: NEVER click destructive, mutating, posting, deleting, or live-write buttons.
const DESTRUCTIVE_RE =
  /删除|作废|清空|清理|重置数据|重建|确认|提交|保存|过账|执行|关账|反关账|审批|通过|驳回|记账|制证|推送|应用|正式|红冲|退出|解绑|禁用|启用|停用|立即|开始同步|开始拉取|拉取云端|一键|冲销|反冲|归档|撤销|回退|取消关联|解除|绑定|登记|正式开具|开具发票|结项|发布|生成凭证|写入|标记已|下载|导出|打印|PDF|Excel|CSV|重置密码|登录|注销|复制/i;

// Safe direct click buttons (read-only refresh/query/preview/drawer/modal openers).
const SAFE_CLICK_RE =
  /刷新|查询|搜索|列设置|自动调整|详情|查看|预览|票面|展开|收起|加载云端期间|加载账户映射|核对本地流水|核对历史科目|柠檬云取票|关联发票|新建|新增|添加|导入|按最早订单自动出库|按销售订单自动出库|批量出库|快速开票|批量开票|编辑|预检|核对|筛选|模板|说明|规则|明细|历史|配置|设置/i;

// Inside an open modal or drawer, NEVER click action buttons; only switch safe tabs/radios then close.
const MODAL_SAFE_TAB_RE =
  /单据信息|耗材|财务|关联|明细|拉取最新|拉取全部|截止|单月|基本|概览|列表|预览|摘要|凭证|记录|按日期|按月份/i;

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: { width: 1600, height: 960 } });
const page = await context.newPage();

let currentEvents = { pageErrors: [], consoleErrors: [], badApis: [] };

page.on("pageerror", (err) => {
  currentEvents.pageErrors.push(err.message || String(err));
});

page.on("console", (msg) => {
  if (msg.type() === "error") {
    const text = msg.text() || "";
    // Ignore benign network abort/favicon noise; capture real app/React/API console errors.
    if (!text.includes("favicon") && !text.includes("ERR_ABORTED")) {
      currentEvents.consoleErrors.push(text.slice(0, 220));
    }
  }
});

page.on("response", async (resp) => {
  const url = resp.url();
  if (!url.includes("/api/")) return;
  const status = resp.status();
  // Report 5xx AND structural client bugs (404 Not Found, 405 Method Not Allowed, 422 Validation Error).
  if (status >= 500 || status === 404 || status === 405 || status === 422) {
    let snippet = "";
    try {
      snippet = (await resp.text()).replace(/\s+/g, " ").slice(0, 160);
    } catch {
      // ignore body read error
    }
    const shortUrl = url.replace(BASE_URL, "");
    currentEvents.badApis.push(`${status} ${resp.request().method()} ${shortUrl}${snippet ? ` :: ${snippet}` : ""}`);
  }
});

function resetEvents() {
  currentEvents = { pageErrors: [], consoleErrors: [], badApis: [] };
}

function collectIssueText() {
  const parts = [];
  if (currentEvents.badApis.length) parts.push(`API: ${currentEvents.badApis.join(" | ")}`);
  if (currentEvents.pageErrors.length) parts.push(`JS: ${currentEvents.pageErrors[0]}`);
  if (currentEvents.consoleErrors.length) parts.push(`Console: ${currentEvents.consoleErrors[0]}`);
  return parts.join(" ; ");
}

async function waitSettled(ms = 350) {
  try {
    await page.waitForFunction(
      () => !document.body.innerText.includes("正在加载页面…"),
      undefined,
      { timeout: 12000 },
    );
  } catch {
    // continue
  }
  await page.waitForTimeout(ms);
}

async function closeOverlays() {
  for (let attempt = 0; attempt < 4; attempt++) {
    const closeSelectors = [
      ".ant-modal-wrap:visible .ant-modal-close",
      ".ant-drawer-open .ant-drawer-close",
      ".cmd-backdrop",
    ];
    let closed = false;
    for (const sel of closeSelectors) {
      const loc = page.locator(sel);
      if (await loc.count()) {
        if (sel === ".cmd-backdrop") {
          await page.keyboard.press("Escape").catch(() => {});
          await page.waitForTimeout(120);
          if (await loc.count()) {
            await loc.first().click({ position: { x: 8, y: 8 }, force: true, timeout: 1500 }).catch(() => {});
          }
        } else {
          await loc.first().click({ force: true, timeout: 1500 }).catch(() => {});
        }
        await page.waitForTimeout(150);
        closed = true;
      }
    }
    if (!closed) {
      // Close any popover/dropdown gently with Escape
      await page.keyboard.press("Escape").catch(() => {});
      await page.waitForTimeout(100);
      break;
    }
  }
}

async function trimOpenTabs() {
  // Close older inactive workspace tabs so cached TabActivity DOM stays fast across all 78 pages.
  const inactiveCloses = page.locator(".wos-tabbar .wos-tab-chip:not(.active) .wos-tab-close");
  const count = await inactiveCloses.count();
  for (let k = 0; k < Math.max(0, count - 2); k++) {
    await inactiveCloses.first().click({ force: true, timeout: 1000 }).catch(() => {});
  }
}

async function exerciseOpenOverlay(pageName, triggerLabel, failures) {
  const modal = page.locator(".ant-modal-wrap:visible .ant-modal-content").last();
  const drawer = page.locator(".ant-drawer-open .ant-drawer-content").last();
  const container = (await modal.count()) ? modal : (await drawer.count()) ? drawer : null;
  if (!container) return 0;

  let subClicks = 0;
  const subTabs = container.locator(".ant-tabs-tab, .ant-radio-button-wrapper, .ant-segmented-item");
  const subCount = Math.min(await subTabs.count(), 6);
  for (let k = 0; k < subCount; k++) {
    const tab = subTabs.nth(k);
    if (!(await tab.isVisible().catch(() => false))) continue;
    const label = ((await tab.innerText().catch(() => "")) || "").trim().replace(/\s+/g, " ");
    if (!label || DESTRUCTIVE_RE.test(label) || !MODAL_SAFE_TAB_RE.test(label)) continue;
    resetEvents();
    await tab.click({ timeout: 2500 }).catch(() => {});
    await page.waitForTimeout(300);
    subClicks++;
    const err = collectIssueText();
    if (err) {
      failures.push({ page: pageName, control: `${triggerLabel} -> [${label}]`, error: err });
    }
  }
  await closeOverlays();
  return subClicks;
}

async function auditCurrentPageButtons(l1Label, l2Label, failures) {
  const pageName = `${l1Label} -> ${l2Label}`;
  const startUrl = page.url();
  let testedControls = 0;

  // 1. Click safe VISIBLE tabs / segmented / radio-buttons inside main.wos-main (skipping hidden cached TabActivity panels)
  const seenTabs = new Set();
  const tabLoc = page.locator(
    "main.wos-main .ant-tabs-tab:visible, main.wos-main .ant-segmented-item:visible, main.wos-main .ant-radio-button-wrapper:visible",
  );
  const tabCount = Math.min(await tabLoc.count(), 12);
  for (let t = 0; t < tabCount; t++) {
    const el = tabLoc.nth(t);
    if (!(await el.isVisible().catch(() => false))) continue;
    const label = ((await el.innerText().catch(() => "")) || "").trim().replace(/\s+/g, " ").slice(0, 40);
    if (!label || seenTabs.has(label) || DESTRUCTIVE_RE.test(label)) continue;
    seenTabs.add(label);
    resetEvents();
    await el.click({ timeout: 2500 }).catch(() => {});
    await waitSettled(300);
    testedControls++;
    const err = collectIssueText();
    if (err) {
      failures.push({ page: pageName, control: `Tab[${label}]`, error: err });
    }
    const crash = await page.locator("main.wos-main").innerText().then((x) => x.includes("页面未能打开")).catch(() => false);
    if (crash) {
      failures.push({ page: pageName, control: `Tab[${label}]`, error: "PageBoundary crash (页面未能打开)" });
    }
    await closeOverlays();
  }

  // 2. Discover distinct safe VISIBLE buttons inside main.wos-main (only active tab, never hidden TabActivity)
  const seenBtnLabels = new Set();
  const btns = page.locator("main.wos-main button:not([disabled]):visible");
  const btnCount = Math.min(await btns.count(), 60);
  const candidateLabels = [];

  for (let b = 0; b < btnCount; b++) {
    const el = btns.nth(b);
    if (!(await el.isVisible().catch(() => false))) continue;
    const rawLabel = ((await el.innerText().catch(() => "")) || "").trim().replace(/\s+/g, " ");
    const aria = ((await el.getAttribute("aria-label").catch(() => "")) || "").trim();
    const label = (rawLabel || aria).slice(0, 40);
    if (!label) continue;
    if (seenBtnLabels.has(label)) continue;
    if (DESTRUCTIVE_RE.test(label)) continue;
    if (!SAFE_CLICK_RE.test(label)) continue;
    seenBtnLabels.add(label);
    candidateLabels.push(label);
    if (candidateLabels.length >= 12) break;
  }

  for (const label of candidateLabels) {
    // Re-locate VISIBLE button by text to avoid stale handles or hidden cached tabs
    const target = page
      .locator("main.wos-main button:not([disabled]):visible")
      .filter({ hasText: label })
      .first();
    if (!(await target.isVisible().catch(() => false))) continue;

    resetEvents();
    await target.click({ timeout: 3000 }).catch(() => {});
    await waitSettled(350);
    testedControls++;

    const err = collectIssueText();
    if (err) {
      failures.push({ page: pageName, control: `Button[${label}]`, error: err });
    }
    const crash = await page.locator("main.wos-main").innerText().then((x) => x.includes("页面未能打开")).catch(() => false);
    if (crash) {
      failures.push({ page: pageName, control: `Button[${label}]`, error: "PageBoundary crash (页面未能打开)" });
    }

    // Exercise any modal/drawer that opened, then close it
    testedControls += await exerciseOpenOverlay(pageName, `Button[${label}]`, failures);

    // If clicking a navigation shortcut button moved us to another route, navigate back cleanly
    if (page.url() !== startUrl) {
      await page.goto(startUrl, { waitUntil: "domcontentloaded", timeout: 20000 }).catch(() => {});
      await waitSettled(300);
    }
  }

  return testedControls;
}

const pageStats = [];
const failures = [];

try {
  console.log(`Opening ${BASE_URL}/ for button-by-button QA audit...`);
  await page.goto(`${BASE_URL}/`, { waitUntil: "domcontentloaded", timeout: 45000 });
  await page.waitForSelector("#studio-username, nav.wos-l1-nav", { timeout: 45000 });

  if (await page.locator("#studio-username").isVisible()) {
    await page.fill("#studio-username", USERNAME);
    await page.fill("#studio-password", PASSWORD);
    await page.click('button.enter-button[type="submit"]');
    await page.waitForSelector("nav.wos-l1-nav", { timeout: 30000 });
    console.log("Login succeeded.");
  }

  // Test Topbar controls (Command Palette & Import Tasks Drawer)
  resetEvents();
  const searchBtn = page.locator("header.wos-topbar button.wos-search-trigger", { hasText: "搜索" });
  if (await searchBtn.count()) {
    await searchBtn.first().click();
    await page.waitForTimeout(200);
    const cmdInput = page.locator("input.cmd-input");
    if (await cmdInput.isVisible().catch(() => false)) {
      await cmdInput.fill("采购");
      await page.waitForTimeout(150);
    }
    await closeOverlays();
    const err = collectIssueText();
    if (err) failures.push({ page: "Topbar", control: "搜索 Ctrl K", error: err });
  }

  const l1Count = await page.locator("nav.wos-l1-nav button.wos-l1-item").count();
  console.log(`Discovered ${l1Count} Level-1 domains.`);

  for (let i = 0; i < l1Count; i++) {
    const l1Btn = page.locator("nav.wos-l1-nav button.wos-l1-item").nth(i);
    const l1Label = ((await l1Btn.innerText()) || "").trim();
    const l1Domain = (await l1Btn.getAttribute("data-domain")) || "";

    await l1Btn.click();
    await page.waitForFunction(
      (domain) =>
        document.querySelector(".wos-shell")?.dataset.domain === domain &&
        document.querySelector("nav.wos-l1-nav [aria-current=page]")?.dataset.domain === domain,
      l1Domain,
      { timeout: 15000 },
    );
    await waitSettled(350);

    if (l1Domain === "yct") {
      const expandBtn = page.locator("nav.yct-menu .yct-menu-tools button", { hasText: "展开" });
      if (await expandBtn.count()) {
        await expandBtn.first().click();
        await page.waitForTimeout(150);
      }
      const l2Count = await page.locator("nav.yct-menu .yct-links button").count();
      for (let j = 0; j < l2Count; j++) {
        resetEvents();
        const btn = page.locator("nav.yct-menu .yct-links button").nth(j);
        const l2Label = ((await btn.locator(".yct-label").innerText()) || "").trim();
        await btn.click();
        await waitSettled(350);
        const loadErr = collectIssueText();
        if (loadErr) failures.push({ page: `${l1Label} -> ${l2Label}`, control: "PageLoad", error: loadErr });
        const clicked = await auditCurrentPageButtons(l1Label, l2Label, failures);
        const urlNow = page.url().replace(BASE_URL, "");
        pageStats.push({ l1: l1Label, l2: l2Label, url: urlNow, clicked });
        console.log(`[AUDITED] ${l1Label} -> ${l2Label} (${urlNow}) :: ${clicked} controls tested`);
        await closeOverlays();
        await trimOpenTabs();
      }
    } else {
      const collapsedToggles = page.locator('aside.wos-sidebar button.wos-side-section-toggle[aria-expanded="false"]');
      const toggleCount = await collapsedToggles.count();
      for (let t = 0; t < toggleCount; t++) {
        await collapsedToggles.first().click();
        await page.waitForTimeout(100);
      }
      const l2Count = await page.locator("aside.wos-sidebar button.wos-l2-item").count();
      for (let j = 0; j < l2Count; j++) {
        resetEvents();
        const cToggles = page.locator('aside.wos-sidebar button.wos-side-section-toggle[aria-expanded="false"]');
        const cCount = await cToggles.count();
        for (let t = 0; t < cCount; t++) {
          await cToggles.first().click();
          await page.waitForTimeout(80);
        }
        const btn = page.locator("aside.wos-sidebar button.wos-l2-item").nth(j);
        const l2Label = ((await btn.innerText()) || "").trim();
        await btn.click();
        await waitSettled(350);
        const loadErr = collectIssueText();
        if (loadErr) failures.push({ page: `${l1Label} -> ${l2Label}`, control: "PageLoad", error: loadErr });
        const clicked = await auditCurrentPageButtons(l1Label, l2Label, failures);
        const urlNow = page.url().replace(BASE_URL, "");
        pageStats.push({ l1: l1Label, l2: l2Label, url: urlNow, clicked });
        console.log(`[AUDITED] ${l1Label} -> ${l2Label} (${urlNow}) :: ${clicked} controls tested`);
        await closeOverlays();
        await trimOpenTabs();
      }
    }
  }

  const totalControls = pageStats.reduce((sum, x) => sum + x.clicked, 0);
  console.log(`\n=== BUTTON AUDIT SUMMARY: ${pageStats.length} pages, ${totalControls} controls clicked, ${failures.length} failures ===`);
  for (const f of failures) {
    console.log(`[FAIL] ${f.page} :: ${f.control} => ${f.error}`);
  }

  if (process.env.GITHUB_STEP_SUMMARY) {
    const lines = [
      `## WORK-OS Live Button-by-Button E2E Audit (${BASE_URL})`,
      `- **Pages Audited**: ${pageStats.length}`,
      `- **Interactive Controls Clicked**: ${totalControls}`,
      `- **Failures Found**: ${failures.length}`,
      "",
    ];
    if (failures.length > 0) {
      lines.push("| 页面 | 控件/按钮 | 错误详情 |", "| --- | --- | --- |");
      for (const f of failures) {
        lines.push(`| ${f.page} | ${f.control} | ${f.error.replace(/\|/g, "/")} |`);
      }
    } else {
      lines.push("All audited pages and buttons passed with 0 JS errors and 0 API 404/405/422/5xx errors.");
    }
    fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, "\n" + lines.join("\n") + "\n");
  }

  if (failures.length > 0) {
    process.exitCode = 1;
  }
} finally {
  await browser.close();
}
