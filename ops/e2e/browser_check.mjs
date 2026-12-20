/**
 * 真瀏覽器檢查 —— 用 Chromium 打開線上真的在跑的那個 index.html,看 jsdom 看不到的東西。
 *
 * 為什麼要有這一支(2026-12-19)
 * ------------------------------
 * 其他橋接器都跑在 jsdom 裡。jsdom 沒有版面引擎:量不到 `scrollWidth > clientWidth`,
 * 算不出實際顏色對比,也不畫 Canvas。2026-12 優化專案裡兩個真 bug 都活在這條縫:
 * `#chartreadout` 在 375px 被裁掉 15px(jsdom 全綠),以及一段要人手動注入 axe
 * 才抓得到的缺 `<main>` 地標。這一支把那兩種人工檢查變成每次 push 都跑。
 *
 * 檢查什麼(五種寬度各一次:手機 375、電腦版斷點邊界 1100、桌機 1280、寬桌機 1440、大螢幕 1920)
 *   1. 頁面真的畫出資料:大數字是百分比、體制面板顯示、週線圖進入「週線模式」
 *      (#chartbar 與 #chartreadout 都 .on、讀數有字、#chartmode 是空的)、沒有錯誤列
 *   2. 沒有水平溢出:整頁與 #chartreadout 的 scrollWidth <= clientWidth
 *   3. axe-core:WCAG 2A / 2AA / 2.1AA + best-practice 零違規(<details> 全展開後掃)
 *   4. 沒有未捕捉的頁面例外、沒有 console.error
 *
 * ⚠ 第 1 條不能只看 #chartpanel 可不可見 —— 它永遠可見。週線資料壞掉時頁面會退回
 *   月頻檢視(fallbackMonthlyChart),#chartreadout 被收起來,溢出檢查也跟著變成
 *   `0 > 0` 恆過。第一版就是這樣寫的,Antigravity 審查時把 weekly_chart.json 改成 {}
 *   照樣全綠才被抓到。判準要對準「週線圖畫出來了」這個宣稱,不是對準容器。
 *
 * 完全離線:所有對外請求都被攔下。ops-data 那幾個檔案(以完整路徑比對)改由
 * make_data.py 從 tests/fixtures/ 產生的資料回應,其他一律中止。時間凍結在 now.txt。
 *
 * 守衛自己也要會紅:`--self-test` 故意弄壞六種東西 —— 低對比、整頁溢出、
 * #chartreadout 溢出、console.error、頁面例外、週線資料壞掉 —— 每一種都**必須被抓到**。
 * CI 兩種模式都跑。一條從來不會紅的檢查是裝飾。
 *
 * 用法:node ops/e2e/browser_check.mjs <make_data.py 的輸出資料夾> [--self-test]
 */
import { createServer } from "node:http";
import { readFileSync, existsSync } from "node:fs";
import { extname, join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { chromium } from "playwright";

const require = createRequire(import.meta.url);
const AXE_SRC = readFileSync(require.resolve("axe-core/axe.min.js"), "utf-8");

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const [dataDir, flag] = process.argv.slice(2);
const SELF_TEST = flag === "--self-test";
if (!dataDir || !existsSync(join(dataDir, "now.txt"))) {
  console.error("用法: node ops/e2e/browser_check.mjs <資料夾> [--self-test]");
  process.exit(2);
}
const NOW = readFileSync(join(dataDir, "now.txt"), "utf-8").trim();

// ops-data 上的完整路徑 → 本機資料夾裡的檔名。用完整路徑比對,不是只比檔名 ——
// 只比檔名的話 index.html 把路徑寫錯(例如 pwa/ 漏掉)這裡照樣回 200,檢查就看不到。
const OPS_DATA = "https://raw.githubusercontent.com/marschannewtag-spec/mars-robot/ops-data/";
const SERVED = new Map([
  ["ops/data/pwa/sp_monthly.json", "sp_monthly.json"],
  ["ops/data/pwa/vix_daily.csv", "vix_daily.csv"],
  ["ops/data/pwa/weekly_chart.json", "weekly_chart.json"],
  ["ops/data/signals.json", "signals.json"],
  ["ops/data/heartbeat.txt", "heartbeat.txt"],
  ["ops/data/manifest.json", "manifest.json"],
]);
// 唯一刻意回 404 的檔:盤中報價在凍結的快照裡不存在,頁面本來就要能處理「檔案不存在」。
const EXPECTED_404 = "ops/data/pwa/vix_today.json";

const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript",
  ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml",
  ".webmanifest": "application/manifest+json", ".ico": "image/x-icon" };

