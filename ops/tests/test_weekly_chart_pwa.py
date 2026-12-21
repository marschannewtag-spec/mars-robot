"""階段 4:週線互動圖 PWA 消費端契約與行為測試。

在 jsdom 裡載入線上真的在跑的 `index.html`,透過 `weekly_chart_bridge.mjs`
驗證下列規格不變量:
  - 失敗即靜默:404 / 壞 JSON / 結構錯 / 空資料 / 單邊壞值 / 無效日曆日期 → 退回月圖(標「月頻檢視」)、無錯誤、上方讀數逐字不變
  - 週線正常:十字線讀數與 weekly 資料對得上、月色帶顏色與透明度單調遞增且跳過 cash=0、Canvas 色票與 :root 對帳
  - 新鮮度:必顯示週線最後日期;月份落後 / 逾 10 天 / 時點錯位 → #chartstale 出現;缺月水位說「缺資料」不畫 0%
  - 硬邊界:圖的程式不寫任何核心讀數節點、不呼叫核心計算(照 test_pwa_regime_layer_does_not_touch_the_cash_number)
  - 互動、無障礙與效能:區間/刻度重載保留、滾輪/拖曳/觸控/縮放邊界、鍵盤 aria-live 播報、同尺寸不重建 canvas、讀數列窄螢幕不隱藏現金 %
  - 路徑與文件契約:OPS_WEEKLY 對齊 publish_pwa.py、WEEKLY_STALE_DAYS 對齊 config.yml、CODEX.md §4.1 同步
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pandas as pd
import pytest

import yaml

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


def _run(scenario: str, payload_path: Path | None = None, now_iso: str | None = None) -> dict:
    require_js_bridge(
        "跑線上真的那支 index.html 週線互動圖:404/壞 JSON 靜默退回月圖、"
        "十字線讀數、月色帶顏色、新鮮度警告、區間/對數/鍵盤互動。失去它,"
        "互動圖壊掉或蓋掉上方讀數都不會被抓到。"
    )
    args = ["node", str(BRIDGE), str(INDEX), scenario]
    if payload_path is not None or now_iso is not None:
        args.append(str(payload_path) if payload_path is not None else "")
    if now_iso is not None:
        args.append(now_iso)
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
    assert ch["chartnavHidden"] is True, f"[{scenario}] 月頻退回時底部總覽軸必須收起來,不留空白"
    assert not ch["chartstaleOn"], f"[{scenario}] 沒有週線資料時不該亮「週線舊」警告"
    # 1-H: 月頻退回時 #chartnote 改為月圖文案,且保留「不改變上方的現金水位」語意
    assert "不改變上方的現金水位" in ch["chartnoteText"], f"[{scenario}] 月圖退回漏掉誠實度文案:{ch['chartnoteText']!r}"
    assert "週線" not in ch["chartnoteText"], f"[{scenario}] 月頻退回時 #chartnote 仍寫週線:{ch['chartnoteText']!r}"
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
    # 從 :root 解析 --rose 與 --teal RGB,避免測試裡硬編第二份副本與 index.html 漂移(B5)
    def _root_rgb(token: str) -> str:
        m = re.search(re.escape(token) + r"\s*:\s*#([0-9a-fA-F]{6})", html)
        assert m, f"在 index.html 找不到 :root 的 {token}"
        hx = m.group(1)
        return f"{int(hx[0:2], 16)},{int(hx[2:4], 16)},{int(hx[4:6], 16)}"

    rose_rgb = _root_rgb("--rose")
    teal_rgb = _root_rgb("--teal")

    # 檢查 2008-10 (cash=1.0 -> rose) 與 2020-03 (cash=1.0 -> rose) 色帶真的出現在畫布上
    rose_band = next(p["expectedBandColor"] for p in inter["probes"] if p["monthly"]["cash"] == 1.0)
    assert rose_band.startswith(f"rgba({rose_rgb},"), f"cash=1.0 應對應 --rose ({rose_rgb}):{rose_band}"
    assert rose_band in inter["drawnBands"], (
        f"100% 現金的 rose 色帶 {rose_band} 沒有畫出來:{inter['drawnBands']}"
    )
    assert inter["riskColorOverflowMatchesFull"], "riskColor(>1) 回退色與 riskColor(1.0) 不一致"
    # cash=0 絕不能畫出 teal 色帶
    for c in inter["drawnBands"]:
        assert not c.startswith(f"rgba({teal_rgb},"), (
            f"cash=0 的月份不該畫背景色帶,卻出現 teal:{c}"
        )


def test_weekly_canvas_colors_match_root_css_tokens(html: str) -> None:
    """B4: 週線圖 Canvas 色票集中於 WEEKLY_COLORS 並與 :root CSS token 對帳,畫布繪圖函式不再硬編 hex。"""
    m_obj = re.search(r"const WEEKLY_COLORS\s*=\s*\{([^}]+)\}", html, re.S)
    assert m_obj, "找不到 WEEKLY_COLORS 常數物件"
    colors = dict(re.findall(r'(\w+)\s*:\s*"([^"]+)"', m_obj.group(1)))

    for key, tok in (("ink", "--ink"), ("text", "--text"), ("muted", "--muted"), ("faint", "--faint"), ("grid", "--track")):
        m_tok = re.search(re.escape(tok) + r"\s*:\s*(#[0-9a-fA-F]{6}|rgba?\([^)]+\))", html)
        assert m_tok, f"在 :root 找不到 {tok}"
        assert colors.get(key, "").upper() == m_tok.group(1).upper(), (
            f"WEEKLY_COLORS.{key}={colors.get(key)!r} 與 :root {tok}={m_tok.group(1)!r} 不同步"
        )

    # vixLine 的 RGB 應對齊 --muted
    m_muted = re.search(r"--muted\s*:\s*#([0-9a-fA-F]{6})", html)
    assert m_muted
    hx = m_muted.group(1)
    muted_rgb = f"{int(hx[0:2], 16)},{int(hx[2:4], 16)},{int(hx[4:6], 16)}"
    assert colors.get("vixLine", "").startswith(f"rgba({muted_rgb},"), (
        f"WEEKLY_COLORS.vixLine={colors.get('vixLine')!r} 未對齊 --muted({muted_rgb})"
    )

    m_draw = re.search(r"function drawWeeklyChart\(\)\{(.*?)\n\}", html, re.S)
    assert m_draw, "找不到 drawWeeklyChart()"
    raw_hex = re.findall(r"#[0-9a-fA-F]{3,6}", m_draw.group(1))
    assert not raw_hex, f"drawWeeklyChart() 仍有硬編 hex 色碼:{raw_hex}"


def test_weekly_band_alpha_scales_monotonically_with_cash_and_skips_zero(
    interactions_run: dict,
) -> None:
    """階段 5 週線背景色帶可分辨度:
      - cash=0 不畫(回傳 null,畫布無對應色帶)
      - 透明度隨 cash 單調不減,且高水位(100%)嚴格比小減碼(24%)更不透明,
        落在約 0.05–0.16 範圍內,且確實畫在畫布上

    2026-12-21 改版:範圍從 0.12–0.30 降到 0.05–0.16。走勢線是主角,背景只負責
    「這段在避險」;讀水位改看繪圖區下方的水位軌(由 weekly_chart_bridge 的 stripsValid 釘住)。
    上限 0.16 是這次改版要守的那件事 —— 回到 0.30 就是又跟走勢線搶視線。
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
        assert 0.05 <= alpha <= 0.16, (
            f"cash={e['cash']} 的色帶 alpha={alpha} 超出 0.05–0.16 規格範圍"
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
    assert hi_alpha - lo_alpha >= 0.05, (
        f"全現金({hi_cash*100:.0f}%, alpha={hi_alpha})與小減碼({lo_cash*100:.0f}%, alpha={lo_alpha})"
        "透明度差距過小,在暗底上仍分不出來"
    )
    # 確認畫布上真的畫出了高、低兩種透明度的色帶
    assert lo_col in inter["drawnBands"], f"低水位色帶 {lo_col} 未出現在畫布:{inter['drawnBands']}"
    assert hi_col in inter["drawnBands"], f"高水位色帶 {hi_col} 未出現在畫布:{inter['drawnBands']}"


def test_canvas_respects_dpr_and_css_height_without_squashing(html: str, ok_run: dict) -> None:
    """C3: 桌機/手機 canvas 高度從真實 <style> 驗證;jsdom 只驗證 canvas 像素 == client × dpr。"""
    import test_pwa_layout as layout

    style = html[html.index("<style>"):html.index("</style>")]
    style_clean = re.sub(r"/\*.*?\*/", "", style, flags=re.S)

    # 1) 真實 CSS 高度:頂層(非 @media)桌機規則 320–360px,手機 @media(max-width:560px) 200–280px
    mobile_block = layout._media_block(style_clean, "@media(max-width:560px)")
    # 剝除所有 @media 區塊(數括號,不依賴正則),避免 @media(max-height:500px) 混進頂層桌機規則
    top_parts, pos, n = [], 0, len(style_clean)
    while pos < n:
        m_at = re.search(r"@media\b", style_clean[pos:])
        if not m_at:
            top_parts.append(style_clean[pos:])
            break
        start = pos + m_at.start()
        top_parts.append(style_clean[pos:start])
        j = style_clean.index("{", start)
        depth, k = 0, j
        while k < n:
            if style_clean[k] == "{":
                depth += 1
            elif style_clean[k] == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        pos = k + 1
    desktop_css = "".join(top_parts)
    desk_heights = [
        int(m.group(1))
        for sel, body in layout._css_rules(desktop_css)
        if sel == "canvas"
        for m in [re.search(r"(\d+)px", layout._prop(body, "height") or "")]
        if m
    ]
    assert desk_heights, "找不到頂層 canvas 的 CSS height"
    assert 320 <= desk_heights[-1] <= 360, f"桌機 canvas CSS height 應在 320–360px:{desk_heights}"

    mob_heights = [
        int(m.group(1))
        for sel, body in layout._css_rules(mobile_block)
        if sel == "canvas"
        for m in [re.search(r"(\d+)px", layout._prop(body, "height") or "")]
        if m
    ]
    assert mob_heights, "找不到 @media(max-width:560px) 下的 canvas height"
    assert 200 <= mob_heights[-1] <= 280, f"手機 canvas CSS height 應在 200–280px:{mob_heights}"

    # 2) jsdom 只驗 dpr 縮放關係(canvasWidth == clientWidth * dpr, canvasHeight == clientHeight * dpr)
    ch = ok_run["chart"]
    assert ch["dpr"] == 2
    assert ch["canvasWidth"] == ch["clientWidth"] * ch["dpr"]
    assert ch["canvasHeight"] == ch["clientHeight"] * ch["dpr"]
    assert not ch["hasNaN"]


# ==========================================================================
# 3. 新鮮度:必顯示週線最後日期;早於上方讀數月份 → 琥珀色行;同月 → 不出現
# ==========================================================================

def test_freshness_warns_when_weekly_month_is_older_than_core_readout(
    fixtures_weekly_json: Path, ok_run: dict
) -> None:
    """週線最後日期月份早於上方讀數 → 琥珀色行出現;同月 → 不出現。"""
    # 同月 (2026-08 vs 2026-08): 顯示週線最後日期(4-C 截到 min(S&P, VIX)=2026-08-04),不亮警告
    assert ok_run["chart"]["weeklyActive"]
    expected_last = json.loads(fixtures_weekly_json.read_text(encoding="utf-8"))["weekly"]["rows"][-1][0]
    assert expected_last == "2026-08-04"
    assert expected_last in ok_run["chart"]["chartasof"], (
        f"圖上必須顯示週線最後日期 {expected_last}:{ok_run['chart']['chartasof']!r}"
    )
    assert not ok_run["chart"]["chartstaleOn"], (
        f"週線與上方讀數同月時不該亮過期行:{ok_run['chart']['chartstaleText']!r}"
    )
    assert ok_run["chart"]["chartstaleText"] == ""

    # 週線停在 2026-06,上方讀數在 2026-08 → 必須亮琥珀色行(同時帶出實際日期與天數)
    stale = _run("stale", fixtures_weekly_json, now_iso="2026-08-06T00:00:00Z")
    ch = stale["chart"]
    assert ch["weeklyActive"]
    assert "2026-06" in ch["chartasof"], f"圖上必須顯示週線最後日期:{ch['chartasof']!r}"
    assert ch["chartstaleOn"], "週線月份早於上方讀數時必須亮琥珀色行 #chartstale"
    assert re.fullmatch(r"週線資料停在 2026-06-\d{2}（已 \d+ 天）,比上方讀數舊", ch["chartstaleText"]), (
        f"新鮮度文案不符規格:{ch['chartstaleText']!r}"
    )

    # 月初跨月但距今 <= 10 天:仍因月份落後而亮警告
    turn = _run("stale_recent_month_turn", now_iso="2026-08-03T00:00:00Z")
    assert turn["chart"]["chartstaleOn"]
    assert turn["chart"]["chartstaleText"] == "週線資料停在 2026-07-31,比上方讀數舊"


def test_freshness_catches_same_month_stale_empty_core_and_ahead_mismatch() -> None:
    """1-B: 同月超過 10 天、coreYM 為空但超過 10 天、以及週線比上方讀數新(錯位)都必須亮 #chartstale。"""
    # 同月但距今 15 天 (> 10):必亮,且寫出實際日期與天數
    sm_stale = _run("same_month_stale", now_iso="2026-08-20T00:00:00Z")
    assert sm_stale["chart"]["chartstaleOn"], f"同月停更 15 天未亮 #chartstale:{sm_stale['chart']}"
    assert "2026-08-05" in sm_stale["chart"]["chartstaleText"]
    assert "15 天" in sm_stale["chart"]["chartstaleText"]

    # 對照組:同月剛好 10 天 (== 10):不亮
    sm_ok = _run("same_month_boundary", now_iso="2026-08-15T00:00:00Z")
    assert not sm_ok["chart"]["chartstaleOn"], f"剛好 10 天不該誤報:{sm_ok['chart']['chartstaleText']!r}"

    # coreYM 空(首載核心離線)但週線距今 15 天:仍須依天數亮警告
    nc_stale = _run("no_core_stale", now_iso="2026-08-20T00:00:00Z")
    assert nc_stale["chart"]["chartstaleOn"], f"coreYM 空且週線舊 15 天未亮:{nc_stale['chart']}"
    assert "2026-08-05" in nc_stale["chart"]["chartstaleText"]
    assert "15 天" in nc_stale["chart"]["chartstaleText"]

    # 對照組:coreYM 空但週線新鮮 (1 天):不亮
    nc_ok = _run("no_core_fresh", now_iso="2026-08-06T00:00:00Z")
    assert not nc_ok["chart"]["chartstaleOn"]

    # 週線(2026-08-05)比上方快取(2026-06)新 → 時點錯位必提示
    ahead = _run("weekly_ahead", now_iso="2026-08-06T00:00:00Z")
    assert ahead["chart"]["chartstaleOn"], f"週線比上方讀數新(錯位)未亮提示:{ahead['chart']}"
    assert "2026-08-05" in ahead["chart"]["chartstaleText"]
    assert "2026-06" in ahead["chart"]["chartstaleText"]


@pytest.mark.parametrize("scenario", [
    "bad_date_99", "bad_date_feb30", "bad_month_00", "bad_month_13",
])
def test_parse_weekly_rejects_invalid_calendar_dates_and_months(scenario: str) -> None:
    """A3: 2026-99-99 / 2026-02-30(會被 Date.parse 進位)與 00/13 月必須拒收並退回月圖。"""
    got = _run(scenario)
    assert not got["chart"]["weeklyActive"], f"[{scenario}] 無效日曆日期/月份竟被放行:{got['chart']}"
    assert got["chart"]["chartmode"] == "月頻檢視"


@pytest.mark.parametrize("scenario", [
    "bad_weekly_null", "bad_weekly_empty_str", "bad_weekly_false",
    "bad_weekly_non_positive", "bad_weekly_negative",
    "bad_monthly_null", "bad_monthly_empty_str", "bad_monthly_false",
    "bad_monthly_negative", "bad_monthly_over_one",
])
def test_parse_weekly_rejects_non_number_and_out_of_range_values(scenario: str) -> None:
    """C1/1-A: 一次只壞一邊(weekly 壞 × monthly 合法、monthly 壞 × weekly 合法)皆須拒絕並退回月圖。"""
    got = _run(scenario)
    assert not got["chart"]["weeklyActive"], f"[{scenario}] 不合法數值竟進了週線模式:{got['chart']}"
    assert got["chart"]["chartmode"] == "月頻檢視"


def test_visibilitychange_refreshes_all_layers_after_6h_and_skips_when_fresh() -> None:
    """1-C: 切回前景逾 6 小時須一併重抓 core / heartbeat / signals / weekly;未逾時則不重抓。"""
    got = _run("visibility_refresh")
    vis = got["visibility"]
    assert vis["freshCounts"] == {"sp": 0, "vix": 0, "heartbeat": 0, "signals": 0, "weekly": 0}, (
        f"快取未逾 6 小時不應重抓:{vis['freshCounts']}"
    )
    for k in ("sp", "vix", "heartbeat", "signals", "weekly"):
        assert vis["staleCounts"][k] >= 1, f"逾 6 小時切回前景漏抓 {k}:{vis['staleCounts']}"


def test_wheel_drag_touch_and_zoom_crosshair_edge_behaviors(fixtures_weekly_json: Path) -> None:
    """1-D / 1-E / 1-F / 1-G 互動邊界行為測試。"""
    got = _run("edge_interactions", fixtures_weekly_json)
    ed = got["edge"]

    # 1-D: deltaY===0 與 |deltaX|>|deltaY| 不縮放、不 preventDefault;垂直滾輪照常縮放
    assert ed["afterHoriz"]["start"] == ed["beforeWheel"]["start"]
    assert ed["afterHoriz"]["end"] == ed["beforeWheel"]["end"]
    assert ed["afterHoriz"]["defaultPrevented"] is False
    assert ed["afterDiag"]["start"] == ed["beforeWheel"]["start"]
    assert ed["afterDiag"]["end"] == ed["beforeWheel"]["end"]
    assert ed["afterDiag"]["defaultPrevented"] is False
    assert ed["afterVert"]["defaultPrevented"] is True
    assert (ed["afterVert"]["end"] - ed["afterVert"]["start"]) < (ed["beforeWheel"]["end"] - ed["beforeWheel"]["start"])

    # 1-E: 1px 抖動不清除 range;mouseleave 不中斷拖曳,在 window 上移動仍可平移並清 range
    assert ed["afterJitter"]["range"] == "8y"
    assert ed["afterJitter"]["start"] == ed["beforeDrag"]["start"]
    assert ed["afterJitter"]["end"] == ed["beforeDrag"]["end"]
    assert ed["afterLeaveWhileDrag"]["dragging"] is True
    assert ed["afterPanOutside"]["range"] is None
    assert ed["afterPanOutside"]["start"] != ed["beforeDrag"]["start"]
    assert ed["afterMouseUp"]["dragging"] is False
    # A4: 拖曳出畫布放開後必須清十字線並重設 hoverIdx 與 aria-label;window blur 清 drag/pinch
    assert ed["afterMouseUp"]["crosshairOn"] is False, "拖曳出畫布放開後十字線未清除"
    assert ed["afterMouseUp"]["hoverIdx"] == ed["afterMouseUp"]["endRounded"]
    assert "目前檢視" not in ed["afterMouseUp"]["ariaLabel"]
    assert ed["afterBlurDrag"] == {"before": True, "after": False}
    assert ed["afterBlurPinch"] == {"before": True, "after": False}

    # A5: 刷新保留使用者的刻度與手動縮放視窗(只有點擊全段按鈕才自動切對數)
    assert ed["afterReloadAllLinear"]["allAutoScale"] == "log"
    assert ed["afterReloadAllLinear"]["range"] == "all"
    assert ed["afterReloadAllLinear"]["scale"] == "linear"
    assert ed["beforeReloadManual"]["range"] is None
    assert ed["afterReloadManual"] == ed["beforeReloadManual"]

    # E1/E2/E3/E4: 無障礙同步與效能快取
    ap = ed["a11yPerf"]
    assert f"目前檢視 {ap['dragHoverDate']}" in ap["dragAria"], f"E1: 拖曳中 aria-label 晚一幀:{ap}"
    assert f"目前檢視 {ap['dateAfterTouchStart']}" in ap["ariaAfterTouchStart"], f"E1: touchstart 漏更新 aria-label:{ap}"
    assert "目前檢視" not in ap["ariaAfterLeave"], f"E1: mouseleave 殘留舊檢視日期:{ap}"
    assert ap["ariaWrites"] == 0, f"E1: 相同狀態重呼 updateWeeklyAria 竟重寫 {ap['ariaWrites']} 次"

    assert ap["liveAfterMouse"] == "", f"E2: 滑鼠移動不應寫入 aria-live:{ap['liveAfterMouse']!r}"
    assert ap["liveAfterTouch"] == "", f"E2: 觸控不應寫入 aria-live:{ap['liveAfterTouch']!r}"
    assert ap["keyDate"] in ap["liveAfterKey"] and "S&P" in ap["liveAfterKey"] and "VIX" in ap["liveAfterKey"] and "現金" in ap["liveAfterKey"], (
        f"E2: 鍵盤步進未將數值摘要寫入 #chartlive:{ap['liveAfterKey']!r}"
    )

    assert ap["resizeWrites"] == 0, f"E3: 同尺寸重繪竟重設 canvas width/height {ap['resizeWrites']} 次"
    assert ap["rectCallsDuringDrag"] == 0, f"E4: 拖曳移動不該重叫 getBoundingClientRect({ap['rectCallsDuringDrag']} 次)"
    assert ap["pressedWrites"] == 0, f"E4: range 已為 null 後不該再重跑 syncWeeklyControls({ap['pressedWrites']} 次)"
    assert ap["readoutWrites"] == 0, f"E4: 同 idx 不該重建 #chartreadout.innerHTML({ap['readoutWrites']} 次)"

    # C2/1-F: 單指垂直捲動鎖定後早退;三處觸控路徑以 preventDefault spy 驗證非 cancelable 不得呼叫、cancelable 控制組必呼叫
    assert ed["afterTouchVert"]["locked"] == "v"
    assert ed["afterTouchVert"]["hoverIdx"] == ed["idxAfterTouchStart"]
    assert ed["afterTouchVert"]["readout"] == ed["roAfterTouchStart"]
    assert ed["afterTouchVert"]["defaultPrevented"] is False
    spy = ed["touchPreventSpy"]
    assert spy["horizNonCancelCalled"] is False, "非 cancelable 水平 touchmove 不得呼叫 preventDefault"
    assert spy["horizCancelCalled"] is True, "對照組:cancelable 水平 touchmove 必須呼叫 preventDefault"
    assert spy["pinchStartNonCancelCalled"] is False, "非 cancelable 雙指 touchstart 不得呼叫 preventDefault"
    assert spy["pinchStartCancelCalled"] is True, "對照組:cancelable 雙指 touchstart 必須呼叫 preventDefault"
    assert spy["pinchMoveNonCancelCalled"] is False, "非 cancelable 雙指 touchmove 不得呼叫 preventDefault"
    assert spy["pinchMoveCancelCalled"] is True, "對照組:cancelable 雙指 touchmove 必須呼叫 preventDefault"

    # 1-G: zoomWeekly 與雙指 pinch 使舊 hoverIdx 落出可視區後,須夾回可視區並同步更新讀數與 aria-label
    for tag, res in (("zoomWeekly", ed["afterZoomClamp"]), ("pinch", ed["afterPinchClamp"])):
        assert res["earlyIdx"] < res["start"], f"[{tag}] 前置條件:舊點應已落出可視區左界:{res}"
        assert res["start"] <= res["hoverIdx"] <= res["end"], f"[{tag}] hoverIdx 未夾回可視區:{res}"
        assert res["hoverDate"] in res["readout"], f"[{tag}] 讀數列未更新為可視區日期:{res}"
        assert f"目前檢視 {res['hoverDate']}" in res["ariaLabel"], f"[{tag}] aria-label 未同步:{res}"


def test_check_weekly_ignores_stale_out_of_order_response() -> None:
    """1-H: 較早發出的慢請求後到並失敗時,不得把較新成功的週線圖打回月圖。"""
    got = _run("race_out_of_order")
    assert got["race"]["afterFast"]["weeklyActive"] is True
    assert got["race"]["afterSlowLate"]["weeklyActive"] is True
    assert got["race"]["afterSlowLate"]["chartmode"] == ""
    assert "週線價格只是脈絡" in got["race"]["afterSlowLate"]["chartnoteText"]


def test_weekly_stale_days_matches_config_yml(html: str) -> None:
    """index.html WEEKLY_STALE_DAYS 必須等於 ops/config.yml 的 pwa.weekly.max_age_days。"""
    cfg = yaml.safe_load((OPS_ROOT / "config.yml").read_text(encoding="utf-8"))
    m = re.search(r"const WEEKLY_STALE_DAYS\s*=\s*(\d+)", html)
    assert m, "index.html 找不到 WEEKLY_STALE_DAYS"
    assert cfg["pwa"]["weekly"]["max_age_days"] == int(m.group(1))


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
    touched = [
        i for i in core_ids
        if re.search(
            r"""(?:\$|getElementById)\(\s*['"`]""" + re.escape(i) + r"""['"`]\s*\)"""
            r"""|querySelector(?:All)?\(\s*['"`][^'"`]*#""" + re.escape(i) + r"""(?![\w-])""",
            block,
        )
    ]
    assert not touched, f"週線互動圖程式碼碰到了核心讀數節點:{touched}"

    for fn in ("momCash", "vixCash", "compute(", "renderTemp", "render("):
        assert fn not in block, f"週線互動圖程式碼呼叫了核心函式 {fn}"

    # 執行期驗證:做完所有區間/對數/鍵盤/滾輪/VIX 互動後,上方讀數逐字不變
    assert interactions_run["interactions"]["coreAfterAllInteractions"] == interactions_run["core"]


def test_honesty_caption_is_always_present(html: str, ok_run: dict) -> None:
    """誠實度說明固定存在於圖下方,且初始 HTML 靜態文案與月頻檢視(CHART_NOTE_MONTHLY)一致(A6)。"""
    want = "背景色塊是月頻引擎算出的現金水位;週線價格只是脈絡，不改變上方的現金水位"
    assert want in html
    assert want in ok_run["chart"]["chartnoteText"]

    m_const = re.search(r'const CHART_NOTE_MONTHLY\s*=\s*"([^"]+)"', html)
    assert m_const, "找不到 CHART_NOTE_MONTHLY"
    m_dom = re.search(r'<div[^>]*id="chartnote"[^>]*>([^<]+)</div>', html)
    assert m_dom, "找不到 #chartnote 靜態標記"
    assert m_dom.group(1) == m_const.group(1), (
        f"A6: 初始靜態 #chartnote({m_dom.group(1)!r}) 與 CHART_NOTE_MONTHLY({m_const.group(1)!r}) 不一致"
    )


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
    assert ch["canvasAriaDescribedby"] == "chartnote"
    for key in ("ArrowLeft", "ArrowRight", "Shift+ArrowLeft", "Shift+ArrowRight", "PageUp", "PageDown", "Home", "End", "+", "-", "Escape"):
        assert key in (ch["canvasAriaKeyshortcuts"] or ""), f"E5: aria-keyshortcuts 缺少 {key}"
    assert ch["chartstaleRole"] == "status", f"E2: #chartstale 缺少 role=status:{ch['chartstaleRole']!r}"
    assert ch["chartliveAriaLive"] == "polite", f"E2: #chartlive 缺少 aria-live=polite:{ch['chartliveAriaLive']!r}"
    assert "sr-only" in (ch["chartliveClass"] or ""), f"E2: #chartlive 應為視覺隱藏(.sr-only):{ch['chartliveClass']!r}"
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
    assert not got["chart"]["navHasNaN"], "單筆週線時底部總覽軸產生了 NaN"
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
        "chartbar", "chartvix", "chartreadout", "chartnote", "chartlive", "chartnav",
    ):
        assert dom_id in sec, f"CODEX.md §4.1 漏列了 DOM id: {dom_id}"


