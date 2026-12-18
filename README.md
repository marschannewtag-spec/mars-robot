# 現金水位儀 · Cash-Weight Gauge

用「趨勢動能 × 真實 VIX」的**聯集**策略,計算 S&P 500 建議的現金比重(0–100%)。
純靜態 PWA — 沒有建置流程、沒有相依套件、沒有後端,丟上 GitHub Pages 就能跑。

**線上版:** https://marschannewtag-spec.github.io/mars-robot/

---

## 檔案結構

| 檔案 | 職責 |
|---|---|
| `index.html` | **整個 App** — CSS、HTML、JS 全部內嵌在這一個檔 |
| `sw.js` | Service Worker:HTML 網路優先、靜態檔快取優先、跨網域資料不介入 |
| `manifest.json` | PWA 安裝設定(自適應方向 `any`、深色 `#0C0D0F`) |
| `icon-192.png` / `icon-512.png` | App 圖示 |
| `ops/` | 維運專案:訊號引擎(真理來源)、資料管線、測試、健檢與年度報告 |
| `ops/pine/` | TradingView 版指標 + [執行層驗證步驟](ops/pine/README.md) |
| [`HANDOFF.md`](HANDOFF.md) | **換一台電腦接手**:環境、安裝、不在 repo 裡的東西、第一天該讀什麼 |
| [`CODEX.md`](CODEX.md) | **給非 Claude 的 AI 代理的維護契約**:哪些能改、哪些改了會讓工具靜默說謊 |

---

## ⚠ 維護第一守則:改完 `index.html` 一定要 bump SW 版本

`sw.js` 開頭:

```js
const CACHE = "cwgauge-vN";   // ← N 去 sw.js 看現在是多少;改一次 index.html 就 +1
```

不 bump 的話,已安裝的使用者可能繼續吃到舊殼。`activate` 事件會清掉所有非當前版本的快取。

---

## 策略邏輯

兩條腿各自算出建議現金,**取較高者**(聯集)。

**趨勢動能腿** — S&P 月收相對 12 月均線的乖離率:

| 乖離 | ≥ 0 | < 0 | < −3% | < −8% | < −13% |
|---|---|---|---|---|---|
| 現金 | 0% | 30% | 60% | 90% | 100% |

**VIX 領先腿** — 風險分數 `0.55×水位 + 0.30×36月z-score + 0.15×月內飆升`
(水位 = `(VIX−16)/9`,飆升 = `(當月最高 − 近6月均)/12`,三項皆先取 `max(·,0)`):

| 分數 | ≤0.5 | >0.5 | >1.0 | >1.8 | >2.6 | >3.4 |
|---|---|---|---|---|---|---|
| 現金 | 0% | 24% | 42% | 66% | 90% | 100% |

**兩腿的階梯不同,別互相套用。**

參數 `MA12 / lvl1.2` 由 1990–2010 樣本內選出。

⚠ **這裡原本寫「2011–2026 樣本外驗證 Calmar 1.25 > 買進持有 0.75」,那句是錯的**,
來自已被淘汰的「月均價」價格定義;改用月收盤後不成立。PWA 上的同一句已於 2026-08 移除,
這份 README 漏改了。誠實的數字是:OOS 2011–2023 窗口策略 Calmar **落後**買進持有
(0.435 vs 0.528,現金收益 0%/2%/4% 三種假設下都成立);全期優勢(0.337 vs 0.202)
由 2000–2002 與 2008 兩段主導。**這個工具是用報酬換回撤,不是兩者兼得。**
完整基準見 [`ops/CLAUDE.md`](ops/CLAUDE.md) 的「黃金基準」一節。

### 黃金基準不會被悄悄換掉

`ops/tests/fixtures/` 裡有六個檔案:三份**輸入快照**(S&P 日線、VIX 日線、
Shiller 月線)與兩份**黃金基準**(逐月訊號、績效指標),加上 CBOE 原始片段。
整套測試拿「現在算出來的」對「黃金基準」比,差異即視為 bug。

那個比法有一個天生的盲點:**同時**改程式與基準、或改輸入再重產基準,
整組測試會是綠的 —— 沒有任何比對型測試能從結果看出這件事。

