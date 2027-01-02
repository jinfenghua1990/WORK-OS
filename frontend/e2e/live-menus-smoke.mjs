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

const results = [];
const api500s = [];
const pageErrors = [];

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: { width: 1600, height: 960 } });
const page = await context.newPage();

page.on("pageerror", (err) => {
  pageErrors.push(err.message || String(err));
});
page.on("response", (resp) => {
  const url = resp.url();
  if (url.includes("/api/") && resp.status() >= 500) {
    api500s.push(`${resp.status()} ${resp.request().method()} ${url.replace(BASE_URL, "")}`);
  }
});

async function dismissAnyOpenModal() {
  for (let attempt = 0; attempt < 3; attempt++) {
    const visibleWrap = page.locator(".ant-modal-wrap:visible");
    if (!(await visibleWrap.count())) break;
    const closeBtn = page.locator(".ant-modal-wrap:visible .ant-modal-close");
    if (await closeBtn.count()) {
      await closeBtn.first().click({ force: true }).catch(() => {});
    } else {
      const cancelBtn = page.locator(".ant-modal-wrap:visible button", { hasText: /取消|关闭|返回/ });
      if (await cancelBtn.count()) {
        await cancelBtn.first().click({ force: true }).catch(() => {});
      } else {
        await page.keyboard.press("Escape").catch(() => {});
      }
    }
    await page.waitForTimeout(250);
  }
}

async function waitPageSettled() {
  try {
    await page.waitForFunction(
      () => !document.body.innerText.includes("正在加载页面…"),
      undefined, { timeout: 15000 }
    );
  } catch {
    // proceed to inspect content
  }
  await page.waitForTimeout(350);
}