def test_readout_line_wraps_instead_of_hiding_the_cash_value() -> None:
    """C6: 讀數列最後一段是「現金 %」,改用 _css_rules 掃所有選到 .chartreadout/#chartreadout 的規則。

    第一版寫成 `white-space:nowrap; overflow-x:auto` 並把捲軸藏起來。`實測`(2026-12-19,
    375px):scrollWidth 320 > clientWidth 305,被藏起來的 15px 正好是現金水位。
    jsdom 沒有版面引擎量不到寬度,所以這條只能釘住造成隱藏的那兩個宣告;
    真正的寬度驗證在瀏覽器實看時做。
    """
    import test_pwa_layout as layout

    html = INDEX.read_text(encoding="utf-8")
    style = html[html.index("<style>"):html.index("</style>")]
    style = re.sub(r"/\*.*?\*/", "", style, flags=re.S)  # 註解裡寫「為什麼不准 nowrap」不算違規
    target_re = re.compile(r"(?:\.chartreadout|#chartreadout)(?![\w-])")
    matched = [(sel, body) for sel, body in layout._css_rules(style) if target_re.search(sel)]
    assert matched, "找不到 .chartreadout / #chartreadout 的 CSS 規則"
    hide = re.compile(r"overflow(?:-x)?\s*:\s*(?:auto|hidden|scroll|clip)")
    for sel, body in matched:
        assert not re.search(r"white-space\s*:\s*nowrap", body), (
            f"讀數列不得 nowrap:窄螢幕會把最後的現金 % 擠到看不見的地方 —— {sel} {{{body}}}"
        )
        assert not hide.search(body), (
            f"讀數列不得橫向捲動/裁切:藏起來的正好是現金 % —— {sel} {{{body}}}"
        )


