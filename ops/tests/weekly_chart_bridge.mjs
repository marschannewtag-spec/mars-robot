/**
 * 週線互動圖橋接器 —— 在 jsdom 裡載入線上真的在跑的 `index.html`,
 * 透過假 fetch 跑真的 `load()` 與 `checkWeekly()`,並掛上可記錄的
 * Canvas 2D context,把 DOM 狀態、讀數列、月色帶顏色與互動結果吐成 JSON。
 *
 * 用法:
 *   node tests/weekly_chart_bridge.mjs <index.html> <scenario> [payload.json] [nowIso]
 *
 * 情境清單以本檔 makeWeeklyResponse() 的 switch 為準(涵蓋正常、失敗退回、
 * 新鮮度邊界、單邊壞值、無效日期、前景刷新、競態與互動/無障礙/效能邊界)。
 */
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const [htmlPath, scenario, payloadPath, nowIsoArg] = process.argv.slice(2);
if (!htmlPath || !scenario) {
  console.error("用法: node weekly_chart_bridge.mjs <index.html> <scenario> [payload.json] [nowIso]");
  process.exit(2);
}
const FIXED_NOW_MS = Date.parse(nowIsoArg || "2026-08-06T00:00:00Z");

// 40 個月的 S&P 與 VIX,結尾固定在 2026-08(與 fixtures 一致)
const MONTHS = 40;
function yahooShape(endYear = 2026, endMonthIndex = 7) {
  const ds = [];
  for (let i = MONTHS - 1; i >= 0; i--) ds.push(new Date(Date.UTC(endYear, endMonthIndex - i, 15)));
  return {
    chart: {
      error: null,
      result: [{
        timestamp: ds.map((d) => Math.floor(d.getTime() / 1000)),
        indicators: { quote: [{ close: ds.map((_, i) => 4000 + i * 50) }] },
      }],
    },
  };
}
function vixCsv(endYear = 2026, endMonthIndex = 7, lastDate = "2026-08-05") {
  const rows = ["DATE,HIGH,CLOSE"];
  for (let i = MONTHS - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(endYear, endMonthIndex - i, 15));
    const ym = d.toISOString().slice(0, 7);
    for (const day of ["05", "15", "25"]) rows.push(`${ym}-${day},18.00,17.00`);
  }
  rows.push(`${lastDate},16.65,16.50`);
  return rows.join("\n") + "\n";
}

const DEFAULT_NOTE = "月水位由月頻引擎算出，週線只供圖表脈絡，不改變現金水位。";
const WK_COLS = ["date", "sp_close", "vix_close", "vix_high"];
const MO_COLS = ["ym", "cash", "mom_cash", "vix_cash"];

function makePayload(weeklyRows, monthlyRows, opts = {}) {
  return {
    generated_at: opts.generated_at || "2026-08-05T12:00:00+00:00",
    note: opts.note || DEFAULT_NOTE,
    weekly: { columns: opts.wkCols || WK_COLS, rows: weeklyRows },
    monthly: { columns: opts.moCols || MO_COLS, rows: monthlyRows },
  };
}

function defaultPayload() {
  if (payloadPath) return JSON.parse(readFileSync(payloadPath, "utf8"));
  return makePayload(
    [
      ["2018-08-10", 2833.28, 13.16, 13.80],
      ["2020-03-20", 2304.92, 66.04, 85.47],
      ["2022-06-17", 3674.84, 31.13, 35.05],
      ["2024-08-09", 5344.16, 20.37, 65.73],
      ["2026-08-05", 6974.12, 23.80, 26.10],
    ],
    [
      ["2018-08", 0.0, 0.0, 0.0],
      ["2020-03", 1.0, 1.0, 1.0],
      ["2022-06", 0.6, 0.6, 0.42],
      ["2024-08", 0.42, 0.0, 0.42],
      ["2026-08", 0.6, 0.6, 0.24],
    ],
  );
}

function makeWeeklyResponse() {
  const base = defaultPayload();
  const okRowW = [["2026-08-05", 6974.12, 23.80, 26.10]];
  const okRowM = [["2026-08", 0.6, 0.6, 0.24]];
  switch (scenario) {
    case "ok":
    case "interactions":
    case "edge_interactions":
    case "same_month_stale":
    case "same_month_boundary":
    case "no_core_stale":
    case "no_core_fresh":
    case "weekly_ahead":
    case "visibility_refresh":
    case "race_out_of_order":
      return { kind: "json", body: base };
    case "stale_recent_month_turn":
      return {
        kind: "json",
        body: makePayload(
          [["2026-07-31", 6800.0, 17.0, 19.0]],
          [["2026-07", 0.3, 0.3, 0.0]],
          { generated_at: "2026-07-31T12:00:00+00:00", note: base.note },
        ),
      };
    case "bad_weekly_null":
      return {
        kind: "json",
        body: makePayload([["2026-07-31", 6800.0, null, 19.0], ...okRowW], [["2026-07", 0.3, 0.3, 0.0], ...okRowM], { note: base.note }),
      };
    case "bad_weekly_empty_str":
      return {
        kind: "json",
        body: makePayload([["2026-07-31", "", 17.0, 19.0], ...okRowW], [["2026-07", 0.3, 0.3, 0.0], ...okRowM], { note: base.note }),
      };
    case "bad_weekly_false":
      return {
        kind: "json",
        body: makePayload([["2026-07-31", 6800.0, false, 19.0], ...okRowW], [["2026-07", 0.3, 0.3, 0.0], ...okRowM], { note: base.note }),
      };
    case "bad_weekly_non_positive":
      return {
        kind: "json",
        body: makePayload([["2026-07-31", 6800.0, 0, 19.0], ...okRowW], [["2026-07", 0.3, 0.3, 0.0], ...okRowM], { note: base.note }),
      };
    case "bad_weekly_negative":
      return {
        kind: "json",
        body: makePayload([["2026-07-31", 6800.0, 17.0, -1.0], ...okRowW], [["2026-07", 0.3, 0.3, 0.0], ...okRowM], { note: base.note }),
      };
    case "bad_monthly_null":
      return {
        kind: "json",
        body: makePayload(okRowW, [["2026-08", null, 0.0, 0.0]], { note: base.note }),
      };
    case "bad_monthly_empty_str":
      return {
        kind: "json",
        body: makePayload(okRowW, [["2026-08", "", 0.0, 0.0]], { note: base.note }),
      };
    case "bad_monthly_false":
      return {
        kind: "json",
        body: makePayload(okRowW, [["2026-08", false, 0.0, 0.0]], { note: base.note }),
      };
    case "bad_monthly_negative":
      return {
        kind: "json",
        body: makePayload(okRowW, [["2026-08", 0.3, -0.1, 0.0]], { note: base.note }),
      };
    case "bad_monthly_over_one":
      return {
        kind: "json",
        body: makePayload(okRowW, [["2026-08", 0.6, 1.2, 0.24]], { note: base.note }),
      };
    case "bad_date_99":
      return {
        kind: "json",
        body: makePayload([["2026-99-99", 6974.12, 23.80, 26.10]], okRowM, { note: base.note }),
      };
    case "bad_date_feb30":
      return {
        kind: "json",
        body: makePayload([["2026-02-30", 6974.12, 23.80, 26.10]], [["2026-02", 0.6, 0.6, 0.24]], { note: base.note }),
      };
    case "bad_month_00":
      return {
        kind: "json",
        body: makePayload(okRowW, [["2026-00", 0.6, 0.6, 0.24]], { note: base.note }),
      };
    case "bad_month_13":
      return {
        kind: "json",
        body: makePayload(okRowW, [["2026-13", 0.6, 0.6, 0.24]], { note: base.note }),
      };
    case "stale": {
      const wRows = base.weekly.rows.filter((r) => r[0] <= "2026-06-30");
      const mRows = base.monthly.rows.filter((r) => r[0] <= "2026-06");
      return {
        kind: "json",
        body: makePayload(
          wRows.length ? wRows : [["2026-06-26", 5900.0, 16.0, 18.0]],
          wRows.length ? mRows : [["2026-06", 0.0, 0.0, 0.0]],
          { generated_at: base.generated_at, note: base.note },
        ),
      };
    }
    case "http_404":
      return { kind: "dead", status: 404 };
    case "bad_json":
      return { kind: "raw_text", text: "{broken json!!!" };
    case "bad_schema":
      return { kind: "json", body: { foo: "bar", weekly: { columns: ["bad"], rows: [[1, 2]] } } };
    case "empty_rows":
      return { kind: "json", body: makePayload([], base.monthly.rows, { generated_at: base.generated_at, note: base.note }) };
    case "single_row":
      return { kind: "json", body: makePayload(okRowW, okRowM, { note: base.note }) };
    case "missing_monthly":
      return {
        kind: "json",
        body: makePayload(
          [
            ["2026-07-31", 6800.0, 17.0, 19.0],
            ["2026-08-05", 6974.12, 23.80, 26.10],
          ],
          [["2026-07", 0.3, 0.3, 0.0]],
          { note: base.note },
        ),
      };
    default:
      console.error(`未知情境:${scenario}`);
      process.exit(4);
  }
}

