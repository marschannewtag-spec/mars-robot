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
 * 檢查什麼(兩種寬度各一次:手機 375、桌機 1280)
 *   1. 頁面真的畫出資料:大數字是百分比、體制面板與週線圖都顯示、沒有錯誤列
 *   2. 沒有水平溢出:整頁與 #chartreadout 的 scrollWidth <= clientWidth
 *   3. axe-core:WCAG 2A / 2AA / 2.1AA + best-practice 零違規(<details> 全展開後掃)
 *   4. 沒有未捕捉的頁面例外、沒有 console.error
 *
 * 完全離線:所有對外請求都被攔下。ops-data 那幾個檔案改由 make_data.py
 * 從 tests/fixtures/ 產生的資料回應,其他一律中止。時間凍結在 now.txt。
 *
 * 守衛自己也要會紅:`--self-test` 會在頁面裡故意塞一個低對比元素和一個
 * 溢出元素,這時檢查**必須失敗**。CI 兩種都跑 —— 一條從來不會紅的檢查是裝飾。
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

// ops-data 上 PWA 會讀的檔案 → 本機資料夾裡的檔名。沒列在這裡的 ops-data 檔(例如
// vix_today.json)回 404,和線上「那個檔案不存在」一樣 —— 頁面本來就要能處理。
const OPS_DATA = "https://raw.githubusercontent.com/marschannewtag-spec/mars-robot/ops-data/";
const SERVED = new Set(["sp_monthly.json", "vix_daily.csv", "weekly_chart.json",
  "signals.json", "heartbeat.txt", "manifest.json"]);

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

async function checkWidth(browser, base, width, height) {
  const problems = [];
  // Service Worker 擋掉:它的快取行為由 test_sw.py 管,在這裡只會讓第二種寬度吃到第一次的快取
  const ctx = await browser.newContext({ viewport: { width, height }, serviceWorkers: "block" });
  const page = await ctx.newPage();
  await page.clock.setFixedTime(new Date(NOW));
  page.on("pageerror", e => problems.push(`頁面例外:${e.message}`));
  page.on("console", m => {
    if (m.type() !== "error") return;
    const at = m.location().url || "";
    // 唯一預期中的網路錯誤:沒發布的 ops-data 檔回 404(頁面本來就要能處理「檔案不存在」)。
    // 只豁免那個網址,其他資源載入失敗與所有 JS 的 console.error 照樣算問題。
    if (at.startsWith(OPS_DATA) && !SERVED.has(at.split("?")[0].split("/").pop())) return;
    problems.push(`console.error:${m.text()}${at ? `(${at})` : ""}`);
  });

  await page.route("**/*", route => {
    const url = route.request().url();
    if (url.startsWith(base)) return route.continue();
    if (url.startsWith(OPS_DATA)) {
      const name = url.split("?")[0].split("/").pop();
      if (SERVED.has(name)) {
        return route.fulfill({ status: 200, body: readFileSync(join(dataDir, name)),
          headers: { "access-control-allow-origin": "*" } });
      }
      return route.fulfill({ status: 404, body: "", headers: { "access-control-allow-origin": "*" } });
    }
    return route.abort();            // 其他一律不出網:L2 必須離線
  });

  await page.goto(base, { waitUntil: "load" });
  // 等到大數字變成百分比、週線圖與體制面板都出來
  try {
    await page.waitForFunction(() => /\d+%/.test(document.getElementById("bigpct")?.textContent || ""),
      null, { timeout: 20000 });
    await page.waitForFunction(() => {
      const vis = id => { const el = document.getElementById(id); return el && el.offsetParent !== null; };
      return vis("regimepanel") && vis("chartpanel");
    }, null, { timeout: 20000 });
  } catch {
    problems.push("資料沒有畫出來(大數字、體制面板或週線圖在 20 秒內沒出現)");
  }
  const err = await page.evaluate(() => {
    const el = document.getElementById("err");
    return el && getComputedStyle(el).display !== "none" ? el.textContent.trim() : "";
  });
  if (err) problems.push(`錯誤列出現:${err}`);

  if (SELF_TEST) {
    // 故意弄壞:一個低對比的字、一個比畫面寬的塊。正常的檢查必須抓到兩者。
    await page.evaluate(() => {
      const m = document.querySelector("main") || document.body;
      const p = document.createElement("p");
      p.textContent = "self-test 低對比"; p.style.color = "#777"; p.style.background = "#888";
      const w = document.createElement("div");
      w.style.width = "3000px"; w.style.height = "4px";
      m.appendChild(p); m.appendChild(w);
    });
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

const srv = await serveRepo();
const base = `http://127.0.0.1:${srv.address().port}/`;
// 本機沒下載 Playwright 自帶的 Chromium 時可設 PW_CHANNEL=chrome 改用已安裝的 Chrome;CI 用自帶的。
const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
let failed = false;
try {
  for (const [w, h] of [[375, 812], [1280, 900]]) {
    const problems = await checkWidth(browser, base, w, h);
    if (SELF_TEST) {
      const caught = ["axe:color-contrast", "水平溢出"].filter(k => !problems.some(p => p.startsWith(k)));
      if (caught.length) { failed = true; console.log(`✗ ${w}px self-test:故意弄壞的 ${caught.join("、")} 沒被抓到`); }
      else console.log(`✓ ${w}px self-test:故意弄壞的兩處都被抓到`);
    } else if (problems.length) {
      failed = true;
      console.log(`✗ ${w}px:\n  ` + problems.join("\n  "));
    } else {
      console.log(`✓ ${w}px:資料畫出、無水平溢出、axe 0 違規、無頁面錯誤`);
    }
  }
} finally {
  await browser.close();
  srv.close();
}
process.exit(failed ? 1 : 0);