# ==========================================================================
# 2026-12-20 圖表重設計:漸層色帶、刻度過渡、底部總覽軸
# ==========================================================================

def test_weekly_mode_shows_the_navigator(ok_run: dict) -> None:
    """有週線資料時底部總覽軸要出現(月頻退回時收起來由上面的退回測試釘住)。"""
    assert ok_run["chart"]["chartnavHidden"] is False


def test_scale_transition_lands_exactly_on_the_target_scale(interactions_run: dict) -> None:
    """線性↔對數的插值過渡(可控時鐘驅動):中途真的有中間態、中間的曲線位置介於兩種刻度之間,
    跑完正好等於直接切過去的位置,且不留殘值。兩個方向都要成立。"""
    inter = interactions_run["interactions"]
    a = inter["afterAnimLog"]
    assert a["midMix"] is not None and 0 < a["midMix"] < 1, f"過渡中沒有中間態:{a}"
    assert a["mixAfter"] is None, f"過渡結束後混合比例沒有歸位:{a}"
    lin, log = inter["afterLinear"]["spLineLinearYs"], inter["afterAll"]["spLineLogYs"]
    assert len(a["ys"]) == 5 and a["ys"] == log, f"過渡結束的位置與直接切對數不同:{a['ys']} vs {log}"
    for y, y0, y1 in zip(a["midYs"], lin, log):
        assert min(y0, y1) - 1e-9 <= y <= max(y0, y1) + 1e-9, f"中間態的曲線不在兩種刻度之間:{a['midYs']}"
    assert a["midYs"] != lin and a["midYs"] != log, "中間態的曲線與某一端相同 —— 沒有插值"
    back = inter["afterAnimBack"]
    assert back["midMix"] is not None and 0 < back["midMix"] < 1, f"對數→線性沒有中間態:{back}"
    assert back["mixAfter"] is None and back["ys"] == lin, f"對數→線性沒有正好落在線性刻度:{back}"