const weeklyResp = makeWeeklyResponse();

function okResp(body, json = true) {
  return Promise.resolve({
    ok: true,
    status: 200,
    json: () => Promise.resolve(json ? body : JSON.parse(body)),
    text: () => Promise.resolve(json ? JSON.stringify(body) : body),
  });
}
function rawResp(text) {
  return Promise.resolve({
    ok: true,
    status: 200,
    json: () => Promise.resolve().then(() => JSON.parse(text)),
    text: () => Promise.resolve(text),
  });
}
function deadResp(status = 404) {
  return Promise.resolve({
    ok: false,
    status,
    json: () => Promise.reject(new TypeError("dead")),
    text: () => Promise.resolve("dead"),
  });
}

let fetchCounts = { sp: 0, vix: 0, heartbeat: 0, signals: 0, weekly: 0 };
let customWeeklyHandler = null;

function fakeFetch(url) {
  const u = String(url);
  if (u.includes("/pwa/weekly_chart.json")) {
    fetchCounts.weekly++;
    if (customWeeklyHandler) return customWeeklyHandler();
    if (weeklyResp.kind === "json") return okResp(weeklyResp.body);
    if (weeklyResp.kind === "raw_text") return rawResp(weeklyResp.text);
    return deadResp(weeklyResp.status || 404);
  }
  if (u.includes("heartbeat.txt")) {
    fetchCounts.heartbeat++;
    return deadResp(404);
  }
  if (u.includes("signals.json")) {
    fetchCounts.signals++;
    return deadResp(404);
  }
  if (scenario === "no_core_stale" || scenario === "no_core_fresh") {
    if (u.includes("/pwa/vix_daily.csv")) fetchCounts.vix++;
    if (u.includes("/pwa/sp_monthly.json")) fetchCounts.sp++;
    return Promise.reject(new TypeError("bridge: core offline"));
  }
  if (scenario === "weekly_ahead") {
    if (u.includes("/pwa/vix_daily.csv")) { fetchCounts.vix++; return okResp(vixCsv(2026, 5, "2026-06-26"), false); }
    if (u.includes("/pwa/sp_monthly.json")) { fetchCounts.sp++; return okResp(yahooShape(2026, 5)); }
    return deadResp(404);
  }
  if (u.includes("/pwa/vix_daily.csv")) { fetchCounts.vix++; return okResp(vixCsv(), false); }
  if (u.includes("/pwa/sp_monthly.json")) { fetchCounts.sp++; return okResp(yahooShape()); }
  return deadResp(404);
}

// 記錄 Canvas 2D 呼叫,供驗證月色帶顏色、線條座標、VIX 虛線與無 NaN
function createRecorder() {
  const log = { fillRects: [], strokes: [], texts: [], hasNaN: false, clears: 0 };
  let curPath = [];
  let dash = [];
  const check = (...nums) => {
    for (const v of nums) {
      if (typeof v !== "number" || !Number.isFinite(v)) log.hasNaN = true;
    }
  };
  const ctx = {
    fillStyle: "",
    strokeStyle: "",
    lineWidth: 1,
    lineJoin: "miter",
    lineCap: "butt",
    font: "",
    textAlign: "start",
    textBaseline: "alphabetic",
    setTransform(...a) { check(...a); },
    scale(x, y) { check(x, y); },
    clearRect(x, y, w, h) { check(x, y, w, h); log.clears++; log.fillRects = []; log.strokes = []; log.texts = []; },
    save() {},
    restore() {},
    rect(x, y, w, h) { check(x, y, w, h); },
    clip() {},
    beginPath() { curPath = []; },
    moveTo(x, y) { check(x, y); curPath.push([x, y]); },
    lineTo(x, y) { check(x, y); curPath.push([x, y]); },
    arc(x, y, r, s, e) { check(x, y, r, s, e); },
    arcTo(x1, y1, x2, y2, r) { check(x1, y1, x2, y2, r); },
    closePath() {},
    measureText(t) { return { width: String(t).length * 6.6 }; },
    // 漸層:記下色標,讓「色帶顏色來自月現金水位」可以對準頂端色標檢查,而不是對準一個 [object] 字串
    createLinearGradient(x0, y0, x1, y1) {
      check(x0, y0, x1, y1);
      const g = { y0, y1, stops: [], addColorStop(o, c) { g.stops.push({ o, c: String(c) }); }, toString() { return "gradient(" + g.stops.map((s) => s.c).join("|") + ")"; } };
      return g;
    },
    setLineDash(arr) { dash = Array.isArray(arr) ? arr.slice() : []; },
    fillRect(x, y, w, h) {
      check(x, y, w, h);
      const fs = ctx.fillStyle;
      log.fillRects.push({ x, y, w, h, fillStyle: String(fs), stops: fs && fs.stops ? fs.stops.slice() : null, gy0: fs && fs.stops ? fs.y0 : null, gy1: fs && fs.stops ? fs.y1 : null });
    },
    stroke() {
      log.strokes.push({
        strokeStyle: String(ctx.strokeStyle),
        lineWidth: ctx.lineWidth,
        dash: dash.slice(),
        points: curPath.slice(),
      });
    },
    fill() {},
    fillText(txt, x, y) {
      check(x, y);
      log.texts.push({ txt: String(txt), x, y });
    },
  };
  return { ctx, log };
}

const rec = createRecorder();
// 底部總覽軸 #chartnav 用的另一份 recorder(主圖之外的畫布)
const otherRec = createRecorder();

const dom = new JSDOM(readFileSync(htmlPath, "utf8"), {
  runScripts: "dangerously",
  pretendToBeVisual: true,
  url: "http://localhost/",
  beforeParse(window) {
    window.Date.now = () => FIXED_NOW_MS;
    window.fetch = (u, o) => fakeFetch(u, o);
    window.devicePixelRatio = 2;
    window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
    window.requestAnimationFrame = (cb) => window.setTimeout(() => cb(Date.now()), 0);
    Object.defineProperty(window.navigator, "serviceWorker", {
      value: { register: () => Promise.reject(new Error("bridge: SW 已停用")) },
      configurable: true,
    });
    const origGetCtx = window.HTMLCanvasElement.prototype.getContext;
    // 主圖 #chart 用受檢的 recorder;其他畫布(底部總覽軸 #chartnav)給一份獨立的,
    // 免得它的 clearRect 把主圖的繪圖紀錄清掉、它的填色混進色帶檢查
    window.HTMLCanvasElement.prototype.getContext = function (type) {
      if (type === "2d") return this.id === "chart" ? rec.ctx : otherRec.ctx;
      return origGetCtx ? origGetCtx.call(this, type) : null;
    };
    Object.defineProperty(window.HTMLCanvasElement.prototype, "clientWidth", {
      get() { return 720; },
      configurable: true,
    });
    Object.defineProperty(window.HTMLCanvasElement.prototype, "clientHeight", {
      get() { return this.id === "chartnav" ? 44 : 340; },
      configurable: true,
    });
    window.HTMLCanvasElement.prototype.getBoundingClientRect = function () {
      return { left: 0, top: 0, width: 720, height: 340, right: 720, bottom: 340 };
    };
  },
});

