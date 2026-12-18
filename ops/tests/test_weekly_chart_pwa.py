"""階段 4:週線互動圖 PWA 消費端契約與行為測試。

在 jsdom 裡載入線上真的在跑的 `index.html`,透過 `weekly_chart_bridge.mjs`
驗證六組規格不變量:
  1. 失敗即靜默:404 / 壞 JSON / 結構錯 / 空資料 → 退回月圖(標「月頻檢視」)、無錯誤、上方讀數逐字不變
  2. 週線正常:十字線讀數與 weekly 資料對得上(挑 3 個日期)、月色帶顏色 = riskColor(monthly cash)、cash=0 不畫
  3. 新鮮度:一律顯示週線最後日期;週線月份早於上方讀數 → 琥珀色行出現;同月 → 不出現;缺月水位說「缺資料」不畫 0%
  4. 硬邊界:圖的程式不寫任何核心讀數節點、不呼叫核心計算(照 test_pwa_regime_layer_does_not_touch_the_cash_number)
  5. 互動與無障礙:區間切換(3年/8年/15年/全段預設對數)、線性/對數切換、鍵盤左右鍵逐週移動、縮放邊界、VIX 切換、n=1 不除零
  6. 路徑與文件契約:OPS_WEEKLY 對齊 publish_pwa.py、CODEX.md §4.1 同步
  7. 讀數列在窄螢幕不得把「現金 %」藏起來(CSS 靜態守衛;寬度實測在瀏覽器做)
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from conftest import INDEX, OPS_ROOT, REPO_ROOT, require_js_bridge
import publish_pwa

BRIDGE = Path(__file__).resolve().parent / "weekly_chart_bridge.mjs"
CODEX = REPO_ROOT / "CODEX.md"


@pytest.fixture(scope="module")
def html() -> str:
    return INDEX.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def fixtures_weekly_json(tmp_path_factory, sp_daily: pd.DataFrame, vix_daily: pd.DataFrame) -> Path:
    """用凍結 fixtures 產出真實的 weekly_chart.json 給 jsdom 互動測試用(完全離線)。"""
    payload = publish_pwa.weekly_chart_payload(sp_daily, vix_daily)
    p = tmp_path_factory.mktemp("weekly") / "weekly_chart.json"
    p.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return p


def _run(scenario: str, payload_path: Path | None = None) -> dict:
    require_js_bridge(
        "跑線上真的那支 index.html 週線互動圖:404/壞 JSON 靜默退回月圖、"
        "十字線讀數、月色帶顏色、新鮮度警告、區間/對數/鍵盤互動。失去它,"
        "互動圖壊掉或蓋掉上方讀數都不會被抓到。"
    )
    args = ["node", str(BRIDGE), str(INDEX), scenario]
    if payload_path is not None:
        args.append(str(payload_path))
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=OPS_ROOT,
        timeout=180,
    )
    if proc.returncode != 0:
        pytest.fail(f"weekly_chart 橋接器失敗(情境 {scenario}):\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def ok_run(fixtures_weekly_json: Path) -> dict:
    return _run("ok", fixtures_weekly_json)


@pytest.fixture(scope="module")
def interactions_run(fixtures_weekly_json: Path) -> dict:
    return _run("interactions", fixtures_weekly_json)


# ==========================================================================
# 1. 失敗即靜默:404 / 壞 JSON / 結構錯 / 空資料 → 退回月圖、無錯誤、上方逐字相同
# ==========================================================================

@pytest.mark.parametrize("scenario", ["http_404", "bad_json", "bad_schema", "empty_rows"])
def test_weekly_failure_silently_falls_back_to_monthly_without_touching_core(
    scenario: str, ok_run: dict
) -> None:
    """週線檔抓不到、JSON 壞、結構錯或全空 → 退回月圖(標「月頻檢視」)、無錯誤、上方讀數與有週線時逐字相同。"""
    got = _run(scenario)
    ch = got["chart"]

    assert not ch["weeklyActive"], f"[{scenario}] 失敗時不該進入週線模式:{ch}"
    assert ch["chartmode"] == "月頻檢視", f"[{scenario}] 退回月圖時標題旁必須標「月頻檢視」:{ch['chartmode']!r}"
    assert not ch["chartbarOn"], f"[{scenario}] 月頻退回時週線控制列不該顯示"
    assert not ch["chartreadoutOn"], f"[{scenario}] 月頻退回時週線十字線讀數列不該顯示"
    assert not ch["chartstaleOn"], f"[{scenario}] 沒有週線資料時不該亮「週線舊」警告"
    assert ch["clears"] >= 1, f"[{scenario}] 沒有退回繪製月圖(canvas 從未畫過)"
    assert not ch["hasNaN"], f"[{scenario}] 月圖繪製出現 NaN"

    # 絕不顯示錯誤
    assert got["core"]["errDisplay"] == "none", f"[{scenario}] 週線失敗竟亮了錯誤列:{got['core']}"
    assert got["core"]["errText"] == "", f"[{scenario}] 錯誤列不該有文字:{got['core']}"

    # 上方讀數與正常載入週線時逐字相同
    assert got["core"] == ok_run["core"], (
        f"[{scenario}] 週線失敗時上方讀數與有週線時不同:\n  fail={got['core']}\n  ok  ={ok_run['core']}"
    )


# ==========================================================================
# 2. 週線正常:十字線讀數對得上(3 個日期) + 月色帶顏色 = riskColor(monthly cash)
# ==========================================================================

def test_crosshair_readout_matches_weekly_data_on_three_dates(interactions_run: dict) -> None:
    """挑 3 個橫跨不同時期的日期,十字線讀數必須與 weekly/monthly 資料逐項對得上。"""
    probes = interactions_run["interactions"]["probes"]
    assert len(probes) == 3, f"預期檢查 3 個日期,實際 {len(probes)}"

    for p in probes:
        ro = p["readout"]
        assert p["date"] in ro, f"讀數列缺少日期 {p['date']}:{ro!r}"
        expected_sp = f"{round(p['sp']):,}"
        assert f"S&P {expected_sp}" in ro, f"S&P 讀數不符(預期 {expected_sp}):{ro!r}"
        assert f"VIX {p['vixClose']:.1f}(週高 {p['vixHigh']:.1f})" in ro, (
            f"VIX 讀數不符(預期 {p['vixClose']:.1f} / {p['vixHigh']:.1f}):{ro!r}"
        )
        m = p["monthly"]
        assert m is not None
        pct = round(m["cash"] * 100)
        assert f"現金 {pct}%" in ro, f"現金水位不符(預期 {pct}%):{ro!r}"
        if m["cash"] > 0:
            if m["mom"] > m["vix"]:
                assert "(趨勢腿)" in ro, f"應標趨勢腿:{ro!r}"
            elif m["vix"] > m["mom"]:
                assert "(VIX腿)" in ro, f"應標 VIX 腿:{ro!r}"
            else:
                assert "(雙腿)" in ro, f"應標雙腿:{ro!r}"


def test_monthly_bands_use_riskColor_and_skip_zero_cash(html: str, interactions_run: dict) -> None:
    """月背景色帶必須使用 riskColor(monthly cash) 並跳過 cash=0。"""
    inter = interactions_run["interactions"]
    assert inter["allBandsValid"], (
        f"畫出的月色帶出現非 riskColor(monthly cash) 的顏色:{inter['drawnBands']}"
    )
    assert len(inter["drawnBands"]) >= 3, (
        f"全段歷史至少應有多種現金水位色階,實際只畫出 {inter['drawnBands']}"
    )
    # 從 :root 的 --rose 解析 RGB,避免測試裡硬編第二份副本與 index.html 漂移
    m_rose = re.search(r"--rose\s*:\s*#([0-9a-fA-F]{6})", html)
    assert m_rose, "在 index.html 找不到 :root 的 --rose"
    hx = m_rose.group(1)
    rose_rgb = f"{int(hx[0:2], 16)},{int(hx[2:4], 16)},{int(hx[4:6], 16)}"

    # 檢查 2008-10 (cash=1.0 -> rose) 與 2020-03 (cash=1.0 -> rose) 色帶真的出現在畫布上
    rose_band = next(p["expectedBandColor"] for p in inter["probes"] if p["monthly"]["cash"] == 1.0)
    assert rose_band.startswith(f"rgba({rose_rgb},"), f"cash=1.0 應對應 --rose ({rose_rgb}):{rose_band}"
    assert rose_band in inter["drawnBands"], (
        f"100% 現金的 rose 色帶 {rose_band} 沒有畫出來:{inter['drawnBands']}"
    )
    assert inter["riskColorOverflowMatchesFull"], "riskColor(>1) 回退色與 riskColor(1.0) 不一致"
    # cash=0 絕不能畫出 teal 色帶
    for c in inter["drawnBands"]:
        assert not c.startswith("rgba(94,234,212,"), (
            f"cash=0 的月份不該畫背景色帶,卻出現 teal:{c}"
        )


def test_weekly_band_alpha_scales_monotonically_with_cash_and_skips_zero(
    interactions_run: dict,
) -> None:
    """階段 5 週線背景色帶可分辨度:
      - cash=0 不畫(回傳 null,畫布無對應色帶)
      - 透明度隨 cash 單調不減,且高水位(100%)嚴格比小減碼(24%)更不透明,
        落在約 0.12–0.30 範圍內,且確實畫在畫布上
    """
    inter = interactions_run["interactions"]
    entries = inter["bandByCash"]
    assert entries and entries[0]["cash"] == 0, f"樣本缺少 cash=0:{entries}"
    assert entries[0]["color"] is None, f"cash=0 必須不畫(null),實際:{entries[0]}"

    pos = [e for e in entries if e["cash"] > 0]
    assert len(pos) >= 5, f"正現金水位階梯只有 {len(pos)} 階,不足以驗證單調性:{pos}"

    rgba_re = re.compile(r"^rgba\(\d+,\d+,\d+,([\d.]+)\)$")
    parsed: list[tuple[float, float, str]] = []
    for e in pos:
        m = rgba_re.fullmatch(e["color"] or "")
        assert m, f"cash={e['cash']} 的色帶格式不是 rgba(r,g,b,a):{e['color']!r}"
        alpha = float(m.group(1))
        assert 0.12 <= alpha <= 0.30, (
            f"cash={e['cash']} 的色帶 alpha={alpha} 超出 0.12–0.30 規格範圍"
        )
        parsed.append((e["cash"], alpha, e["color"]))

    # 單調不減
    for (c0, a0, _), (c1, a1, _) in zip(parsed, parsed[1:]):
        assert a1 >= a0, (
            f"色帶透明度未隨現金水位單調不減:cash={c0} alpha={a0} > cash={c1} alpha={a1}"
        )

    # 嚴格拉開小減碼與全現金的差距(避免退回定值 0.18 仍靜靜通過)
    lo_cash, lo_alpha, lo_col = parsed[0]
    hi_cash, hi_alpha, hi_col = parsed[-1]
    assert hi_alpha - lo_alpha >= 0.08, (
        f"全現金({hi_cash*100:.0f}%, alpha={hi_alpha})與小減碼({lo_cash*100:.0f}%, alpha={lo_alpha})"
        "透明度差距過小,在暗底上仍分不出來"
    )
    # 確認畫布上真的畫出了高、低兩種透明度的色帶
    assert lo_col in inter["drawnBands"], f"低水位色帶 {lo_col} 未出現在畫布:{inter['drawnBands']}"
    assert hi_col in inter["drawnBands"], f"高水位色帶 {hi_col} 未出現在畫布:{inter['drawnBands']}"


def test_canvas_respects_dpr_and_css_height_without_squashing(ok_run: dict) -> None:
    """devicePixelRatio 縮放且繪圖高 == CSS 高(修掉原本 190px vs 200 壓扁)。"""
    ch = ok_run["chart"]
    assert ch["dpr"] == 2
    assert ch["canvasWidth"] == ch["clientWidth"] * ch["dpr"]
    assert ch["canvasHeight"] == ch["clientHeight"] * ch["dpr"]
    assert 320 <= ch["clientHeight"] <= 360, f"桌機圖高應在 320–360px:{ch['clientHeight']}"
    assert not ch["hasNaN"]


# ==========================================================================
# 3. 新鮮度:必顯示週線最後日期;早於上方讀數月份 → 琥珀色行;同月 → 不出現
# ==========================================================================

def test_freshness_warns_when_weekly_month_is_older_than_core_readout(
    fixtures_weekly_json: Path, ok_run: dict
) -> None:
    """週線最後日期月份早於上方讀數 → 琥珀色行出現;同月 → 不出現。"""
    # 同月 (2026-08 vs 2026-08): 顯示最後日期,不亮警告
    assert ok_run["chart"]["weeklyActive"]
    assert "2026-08-05" in ok_run["chart"]["chartasof"], (
        f"圖上必須顯示週線最後日期:{ok_run['chart']['chartasof']!r}"
    )
    assert not ok_run["chart"]["chartstaleOn"], (
        f"週線與上方讀數同月時不該亮過期行:{ok_run['chart']['chartstaleText']!r}"
    )
    assert ok_run["chart"]["chartstaleText"] == ""

    # 週線停在 2026-06,上方讀數在 2026-08 → 必須亮琥珀色行
    stale = _run("stale", fixtures_weekly_json)
    ch = stale["chart"]
    assert ch["weeklyActive"]
    assert "2026-06" in ch["chartasof"], f"圖上必須顯示週線最後日期:{ch['chartasof']!r}"
    assert ch["chartstaleOn"], "週線月份早於上方讀數時必須亮琥珀色行 #chartstale"
    assert re.fullmatch(r"週線資料停在 2026-06-\d{2},比上方讀數舊", ch["chartstaleText"]), (
        f"新鮮度文案不符規格:{ch['chartstaleText']!r}"
    )


def test_missing_monthly_entry_renders_as_missing_not_zero() -> None:
    """缺資料與沒觸發必須長得不一樣:該週月份不在 monthly 表裡 → 顯示「缺資料」,不准畫成 0%。"""
    got = _run("missing_monthly")
    ro = got["chart"]["chartreadoutText"]
    assert "缺資料" in ro, f"缺月水位時應標示缺資料:{ro!r}"
    assert "現金 0%" not in ro, f"缺月水位被偷畫成 0%:{ro!r}"


# ==========================================================================
# 4. 硬邊界:圖的程式不寫任何核心讀數節點、不呼叫核心計算
# ==========================================================================

def test_weekly_chart_layer_does_not_touch_core_readouts(
    html: str, interactions_run: dict
) -> None:
    """照 test_pwa_regime_layer_does_not_touch_the_cash_number 的做法釘死硬邊界。"""
    start = html.index("const OPS_WEEKLY=")
    end = html.index("checkWeekly();") + len("checkWeekly();")
    block = html[start:end]

    core_ids = [
        "bigpct", "verdict", "momcash", "vixcash", "tmark", "tval", "tfill",
        "allin", "svix", "sma", "ddbig", "mainstate", "asof", "momdesc",
        "vixdesc", "mompill", "vixpill", "defnote", "lagnote", "opsnote",
        "srcnote", "tempstate", "err",
    ]
    touched = [i for i in core_ids if f'$("{i}")' in block or f'getElementById("{i}")' in block]
    assert not touched, f"週線互動圖程式碼碰到了核心讀數節點:{touched}"

    for fn in ("momCash", "vixCash", "compute(", "renderTemp", "render("):
        assert fn not in block, f"週線互動圖程式碼呼叫了核心函式 {fn}"

    # 執行期驗證:做完所有區間/對數/鍵盤/滾輪/VIX 互動後,上方讀數逐字不變
    assert interactions_run["interactions"]["coreAfterAllInteractions"] == interactions_run["core"]


def test_honesty_caption_is_always_present(html: str, ok_run: dict) -> None:
    """誠實度說明固定存在於圖下方。"""
    want = "背景色塊是月頻引擎算出的現金水位;週線價格只是脈絡，不改變上方的現金水位"
    assert want in html
    assert want in ok_run["chart"]["chartnoteText"]


# ==========================================================================
# 5. 互動:區間切換 / 對數與線性 / 鍵盤左右鍵 / 縮放邊界 / VIX 切換 / n=1 邊界
# ==========================================================================

def test_range_scale_keyboard_zoom_and_vix_interactions(interactions_run: dict) -> None:
    inter = interactions_run["interactions"]
    ch = interactions_run["chart"]

    # 初始預設為 8 年、線性、VIX 關
    assert ch["range"] == "8y"
    assert ch["scale"] == "linear"
    assert ch["showVix"] is False
    assert ch["canvasRole"] == "img"
    assert ch["canvasTabindex"] == "0"
    assert "線性刻度" in ch["canvasAriaLabel"]

    # 區間切換改變可見範圍: 3y < 8y < 15y < all
    span_3y = inter["after3y"]["end"] - inter["after3y"]["start"]
    span_8y = inter["after8y"]["end"] - inter["after8y"]["start"]
    span_15y = inter["after15y"]["end"] - inter["after15y"]["start"]
    span_all = inter["afterAll"]["end"] - inter["afterAll"]["start"]
    assert 100 < span_3y < span_8y < span_15y < span_all, (
        f"區間寬度未嚴格遞增: 3y={span_3y}, 8y={span_8y}, 15y={span_15y}, all={span_all}"
    )
    assert inter["afterAll"]["start"] == 0
    assert inter["after3y"]["ariaLabel"] != inter["afterAll"]["ariaLabel"]

    # 全段預設對數刻度,且切回線性會真正改變繪圖 Y 座標與 aria-label
    assert inter["afterAll"]["scale"] == "log"
    assert inter["afterAll"]["logPressed"] == "true"
    assert "對數刻度" in inter["afterAll"]["ariaLabel"]

    assert inter["afterLinear"]["scale"] == "linear"
    assert inter["afterLinear"]["linearPressed"] == "true"
    assert inter["afterLinear"]["logPressed"] == "false"
    assert "線性刻度" in inter["afterLinear"]["ariaLabel"]
    assert len(inter["afterAll"]["spLineLogYs"]) == 5, (
        f"對數刻度沒有畫出 S&P 曲線:{inter['afterAll']['spLineLogYs']}"
    )
    assert len(inter["afterLinear"]["spLineLinearYs"]) == 5, (
        f"線性刻度沒有畫出 S&P 曲線:{inter['afterLinear']['spLineLinearYs']}"
    )
    assert inter["afterAll"]["spLineLogYs"] != inter["afterLinear"]["spLineLinearYs"], (
        "切換對數/線性後 S&P 繪圖 Y 座標沒有改變"
    )
    assert inter["afterAll"]["spLineLogYs"][0] < inter["afterLinear"]["spLineLinearYs"][0], (
        "對數刻度下 1990 低價點應比線性刻度畫得更高(較小 Y 像素)"
    )

    # 鍵盤左右鍵逐週移動十字線
    assert inter["afterLeft"]["idx"] == inter["beforeKeyIdx"] - 1
    assert inter["afterLeft"]["text"] != inter["beforeKeyText"]
    assert inter["afterLeft2"]["idx"] == inter["beforeKeyIdx"] - 2
    assert inter["afterRight"]["idx"] == inter["beforeKeyIdx"] - 1
    assert inter["afterRight"]["text"] == inter["afterLeft"]["text"]
    assert "目前檢視" in inter["afterLeft"]["ariaLabel"]

    # 滑鼠滾輪縮放與邊界夾限
    assert inter["afterZoomIn"]["span"] < inter["spanBeforeWheel"]
    assert inter["afterMaxZoomIn"]["span"] >= 12
    assert inter["afterMaxZoomIn"]["start"] >= 0
    assert inter["afterMaxZoomOut"]["start"] == 0
    assert inter["afterMaxZoomOut"]["end"] == inter["afterMaxZoomOut"]["maxIdx"]

    # VIX 副軸切換
    assert inter["afterVixOn"]["showVix"] is True
    assert inter["afterVixOn"]["vixPressed"] == "true"
    assert inter["afterVixOn"]["hasDashedVixStroke"] is True
    assert "含 VIX" in inter["afterVixOn"]["ariaLabel"]


def test_single_row_boundary_never_divides_by_zero() -> None:
    """n=1 邊界不可除零或產生 NaN。"""
    got = _run("single_row")
    assert got["chart"]["weeklyActive"]
    assert not got["chart"]["hasNaN"], "單筆週線繪製產生了 NaN"
    assert "2026-08-05" in got["chart"]["chartreadoutText"]


# ==========================================================================
# 6. URL / CODEX.md §4.1 契約(OPS_WEEKLY 走 raw.githubusercontent,SW 不快取)
# ==========================================================================

def test_ops_weekly_url_matches_publish_pwa_and_is_cross_origin(html: str) -> None:
    """OPS_WEEKLY 必須對齊 publish_pwa.py 的輸出路徑,且位於 raw.githubusercontent (SW 不快取)。"""
    m = re.search(r'const OPS_WEEKLY\s*=\s*"([^"]+)"', html)
    assert m, "index.html 找不到 OPS_WEEKLY"
    url = m.group(1)

    rel = (publish_pwa.PWA_DIR / publish_pwa.WEEKLY_CHART).relative_to(REPO_ROOT).as_posix()
    assert url.endswith(rel), f"OPS_WEEKLY={url} 與 publish_pwa 寫出的 {rel} 對不上"
    assert "/ops-data/" in url, "必須讀 ops-data 分支"
    assert url.startswith("https://raw.githubusercontent.com/"), (
        "必須來自 raw.githubusercontent.com(跨網域,SW 分支①放行不快取且送 ACAO:*)"
    )


def test_codex_section_4_1_lists_new_chart_ids() -> None:
    """CODEX.md §4.1 必須同步列出所有新增的圖表 DOM id。"""
    text = CODEX.read_text(encoding="utf-8")
    sec = text[text.index("### 4.1"):text.index("### 4.2")]
    for dom_id in (
        "chart", "chartpanel", "chartmode", "chartasof", "chartstale",
        "chartbar", "chartvix", "chartreadout", "chartnote",
    ):
        assert dom_id in sec, f"CODEX.md §4.1 漏列了 DOM id: {dom_id}"


def test_readout_line_wraps_instead_of_hiding_the_cash_value() -> None:
    """讀數列最後一段是「現金 %」—— 整行裡最重要的那個數字。

    第一版寫成 `white-space:nowrap; overflow-x:auto` 並把捲軸藏起來。`實測`(2026-12-19,
    375px):scrollWidth 320 > clientWidth 305,被藏起來的 15px 正好是現金水位。
    jsdom 沒有版面引擎量不到寬度,所以這條只能釘住造成隱藏的那兩個宣告;
    真正的寬度驗證在瀏覽器實看時做。
    """
    html = INDEX.read_text(encoding="utf-8")
    style = html[html.index("<style>"):html.index("</style>")]
    style = re.sub(r"/\*.*?\*/", "", style, flags=re.S)  # 註解裡寫「為什麼不准 nowrap」不算違規
    # 掃**每一個**選到 .chartreadout 本身的規則(含 @media 覆寫),不只第一個
    rules = re.findall(r"\.chartreadout\s*\{[^}]*\}", style)
    assert rules, "找不到 .chartreadout 的 CSS 規則"
    hide = re.compile(r"overflow(?:-x)?\s*:\s*(?:auto|hidden|scroll|clip)")
    for rule in rules:
        assert not re.search(r"white-space\s*:\s*nowrap", rule), \
            f"讀數列不得 nowrap:窄螢幕會把最後的現金 % 擠到看不見的地方 —— {rule}"
        assert not hide.search(rule), f"讀數列不得橫向捲動/裁切:藏起來的正好是現金 % —— {rule}"