def test_reduced_motion_switches_scale_without_animating(interactions_run: dict) -> None:
    """偏好減少動態 → 時鐘不動也立刻落到目標刻度(有插值的話會停在中間某個數值)。"""
    inter = interactions_run["interactions"]
    assert inter["reducedMixAfterFlush"] is None, f"減少動態時仍在插值:{inter['reducedMixAfterFlush']}"
    assert inter["afterReducedLinearYs"] == inter["afterLinear"]["spLineLinearYs"]


def test_navigator_pans_jumps_and_keeps_the_rest_in_sync(interactions_run: dict) -> None:
    """總覽軸拖中間 = 平移(位移量對得上拖的距離、長度不變);點視窗外 = 放開時才跳、視窗中心對準點擊處;
    兩者都要清掉區間鈕選中狀態、把十字線夾回可視區,而且不寫 #chartlive(拖曳不洗屏)。"""
    inter = interactions_run["interactions"]
    b, p = inter["navBefore"], inter["navAfterPan"]
    shift = p["start"] - b["start"]
    assert abs(shift - p["expectedShift"]) < 1e-6, f"平移量不對:{shift} vs {p['expectedShift']}"
    assert abs((p["end"] - p["start"]) - (b["end"] - b["start"])) < 1e-6, "平移不該改變區間長度"
    assert p["range"] is None and "true" not in p["pressed"], f"拖過之後區間鈕仍顯示選中:{p}"
    assert p["hoverInView"], "十字線沒有夾回可視區"
    d, j = inter["navAfterJumpDown"], inter["navAfterJump"]
    assert d["range"] == "8y", f"按下(還沒放開)就跳了 —— 上下捲頁會誤觸:{d}"
    assert abs(j["center"] - j["expectedCenter"]) < 1e-6, f"跳轉後視窗中心沒對準點擊處:{j}"
    assert abs(j["span"] - j["spanBefore"]) < 1e-6, f"跳轉改變了區間長度:{j}"
    assert j["range"] is None and "true" not in j["pressed"] and j["hoverInView"], f"跳轉後狀態沒同步:{j}"
    assert inter["liveAfterNav"] == inter["liveBeforeNav"], "總覽軸操作不該寫入 aria-live"


