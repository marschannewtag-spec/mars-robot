/**
 * 「使用者設定的 S&P 來源 vs 本專案鏡像」對帳的橋接器(2026-12-18)。
 *
 * 在 jsdom 裡跑線上真的那支 `load()`,先在 localStorage 放一個 Worker 網址
 * (就像使用者在設定頁填過那樣),用假的 fetch 分別控制 Worker 與鏡像回什麼,
 * 再把 `#srcnote`、上方水位、趨勢腿、快取與離線重畫一起吐出來。
 *
 * 為什麼走 load() 而不是只測 crossCheckSP():宣稱是「使用者看得到兩個來源
 * 對不上」。純函式算對了、但沒被呼叫、沒送到畫面、或離線時回不來,
 * 使用者一樣什麼都看不到。
 *
 * 用法:
 *   node tests/srccheck_bridge.mjs <index.html> <scenario>
 * 情境:no_worker | agree | differ | mirror_dead | worker_dead | twelvedata
 * 輸出 stdout 的 JSON。
 */
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const [htmlPath, scenario] = process.argv.slice(2);
if (!htmlPath || !scenario) {
  console.error("用法: node srccheck_bridge.mjs <index.html> <scenario>");
  process.exit(2);
}

const WORKER = "https://worker.example/sp";
const API_KEY = "test-td-key";

// ---- 假資料 ---------------------------------------------------------------
// 40 個月到 2026-10。前面全是 1000,只有最後一個月不同 ——
// 趨勢腿只看最後一個月對 MA12 的乖離,這樣每個情境的水位可以手算:
//   最後一月 958 → MA12 996.5  → 乖離 -3.86% → 60%
//   最後一月 986 → MA12 998.83 → 乖離 -1.28% → 30%
const MONTHS = 40;
function isoMonths(n) {
  const out = [];
  for (let i = n - 1; i >= 0; i--) out.push(new Date(Date.UTC(2026, 9 - i, 15)));
  return out;
}
function yahooShape(last) {
  const ds = isoMonths(MONTHS);
  return { chart: { error: null, result: [{
    timestamp: ds.map((d) => Math.floor(d.getTime() / 1000)),
    indicators: { quote: [{ close: ds.map((_, i) => (i === MONTHS - 1 ? last : 1000)) }] },
  }] } };
}
function twelveDataShape(last) {
  const ds = isoMonths(MONTHS);
  return {
    status: "ok",
    values: ds.map((d, i) => ({
      datetime: d.toISOString().slice(0, 10),
      close: String(i === MONTHS - 1 ? last : 1000),
    })).reverse(),
  };
}
// VIX 平靜(收盤 12、月內高 12)→ VIX 腿 0%,上方水位就等於趨勢腿,好判讀。
function vixCsv() {
  const rows = ["DATE,HIGH,CLOSE"];
  for (const d of isoMonths(MONTHS)) {
    const ym = d.toISOString().slice(0, 7);
    for (const day of ["05", "15", "25"]) rows.push(`${ym}-${day},12.00,12.00`);
  }
  return rows.join("\n") + "\n";
}

const SCENARIOS = {
  //            有沒有設 Worker   Worker 回什麼   鏡像回什麼
  no_worker:   { worker: false, w: null, m: 958 },
  agree:       { worker: true,  w: 958,  m: 958 },
  differ:      { worker: true,  w: 986,  m: 958 },
  mirror_dead: { worker: true,  w: 986,  m: null },
  // Worker 掛了 → fetchSP 自己退到鏡像。那時畫面用的就是鏡像,沒有東西要對帳。
  worker_dead: { worker: true,  w: null, m: 958 },
  // 沒設 Worker、設了 TwelveData key → user:true 同樣要觸發與鏡像的對帳。
  twelvedata:  { worker: false, key: true, w: null, td: 986, m: 958 },
};
const sc = SCENARIOS[scenario];
if (!sc) {
  console.error(`未知情境 ${scenario};可用:${Object.keys(SCENARIOS).join(", ")}`);
  process.exit(4);
}

function ok(body, json = true) {
  return Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve(json ? body : JSON.parse(body)),
    text: () => Promise.resolve(json ? JSON.stringify(body) : body),
  });
}
function dead(status = 404) {
  return Promise.resolve({
    ok: false, status,
    json: () => Promise.reject(new TypeError("dead")),
    text: () => Promise.resolve("dead"),
  });
}
let mirrorCalls = 0;
function fakeFetch(url) {
  const u = String(url);
  if (u === WORKER) return sc.w === null ? dead(500) : ok(yahooShape(sc.w));
  if (u.startsWith("https://api.twelvedata.com/")) {
    return sc.td === null || sc.td === undefined ? dead(500) : ok(twelveDataShape(sc.td));
  }
  if (u.includes("/pwa/sp_monthly.json")) {
    mirrorCalls++;
    return sc.m === null ? dead() : ok(yahooShape(sc.m));
  }
  if (u.includes("/pwa/vix_daily.csv")) return ok(vixCsv(), false);
  return dead();
}

const dom = new JSDOM(readFileSync(htmlPath, "utf8"), {
  runScripts: "dangerously",
  pretendToBeVisual: true,
  url: "http://localhost/",
  beforeParse(window) {
    window.fetch = (u, o) => fakeFetch(u, o);
    window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
    Object.defineProperty(window.navigator, "serviceWorker", {
      value: { register: () => Promise.reject(new Error("bridge: SW 已停用")) },
      configurable: true,
    });
    window.localStorage.clear();
    if (sc.worker) window.localStorage.setItem("cwgauge_worker", WORKER);
    if (sc.key) window.localStorage.setItem("cwgauge_apikey", API_KEY);
  },
});

const w = dom.window;
for (const fn of ["load", "paintFromCache"]) {
  if (typeof w[fn] !== "function") {
    console.error(`index.html 缺少 ${fn}(或已不是 function 宣告)`);
    process.exit(3);
  }
}

const note = () => {
  const e = w.document.getElementById("srcnote");
  return e ? { on: e.classList.contains("on"), text: e.textContent.trim() } : null;
};
const txt = (id) => {
  const e = w.document.getElementById(id);
  return e ? e.textContent.trim() : null;
};

// 頁面一載入就會自己跑一次 load();等它跑完再數,免得兩次交錯。
await new Promise((r) => setTimeout(r, 50));
mirrorCalls = 0;
let parseCsvCalls = 0;
const origParseCSV = w.parseCSV;
w.parseCSV = function (...args) {
  parseCsvCalls++;
  return origParseCSV.apply(this, args);
};
await w.load(true);
w.parseCSV = origParseCSV;
const online = { note: note(), bigpct: txt("bigpct"), momcash: txt("momcash"), src: txt("sfreshd") };

let cache = null;
for (let i = 0; i < w.localStorage.length; i++) {
  try {
    const o = JSON.parse(w.localStorage.getItem(w.localStorage.key(i)));
    if (o && typeof o.vt === "string") { cache = o; break; }
  } catch (e) { /* 不是我們要的那一筆 */ }
}

let offline = null;
if (cache) {
  const e = w.document.getElementById("srcnote");
  e.classList.remove("on"); e.innerHTML = "";
  offline = { painted: w.paintFromCache(cache), note: note() };
}

process.stdout.write(JSON.stringify({
  scenario,
  online,
  mirrorCalls,
  parseCsvCalls,
  cacheSrcCheck: cache ? (cache.srcCheck === undefined ? "<缺鍵>" : cache.srcCheck) : "<沒有快取>",
  offline,
}));
