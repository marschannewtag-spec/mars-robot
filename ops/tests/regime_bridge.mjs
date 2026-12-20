/**
 * 體制面板橋接器 —— 餵一份 signals.json 給【線上真的在跑的那支
 * `renderRegime()`】,把畫面吐回來。
 *
 * 為什麼不用 grep:「已觸發的那條有沒有把門檻露在外面」是一個**畫面**問題。
 * 原始碼比對會在任何一次模板改寫後失效卻仍然通過 —— 和 sw.js 那次同一個理由。
 *
 * 用法:
 *   node tests/regime_bridge.mjs <index.html> <signals.json>
 *   node tests/regime_bridge.mjs <index.html> --fetch-mode <offline|http_404|http_500|bad_json|render_throw>
 * 輸出:stdout 的 JSON
 */
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const [htmlPath, arg2, arg3] = process.argv.slice(2);
if (!htmlPath || !arg2) {
  console.error("用法: node regime_bridge.mjs <index.html> <signals.json | --fetch-mode MODE>");
  process.exit(2);
}

if (arg2 === "--fetch-mode") {
  const mode = arg3;
  if (!mode) {
    console.error("缺少 --fetch-mode 參數");
    process.exit(2);
  }
  let unhandledRejections = 0;
  process.on("unhandledRejection", () => { unhandledRejections++; });

  const consoleErrors = [];
  // 最小可用核心資料,讓 load() 正常完成、不點亮 #err,確保下面量到的是 checkRegime() 自己的行為
  const months = [];
  for (let i = 39; i >= 0; i--) months.push(new Date(Date.UTC(2026, 7 - i, 15)));
  const spBody = {
    chart: {
      error: null,
      result: [{
        timestamp: months.map((d) => Math.floor(d.getTime() / 1000)),
        indicators: { quote: [{ close: months.map((_, i) => 4000 + i * 50) }] },
      }],
    },
  };
  const vixLines = ["DATE,HIGH,CLOSE"];
  for (const d of months) {
    const ym = d.toISOString().slice(0, 7);
    for (const day of ["05", "15", "25"]) vixLines.push(`${ym}-${day},18.00,17.00`);
  }
  const vixCsv = vixLines.join("\n") + "\n";

  const okJson = (obj) => Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve(obj),
    text: () => Promise.resolve(JSON.stringify(obj)),
  });
  const okText = (txt) => Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve().then(() => JSON.parse(txt)),
    text: () => Promise.resolve(txt),
  });
  const errStatus = (status) => Promise.resolve({
    ok: false, status,
    json: () => Promise.reject(new Error(`HTTP ${status}`)),
    text: () => Promise.resolve(`HTTP ${status}`),
  });

  function signalsResponse() {
    switch (mode) {
      case "offline":
        return Promise.reject(new TypeError("bridge: offline"));
      case "http_404":
        return errStatus(404);
      case "http_500":
        return errStatus(500);
      case "bad_json":
        return okText("{broken json");
      case "render_throw":
        return okJson({
          schema: 1,
          generated_at: "2026-08-12T00:00:00+00:00",
          dominance: { leader: "美國", scores: { "美國": null }, margin: 1.0, window: "2y" },
          warning: {
            n_triggered: 0, n_usable: 1, band: "無",
            flags: [{
              key: "greed", label: "情緒", triggered: false, detail: "50",
              rule: ">=75", source: "CNN", ok: true, why: "test",
            }],
          },
        });
      default:
        console.error(`未知 fetch-mode:${mode}`);
        process.exit(4);
    }
  }

  const dom = new JSDOM(readFileSync(htmlPath, "utf8"), {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "http://localhost/",
    beforeParse(window) {
      window.console.error = (...a) => { consoleErrors.push(a.map(String).join(" ")); };
      window.fetch = (url) => {
        const u = String(url);
        if (u.includes("signals.json")) return signalsResponse();
        if (u.includes("/pwa/sp_monthly.json")) return okJson(spBody);
        if (u.includes("/pwa/vix_daily.csv")) return okText(vixCsv);
        return errStatus(404);
      };
      window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
      Object.defineProperty(window.navigator, "serviceWorker", {
        value: { register: () => Promise.reject(new Error("bridge: SW 已停用")) },
        configurable: true,
      });
    },
  });

  const w = dom.window;
  if (typeof w.checkRegime !== "function") {
    console.error("index.html 沒有 checkRegime");
    process.exit(3);
  }
  await new Promise((r) => setTimeout(r, 60));
  w.checkRegime(true);
  await new Promise((r) => setTimeout(r, 60));

  const el = (id) => w.document.getElementById(id);
  process.stdout.write(JSON.stringify({
    panel_on: el("regimepanel").classList.contains("on"),
    err_display: el("err").style.display,
    err_text: el("err").textContent.trim(),
    opsnote_on: el("opsnote").classList.contains("on"),
    console_errors: consoleErrors,
    unhandled_rejections: unhandledRejections,
  }));
  process.exit(0);
}

const signalsPath = arg2;
const dom = new JSDOM(readFileSync(htmlPath, "utf8"), {
  runScripts: "dangerously",
  pretendToBeVisual: true,
  url: "http://localhost/",
  beforeParse(window) {
    window.fetch = () => Promise.reject(new TypeError("bridge: 網路已停用"));
    window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
    Object.defineProperty(window.navigator, "serviceWorker", {
      value: { register: () => Promise.reject(new Error("bridge: SW 已停用")) },
      configurable: true,
    });
    // 可選:REGIME_WIDTH 模擬視窗寬度(寬螢幕時未觸發群組預設展開)。
    if (process.env.REGIME_WIDTH) {
      Object.defineProperty(window, "innerWidth", { value: Number(process.env.REGIME_WIDTH), configurable: true });
    }
  },
});

const w = dom.window;
if (typeof w.renderRegime !== "function") {
  console.error("index.html 沒有 renderRegime —— 這個橋接器的前提不成立了");
  process.exit(3);
}

w.renderRegime(JSON.parse(readFileSync(signalsPath, "utf8")));

const el = (id) => w.document.getElementById(id);
process.stdout.write(JSON.stringify({
  panel_on: el("regimepanel").classList.contains("on"),
  flaglist_html: el("flaglist").innerHTML,
  flaglist_text: el("flaglist").textContent,
  warnband_text: el("warnband").textContent,
  warnband_html: el("warnband").innerHTML,
  warnband_children: el("warnband").children.length,
  note: el("regimenote").textContent,
  // 對照組:renderRegime 不得動到這一行(它由核心寫)
  mainstate: el("mainstate").textContent,
}));