def test_navigator_does_not_jump_when_the_browser_takes_over_for_scrolling(interactions_run: dict) -> None:
    """手指按在視窗外準備上下捲頁,瀏覽器接管後送 pointercancel:視窗不准跳、區間鈕不准被清。"""
    c = interactions_run["interactions"]["navAfterCancel"]
    assert c["after"] == c["before"] and c["range"] == "8y", f"被接管的觸控仍然跳了:{c}"


def test_navigator_handles_resize_one_side_only(interactions_run: dict) -> None:
    """拖右把手只動終點、拖左把手只動起點,位移量對得上拖的距離。"""
    inter = interactions_run["interactions"]
    r, l = inter["navRightHandle"], inter["navLeftHandle"]
    assert abs(r["after"]["start"] - r["before"]["start"]) < 1e-9, f"拖右把手動到了起點:{r}"
    assert abs((r["after"]["end"] - r["before"]["end"]) - r["expected"]) < 1e-6, f"右把手位移不對:{r}"
    assert abs(l["after"]["end"] - l["before"]["end"]) < 1e-9, f"拖左把手動到了終點:{l}"
    assert abs((l["after"]["start"] - l["before"]["start"]) - l["expected"]) < 1e-6, f"左把手位移不對:{l}"


def test_narrow_navigator_window_only_pans(interactions_run: dict) -> None:
    """視窗窄到把手熱區重疊時,按在把手位置拖也只能平移(長度不變),不會被某一側把手搶走。"""
    n = interactions_run["interactions"]["navNarrow"]
    assert abs(n["span"] - 12) < 1e-9 and n["moved"] > 0, f"窄視窗沒有平移或被改了長度:{n}"