const w = dom.window;
const flush = () => new Promise((r) => w.setTimeout(r, 25));

for (const fn of ["load", "checkWeekly", "riskColor", "weeklyBandColor", "weeklyReadoutParts"]) {
  if (typeof w[fn] !== "function") {
    console.error(`index.html 缺少預期的函式:${fn}`);
    process.exit(3);
  }
}

await w.load(true);
await w.checkWeekly(true);
await flush();

const el = (id) => w.document.getElementById(id);
const text = (id) => (el(id) ? el(id).textContent.trim() : null);

function coreSnapshot() {
  return {
    bigpct: text("bigpct"),
    verdict: text("verdict"),
    momcash: text("momcash"),
    vixcash: text("vixcash"),
    asof: text("asof"),
    momdesc: text("momdesc"),
    vixdesc: text("vixdesc"),
    mompill: text("mompill"),
    vixpill: text("vixpill"),
    allinClass: el("allin").className,
    tmarkLeft: el("tmark").style.left,
    tvalText: text("tval"),
    tvalLeft: el("tval").style.left,
    tfillWidth: el("tfill").style.width,
    tfillBg: el("tfill").style.background,
    tempstate: text("tempstate"),
    svix: text("svix"),
    sma: text("sma"),
    ddbig: text("ddbig"),
    mainstate: text("mainstate"),
    defnoteClass: el("defnote").className,
    defnoteText: text("defnote"),
    lagnoteClass: el("lagnote").className,
    lagnoteText: text("lagnote"),
    opsnoteClass: el("opsnote").className,
    opsnoteText: text("opsnote"),
    srcnoteClass: el("srcnote").className,
    srcnoteText: text("srcnote"),
    errDisplay: el("err").style.display,
    errText: text("err"),
  };
}

function chartSnapshot() {
  const cv = el("chart");
  const st = w.wkState();
  return {
    weeklyActive: w.isWeeklyActive(),
    chartmode: text("chartmode"),
    chartasof: text("chartasof"),
    chartstaleOn: el("chartstale").classList.contains("on"),
    chartstaleText: text("chartstale"),
    chartbarOn: el("chartbar").classList.contains("on"),
    chartreadoutOn: el("chartreadout").classList.contains("on"),
    chartnavHidden: el("chartnav") ? el("chartnav").hidden : null,
    chartreadoutText: text("chartreadout"),
    chartnoteText: text("chartnote"),
    canvasRole: cv.getAttribute("role"),
    canvasTabindex: cv.getAttribute("tabindex"),
    canvasAriaLabel: cv.getAttribute("aria-label"),
    canvasAriaDescribedby: cv.getAttribute("aria-describedby"),
    canvasAriaKeyshortcuts: cv.getAttribute("aria-keyshortcuts"),
    chartstaleRole: el("chartstale").getAttribute("role"),
    chartliveAriaLive: el("chartlive").getAttribute("aria-live"),
    chartliveClass: el("chartlive").className,
    canvasWidth: cv.width,
    canvasHeight: cv.height,
    clientWidth: cv.clientWidth,
    clientHeight: cv.clientHeight,
    dpr: w.devicePixelRatio,
    range: st.range,
    scale: st.scale,
    showVix: st.showVix,
    start: st.start,
    end: st.end,
    hoverIdx: st.hoverIdx,
    hasNaN: rec.log.hasNaN,
    clears: rec.log.clears,
    fillRectColors: [...new Set(rec.log.fillRects.map((r) => r.fillStyle))],
    fillRectCount: rec.log.fillRects.length,
    strokeCount: rec.log.strokes.length,
    navHasNaN: otherRec.log.hasNaN,
    navStrokeCount: otherRec.log.strokes.length,
    navFillColors: [...new Set(otherRec.log.fillRects.map((r) => r.fillStyle))],
    navFillsAreCashStrips: st.data ? otherRec.log.fillRects.length > 0 && otherRec.log.fillRects.every((r) =>
      Object.values(st.data.mMap).some((m) => m.cash > 0 && w.riskColor(m.cash) === r.fillStyle)) : null,
  };
}

const out = {
  scenario,
  core: coreSnapshot(),
  chart: chartSnapshot(),
};

