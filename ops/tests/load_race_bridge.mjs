/**
 * load(force) 請求序號競態橋接器(B-2)—— 在 jsdom 裡跑線上真的在跑的 `load()`,
 * 驗證慢的舊請求(不論失敗、晚到成功、或在 crossCheckSP 階段過期)不得覆寫新請求的
 * 畫面、localStorage 或提前解除 #refresh.spin。
 *
 * 用法:
 *   node tests/load_race_bridge.mjs <index.html>
 * 輸出 stdout 的 JSON(五個獨立 JSDOM 情境結果)。
 */
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const [htmlPath] = process.argv.slice(2);
if (!htmlPath) {
  console.error("用法: node load_race_bridge.mjs <index.html>");
  process.exit(2);
}
const HTML = readFileSync(htmlPath, "utf8");
const WORKER = "https://worker.example/sp";

// 40 個月到 2026-10:最後一月 958 → 60%、986 → 30%;VIX 平靜 12 → 0%
const MONTHS = 40;
function isoMonths(n) {
  const out = [];
  for (let i = n - 1; i >= 0; i--) out.push(new Date(Date.UTC(2026, 9 - i, 15)));
  return out;
}
function yahooShape(last) {
  const ds = isoMonths(MONTHS);
  return {
    chart: {
      error: null,
      result: [{
        timestamp: ds.map((d) => Math.floor(d.getTime() / 1000)),
        indicators: { quote: [{ close: ds.map((_, i) => (i === MONTHS - 1 ? last : 1000)) }] },
      }],
    },
  };
}
function vixCsv() {
  const rows = ["DATE,HIGH,CLOSE"];
  for (const d of isoMonths(MONTHS)) {
    const ym = d.toISOString().slice(0, 7);
    for (const day of ["05", "15", "25"]) rows.push(`${ym}-${day},12.00,12.00`);
  }
  return rows.join("\n") + "\n";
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
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

async function bootDom(fetchHandler, { worker = false } = {}) {
  let activeFetch = (u) => {
    const s = String(u);
    if (s === WORKER) return ok(yahooShape(958));
    if (s.includes("/pwa/sp_monthly.json")) return ok(yahooShape(958));
    if (s.includes("/pwa/vix_daily.csv")) return ok(vixCsv(), false);
    return dead();
  };
  const dom = new JSDOM(HTML, {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "http://localhost/",
    beforeParse(window) {
      window.fetch = (u, o) => activeFetch(u, o);
      window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
      Object.defineProperty(window.navigator, "serviceWorker", {
        value: { register: () => Promise.reject(new Error("bridge: SW 已停用")) },
        configurable: true,
      });
      window.localStorage.clear();
      if (worker) window.localStorage.setItem("cwgauge_worker", WORKER);
    },
  });
  const w = dom.window;
  if (typeof w.load !== "function") {
    console.error("index.html 缺少 load()");
    process.exit(3);
  }
  // 等頁面啟動那次自動 load(false) 走完並寫入一筆快取
  await new Promise((r) => setTimeout(r, 40));
  activeFetch = fetchHandler;
  return w;
}

function snap(w) {
  const txt = (id) => {
    const el = w.document.getElementById(id);
    return el ? el.textContent.trim() : "";
  };
  const errEl = w.document.getElementById("err");
  const btn = w.document.getElementById("refresh");
  let cachedLastSp = null;
  for (let i = 0; i < w.localStorage.length; i++) {
    const k = w.localStorage.key(i);
    try {
      const o = JSON.parse(w.localStorage.getItem(k));
      if (o && Array.isArray(o.spArr) && o.spArr.length) {
        cachedLastSp = o.spArr[o.spArr.length - 1].price;
        break;
      }
    } catch (e) { /* 非主快取 */ }
  }
  return {
    errDisplay: errEl ? errEl.style.display : "",
    errText: txt("err"),
    sfresh: txt("sfresh"),
    asof: txt("asof"),
    bigpct: txt("bigpct"),
    spin: !!(btn && btn.classList.contains("spin")),
    cachedLastSp,
  };
}

// 1) 慢的舊請求失敗 vs 快的新請求成功
async function scenarioStaleFailAfterFreshOk() {
  const slowVix = deferred();
  let vixCalls = 0;
  const w = await bootDom((u) => {
    const s = String(u);
    if (s.includes("/pwa/vix_daily.csv")) {
      vixCalls++;
      return vixCalls === 1 ? slowVix.promise : ok(vixCsv(), false);
    }
    if (s.includes("/pwa/sp_monthly.json")) return ok(yahooShape(958));
    return dead();
  });
  const p1 = w.load(false);
  const p2 = w.load(true);
  await p2;
  const afterNew = snap(w);
  slowVix.reject(new TypeError("slow timeout"));
  await p1;
  const afterOldFail = snap(w);
  return { afterNew, afterOldFail };
}

// 2) 慢的舊請求成功(30%) vs 快的新請求成功(60%)
async function scenarioStaleOkAfterFreshOk() {
  const slowSp = deferred();
  let spCalls = 0;
  const w = await bootDom((u) => {
    const s = String(u);
    if (s.includes("/pwa/sp_monthly.json")) {
      spCalls++;
      return spCalls === 1 ? slowSp.promise : ok(yahooShape(958));
    }
    if (s.includes("/pwa/vix_daily.csv")) return ok(vixCsv(), false);
    return dead();
  });
  const p1 = w.load(false);
  const p2 = w.load(true);
  await p2;
  const afterNew = snap(w);
  let staleComputeCalls = 0;
  const origCompute = w.compute;
  w.compute = function (...args) {
    staleComputeCalls++;
    return origCompute.apply(this, args);
  };
  slowSp.resolve(ok(yahooShape(986)));
  await p1;
  w.compute = origCompute;
  const afterOldOk = snap(w);
  return { afterNew, afterOldOk, staleComputeCalls };
}

// 3) 舊請求卡在 await crossCheckSP() 期間被新請求超越,不可把畫面蓋回 30%
async function scenarioStaleCrossCheckAfterFreshOk() {
  const slowMirror = deferred();
  let workerCalls = 0;
  let mirrorCalls = 0;
  const w = await bootDom((u) => {
    const s = String(u);
    if (s === WORKER) {
      workerCalls++;
      return workerCalls === 1 ? ok(yahooShape(986)) : ok(yahooShape(958));
    }
    if (s.includes("/pwa/sp_monthly.json")) {
      mirrorCalls++;
      return mirrorCalls === 1 ? slowMirror.promise : ok(yahooShape(958));
    }
    if (s.includes("/pwa/vix_daily.csv")) return ok(vixCsv(), false);
    return dead();
  }, { worker: true });
  const p1 = w.load(false);
  // 等 p1 走完 Promise.all 並進入 crossCheckSP 的鏡像請求
  for (let i = 0; i < 20 && mirrorCalls < 1; i++) {
    await new Promise((r) => setTimeout(r, 5));
  }
  const p2 = w.load(true);
  await p2;
  const afterNew = snap(w);
  slowMirror.resolve(ok(yahooShape(958)));
  await p1;
  const afterOldCrossCheck = snap(w);
  return { mirrorCallsAtHandover: mirrorCalls, afterNew, afterOldCrossCheck };
}

// 4) 新請求還在跑時,舊請求先失敗結束不可提前拿掉 #refresh.spin
async function scenarioStaleFinishKeepsSpin() {
  const d1 = deferred();
  const d2 = deferred();
  let vixCalls = 0;
  const w = await bootDom((u) => {
    const s = String(u);
    if (s.includes("/pwa/vix_daily.csv")) {
      vixCalls++;
      return vixCalls === 1 ? d1.promise : d2.promise;
    }
    if (s.includes("/pwa/sp_monthly.json")) return ok(yahooShape(958));
    return dead();
  });
  const p1 = w.load(false);
  const p2 = w.load(true);
  d1.reject(new TypeError("old failed early"));
  await p1;
  const whileNewPending = snap(w);
  d2.resolve(ok(vixCsv(), false));
  await p2;
  const afterNewDone = snap(w);
  return { whileNewPending, afterNewDone };
}

// 5) 對照組:單一(最新)請求失敗仍必須顯示 #err、退回離線快取並解除 .spin
async function scenarioSingleFailControl() {
  const w = await bootDom(() => Promise.reject(new TypeError("offline")));
  await w.load(true);
  return snap(w);
}

const out = {
  stale_fail_after_fresh_ok: await scenarioStaleFailAfterFreshOk(),
  stale_ok_after_fresh_ok: await scenarioStaleOkAfterFreshOk(),
  stale_crosscheck_after_fresh_ok: await scenarioStaleCrossCheckAfterFreshOk(),
  stale_finish_keeps_spin: await scenarioStaleFinishKeepsSpin(),
  single_fail_control: await scenarioSingleFailControl(),
};
process.stdout.write(JSON.stringify(out));
process.exit(0);