def test_page_keys_and_shift_arrows_are_the_keyboard_equivalent(interactions_run: dict) -> None:
    """鍵盤對等:PageDown/PageUp 正好平移半頁且長度不變;已在邊界時不動、也不清區間鈕;
    Shift+方向鍵十字線一次 52 週。"""
    inter = interactions_run["interactions"]
    k = inter["navKeyboard"]
    span = k["before"]["end"] - k["before"]["start"]
    assert abs((k["afterDown"]["start"] - k["before"]["start"]) - span / 2) < 1e-6, f"PageDown 不是半頁:{k}"
    assert abs((k["afterDown"]["end"] - k["afterDown"]["start"]) - span) < 1e-6, "PageDown 改變了區間長度"
    assert abs(k["afterUp"]["start"] - k["before"]["start"]) < 1e-6, f"PageUp 沒有平移回去:{k}"
    assert k["atEdge"]["range"] == "8y" and "true" in k["atEdge"]["pressed"], f"在邊界按 PageDown 清掉了區間鈕:{k}"
    sk = inter["shiftKeys"]
    assert sk["left"] == sk["idx0"] - 52 and sk["right"] == sk["idx0"], f"Shift+方向鍵不是 52 週:{sk}"


def test_navigator_draws_without_nan_and_only_uses_cash_colours(ok_run: dict) -> None:
    """總覽軸自己的畫布:沒有 NaN、有畫出縮影,實色塊只會是月現金水位的 riskColor 頂帶。"""
    ch = ok_run["chart"]
    assert not ch["navHasNaN"], "總覽軸繪圖產生了 NaN"
    assert ch["navStrokeCount"] > 0, "總覽軸沒有畫出縮影"
    assert ch["navFillsAreCashStrips"], f"總覽軸的實色塊不是 cash>0 月份的 riskColor:{ch['navFillColors']}"