if (scenario === "interactions") {
  const st = w.wkState();
  const rows = st.data.rows;
  const mMap = st.data.mMap;
  const cv = el("chart");
  const bar = el("chartbar");
  const btnRange = (k) => bar.querySelector(`[data-range="${k}"]`);
  const btnScale = (k) => bar.querySelector(`[data-scale="${k}"]`);

  // 切到全段以檢查 3 個橫跨不同年代的日期
  btnRange("all").click();
  await flush();
  const afterAll = {
    range: st.range,
    scale: st.scale,
    start: st.start,
    end: st.end,
    ariaLabel: cv.getAttribute("aria-label"),
    allPressed: btnRange("all").getAttribute("aria-pressed"),
    logPressed: btnScale("log").getAttribute("aria-pressed"),
    spLineLogYs: rec.log.strokes.find((s) => s.strokeStyle === "#FFFFFF")?.points.slice(0, 5).map((p) => p[1]) || [],
  };

  // 切回線性並比對 Y 座標變化
  btnScale("linear").click();
  await flush();
  const afterLinear = {
    scale: st.scale,
    linearPressed: btnScale("linear").getAttribute("aria-pressed"),
    logPressed: btnScale("log").getAttribute("aria-pressed"),
    ariaLabel: cv.getAttribute("aria-label"),
    spLineLinearYs: rec.log.strokes.find((s) => s.strokeStyle === "#FFFFFF")?.points.slice(0, 5).map((p) => p[1]) || [],
  };

  // 線性→對數過渡:用可控時鐘(performance.now)驅動,不賭牆鐘 25ms 與 220ms 的競速。
  // 有 matchMedia 且沒要求減少動態時要經過中間態,跑完必須正好落在對數刻度上;反向亦同。
  // rAF 也改成手動佇列:時鐘不動時不會用 setTimeout(0) 一直空轉重畫,每推一次時鐘只跑一幀
  const origMM = w.matchMedia;
  let fakeT = 1000;
  const origPerfNow = w.performance.now;
  const origRaf = w.requestAnimationFrame;
  let rafQ = [];
  w.requestAnimationFrame = (cb) => { rafQ.push(cb); return rafQ.length; };
  const frame = async () => { const q = rafQ; rafQ = []; q.forEach((cb) => cb(fakeT)); await flush(); };
  Object.defineProperty(w.performance, "now", { value: () => fakeT, configurable: true, writable: true });
  const spYs = () => rec.log.strokes.find((s) => s.strokeStyle === "#FFFFFF")?.points.slice(0, 5).map((p) => p[1]) || [];
  w.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
  btnScale("log").click();
  await frame();                 // 第一幀:k=0
  fakeT += 110;  await frame();  // 過一半
  const midMix = st.scaleMix;
  const midYs = spYs();
  fakeT += 300;  await frame();  // 跑完
  const afterAnimLog = {
    mixAfter: st.scaleMix === undefined ? null : st.scaleMix,
    midMix: typeof midMix === "number" ? midMix : null,
    midYs,
    ys: spYs(),
  };
  btnScale("linear").click();
  await frame(); fakeT += 110; await frame();
  const backMid = st.scaleMix;
  fakeT += 300; await frame();
  const afterAnimBack = { midMix: typeof backMid === "number" ? backMid : null, mixAfter: st.scaleMix === undefined ? null : st.scaleMix, ys: spYs() };
  // 偏好減少動態:時鐘不動也要立刻落到目標刻度(有插值的話會停在 mix=from 的數值上)
  btnScale("log").click(); await frame(); fakeT += 400; await frame();   // 先回到對數
  w.matchMedia = (q) => ({ matches: /reduce/.test(q), addListener() {}, removeListener() {} });
  btnScale("linear").click();
  await frame(); await frame();
  const reducedMixAfterFlush = st.scaleMix === undefined ? null : st.scaleMix;
  const afterReducedLinearYs = spYs();
  w.matchMedia = origMM;
  rafQ = [];
  w.requestAnimationFrame = origRaf;
  Object.defineProperty(w.performance, "now", { value: origPerfNow, configurable: true, writable: true });

  // 挑 3 個關鍵日期(2008-10 金融海嘯、2020-03 疫情、最後一週),比對十字線讀數與色帶顏色
  const pickTargets = [
    rows.findIndex((r) => r[0].startsWith("2008-10")),
    rows.findIndex((r) => r[0].startsWith("2020-03")),
    rows.length - 1,
  ].filter((i) => i >= 0);

  const probes = [];
  for (const idx of pickTargets) {
    // 透過滑鼠移動到該索引對應的 clientX 位置(共用 weeklyPlotBox)
    const span = st.end - st.start;
    const box = w.weeklyPlotBox(cv, st);
    const clientX = box.left + box.padL + box.iw * (idx - st.start) / (span || 1);
    cv.dispatchEvent(new w.MouseEvent("mousemove", { clientX, bubbles: true }));
    await flush();
    const row = rows[idx];
    const ym = row[0].slice(0, 7);
    const m = mMap[ym] || null;
    probes.push({
      idx,
      date: row[0],
      sp: row[1],
      vixClose: row[2],
      vixHigh: row[3],
      monthly: m,
      expectedRiskColor: m ? w.riskColor(m.cash) : null,
      expectedBandColor: m ? w.weeklyBandColor(m.cash) : null,
      readout: text("chartreadout"),
      hoverIdx: st.hoverIdx,
    });
  }

  // 驗證所有畫出來的月色帶顏色都是合法的 riskColor(monthly cash)
  const cashLevels = [...new Set(Object.values(mMap).map((m) => m.cash))].sort((a, b) => a - b);
  const bandByCash = cashLevels.map((cash) => ({ cash, color: w.weeklyBandColor(cash) }));
  const validBandColors = new Set(
    Object.values(mMap).map((m) => w.weeklyBandColor(m.cash)).filter(Boolean)
  );
  // 色帶 = 漸層主體(頂端色標 = weeklyBandColor(cash),底端同色更淡)+ 頂部實色帶(riskColor(cash))。
  // 主圖上的 fillRect 只准是這兩種,否則就是有不是來自月現金水位的顏色畫上去了。
  const validStripColors = new Set(
    Object.values(mMap).filter((m) => m.cash > 0).map((m) => w.riskColor(m.cash))
  );
  const rgbOf = (c) => (c.match(/^rgba?\((\d+,\d+,\d+)/) || [])[1];
  const alphaOf = (c) => Number((c.match(/,([\d.]+)\)$/) || [])[1]);
  const bodyRects = rec.log.fillRects.filter((r) => r.stops);
  // 水位軌的空軌道:一條 --track 色、與水位軌同高同 y 的底;它不是資料,另外點名,其餘無漸層的 fillRect 都必須是水位軌
  const railH = w.eval("WEEKLY_BAND_STRIP"), trackColor = w.eval("WEEKLY_COLORS.grid");
  const trackRects = rec.log.fillRects.filter((r) => !r.stops && r.fillStyle === trackColor);
  const stripRects = rec.log.fillRects.filter((r) => !r.stops && r.fillStyle !== trackColor);
  const trackY = trackRects.length === 1 ? trackRects[0].y : NaN;
  const drawnBands = [...new Set(bodyRects.map((r) => r.stops[0].c))];
  const drawnStrips = [...new Set(stripRects.map((r) => r.fillStyle))];
  // 主體:兩個色標、頂端是合法 weeklyBandColor、底端同色且更淡但不是 0、漸層由上往下
  const bodiesValid = bodyRects.length > 0 && bodyRects.every((r) =>
    r.stops.length === 2 && r.stops[0].o === 0 && r.stops[1].o === 1
    && validBandColors.has(r.stops[0].c)
    && rgbOf(r.stops[1].c) === rgbOf(r.stops[0].c)
    && alphaOf(r.stops[1].c) < alphaOf(r.stops[0].c) && alphaOf(r.stops[1].c) > 0
    && r.gy0 < r.gy1);
  // 水位軌(2026-12-21 起在繪圖區【下方】):每一段淡色塊正下方都有一條同 x、同寬、同色系的實色段,
  // 落在唯一那條空軌道上、高度等於軌道高,而且整段在淡色塊底緣之下(不得疊進繪圖區)。
  const plotLeft = bodyRects.length ? Math.min(...bodyRects.map((r) => r.x)) : NaN;
  const plotRight = bodyRects.length ? Math.max(...bodyRects.map((r) => r.x + r.w)) : NaN;
  const cvH = dom.window.document.getElementById("chart").clientHeight || w.chartFallbackH();
  const railGap = w.eval("WEEKLY_RAIL_GAP");
  const stripsValid = trackRects.length === 1 && railH >= 4 && railH <= 12 && railGap >= 2
    && trackRects[0].h === railH && trackRects[0].w > 0
    && trackRects[0].x <= plotLeft && trackRects[0].x + trackRects[0].w >= plotRight
    && trackRects[0].y + railH <= cvH
    && stripRects.length === bodyRects.length && stripRects.every((sr) =>
    validStripColors.has(sr.fillStyle) && sr.h === railH && sr.y === trackY
    && bodyRects.some((br) => br.x === sr.x && br.w === sr.w && sr.y >= br.y + br.h + railGap && rgbOf(br.stops[0].c) === rgbOf(sr.fillStyle)));
  const allBandsValid = bodiesValid && stripsValid;
  const riskColorOverflowMatchesFull = w.riskColor(1.2) === w.riskColor(1.0);
  // 對數刻度(2026-12-21):全段、15 年、8 年三種寬度,加上審查找到的三個跨 1,000 / 剛過 6 倍的反例
  const axisLabels = rec.log.texts.filter((t) => /^\d{4}(-\d\d)?$/.test(t.txt)).map((t) => t.txt);
  const logTicks = [[300, 7300], [2300, 7000], [1100, 7000], [681, 1362], [814, 1221], [520, 3380]].map(([lo, hi]) =>
    ({ lo, hi, ticks: w.nicePriceTicks(lo, hi, "log") }));
  // 圖例色條:背景必須由 riskColor() 取樣(24% 與 100% 兩端)
  const ckRampBg = (dom.window.document.getElementById("ckramp") || {}).style?.background || "";
  const ckRampEnds = [w.riskColor(0.24), w.riskColor(1)];

  // 區間切換: 3y / 8y / 15y
  btnRange("3y").click();
  await flush();
  const after3y = { range: st.range, start: st.start, end: st.end, ariaLabel: cv.getAttribute("aria-label") };

  btnRange("15y").click();
  await flush();
  const after15y = { range: st.range, start: st.start, end: st.end, ariaLabel: cv.getAttribute("aria-label") };

  btnRange("8y").click();
  await flush();
  const after8y = { range: st.range, start: st.start, end: st.end, ariaLabel: cv.getAttribute("aria-label") };

  // 鍵盤左右鍵逐週移動十字線
  const beforeKeyIdx = st.hoverIdx;
  const beforeKeyText = text("chartreadout");
  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
  await flush();
  const afterLeft = { idx: st.hoverIdx, text: text("chartreadout"), ariaLabel: cv.getAttribute("aria-label") };

  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
  await flush();
  const afterLeft2 = { idx: st.hoverIdx, text: text("chartreadout") };

  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
  await flush();
  const afterRight = { idx: st.hoverIdx, text: text("chartreadout") };

  // 滾輪縮放與邊界夾限
  const spanBeforeWheel = st.end - st.start;
  cv.dispatchEvent(new w.WheelEvent("wheel", { deltaY: -120, clientX: 360, bubbles: true, cancelable: true }));
  await flush();
  const afterZoomIn = { start: st.start, end: st.end, span: st.end - st.start };
  // 過度放大很多次,不得小於 minSpan 或超出範圍
  for (let k = 0; k < 40; k++) {
    cv.dispatchEvent(new w.WheelEvent("wheel", { deltaY: -200, clientX: 360, bubbles: true, cancelable: true }));
  }
  await flush();
  const afterMaxZoomIn = { start: st.start, end: st.end, span: st.end - st.start };
  // 過度縮小很多次,必須夾在 [0, rows.length - 1]
  for (let k = 0; k < 40; k++) {
    cv.dispatchEvent(new w.WheelEvent("wheel", { deltaY: 200, clientX: 360, bubbles: true, cancelable: true }));
  }
  await flush();
  const afterMaxZoomOut = { start: st.start, end: st.end, span: st.end - st.start, maxIdx: rows.length - 1 };

  // 底部總覽軸:拖中間 = 平移、拖兩側 = 改區間、點視窗外 = 放開時跳過去;
  // 都要清掉區間鈕狀態、夾回十字線、且不寫 #chartlive
  const nv = el("chartnav");
  // jsdom 沒有 PointerEvent:用 MouseEvent 再補上 pointerId / isPrimary / pointerType,多指隔離才量得到
  const pe = (type, x, extra = {}) => {
    const ev = new w.MouseEvent(type, { clientX: x, clientY: extra.clientY ?? 20, bubbles: true, cancelable: true, button: 0 });
    for (const [k, v] of Object.entries({ pointerId: 1, isPrimary: true, pointerType: "mouse", ...extra })) {
      if (k !== "clientY") Object.defineProperty(ev, k, { value: v });
    }
    nv.dispatchEvent(ev);
    return ev;
  };
  const pressedNow = () => [...bar.querySelectorAll("[data-range]")].map((b) => b.getAttribute("aria-pressed"));
  const hoverInView = () => st.hoverIdx >= Math.floor(st.start) && st.hoverIdx <= Math.ceil(st.end);
  btnRange("8y").click();
  await flush();
  let g = w.weeklyNavGeom(nv);
  const liveBeforeNav = el("chartlive").textContent;
  const navBefore = { start: st.start, end: st.end };
  const midX = (g.xOf(st.start) + g.xOf(st.end)) / 2;
  pe("pointerdown", midX); pe("pointermove", midX - 100); pe("pointerup", midX - 100);
  await flush();
  const navAfterPan = {
    start: st.start, end: st.end, range: st.range, pressed: pressedNow(), hoverInView: hoverInView(),
    expectedShift: -100 / g.iw * (rows.length - 1),
  };
  // 跳轉:先重選 8 年,點在視窗外的中段;按下時不能動,放開才跳,且視窗中心對準點擊處
  btnRange("8y").click();
  await flush();
  g = w.weeklyNavGeom(nv);
  const jumpX = g.xOf(Math.round(rows.length * 0.35));
  const spanJ = st.end - st.start;
  pe("pointerdown", jumpX);
  const navAfterJumpDown = { start: st.start, end: st.end, range: st.range };
  pe("pointerup", jumpX);
  await flush();
  const navAfterJump = { start: st.start, end: st.end, center: (st.start + st.end) / 2, expectedCenter: g.idxOf(jumpX), span: st.end - st.start, spanBefore: spanJ, range: st.range, pressed: pressedNow(), hoverInView: hoverInView() };
  // 按在視窗外但被瀏覽器接管成上下捲頁(pointercancel):不准跳
  btnRange("8y").click();
  await flush();
  const beforeCancel = { start: st.start, end: st.end };
  pe("pointerdown", jumpX); pe("pointercancel", jumpX);
  pe("pointerup", jumpX);
  await flush();
  const navAfterCancel = { before: beforeCancel, after: { start: st.start, end: st.end }, range: st.range };
  // 右把手往左拖 50px:終點變小、起點不動
  g = w.weeklyNavGeom(nv);
  const rH0 = { start: st.start, end: st.end };
  pe("pointerdown", g.xOf(st.end)); pe("pointermove", g.xOf(rH0.end) - 50); pe("pointerup", g.xOf(rH0.end) - 50);
  await flush();
  const navRightHandle = { before: rH0, after: { start: st.start, end: st.end }, expected: -50 / g.iw * (rows.length - 1) };
  // 左把手往右拖 40px:起點變大、終點不動
  const lH0 = { start: st.start, end: st.end };
  pe("pointerdown", g.xOf(st.start)); pe("pointermove", g.xOf(lH0.start) + 40); pe("pointerup", g.xOf(lH0.start) + 40);
  await flush();
  const navLeftHandle = { before: lH0, after: { start: st.start, end: st.end }, expected: 40 / g.iw * (rows.length - 1) };
  // 窄視窗:12 週在 720px 寬的軸上不到 5px,按在右把手位置往右拖 → 只能是平移(區間長度不變)
  st.start = 500; st.end = 512; st.range = null;
  const narrowX = g.xOf(512);
  pe("pointerdown", narrowX); pe("pointermove", narrowX + 30); pe("pointerup", narrowX + 30);
  await flush();
  const navNarrow = { span: st.end - st.start, moved: st.start - 500 };
  // 多指:第一指拖曳中,第二指(非主要、不同 id)的按下與移動都不准插手
  btnRange("8y").click();
  await flush();
  g = w.weeklyNavGeom(nv);
  const mpBefore = { start: st.start, end: st.end };
  const mx = (g.xOf(st.start) + g.xOf(st.end)) / 2;
  pe("pointerdown", mx, { pointerId: 1, pointerType: "touch" });
  pe("pointerdown", g.xOf(10), { pointerId: 2, isPrimary: false, pointerType: "touch" });
  // 往左移(8 年視窗貼著右緣,往右移會被夾住而看不出有沒有被搶)
  pe("pointermove", mx - 300, { pointerId: 2, pointerType: "touch" });
  const mpAfterSecond = { start: st.start, end: st.end };
  pe("pointermove", mx - 60, { pointerId: 1, pointerType: "touch" });
  pe("pointerup", mx - 60, { pointerId: 1, pointerType: "touch" });
  await flush();
  const navMulti = { before: mpBefore, afterSecond: mpAfterSecond, after: { start: st.start, end: st.end }, expected: -60 / g.iw * (rows.length - 1) };
  // 觸控斜向上下捲頁(dx 14 已過門檻、但 dy 30 更大):方向判定必須擋下來
  btnRange("8y").click();
  await flush();
  const diagBefore = { start: st.start, end: st.end };
  const dx0 = (g.xOf(st.start) + g.xOf(st.end)) / 2;
  pe("pointerdown", dx0, { pointerType: "touch", clientY: 20 });
  pe("pointermove", dx0 - 14, { pointerType: "touch", clientY: 50 });
  pe("pointercancel", dx0 - 14, { pointerType: "touch", clientY: 50 });
  await flush();
  const navDiagonal = { before: diagBefore, after: { start: st.start, end: st.end }, range: st.range };
  // 觸控的小幅橫向抖動(dx 7、dy 1,未過 10px 觸控門檻):不准平移
  pe("pointerdown", dx0, { pointerType: "touch", clientY: 20 });
  pe("pointermove", dx0 - 7, { pointerType: "touch", clientY: 21 });
  pe("pointerup", dx0 - 7, { pointerType: "touch", clientY: 21 });
  await flush();
  const navJitter = { before: diagBefore, after: { start: st.start, end: st.end }, range: st.range };
  // 滑鼠拖曳的 pointerdown 要擋掉預設行為(不選取文字);觸控不擋(留給捲頁)
  const mouseDown = pe("pointerdown", dx0, { pointerType: "mouse" }); pe("pointerup", dx0, { pointerType: "mouse" });
  const touchDown = pe("pointerdown", dx0, { pointerType: "touch" }); pe("pointerup", dx0, { pointerType: "touch" });
  const navDefaults = { mousePrevented: mouseDown.defaultPrevented, touchPrevented: touchDown.defaultPrevented };
  const liveAfterNav = el("chartlive").textContent;
  // 鍵盤對等:PageDown/PageUp 平移半頁、區間長度不變;Shift+方向鍵十字線跳 52 週
  btnRange("15y").click();
  await flush();
  st.start = 300; st.end = 700; st.range = null;
  const pgBefore = { start: st.start, end: st.end };
  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "PageDown", bubbles: true, cancelable: true }));
  await flush();
  const pgAfterDown = { start: st.start, end: st.end };
  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "PageUp", bubbles: true, cancelable: true }));
  await flush();
  const pgAfterUp = { start: st.start, end: st.end };
  // 已在最右緣按 PageDown:視窗沒動,區間鈕的選中狀態也不准被清掉
  btnRange("8y").click();
  await flush();
  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "PageDown", bubbles: true, cancelable: true }));
  await flush();
  const pgAtEdge = { range: st.range, pressed: pressedNow() };
  const navKeyboard = { before: pgBefore, afterDown: pgAfterDown, afterUp: pgAfterUp, atEdge: pgAtEdge };
  const shiftIdx0 = st.hoverIdx >= 0 ? st.hoverIdx : Math.round(st.end);
  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowLeft", shiftKey: true, bubbles: true, cancelable: true }));
  await flush();
  const shiftLeftIdx = st.hoverIdx;
  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowRight", shiftKey: true, bubbles: true, cancelable: true }));
  await flush();
  const shiftKeys = { idx0: shiftIdx0, left: shiftLeftIdx, right: st.hoverIdx };

  // 切換 VIX 副軸
  el("chartvix").click();
  await flush();
  const afterVixOn = {
    showVix: st.showVix,
    vixPressed: el("chartvix").getAttribute("aria-pressed"),
    hasDashedVixStroke: rec.log.strokes.some((s) => s.strokeStyle === "rgba(180,180,180,.78)" && s.dash.length > 0),
    ariaLabel: cv.getAttribute("aria-label"),
  };

  out.interactions = {
    afterAll,
    afterLinear,
    probes,
    bandByCash,
    drawnBands,
    drawnStrips,
    allBandsValid,
    riskColorOverflowMatchesFull,
    logTicks, ckRampBg, ckRampEnds, axisLabels,
    after3y,
    after15y,
    after8y,
    beforeKeyIdx,
    beforeKeyText,
    afterLeft,
    afterLeft2,
    afterRight,
    spanBeforeWheel,
    afterZoomIn,
    afterMaxZoomIn,
    afterMaxZoomOut,
    afterVixOn,
    afterAnimLog,
    afterAnimBack,
    reducedMixAfterFlush,
    afterReducedLinearYs,
    navBefore,
    navAfterPan,
    navAfterJumpDown,
    navAfterJump,
    navAfterCancel,
    navRightHandle,
    navLeftHandle,
    navNarrow,
    navMulti,
    navDiagonal,
    navJitter,
    navDefaults,
    navKeyboard,
    shiftKeys,
    liveBeforeNav,
    liveAfterNav,
    coreAfterAllInteractions: coreSnapshot(),
  };
  // 週線模式中途退回月圖(例:刷新時週線檔壞掉):總覽軸要跟著收起來。
  // 初始 HTML 本來就是 hidden,只測「一開始就失敗」的情境量不到這條 —— 必須先進週線再退回。
  // 刻度過渡進行到一半時退回月圖、之後資料又回來:不准殘留「半線性半對數」的混合比例
  const savedData = st.data;
  let fakeT2 = 5000;
  const origPerfNow2 = w.performance.now, origRaf2 = w.requestAnimationFrame;
  let rafQ2 = [];
  w.requestAnimationFrame = (cb) => { rafQ2.push(cb); return rafQ2.length; };
  const frame2 = async () => { const q = rafQ2; rafQ2 = []; q.forEach((cb) => cb(fakeT2)); await flush(); };
  Object.defineProperty(w.performance, "now", { value: () => fakeT2, configurable: true, writable: true });
  w.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
  bar.querySelector('[data-scale="log"]').click();
  await frame2(); fakeT2 += 110; await frame2();
  const mixBeforeFallback = st.scaleMix;
  const navShownBeforeFallback = el("chartnav").hidden === false;
  w.fallbackMonthlyChart();
  await flush();
  out.interactions.afterFallback = { navShownBefore: navShownBeforeFallback, navHidden: el("chartnav").hidden, barOn: el("chartbar").classList.contains("on") };
  w.initWeeklyChart(savedData);
  fakeT2 += 1000; await frame2(); await frame2();
  out.interactions.afterReinit = { mixBeforeFallback: typeof mixBeforeFallback === "number" ? mixBeforeFallback : null, mixAfter: st.scaleMix === undefined ? null : st.scaleMix, scale: st.scale };
  w.matchMedia = origMM;
  rafQ2 = [];
  w.requestAnimationFrame = origRaf2;
  Object.defineProperty(w.performance, "now", { value: origPerfNow2, configurable: true, writable: true });
}