function serveRepo() {
  const srv = createServer((req, res) => {
    const path = decodeURIComponent(new URL(req.url, "http://x").pathname);
    const file = join(REPO, path === "/" ? "index.html" : path);
    if (!file.startsWith(REPO) || !existsSync(file)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { "content-type": TYPES[extname(file)] || "application/octet-stream" });
    res.end(readFileSync(file));
  });
  return new Promise(ok => srv.listen(0, "127.0.0.1", () => ok(srv)));
}

const opsPath = url => url.startsWith(OPS_DATA) ? url.slice(OPS_DATA.length).split("?")[0] : null;

// breakage:self-test 用。"page" = 頁面上故意塞壞東西;"weekly" = 週線資料回壞掉的 JSON。
async function checkWidth(browser, base, width, height, breakage = null) {
  const problems = [];
  // Service Worker 擋掉:它的快取行為由 test_sw.py 管,在這裡只會讓第二種寬度吃到第一次的快取
  const ctx = await browser.newContext({ viewport: { width, height }, serviceWorkers: "block" });
  const page = await ctx.newPage();
  await page.clock.setFixedTime(new Date(NOW));
  page.on("pageerror", e => problems.push(`頁面例外:${e.message}`));
  page.on("console", m => {
    if (m.type() !== "error") return;
    const at = m.location().url || "";
    if (opsPath(at) === EXPECTED_404) return;        // 只豁免這一個網址
    problems.push(`console.error:${m.text()}${at ? `(${at})` : ""}`);
  });

  await page.route("**/*", route => {
    const url = route.request().url();
    if (url.startsWith(base)) return route.continue();
    const p = opsPath(url);
    if (p !== null) {
      const headers = { "access-control-allow-origin": "*" };
      if (SERVED.has(p)) {
        const body = breakage === "weekly" && p.endsWith("weekly_chart.json")
          ? "{}" : readFileSync(join(dataDir, SERVED.get(p)));
        return route.fulfill({ status: 200, body, headers });
      }
      return route.fulfill({ status: 404, body: "", headers });
    }
    return route.abort();            // 其他一律不出網:L2 必須離線
  });

  await page.goto(base, { waitUntil: "load" });
  try {
    await page.waitForFunction(() => /\d+%/.test(document.getElementById("bigpct")?.textContent || ""),
      null, { timeout: 20000 });
    await page.waitForFunction(() => {
      const $ = id => document.getElementById(id);
      const vis = id => { const el = $(id); return !!el && el.offsetParent !== null; };
      return vis("regimepanel")
        && $("chartbar")?.classList.contains("on") && vis("chartbar")
        && $("chartreadout")?.classList.contains("on") && vis("chartreadout")
        && ($("chartreadout").textContent || "").trim() !== ""
        && ($("chartmode")?.textContent || "").trim() === "";
    }, null, { timeout: 20000 });
  } catch {
    problems.push("資料沒有畫出來(大數字、體制面板或週線圖在 20 秒內沒進入正常狀態)");
  }
  const err = await page.evaluate(() => {
    const el = document.getElementById("err");
    return el && getComputedStyle(el).display !== "none" ? el.textContent.trim() : "";
  });
  if (err) problems.push(`錯誤列出現:${err}`);

  if (breakage === "page") {
    await page.evaluate(() => {
      const m = document.querySelector("main") || document.body;
      const p = document.createElement("p");
      p.textContent = "self-test 低對比"; p.style.color = "#777"; p.style.background = "#888";
      const w = document.createElement("div");
      w.style.width = "3000px"; w.style.height = "4px";
      m.appendChild(p); m.appendChild(w);
      const ro = document.getElementById("chartreadout");
      const s = document.createElement("span");
      // 讀數列 2026-12-20 起是 flex 容器:預設 flex-shrink:1 的子元素會被壓到塞得下,
      // 那就造不出溢出。flex:none 模擬「一片不肯縮的膠片」—— 真實會溢出的就是這種。
      s.style.cssText = "display:inline-block;white-space:nowrap;width:2000px;flex:none";
      s.textContent = "self-test 讀數溢出";
      ro.appendChild(s);
      console.error("self-test console.error");
    });
    // 用 script 標籤丟一個真的未捕捉例外。setTimeout 版在凍結時鐘下不一定會跑 ——
    // 第一版就是那樣寫的,self-test 自己抓到這條沒被觸發。
    await page.addScriptTag({ content: 'throw new Error("self-test 頁面例外");' }).catch(() => {});
    await page.waitForTimeout(200);
  }

  // 收起來的內容 axe 掃不到,全部展開再掃
  await page.evaluate(() => document.querySelectorAll("details").forEach(d => { d.open = true; }));

  const overflow = await page.evaluate(() => {
    const out = [];
    const de = document.documentElement;
    if (de.scrollWidth > de.clientWidth) out.push(`整頁 scrollWidth ${de.scrollWidth} > ${de.clientWidth}`);
    const ro = document.getElementById("chartreadout");
    if (ro && ro.scrollWidth > ro.clientWidth) out.push(`#chartreadout ${ro.scrollWidth} > ${ro.clientWidth}`);
    return out;
  });
  overflow.forEach(o => problems.push(`水平溢出:${o}`));

  await page.addScriptTag({ content: AXE_SRC });
  const axe = await page.evaluate(async () => {
    const r = await window.axe.run(document, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21aa", "best-practice"] } });
    return r.violations.map(v => `${v.id}(${v.nodes.length} 處):${v.help}`);
  });
  axe.forEach(v => problems.push(`axe:${v}`));

  await ctx.close();
  return problems;
}

// self-test:每一種故意弄壞的東西,和它必須留下的問題字首
const SELF_TEST_CASES = [
  ["page", ["axe:color-contrast", "水平溢出:整頁", "水平溢出:#chartreadout",
            "console.error:self-test", "頁面例外:self-test"]],
  ["weekly", ["資料沒有畫出來"]],
];

const srv = await serveRepo();
const base = `http://127.0.0.1:${srv.address().port}/`;
// 本機沒下載 Playwright 自帶的 Chromium 時可設 PW_CHANNEL=chrome 改用已安裝的 Chrome;CI 用自帶的。
const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
let failed = false;
try {
  for (const [w, h] of [[375, 812], [1100, 800], [1280, 900], [1440, 900], [1920, 1080]]) {
    if (SELF_TEST) {
      for (const [breakage, expect] of SELF_TEST_CASES) {
        const problems = await checkWidth(browser, base, w, h, breakage);
        const missed = expect.filter(k => !problems.some(p => p.startsWith(k)));
        if (missed.length) {
          failed = true;
          console.log(`✗ ${w}px self-test(${breakage}):故意弄壞的 ${missed.join("、")} 沒被抓到`);
        } else {
          console.log(`✓ ${w}px self-test(${breakage}):故意弄壞的 ${expect.length} 處都被抓到`);
        }
      }
    } else {
      const problems = await checkWidth(browser, base, w, h);
      if (problems.length) {
        failed = true;
        console.log(`✗ ${w}px:\n  ` + problems.join("\n  "));
      } else {
        console.log(`✓ ${w}px:週線圖畫出、無水平溢出、axe 0 違規、無頁面錯誤`);
      }
    }
  }
} finally {
  await browser.close();
  srv.close();
}
process.exit(failed ? 1 : 0);