def test_new_canvas_colours_are_tied_to_root_tokens(html: str) -> None:
    """重設計新增的畫布色票也要跟 :root 對帳,總覽軸繪圖函式同樣不准硬編 hex。"""
    m_obj = re.search(r"const WEEKLY_COLORS\s*=\s*\{([^}]+)\}", html, re.S)
    colors = dict(re.findall(r'(\w+)\s*:\s*"([^"]+)"', m_obj.group(1)))

    def rgb(tok: str) -> str:
        m = re.search(re.escape(tok) + r"\s*:\s*#([0-9a-fA-F]{6})", html)
        assert m, tok
        hx = m.group(1)
        return f"{int(hx[0:2], 16)},{int(hx[2:4], 16)},{int(hx[4:6], 16)}"

    m_s2 = re.search(r"--surf2\s*:\s*(#[0-9a-fA-F]{6})", html)
    assert colors.get("tagBg", "").upper() == m_s2.group(1).upper(), "tagBg 要等於 --surf2"
    for key, tok in (("tagLine", "--teal"), ("navFrame", "--teal"), ("navLine", "--muted"), ("navDim", "--ink")):
        assert colors.get(key, "").startswith(f"rgba({rgb(tok)},"), f"WEEKLY_COLORS.{key}={colors.get(key)!r} 未對齊 {tok}"
    m_nav = re.search(r"function drawWeeklyNav\(\)\{(.*?)\n\}", html, re.S)
    assert m_nav, "找不到 drawWeeklyNav()"
    assert not re.findall(r"#[0-9a-fA-F]{3,6}", m_nav.group(1)), "drawWeeklyNav() 有硬編 hex 色碼"


def test_navigator_hides_when_weekly_mode_falls_back_midway(interactions_run: dict) -> None:
    """先在週線模式(總覽軸顯示中)再退回月圖 → 總覽軸必須收起來,不留一條空白帶。"""
    f = interactions_run["interactions"]["afterFallback"]
    assert f["navShownBefore"], f"前提不成立:退回前總覽軸沒有顯示:{f}"
    assert f["navHidden"] is True and f["barOn"] is False, f"退回月圖後總覽軸或控制列還在:{f}"


def test_fallback_mid_transition_leaves_no_half_scale_behind(interactions_run: dict) -> None:
    """刻度過渡跑到一半時退回月圖、資料回來重新進週線:圖必須落在按鈕宣稱的刻度上,
    不准停在既非線性也非對數的混合曲線。

    取消過渡寫在三處(退回月圖、重新進週線、換區間),任一處都足以讓這條綠 ——
    單獨拿掉一處不會紅是刻意的冗餘;`實測`(2026-12-20)三處一起拿掉才紅,證明這條守衛承重。"""
    r = interactions_run["interactions"]["afterReinit"]
    assert r["mixBeforeFallback"] is not None and 0 < r["mixBeforeFallback"] < 1, f"前提不成立:退回時不在過渡中:{r}"
    assert r["mixAfter"] is None, f"重新進週線後殘留混合比例:{r}"