if (scenario === "visibility_refresh") {
  // 1) 快取剛更新 (1 小時前) -> 切回前景不該重抓
  const lsKey = "cwgauge_v2";
  const cached = JSON.parse(w.localStorage.getItem(lsKey) || "{}");
  cached.at = FIXED_NOW_MS - 3600 * 1000;
  w.localStorage.setItem(lsKey, JSON.stringify(cached));
  fetchCounts = { sp: 0, vix: 0, heartbeat: 0, signals: 0, weekly: 0 };
  Object.defineProperty(w.document, "visibilityState", { value: "visible", configurable: true });
  w.document.dispatchEvent(new w.Event("visibilitychange"));
  await flush();
  const freshCounts = { ...fetchCounts };

  // 2) 快取逾 6 小時 (7 小時前) -> 切回前景必須同時重抓 core / heartbeat / signals / weekly
  cached.at = FIXED_NOW_MS - 7 * 3600 * 1000;
  w.localStorage.setItem(lsKey, JSON.stringify(cached));
  fetchCounts = { sp: 0, vix: 0, heartbeat: 0, signals: 0, weekly: 0 };
  w.document.dispatchEvent(new w.Event("visibilitychange"));
  await flush();
  const staleCounts = { ...fetchCounts };
  out.visibility = { freshCounts, staleCounts };
}