try {
  console.log(`Opening ${BASE_URL}/ ...`);
  await page.goto(`${BASE_URL}/`, { waitUntil: "domcontentloaded", timeout: 45000 });

  // Wait for either login form or authenticated topbar (cold start safe)
  await page.waitForSelector("#studio-username, nav.wos-l1-nav", { timeout: 45000 });

  if (await page.locator("#studio-username").isVisible()) {
    console.log("Login screen detected; signing in with WORKOS_E2E credentials...");
    await page.fill("#studio-username", USERNAME);
    await page.fill("#studio-password", PASSWORD);
    await page.click('button.enter-button[type="submit"]');
    await page.waitForSelector("nav.wos-l1-nav", { timeout: 30000 });
    console.log("Login succeeded! Level-1 navigation bar is visible.");
  }

  const l1Count = await page.locator("nav.wos-l1-nav button.wos-l1-item").count();
  console.log(`Discovered ${l1Count} Level-1 menu items.`);

  for (let i = 0; i < l1Count; i++) {
    const l1Btn = page.locator("nav.wos-l1-nav button.wos-l1-item").nth(i);
    const l1Label = ((await l1Btn.innerText()) || "").trim();
    const l1Domain = (await l1Btn.getAttribute("data-domain")) || "";

    await l1Btn.click();
    // A lazy route can keep the previous sidebar visible during a transition.
    // Never enumerate that sidebar under the next domain.
    await page.waitForFunction(
      (domain) => document.querySelector(".wos-shell")?.dataset.domain === domain
        && document.querySelector("nav.wos-l1-nav [aria-current=page]")?.dataset.domain === domain,
      l1Domain, { timeout: 15000 }
    ).catch(async (error) => {
      const actual = await page.locator(".wos-shell").getAttribute("data-domain");
      throw new Error(`Expected ${l1Domain}, got ${actual} at ${page.url()}`, { cause: error });
    });
    await waitPageSettled();

    if (l1Domain === "yct") {
      // Expand all YCT groups first
      const expandBtn = page.locator("nav.yct-menu .yct-menu-tools button", { hasText: "展开" });
      if (await expandBtn.count()) {
        await expandBtn.first().click();
        await page.waitForTimeout(150);
      }
      const yctBtns = page.locator("nav.yct-menu .yct-links button");
      const l2Count = await yctBtns.count();
      for (let j = 0; j < l2Count; j++) {
        api500s.length = 0;
        pageErrors.length = 0;
        const btn = page.locator("nav.yct-menu .yct-links button").nth(j);
        const l2Label = ((await btn.locator(".yct-label").innerText()) || "").trim();
        const isDisabled = await btn.isDisabled();
        let ok = true;
        let note = "OK";
        if (isDisabled) {
          ok = false;
          note = "Button is disabled";
        } else {
          await dismissAnyOpenModal();
          await btn.click();
          await waitPageSettled();
          const shellDomain = await page.locator(".wos-shell").getAttribute("data-domain");
          const mainText = ((await page.locator("main.wos-main").innerText()) || "").trim();
          if (mainText.includes("页面未能打开")) {
            ok = false;
            note = "PageBoundary crash (页面未能打开)";
          } else if (!mainText) {
            ok = false;
            note = "Blank main workspace";
          } else if (shellDomain !== l1Domain) {
            ok = false;
            note = `Jumped out of L1 '${l1Domain}' to '${shellDomain}'`;
          } else if (pageErrors.length > 0) {
            ok = false;
            note = `JS error: ${pageErrors[0]}`;
          } else if (api500s.length > 0) {
            ok = false;
            note = `API 500: ${api500s[0]}`;
          }

          // Extra check inside 财务对账 -> 银行对账
          if (ok && l2Label === "财务对账") {
            const bankSubBtn = page.locator("main.wos-main button", { hasText: "银行对账" });
            if (await bankSubBtn.count()) {
              await bankSubBtn.first().click();
              await waitPageSettled();
              const subDom = await page.locator(".wos-shell").getAttribute("data-domain");
              if (subDom !== "yct") {
                ok = false;
                note = `Clicking 银行对账 inside 财务对账 jumped L1 to '${subDom}'`;
              }
            }
          }
        }
        const urlNow = page.url().replace(BASE_URL, "");
        console.log(`[${ok ? "PASS" : "FAIL"}] ${l1Label} -> ${l2Label} (${urlNow}) :: ${note}`);
        results.push({ l1: l1Label, l2: l2Label, url: urlNow, ok, note });
        await dismissAnyOpenModal();
      }
    } else {
      // Expand any collapsed collapsible sections
      const collapsedToggles = page.locator('aside.wos-sidebar button.wos-side-section-toggle[aria-expanded="false"]');
      const toggleCount = await collapsedToggles.count();
      for (let t = 0; t < toggleCount; t++) {
        await collapsedToggles.first().click();
        await page.waitForTimeout(100);
      }
      const l2Btns = page.locator("aside.wos-sidebar button.wos-l2-item");
      const l2Count = await l2Btns.count();
      for (let j = 0; j < l2Count; j++) {
        api500s.length = 0;
        pageErrors.length = 0;
        // Re-ensure collapsed sections open in case navigation modified state
        const cToggles = page.locator('aside.wos-sidebar button.wos-side-section-toggle[aria-expanded="false"]');
        const cCount = await cToggles.count();
        for (let t = 0; t < cCount; t++) {
          await cToggles.first().click();
          await page.waitForTimeout(80);
        }
        const btn = page.locator("aside.wos-sidebar button.wos-l2-item").nth(j);
        const l2Label = ((await btn.innerText()) || "").trim();
        const isDisabled = await btn.isDisabled();
        let ok = true;
        let note = "OK";
        if (isDisabled) {
          ok = false;
          note = "Button is disabled";
        } else {
          await dismissAnyOpenModal();
          await btn.click();
          await waitPageSettled();
          const shellDomain = await page.locator(".wos-shell").getAttribute("data-domain");
          const mainText = ((await page.locator("main.wos-main").innerText()) || "").trim();
          if (mainText.includes("页面未能打开")) {
            ok = false;
            note = "PageBoundary crash (页面未能打开)";
          } else if (!mainText) {
            ok = false;
            note = "Blank main workspace";
          } else if (shellDomain !== l1Domain) {
            ok = false;
            note = `Jumped out of L1 '${l1Domain}' to '${shellDomain}'`;
          } else if (pageErrors.length > 0) {
            ok = false;
            note = `JS error: ${pageErrors[0]}`;
          } else if (api500s.length > 0) {
            ok = false;
            note = `API 500: ${api500s[0]}`;
          }

          // Extra check inside 发票 -> 开票管理
          if (ok && l1Domain === "tax" && l2Label === "开票管理") {
            try {
              await page.waitForFunction(
                () => (document.querySelector("main.wos-main")?.innerText || "").includes("关联单号："),
                undefined,
                { timeout: 10000 }
              );
            } catch {
              // fall through to explicit failure report below
            }
            const issueText = ((await page.locator("main.wos-main").innerText()) || "").trim();
            const hasContractLabel = issueText.includes("关联单号：");
            const disabledTopSelects = await page.locator("main.wos-main .ant-select-disabled").count();
            if (!hasContractLabel) {
              ok = false;
              note = "关联单号 not visible by default";
            } else if (disabledTopSelects > 0) {
              ok = false;
              note = `Found ${disabledTopSelects} disabled Select dropdown(s) on 开票管理`;
            } else {
              note = "OK (关联单号默认展开 + 特定业务/差额/减按下拉均启用)";
            }
          }
        }
        const urlNow = page.url().replace(BASE_URL, "");
        console.log(`[${ok ? "PASS" : "FAIL"}] ${l1Label} -> ${l2Label} (${urlNow}) :: ${note}`);
        results.push({ l1: l1Label, l2: l2Label, url: urlNow, ok, note });
        await dismissAnyOpenModal();
      }
    }
  }

  const passed = results.filter((r) => r.ok).length;
  const failed = results.filter((r) => !r.ok);
  const summaryLines = [
    `## WORK-OS Live Menu E2E Acceptance (${BASE_URL})`,
    `- **Total Level-2 Menus Clicked**: ${results.length}`,
    `- **Passed**: ${passed}`,
    `- **Failed**: ${failed.length}`,
    "",
    "| 状态 | 一级菜单 | 二级菜单 | 路径 | 结果说明 |",
    "| --- | --- | --- | --- | --- |",
    ...results.map((r) => `| ${r.ok ? "✅" : "❌"} | ${r.l1} | ${r.l2} | \`${r.url}\` | ${r.note} |`),
  ];
  if (process.env.GITHUB_STEP_SUMMARY) {
    fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, summaryLines.join("\n") + "\n");
  }
  console.log(`\n=== SUMMARY: ${passed}/${results.length} PASSED, ${failed.length} FAILED ===`);
  if (failed.length > 0) {
    process.exitCode = 1;
  }
} finally {
  await browser.close();
}