所以每個檔案的 sha256 記在 [`ops/tests/fixtures/CHECKSUMS.txt`](ops/tests/fixtures/CHECKSUMS.txt),
由 `test_golden.py::test_the_frozen_fixtures_have_not_moved` 每次 CI 檢查。

> 它**不是**在禁止重產。Shiller 修訂歷史、CBOE 補回缺漏交易日,都是真的會
> 發生而且應該被接受的事。被禁止的是**讓它看起來沒發生過** ——
> 一個兩萬列的 CSV 改幾列,在 review 裡看起來像雜訊;一行 hash 變了不像。

真的需要重產時:

```bash
python ops/scripts/refresh_fixture_checksums.py
```

預設**只印出哪些 hash 會變、不寫檔**(要寫加 `--write`)。寫完之後,
commit 訊息要說清楚三件事:為什麼重產、哪些數字動了、**訊號層有沒有動**
(訊號層任何差異都是 bug,不是資料修訂)。

hash 算的是行尾正規化後(CRLF → LF)的內容 —— 否則 Windows 與 Linux
會得到不同答案,而那是環境差異,不是基準漂移。

---

## 資料來源(逐層自動退回)

瀏覽器抓不到 Yahoo / CBOE —— 它們不送 `Access-Control-Allow-Origin` 標頭。
2026-10 之前的解法是串免費 CORS 代理,而那些代理**已經全數失效**。

**現在的解法:這個 repo 自己發布資料。** 每日 workflow 在 server 端抓
(沒有 CORS 問題),寫成 PWA 現有解析器就讀得懂的格式,推到 `ops-data` 分支:

```
ops/data/pwa/sp_monthly.json     Yahoo chart JSON 的子集,每月最後一個交易日
ops/data/pwa/vix_daily.csv       DATE,HIGH,CLOSE,近 14 年
ops/data/pwa/vix_today.json      CBOE 盤中延遲報價(交易時段由 intraday-vix.yml 更新)
ops/data/pwa/weekly_chart.json   1990 起週線脈絡與月頻水位色帶(唯讀圖表,不改核心水位)
```

瀏覽器直接讀 `raw.githubusercontent.com` —— 那個網域送 `ACAO: *`。
**不需要代理、不需要金鑰、不需要自架 Cloudflare Worker。**

**VIX**:CBOE 官方 `VIX_History.csv`(1990 起)→ 鏡像到上面那個 CSV。
2026-10-19 從 GitHub `datasets/finance-vix` 換過來 —— 那份鏡像自 2026-09-22
起凍結,但仍回 HTTP 200,所以只有新鮮度看得出來。

**S&P 趨勢腿**,逐層自動退回:

1. **自有 Cloudflare Worker**(選填)— 使用者在 UI 填網址,存 localStorage。回傳 Yahoo chart JSON 格式。
2. **TwelveData**(選填)— 使用者填 API key。盤中即時 SPY。
3. **本專案資料鏡像** ← **預設路徑**,也是上面兩層失敗時的退回點。
4. **Yahoo `^GSPC` 經 CORS 代理** — 2026-10 實測已全死,留著是因為它哪天會回來。
5. **Shiller 月頻**(保底)— 永遠可用,但那是**月均價**定義,與回測基準不同,畫面會顯示警示列。

每一層失敗都往下掉,**不跳過任何一層**(`ops/tests/test_source_chain.py` 在
jsdom 裡跑真的那支 `fetchSP`,用假的 fetch 控制每層死活逐一驗證)。

**逾時保護:** 每個請求單次上限 7–12 秒,第 4 層整段有 12 秒總預算。
實測冷啟動(繞過快取、跨來源):**135ms**。

### 已知不可用的來源(別再加回來)

- **Stooq** — 不送 CORS 標頭,瀏覽器直連必失敗;經代理則回傳擋爬蟲的 HTML(HTTP 200 但不是 CSV)。已於 2026-08 移除。
- **FRED `fredgraph.csv`** — 不送 CORS 標頭,瀏覽器無法直接讀。
- 體制層另外實測失敗的七個來源(MacroMicro、AAII、FINRA、TradingEconomics、財政部 383、國發會網站直連、證交所 OpenAPI)逐項理由見 [`ops/CLAUDE.md`](ops/CLAUDE.md)。

---

## 市場體制與早期警訊(輔助層 · 2026-08 新增)

主畫面下方多一塊面板,回答兩個問題:

1. **目前哪個市場是金融主體** — 對每一對市場算「跟隨者今日報酬 ~ 領先者前一交易日報酬」的 R²,加總後最高者即主體。實測(近兩年、6 個市場):美國 **0.763** ≫ 歐洲 0.159 ≫ 其餘 <0.05,而美國當跟隨者時全部 ≤0.021 —— 沒有市場帶得動美國。
2. **六條外部早期警訊** — 情緒極端貪婪、廣度背離、強度背離、信用需求轉弱、避險需求上升、台灣景氣過熱。

> ⚠ **這層不參與現金水位計算,而且是刻意的。**
> `cash = max(趨勢腿, VIX腿)` 由 440 個月的凍結黃金基準釘住,那是判斷「有沒有改壞」的唯一依據;
> 而新訊號的資料只有 250 天歷史。把它併進去會同時毀掉基準與驗證能力。
> 六條門檻**未經回測**,是常識性極端值,面板上已寫明。由三個測試從三個角度釘死這條邊界。

資料由每日 workflow 產生 `signals.json` 推到 `ops-data` 分支,PWA 從 `raw.githubusercontent.com` 讀(那是少數會送 `Access-Control-Allow-Origin: *` 的來源)。**抓不到就整塊隱藏**,不報錯、不佔版面。

---

## 本機開發

沒有建置流程,但**必須用 http:// 開**(Service Worker 和跨網域 fetch 在 `file://` 下不會動):

```bash
python -m http.server 8765
```

然後開 http://localhost:8765 。

改完 JS 後如果行為沒變,先確認 SW 沒有餵你舊檔 — DevTools → Application → Service Workers → Unregister,或直接 bump `CACHE` 版本號。

---

## 已知限制

- **月頻訊號,非日內。** 趨勢腿用月收算 MA12。
- **價格定義是「月收盤」**(2026-08 定案)。Shiller 資料集的 `SP500` 欄是
  「當月每日收盤的**平均價**」—— 已實測與 Yahoo 月均價差異精確為 0.00。
  兩種定義在 17.3% 的月份會給出不同的現金建議,乖離率最大差 10.19 個百分點。
  退回 Shiller 時畫面會出現黃色警示列,不會無聲切換。
- **這個工具是用報酬換回撤,不是兩者兼得。** 1990–2026 月收盤回測(現金不計息):
  最大回撤 -25.8% vs 買進持有 -52.6%,但年化 7.5% 低於買進持有 9.0%。
- **「距高點」的回看區間隨資料源而變** — 走本專案鏡像可回看到 1970(鏡像發的是全段歷史),退回 Shiller 可到 1871,走 Yahoo 代理則只有約 10 年。UI 左上角會標示實際區間,別把「距 10 年高點」讀成「距歷史高點」。
- **現金水位本身不含信用利差** — 純信用事件預警未納入計算。信用面只在下方「早期警訊」面板以 CNN 的垃圾債需求子指標**間接**觀察,而那一層不參與水位計算。(FRED HY-OAS 的管線曾經存在但從未接上出海口,已於 2026-08 移除。)
- **免費 CORS 代理已經全死** — 但那不再影響你:趨勢腿的預設路徑是本專案的資料鏡像(第 3 層),代理退到第 4 順位。健檢仍然每天探測它,只是在鏡像正常時不當成異常。
- 本機快取(`localStorage`)存的是 VIX 原文 + S&P 月序列,**實測 222 KB**(2026-10-19 於線上版量測;改用鏡像之前是約 550 KB)。
- **僅供研究,非投資建議,盈虧自負。**

---

## 資料源致謝

[CBOE VIX 歷史資料](https://www.cboe.com/tradable_products/vix/vix_historical_data/) ·
[Yahoo Finance ^GSPC](https://finance.yahoo.com/quote/%5EGSPC) ·
[s-and-p-500](https://github.com/datasets/s-and-p-500) ·
[Twelve Data](https://twelvedata.com)

> 2026-10-19 之前 VIX 走的是 [finance-vix](https://github.com/datasets/finance-vix)
> —— CBOE 這份檔案的 GitHub 鏡像。它自 2026-09-22 起停止更新(但仍回 HTTP 200),
> 所以改成直接抓上游。重疊的 9,278 個交易日 CLOSE 逐筆比對 0 筆不同。