if (scenario === "edge_interactions") {
  const st = w.wkState();
  const rows = st.data.rows;
  const cv = el("chart");

  // 1-D: wheel deltaY===0 與 |deltaX|>|deltaY| 不縮放、不 preventDefault
  const beforeWheel = { start: st.start, end: st.end };
  const evHoriz = new w.WheelEvent("wheel", { deltaX: 50, deltaY: 0, clientX: 360, bubbles: true, cancelable: true });
  cv.dispatchEvent(evHoriz);
  const afterHoriz = { start: st.start, end: st.end, defaultPrevented: evHoriz.defaultPrevented };

  const evDiag = new w.WheelEvent("wheel", { deltaX: 60, deltaY: -20, clientX: 360, bubbles: true, cancelable: true });
  cv.dispatchEvent(evDiag);
  const afterDiag = { start: st.start, end: st.end, defaultPrevented: evDiag.defaultPrevented };

  const evVert = new w.WheelEvent("wheel", { deltaX: 0, deltaY: -120, clientX: 360, bubbles: true, cancelable: true });
  cv.dispatchEvent(evVert);
  const afterVert = { start: st.start, end: st.end, defaultPrevented: evVert.defaultPrevented };

  // 1-E: 輕點 1px 抖動不清除 range;mouseleave 不中斷拖曳,在 window 上移動仍可平移
  w.setWeeklyRange("8y");
  await flush();
  const beforeDrag = { range: st.range, start: st.start, end: st.end };
  cv.dispatchEvent(new w.MouseEvent("mousedown", { button: 0, clientX: 300, bubbles: true }));
  w.dispatchEvent(new w.MouseEvent("mousemove", { clientX: 301, bubbles: true }));
  await flush();
  const afterJitter = { range: st.range, start: st.start, end: st.end, dragging: !!st.drag };

  cv.dispatchEvent(new w.MouseEvent("mouseleave", { bubbles: false }));
  const afterLeaveWhileDrag = { dragging: !!st.drag };
  // 向右拖曳 (dx > 0) 往歷史方向平移,避免在最新右邊界被 clampWeeklyView 擋回原位
  w.dispatchEvent(new w.MouseEvent("mousemove", { clientX: 420, bubbles: true }));
  await flush();
  const afterPanOutside = { range: st.range, start: st.start, end: st.end };
  w.dispatchEvent(new w.MouseEvent("mouseup", { bubbles: true }));
  await flush();
  const afterMouseUp = {
    dragging: !!st.drag,
    crosshairOn: st.crosshairOn,
    hoverIdx: st.hoverIdx,
    endRounded: Math.round(st.end),
    ariaLabel: cv.getAttribute("aria-label"),
  };

  // A4: window blur 必須清除進行中的 drag 與 pinch
  cv.dispatchEvent(new w.MouseEvent("mousedown", { button: 0, clientX: 300, bubbles: true }));
  const draggingBeforeBlur = !!st.drag;
  w.dispatchEvent(new w.Event("blur"));
  const afterBlurDrag = { before: draggingBeforeBlur, after: !!st.drag };

  // 1-F: 單指垂直捲動 (locked==="v") 早退不改 hoverIdx/readout,且水平不可取消事件不報錯
  w.setWeeklyRange("8y");
  await flush();
  const makeTouchEv = (type, touches, cancelable = true) => {
    const ev = new w.Event(type, { bubbles: true, cancelable });
    Object.defineProperty(ev, "touches", { value: touches });
    return ev;
  };
  cv.dispatchEvent(makeTouchEv("touchstart", [{ clientX: 300, clientY: 100 }]));
  await flush();
  const idxAfterTouchStart = st.hoverIdx;
  const roAfterTouchStart = text("chartreadout");
  const evVertLock = makeTouchEv("touchmove", [{ clientX: 302, clientY: 140 }], true);
  cv.dispatchEvent(evVertLock);
  const evVertMove = makeTouchEv("touchmove", [{ clientX: 460, clientY: 200 }], true);
  cv.dispatchEvent(evVertMove);
  await flush();
  const afterTouchVert = {
    locked: st.drag && st.drag.locked,
    hoverIdx: st.hoverIdx,
    readout: text("chartreadout"),
    defaultPrevented: evVertMove.defaultPrevented,
  };
  cv.dispatchEvent(makeTouchEv("touchend", []));

  // C2: 水平單指、雙指 touchstart 與雙指 touchmove 的 preventDefault spy(非 cancelable 不得呼叫;cancelable 控制組必呼叫)
  const makeSpiedTouch = (type, touches, cancelable) => {
    const ev = makeTouchEv(type, touches, cancelable);
    let called = false;
    const orig = ev.preventDefault.bind(ev);
    ev.preventDefault = () => { called = true; orig(); };
    return { ev, wasCalled: () => called };
  };

  cv.dispatchEvent(makeTouchEv("touchstart", [{ clientX: 300, clientY: 100 }]));
  const hNonCancel = makeSpiedTouch("touchmove", [{ clientX: 250, clientY: 100 }], false);
  cv.dispatchEvent(hNonCancel.ev);
  cv.dispatchEvent(makeTouchEv("touchend", []));

  cv.dispatchEvent(makeTouchEv("touchstart", [{ clientX: 300, clientY: 100 }]));
  const hCancel = makeSpiedTouch("touchmove", [{ clientX: 250, clientY: 100 }], true);
  cv.dispatchEvent(hCancel.ev);
  cv.dispatchEvent(makeTouchEv("touchend", []));

  const pStartNonCancel = makeSpiedTouch("touchstart", [
    { clientX: 600, clientY: 150 },
    { clientX: 700, clientY: 150 },
  ], false);
  cv.dispatchEvent(pStartNonCancel.ev);
  const pMoveNonCancel = makeSpiedTouch("touchmove", [
    { clientX: 550, clientY: 150 },
    { clientX: 750, clientY: 150 },
  ], false);
  cv.dispatchEvent(pMoveNonCancel.ev);
  cv.dispatchEvent(makeTouchEv("touchend", []));

  const pStartCancel = makeSpiedTouch("touchstart", [
    { clientX: 600, clientY: 150 },
    { clientX: 700, clientY: 150 },
  ], true);
  cv.dispatchEvent(pStartCancel.ev);
  const pMoveCancel = makeSpiedTouch("touchmove", [
    { clientX: 550, clientY: 150 },
    { clientX: 750, clientY: 150 },
  ], true);
  cv.dispatchEvent(pMoveCancel.ev);
  cv.dispatchEvent(makeTouchEv("touchend", []));

  const touchPreventSpy = {
    horizNonCancelCalled: hNonCancel.wasCalled(),
    horizCancelCalled: hCancel.wasCalled(),
    pinchStartNonCancelCalled: pStartNonCancel.wasCalled(),
    pinchStartCancelCalled: pStartCancel.wasCalled(),
    pinchMoveNonCancelCalled: pMoveNonCancel.wasCalled(),
    pinchMoveCancelCalled: pMoveCancel.wasCalled(),
  };

  // 1-G: 縮放 (zoomWeekly 與雙指 pinch) 把 hoverIdx 夾回可視區並重寫讀數與 aria-label
  w.setWeeklyRange("8y");
  await flush();
  const earlyIdx = Math.min(rows.length - 1, Math.floor(st.start) + 2);
  st.hoverIdx = earlyIdx;
  st.crosshairOn = true;
  w.renderWeeklyReadout(earlyIdx);
  w.updateWeeklyAria();
  w.zoomWeekly(0.35, 1.0); // 以右端為錨點放大,讓 earlyIdx 落出可視區左界
  await flush();
  const afterZoomClamp = {
    earlyIdx,
    start: st.start,
    end: st.end,
    hoverIdx: st.hoverIdx,
    hoverDate: rows[st.hoverIdx][0],
    readout: text("chartreadout"),
    ariaLabel: cv.getAttribute("aria-label"),
  };

  // 雙指 pinch 同樣夾回
  w.setWeeklyRange("8y");
  await flush();
  st.hoverIdx = earlyIdx;
  st.crosshairOn = true;
  w.renderWeeklyReadout(earlyIdx);
  w.updateWeeklyAria();
  cv.dispatchEvent(makeTouchEv("touchstart", [
    { clientX: 600, clientY: 150 },
    { clientX: 700, clientY: 150 },
  ]));
  cv.dispatchEvent(makeTouchEv("touchmove", [
    { clientX: 500, clientY: 150 },
    { clientX: 800, clientY: 150 },
  ]));
  cv.dispatchEvent(makeTouchEv("touchend", []));
  await flush();
  const afterPinchClamp = {
    earlyIdx,
    start: st.start,
    end: st.end,
    hoverIdx: st.hoverIdx,
    hoverDate: rows[st.hoverIdx][0],
    readout: text("chartreadout"),
    ariaLabel: cv.getAttribute("aria-label"),
  };

  // A4: pinch 中 window blur 清除 st.pinch
  cv.dispatchEvent(makeTouchEv("touchstart", [
    { clientX: 600, clientY: 150 },
    { clientX: 700, clientY: 150 },
  ]));
  const pinchingBeforeBlur = !!st.pinch;
  w.dispatchEvent(new w.Event("blur"));
  const afterBlurPinch = { before: pinchingBeforeBlur, after: !!st.pinch };

  // A5: 刷新時保留全段手動線性刻度與手動縮放視窗
  const bar = el("chartbar");
  bar.querySelector('[data-range="all"]').click();
  await flush();
  const allAutoScale = st.scale;
  bar.querySelector('[data-scale="linear"]').click();
  await flush();
  await w.checkWeekly(true);
  await flush();
  const afterReloadAllLinear = { allAutoScale, range: st.range, scale: st.scale };

  w.setWeeklyRange("8y");
  w.setWeeklyScale("log");
  w.zoomWeekly(0.5, 0.5);
  await flush();
  const beforeReloadManual = { range: st.range, scale: st.scale, start: st.start, end: st.end };
  await w.checkWeekly(true);
  await flush();
  const afterReloadManual = { range: st.range, scale: st.scale, start: st.start, end: st.end };

  // E1 / E2 / E3 / E4: 無障礙同步與效能快取驗證
  w.setWeeklyRange("8y");
  await flush();
  const liveEl = el("chartlive");
  liveEl.textContent = "";

  // E2: 滑鼠移動與觸控不寫 #chartlive
  cv.dispatchEvent(new w.MouseEvent("mousemove", { clientX: 300, bubbles: true }));
  await flush();
  const liveAfterMouse = liveEl.textContent;
  cv.dispatchEvent(makeTouchEv("touchstart", [{ clientX: 320, clientY: 100 }]));
  await flush();
  const ariaAfterTouchStart = cv.getAttribute("aria-label");
  const dateAfterTouchStart = rows[st.hoverIdx][0];
  const liveAfterTouch = liveEl.textContent;
  cv.dispatchEvent(makeTouchEv("touchend", []));

  // E1: 拖曳中 aria-label 與當前 hoverIdx 同步(不晚一幀),且 mouseleave 清除目前檢視
  cv.dispatchEvent(new w.MouseEvent("mousedown", { button: 0, clientX: 300, bubbles: true }));
  let rectCallsDuringDrag = 0;
  const origGetRect = cv.getBoundingClientRect.bind(cv);
  cv.getBoundingClientRect = () => { rectCallsDuringDrag++; return origGetRect(); };
  w.dispatchEvent(new w.MouseEvent("mousemove", { clientX: 360, bubbles: true }));
  const dragHoverDate = rows[st.hoverIdx][0];
  const dragAria = cv.getAttribute("aria-label");
  // 第二次以後移動不再呼叫 syncWeeklyControls(已為 range===null)
  let pressedWrites = 0;
  const rangeBtn = bar.querySelector('[data-range="8y"]');
  const origBtnSetAttr = rangeBtn.setAttribute.bind(rangeBtn);
  rangeBtn.setAttribute = (k, v) => { if (k === "aria-pressed") pressedWrites++; return origBtnSetAttr(k, v); };
  w.dispatchEvent(new w.MouseEvent("mousemove", { clientX: 400, bubbles: true }));
  w.dispatchEvent(new w.MouseEvent("mousemove", { clientX: 420, bubbles: true }));
  rangeBtn.setAttribute = origBtnSetAttr;
  cv.getBoundingClientRect = origGetRect;
  w.dispatchEvent(new w.MouseEvent("mouseup", { bubbles: true }));

  // E1: 鍵盤檢視後 mouseleave 必須清除 aria-label 的「目前檢視」,同時驗證 E2 鍵盤寫入 #chartlive
  cv.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
  await flush();
  const liveAfterKey = liveEl.textContent;
  const keyDate = rows[st.hoverIdx][0];
  cv.dispatchEvent(new w.MouseEvent("mouseleave", { bubbles: false }));
  await flush();
  const ariaAfterLeave = cv.getAttribute("aria-label");

  // E1 快取: 相同狀態重呼 updateWeeklyAria 不重寫 setAttribute
  let ariaWrites = 0;
  const origCvSetAttr = cv.setAttribute.bind(cv);
  cv.setAttribute = (k, v) => { if (k === "aria-label") ariaWrites++; return origCvSetAttr(k, v); };
  w.updateWeeklyAria();
  w.updateWeeklyAria();
  cv.setAttribute = origCvSetAttr;

  // E3: 同尺寸重繪不重設 canvas width/height
  const wDesc = Object.getOwnPropertyDescriptor(w.HTMLCanvasElement.prototype, "width");
  const hDesc = Object.getOwnPropertyDescriptor(w.HTMLCanvasElement.prototype, "height");
  let resizeWrites = 0;
  Object.defineProperty(cv, "width", {
    get() { return wDesc.get.call(this); },
    set(v) { resizeWrites++; return wDesc.set.call(this, v); },
    configurable: true,
  });
  Object.defineProperty(cv, "height", {
    get() { return hDesc.get.call(this); },
    set(v) { resizeWrites++; return hDesc.set.call(this, v); },
    configurable: true,
  });
  w.drawWeeklyChart();
  w.drawWeeklyChart();
  delete cv.width;
  delete cv.height;

  // E4: 同 idx 不重建 #chartreadout.innerHTML
  const roEl = el("chartreadout");
  const roDesc = Object.getOwnPropertyDescriptor(w.Element.prototype, "innerHTML");
  let readoutWrites = 0;
  Object.defineProperty(roEl, "innerHTML", {
    get() { return roDesc.get.call(this); },
    set(v) { readoutWrites++; return roDesc.set.call(this, v); },
    configurable: true,
  });
  w.renderWeeklyReadout(st.hoverIdx);
  w.renderWeeklyReadout(st.hoverIdx);
  delete roEl.innerHTML;

  out.edge = {
    beforeWheel, afterHoriz, afterDiag, afterVert,
    beforeDrag, afterJitter, afterLeaveWhileDrag, afterPanOutside, afterMouseUp,
    afterBlurDrag, afterBlurPinch,
    idxAfterTouchStart, roAfterTouchStart, afterTouchVert, touchPreventSpy,
    afterZoomClamp, afterPinchClamp,
    afterReloadAllLinear, beforeReloadManual, afterReloadManual,
    a11yPerf: {
      liveAfterMouse, liveAfterTouch, liveAfterKey, keyDate,
      ariaAfterTouchStart, dateAfterTouchStart,
      dragHoverDate, dragAria, ariaAfterLeave,
      ariaWrites, resizeWrites, rectCallsDuringDrag, pressedWrites, readoutWrites,
    },
  };
}

if (scenario === "race_out_of_order") {
  // 1-H: 先發一個慢請求(最終失敗/404),再發一個快請求(成功);慢請求後到不得把週線打回月圖
  let resolveSlow;
  let callNum = 0;
  const goodBody = defaultPayload();
  customWeeklyHandler = () => {
    callNum++;
    if (callNum === 1) {
      return new Promise((resolve) => { resolveSlow = resolve; });
    }
    return okResp(goodBody);
  };
  const pSlow = w.checkWeekly(true);
  const pFast = w.checkWeekly(true);
  await pFast;
  const afterFast = { weeklyActive: w.isWeeklyActive(), chartmode: text("chartmode") };
  // 慢請求此時才以 404 回來
  resolveSlow(await deadResp(404));
  await pSlow;
  await flush();
  const afterSlowLate = {
    weeklyActive: w.isWeeklyActive(),
    chartmode: text("chartmode"),
    chartnoteText: text("chartnote"),
  };
  out.race = { afterFast, afterSlowLate };
}

process.stdout.write(JSON.stringify(out));