def test_navigator_ignores_a_second_finger(interactions_run: dict) -> None:
    """第一指拖曳中,第二指(非主要、不同 pointerId)按下與移動都不准插手;第一指的平移照算。"""
    m = interactions_run["interactions"]["navMulti"]
    assert m["afterSecond"] == m["before"], f"第二指搶走了拖曳:{m}"
    assert abs((m["after"]["start"] - m["before"]["start"]) - m["expected"]) < 1e-6, f"第一指平移量不對:{m}"


def test_navigator_does_not_treat_a_diagonal_scroll_as_a_drag(interactions_run: dict) -> None:
    """拇指上下捲頁常帶弧度:橫向已過門檻但縱向更大(dx 14、dy 30)→ 不准平移;
    觸控的小幅橫向抖動(7px,未過 10px 觸控門檻)→ 也不准平移。"""
    inter = interactions_run["interactions"]
    d = inter["navDiagonal"]
    assert d["after"] == d["before"] and d["range"] == "8y", f"斜向捲頁被當成橫拖:{d}"
    j = inter["navJitter"]
    assert j["after"] == j["before"] and j["range"] == "8y", f"觸控小幅抖動被當成拖曳:{j}"


def test_mouse_drag_on_navigator_does_not_select_text(html: str, interactions_run: dict) -> None:
    """滑鼠按下要擋預設(不選取文字),觸控不擋(留給上下捲頁);CSS 同時關掉選取。"""
    d = interactions_run["interactions"]["navDefaults"]
    assert d["mousePrevented"] is True and d["touchPrevented"] is False, d
    rule = re.search(r"#chartnav\{([^}]*)\}", html)
    assert rule and "user-select:none" in rule.group(1), "#chartnav 沒有 user-select:none"


# ==========================================================================
# 2026-12-21 視覺改版:對數刻度等距、圖例色條取自 riskColor()
# ==========================================================================

def test_log_scale_ticks_are_evenly_spaced_on_the_log_axis(interactions_run: dict) -> None:
    """對數軸上「等距」= 相鄰刻度的比值相同。舊版 1-2-3-5 序列(300、500、1000、2000、3000…)
    比值在 ×1.5 到 ×2 之間跳,畫出來間距忽大忽小(2026-12-21 使用者截圖指出)。

    範圍:全段(約 24 倍)、15 年(約 6 倍)、8 年(約 3 倍),以及 Antigravity 審查找到的三個反例
    (681–1362、814–1221 跨過 1,000;520–3380 剛過 6 倍、×2 序列只湊到 2 條)。
    中段的刻度以整條軸同一個單位捨入,判準是「最大比值 / 最小比值 ≤ 1.12」。
    很窄的範圍(< 1.5 倍)本來就退回線性刻度,那時對數軸近乎直線,不在這條檢查內。
    每個範圍至少要 3 條 —— 只剩 0–1 條格線的對數軸等於沒有刻度。
    """
    cases = interactions_run["interactions"]["logTicks"]
    assert len(cases) == 6, cases
    for c in cases:
        t = c["ticks"]
        assert len(t) >= 3, f"範圍 {c['lo']}–{c['hi']} 只畫出 {len(t)} 條刻度:{t}"
        assert all(c["lo"] <= v <= c["hi"] for v in t), f"刻度跑出範圍:{c}"
        if c["hi"] / c["lo"] < 1.5:
            continue
        ratios = [b / a for a, b in zip(t, t[1:])]
        assert max(ratios) / min(ratios) <= 1.12, (
            f"範圍 {c['lo']}–{c['hi']} 的刻度 {t} 相鄰比值 {[round(r, 3) for r in ratios]} 不一致,"
            "在對數軸上會忽寬忽窄")


def test_chart_legend_ramp_is_sampled_from_riskColor(interactions_run: dict) -> None:
    """圖例色條的顏色必須由 riskColor() 產生,兩端是 24%(最小非零階)與 100%。
    在 CSS 裡另抄一份色碼就是第 N+1 份定義 —— 改了風險色,圖例不會跟著變,而畫面不會報錯。"""
    inter = interactions_run["interactions"]
    bg = inter["ckRampBg"].replace(" ", "")
    lo, hi = (c.replace(" ", "") for c in inter["ckRampEnds"])
    assert bg.startswith("linear-gradient("), f"圖例色條不是漸層:{inter['ckRampBg']!r}"
    assert lo in bg and hi in bg, (
        f"圖例色條 {inter['ckRampBg']!r} 沒有用 riskColor(0.24)={lo} 與 riskColor(1)={hi}")
    assert bg.index(lo) < bg.index(hi), "圖例色條方向反了:左端應是 24%、右端 100%"


def test_date_axis_labels_use_a_fixed_step(interactions_run: dict) -> None:
    """X 軸標籤必須是固定步長、只標整除的那一期。舊版「夠遠就畫」會出現 2017 → 2019 → 2020
    這種跳號(2026-12-21 截圖)。判準:至少 3 個標籤,相鄰標籤的期數差全部相同,且每個都整除那個步長。"""
    labels = interactions_run["interactions"]["axisLabels"]
    assert len(labels) >= 3, f"X 軸只畫出 {labels}"
    def idx(t: str) -> int:
        return int(t[:4]) * 12 + (int(t[5:7]) - 1 if len(t) > 4 else 0)
    unit = 1 if len(labels[0]) > 4 else 12
    nums = [idx(t) for t in labels]
    gaps = {b - a for a, b in zip(nums, nums[1:])}
    assert len(gaps) == 1, f"X 軸標籤 {labels} 的間隔不一致:{sorted(gaps)}"
    step = gaps.pop()
    assert step > 0 and all(n % step == 0 for n in nums), f"X 軸標籤 {labels} 沒有落在步長 {step // unit} 的整除點"
