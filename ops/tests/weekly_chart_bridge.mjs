/**
 * 週線互動圖橋接器 —— 在 jsdom 裡載入線上真的在跑的 `index.html`,
 * 透過假 fetch 跑真的 `load()` 與 `checkWeekly()`,並掛上可記錄的
 * Canvas 2D context,把 DOM 狀態、讀數列、月色帶顏色與互動結果吐成 JSON。
 *
 * 用法:
 *   node tests/weekly_chart_bridge.mjs <index.html> <scenario> [payload.json]
 *
 * 情境:
 *   ok | stale | http_404 | bad_json | bad_schema | empty_rows |
 *   single_row | missing_monthly | interactions
 */
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const [htmlPath, scenario, payloadPath] = process.argv.slice(2);
if (!htmlPath || !scenario) {
  console.error("用法: node weekly_chart_bridge.mjs <index.html> <scenario> [payload.json]");
  process.exit(2);
}

// 40 個月的 S&P 與 VIX,結尾固定在 2026-08(與 fixtures 一致)
const MONTHS = 40;
function isoMonths(n) {
  const out = [];
  for (let i = n - 1; i >= 0; i--) out.push(new Date(Date.UTC(2026, 7 - i, 15)));
  return out;
}
function yahooShape() {
  const ds = isoMonths(MONTHS);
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
function vixCsv() {
  const rows = ["DATE,HIGH,CLOSE"];
  for (const d of isoMonths(MONTHS)) {
    const ym = d.toISOString().slice(0, 7);
    for (const day of ["05", "15", "25"]) rows.push(`${ym}-${day},18.00,17.00`);
  }
  rows.push("2026-08-05,16.65,16.50");
  return rows.join("\n") + "\n";
}

function defaultPayload() {
  if (payloadPath) return JSON.parse(readFileSync(payloadPath, "utf8"));
  return {
    generated_at: "2026-08-05T12:00:00+00:00",
    note: "月水位由月頻引擎算出，週線只供圖表脈絡，不改變現金水位。",
    weekly: {
      columns: ["date", "sp_close", "vix_close", "vix_high"],
      rows: [
        ["2018-08-10", 2833.28, 13.16, 13.80],
        ["2020-03-20", 2304.92, 66.04, 85.47],
        ["2022-06-17", 3674.84, 31.13, 35.05],
        ["2024-08-09", 5344.16, 20.37, 65.73],
        ["2026-08-05", 6974.12, 23.80, 26.10],
      ],
    },
    monthly: {
      columns: ["ym", "cash", "mom_cash", "vix_cash"],
      rows: [
        ["2018-08", 0.0, 0.0, 0.0],
        ["2020-03", 1.0, 1.0, 1.0],
        ["2022-06", 0.6, 0.6, 0.42],
        ["2024-08", 0.42, 0.0, 0.42],
        ["2026-08", 0.6, 0.6, 0.24],
      ],
    },
  };
}

function makeWeeklyResponse() {
  const base = defaultPayload();
  switch (scenario) {
    case "ok":
    case "interactions":
      return { kind: "json", body: base };
    case "stale": {
      const cut = {
        ...base,
        weekly: {
          ...base.weekly,
          rows: base.weekly.rows.filter((r) => r[0] <= "2026-06-30"),
        },
        monthly: {
          ...base.monthly,
          rows: base.monthly.rows.filter((r) => r[0] <= "2026-06"),
        },
      };
      if (!cut.weekly.rows.length) {
        cut.weekly.rows = [["2026-06-26", 5900.0, 16.0, 18.0]];
        cut.monthly.rows = [["2026-06", 0.0, 0.0, 0.0]];
      }
      return { kind: "json", body: cut };
    }
    case "http_404":
      return { kind: "dead", status: 404 };
    case "bad_json":
      return { kind: "raw_text", text: "{broken json!!!" };
    case "bad_schema":
      return { kind: "json", body: { foo: "bar", weekly: { columns: ["bad"], rows: [[1, 2]] } } };
    case "empty_rows":
      return {
        kind: "json",
        body: {
          ...base,
          weekly: { columns: ["date", "sp_close", "vix_close", "vix_high"], rows: [] },
        },
      };
    case "single_row":
      return {
        kind: "json",
        body: {
          generated_at: "2026-08-05T12:00:00+00:00",
          note: base.note,
          weekly: {
            columns: ["date", "sp_close", "vix_close", "vix_high"],
            rows: [["2026-08-05", 6974.12, 23.80, 26.10]],
          },
          monthly: {
            columns: ["ym", "cash", "mom_cash", "vix_cash"],
            rows: [["2026-08", 0.6, 0.6, 0.24]],
          },
        },
      };
    case "missing_monthly":
      return {
        kind: "json",
        body: {
          generated_at: "2026-08-05T12:00:00+00:00",
          note: base.note,
          weekly: {
            columns: ["date", "sp_close", "vix_close", "vix_high"],
            rows: [
              ["2026-07-31", 6800.0, 17.0, 19.0],
              ["2026-08-05", 6974.12, 23.80, 26.10],
            ],
          },
          monthly: {
            columns: ["ym", "cash", "mom_cash", "vix_cash"],
            rows: [["2026-07", 0.3, 0.3, 0.0]],
          },
        },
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

function fakeFetch(url) {
  const u = String(url);
  if (u.includes("/pwa/weekly_chart.json")) {
    if (weeklyResp.kind === "json") return okResp(weeklyResp.body);
    if (weeklyResp.kind === "raw_text") return rawResp(weeklyResp.text);
    return deadResp(weeklyResp.status || 404);
  }
  if (u.includes("/pwa/vix_daily.csv")) return okResp(vixCsv(), false);
  if (u.includes("/pwa/sp_monthly.json")) return okResp(yahooShape());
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
    setLineDash(arr) { dash = Array.isArray(arr) ? arr.slice() : []; },
    fillRect(x, y, w, h) {
      check(x, y, w, h);
      log.fillRects.push({ x, y, w, h, fillStyle: String(ctx.fillStyle) });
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

const dom = new JSDOM(readFileSync(htmlPath, "utf8"), {
  runScripts: "dangerously",
  pretendToBeVisual: true,
  url: "http://localhost/",
  beforeParse(window) {
    window.fetch = (u, o) => fakeFetch(u, o);
    window.devicePixelRatio = 2;
    window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
    window.requestAnimationFrame = (cb) => window.setTimeout(() => cb(Date.now()), 0);
    Object.defineProperty(window.navigator, "serviceWorker", {
      value: { register: () => Promise.reject(new Error("bridge: SW 已停用")) },
      configurable: true,
    });
    const origGetCtx = window.HTMLCanvasElement.prototype.getContext;
    window.HTMLCanvasElement.prototype.getContext = function (type) {
      if (type === "2d") return rec.ctx;
      return origGetCtx ? origGetCtx.call(this, type) : null;
    };
    Object.defineProperty(window.HTMLCanvasElement.prototype, "clientWidth", {
      get() { return 720; },
      configurable: true,
    });
    Object.defineProperty(window.HTMLCanvasElement.prototype, "clientHeight", {
      get() { return 340; },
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
    svix: text("svix"),
    sma: text("sma"),
    ddbig: text("ddbig"),
    mainstate: text("mainstate"),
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
    chartreadoutText: text("chartreadout"),
    chartnoteText: text("chartnote"),
    canvasRole: cv.getAttribute("role"),
    canvasTabindex: cv.getAttribute("tabindex"),
    canvasAriaLabel: cv.getAttribute("aria-label"),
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

  // 挑 3 個關鍵日期(2008-10 金融海嘯、2020-03 疫情、最後一週),比對十字線讀數與色帶顏色
  const pickTargets = [
    rows.findIndex((r) => r[0].startsWith("2008-10")),
    rows.findIndex((r) => r[0].startsWith("2020-03")),
    rows.length - 1,
  ].filter((i) => i >= 0);

  const probes = [];
  for (const idx of pickTargets) {
    // 透過滑鼠移動到該索引對應的 clientX 位置
    const span = st.end - st.start;
    const iw = 720 - 48 - 10;
    const clientX = 48 + iw * (idx - st.start) / (span || 1);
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
  const drawnBands = [...new Set(rec.log.fillRects.map((r) => r.fillStyle))];
  const allBandsValid = drawnBands.length > 0 && drawnBands.every((c) => validBandColors.has(c));
  const riskColorOverflowMatchesFull = w.riskColor(1.2) === w.riskColor(1.0);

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
    allBandsValid,
    riskColorOverflowMatchesFull,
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
    coreAfterAllInteractions: coreSnapshot(),
  };
}

process.stdout.write(JSON.stringify(out));
