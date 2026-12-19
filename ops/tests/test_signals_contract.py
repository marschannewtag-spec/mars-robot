"""signals.json 的契約 —— 產生端與消費端之間的那條縫。

這層的設計是「失敗即靜默」,所以任何路徑或欄位對不上都**沒有症狀**:
畫面就是不顯示那塊,和「今天剛好沒訊號」長得一模一樣。心跳指示器就踩過
同一個坑(路徑寫成 `data/manifest.json`,實際是 `ops/data/manifest.json`)。
所以這裡把兩端釘在一起,靠測試而不是靠記性。
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

from conftest import require_js_bridge  # noqa: E402
import fetch_signals
import regime

OPS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = OPS_ROOT.parent
INDEX = REPO_ROOT / "index.html"


@pytest.fixture(scope="module")
def html() -> str:
    return INDEX.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def payload() -> dict:
    """完全離線組出一份 payload —— 六條旗標全部缺資料的極端情況。

    刻意用最壞的輸入:如果連「什麼都抓不到」都能產出結構正確的 JSON,
    那真實資料只會更好。
    """
    dom = regime.dominance({})
    warn = regime.warning_flags(None, None)
    return {
        "schema": 1,
        "generated_at": "2026-08-12T00:00:00+00:00",
        "dominance": {"leader": dom.leader, "scores": dom.scores, "matrix": dom.matrix,
                      "margin": None, "n_markets": dom.n_markets, "window": "2y"},
        "warning": {"n_triggered": warn.n_triggered, "n_usable": warn.n_usable,
                    "band": warn.band,
                    "flags": [{"key": f.key, "label": f.label, "triggered": f.triggered,
                               "detail": f.detail, "rule": f.rule, "source": f.source,
                               "ok": f.ok, "why": f.why} for f in warn.flags]},
        "cnn": None, "ndc": None, "sources": {},
    }


# ── 路徑必須對得上 ───────────────────────────────────────────────────────


def test_pwa_url_matches_where_the_writer_actually_writes(html: str) -> None:
    m = re.search(r'OPS_SIGNALS\s*=\s*"([^"]+)"', html)
    assert m, "index.html 找不到 OPS_SIGNALS"
    url = m.group(1)

    rel = fetch_signals.SIGNALS_PATH.relative_to(REPO_ROOT).as_posix()
    assert url.endswith(rel), (
        f"PWA 抓 {url},但 fetch_signals 寫到 {rel} —— 路徑對不上會 404,"
        f"而 404 在這個設計下【完全沒有症狀】"
    )
    assert "/ops-data/" in url, "必須讀 ops-data 分支(main 上沒有這個檔)"
    assert url.startswith("https://raw.githubusercontent.com/"), (
        "只有 raw.githubusercontent.com 會送 Access-Control-Allow-Origin: *"
    )


def test_signals_is_pushed_by_the_daily_workflow() -> None:
    """產生了卻沒推上去,PWA 一樣讀不到。把 workflow 也綁進來。"""
    wf = (REPO_ROOT / ".github" / "workflows" / "daily-health.yml").read_text(encoding="utf-8")
    assert "fetch_signals.py" in wf, "daily-health.yml 沒有產生 signals.json"
    assert "ops/data/signals.json" in wf, "daily-health.yml 沒有把 signals.json 加進 git"


# ── 結構契約 ─────────────────────────────────────────────────────────────


FLAG_FIELDS = {"key", "label", "triggered", "detail", "rule", "source", "ok", "why"}


def test_payload_shape(payload: dict) -> None:
    assert payload["schema"] == 1
    for k in ("generated_at", "dominance", "warning"):
        assert k in payload
    for k in ("leader", "scores", "margin", "n_markets", "window"):
        assert k in payload["dominance"]
    for k in ("n_triggered", "n_usable", "band", "flags"):
        assert k in payload["warning"]


def test_every_flag_carries_every_field_the_pwa_renders(payload: dict) -> None:
    for f in payload["warning"]["flags"]:
        assert FLAG_FIELDS <= set(f), f"旗標缺欄位:{FLAG_FIELDS - set(f)}"


def test_pwa_reads_only_fields_the_writer_emits(html: str, payload: dict) -> None:
    """PWA 裡出現的 f.xxx 必須都是產生端真的有寫的欄位。

    少一個欄位在畫面上只會顯示 undefined —— 沒有錯誤、沒人會發現。
    """
    used = set(re.findall(r"\bf\.([a-z_]+)", html))
    assert used, "index.html 裡找不到旗標欄位的使用"
    assert used <= FLAG_FIELDS, f"PWA 讀了產生端沒寫的欄位:{used - FLAG_FIELDS}"


def test_payload_survives_json_roundtrip(payload: dict) -> None:
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload


# ── 產出的必須是【JS 讀得懂的】JSON ──────────────────────────────────────
#
# 2026-08-13 實測到的 bug:`dominance()` 在第二名總分為 0 時回 `float("inf")`
# (「領先到沒有可比性」,語意正確)。build_signals 的守門式寫的是 `x != x`,
# 那只擋 NaN —— `inf != inf` 是 False,所以 inf 一路溜到 json.dumps,
# 寫出裸的 `Infinity`。那不是合法 JSON(RFC 8259 沒這個字面值),
# 瀏覽器的 JSON.parse 直接拋,而 checkRegime 的 catch 是空的
# => **整塊體制面板無聲消失**,症狀和「檔案不存在」一模一樣。
#
# 上面那條 round-trip 測試永遠抓不到它:**Python 的 json 接受 Infinity。**
# 真正的消費端是 JS,所以判準必須用 JS 的。


def _reject_constant(name: str):
    raise AssertionError(
        f"signals.json 出現了 `{name}` —— 那不是合法 JSON,"
        f"瀏覽器的 JSON.parse 會拋,體制面板會無聲消失"
    )


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_non_finite_numbers_never_reach_the_json(bad: float) -> None:
    assert fetch_signals.jsonable(bad) is None, (
        f"{bad} 沒有被擋下。注意 `x != x` 只擋 NaN,擋不住 inf"
    )


def test_jsonable_keeps_real_numbers() -> None:
    """對照組 —— 不能是靠「什麼都回 None」達成的。"""
    for good in (0.0, -1.5, 4.79, 1e9):
        assert fetch_signals.jsonable(good) == good
    assert fetch_signals.jsonable(None) is None


def test_dominance_really_can_produce_an_infinite_margin() -> None:
    """先證明這個情境存在,否則下面那條只是在測一個不會發生的事。

    兩個市場、其中一個的報酬是常數 -> 它當領先者時 R² 全是 NaN
    -> 第二名總分 0 -> `margin = top / 0` 被寫成 `float("inf")`。
    """
    a = {d: (0.01 if d % 2 else -0.01) for d in range(1, 200)}
    b = {d: 0.0 for d in range(1, 200)}
    assert regime.dominance({"甲": a, "乙": b}).margin == float("inf")


def test_build_signals_output_is_strict_json_when_margin_is_infinite(
        monkeypatch) -> None:
    """走**真正的組裝路徑**,不是只測 jsonable() 這個小工具。

    這一條是 S2 突變(把守門式改回 `x != x`)唯一抓得到的地方 ——
    只測工具函式的話,呼叫點改壞了也沒人知道。
    """
    prices_alt = {1_900_000 + i: (100.0 if i % 2 else 101.0) for i in range(200)}
    prices_flat = {1_900_000 + i: 100.0 for i in range(200)}
    live = list(fetch_signals.MARKETS)[:2]

    def fake_market(symbol: str) -> dict[int, float]:
        syms = [fetch_signals.MARKETS[n] for n in live]
        if symbol == syms[0]:
            return prices_alt
        if symbol == syms[1]:
            return prices_flat
        raise RuntimeError("這個市場今天抓不到")   # 其餘四個市場失敗

    def boom() -> dict:
        raise RuntimeError("來源掛了")

    monkeypatch.setattr(fetch_signals, "fetch_market", fake_market)
    monkeypatch.setattr(fetch_signals, "fetch_cnn", boom)
    monkeypatch.setattr(fetch_signals, "fetch_ndc", boom)

    payload = fetch_signals.build_signals()
    assert payload["dominance"]["margin"] is None, (
        f"margin 應該被擋成 None,實際是 {payload['dominance']['margin']!r}"
    )
    # 用 JS 的尺量:Python 的 json 接受 Infinity,拿它當判準等於量錯了
    json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=True),
               parse_constant=_reject_constant)


def test_write_signals_refuses_to_emit_invalid_json(tmp_path, monkeypatch) -> None:
    """第二道防線:jsonable() 若哪天漏了一條路徑,寫檔要**拋**而不是安靜寫壞。

    寫不出來時 workflow 會沿用 ops-data 上的舊版 ——
    舊資料好過一份會讓面板消失的新資料。
    """
    monkeypatch.setattr(fetch_signals, "SIGNALS_PATH", tmp_path / "signals.json")
    with pytest.raises(ValueError):
        fetch_signals.write_signals({"margin": float("inf")})


def test_the_locally_produced_signals_file_is_strict_json() -> None:
    """跑過 `fetch_signals.py` 的機器上,那份真的檔案也要通過同一把尺。

    ⚠ 2026-10-20 更正一句假話。原本的 skip 訊息寫
    「本機還沒有 signals.json(**CI 上由 workflow 產生**)」—— 那是錯的:
    `ops/data/signals.json` 在 `.gitignore` 裡,而 L2 的 CI job 只做
    checkout + 裝相依 + 跑 pytest,**沒有任何一步會產生它**。
    `實測`:`git ls-files ops/data/signals.json` → 0 筆。

    也就是說這條測試在 CI 上**永遠**跳過,而它的訊息讓人以為它在那邊跑。
    一條永遠跳過、又宣稱自己會在別處跑的測試,比沒有這條測試更糟。

    那為什麼不刪掉它?因為它在**有真檔案的機器**上(開發機、
    每日健檢的 runner)確實有價值 —— 它量的是真的被寫出來的那一份,
    不是合成的 payload。

    CI 那一側的覆蓋由另外兩個地方頂住,兩者都不依賴這個檔案存在:
      · `test_write_signals_rejects_non_finite`(上面)—— 寫出端的防線
      · `test_signals_mirror.py::test_a_payload_javascript_cannot_parse_is_a_failure`
        —— 健檢用瀏覽器的判準讀**線上那一份**,每天跑

    所以這裡維持「有就驗」,但不再假裝它在 CI 上跑。
    """
    path = fetch_signals.SIGNALS_PATH
    if not path.exists():
        pytest.skip(
            "這台機器上沒有 data/signals.json —— 它不進版控,CI 上也不會有。"
            "跑過 `python src/fetch_signals.py` 之後這條才會真的執行。")
    json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)


def test_javascript_can_parse_what_python_wrote(payload: dict, tmp_path) -> None:
    """最終判準:交給**真正的** JSON.parse。

    Python 的 json 對 Infinity/NaN 太寬容,拿它當判準等於用錯的尺量。
    """
    require_js_bridge(
        "用真正的 JSON.parse 當判準。Python 的 json 對 Infinity/NaN 太寬容,"
        "拿它量等於用錯的尺 —— 而一個含 Infinity 的 signals.json 會讓 PWA "
        "的體制層面板整塊消失。")
    p = tmp_path / "signals.json"
    p.write_text(json.dumps({**payload, "dominance": {**payload["dominance"],
                                                      "margin": None}},
                            ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(
        ["node", "-e",
         "const fs=require('fs');JSON.parse(fs.readFileSync(process.argv[1],'utf8'));"
         "console.log('ok')", str(p)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert r.returncode == 0, f"JS 解析不了 Python 寫出的 JSON:\n{r.stderr}"


def test_everything_missing_still_produces_a_valid_payload(payload: dict) -> None:
    """全部資料源掛掉時不能爆,而且必須誠實回報「不知道」。"""
    assert payload["dominance"]["leader"] is None
    assert payload["warning"]["n_usable"] == 0
    assert payload["warning"]["band"] == "無"
    assert len(payload["warning"]["flags"]) == 6


# ── 失敗即靜默(jsdom 行為測試,取代曾被註解騙過的正則比對)────────────────

REGIME_BRIDGE = Path(__file__).resolve().parent / "regime_bridge.mjs"


def _run_regime_fetch(mode: str) -> dict:
    require_js_bridge(
        "在 jsdom 裡跑線上真的 checkRegime():驗證抓不到資料時靜默隱藏、無未捕捉例外,"
        "而渲染本身拋例外時仍會輸出 console.error 而不被吞掉。"
    )
    r = subprocess.run(
        ["node", str(REGIME_BRIDGE), str(INDEX), "--fetch-mode", mode],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=OPS_ROOT, timeout=120,
    )
    if r.returncode != 0:
        pytest.fail(f"regime_bridge --fetch-mode {mode} 失敗:\n{r.stdout}\n{r.stderr}")
    return json.loads(r.stdout)


@pytest.mark.parametrize("mode", ["offline", "http_404", "http_500", "bad_json"])
def test_regime_fetch_failure_is_silent(mode: str) -> None:
    """抓不到 / 非 200 / 壞 JSON → 整塊不顯示、不亮錯誤列、不丟未捕捉例外、不記 console.error。

    舊版直接對原始碼跑正則找 `.catch(()=>{})`,會被上方註解裡的字面字串騙過;
    比照 2026-10-20 心跳指示器改為 jsdom 真實行為測試。
    """
    got = _run_regime_fetch(mode)
    assert got["unhandled_rejections"] == 0, f"[{mode}] 產生了未捕捉 rejection:{got}"
    assert got["console_errors"] == [], f"[{mode}] 抓取失敗不應輸出 console.error:{got}"
    assert got["panel_on"] is False, f"[{mode}] 抓取失敗不應顯示體制面板:{got}"
    assert got["err_display"] == "none" and got["err_text"] == "", f"[{mode}] 不應亮 #err:{got}"
    assert got["opsnote_on"] is False, f"[{mode}] 不應亮 #opsnote:{got}"


def test_regime_render_exception_logs_to_console_instead_of_hiding_bugs() -> None:
    """對照組:資料抓到了但 renderRegime() 內部拋例外時,必須 console.error 而非被外層空 catch 吞掉。"""
    got = _run_regime_fetch("render_throw")
    assert got["unhandled_rejections"] == 0, f"渲染例外不該外洩為 unhandledRejection:{got}"
    assert got["panel_on"] is False, f"渲染中途拋例外不該顯示半殘面板:{got}"
    assert len(got["console_errors"]) >= 1, (
        f"renderRegime() 拋例外竟沒有進 console.error(被外層空 catch 吞掉了):{got}"
    )


def test_panel_is_hidden_until_data_arrives(html: str) -> None:
    assert "#regimepanel{display:none}" in html
    assert "#regimepanel.on{display:block}" in html
    assert 'classList.add("on")' in html


def test_external_strings_are_escaped_before_innerhtml(html: str) -> None:
    """signals.json 帶有外部來源的字串(國發會燈號、錯誤訊息)。

    CLAUDE.md 第四道防線:外部內容進 innerHTML 必須經 esc();
    走 textContent 的節點(如 #warnband)則不得進 innerHTML,也不應再包 esc() 造成雙重轉義。
    """
    block = html[html.index("function renderRegime"):html.index("function checkRegime")]
    for field in ("f.label", "f.detail", "f.rule", "f.source", "f.why"):
        assert f"esc({field})" in block, f"{field} 未經 esc() 就進了 innerHTML"
    assert '$("warnband").innerHTML' not in block, "#warnband 不可改用 innerHTML"
    assert re.search(r'\$\("warnband"\)\.textContent\s*=\s*warn\.band', block), (
        "#warnband 應直接以 textContent 寫入 warn.band(不需再包 esc())"
    )
    assert "esc(n)" in block, "市場名稱未逸出"


# ── 硬邊界 ───────────────────────────────────────────────────────────────


def test_pwa_regime_layer_does_not_touch_the_cash_number(html: str) -> None:
    """renderRegime 不得寫入任何核心讀數的 DOM 節點。

    這是「不要把 PWA 改爛」的機械化保證:就算以後有人想「順手」讓警訊
    調整水位,這條會擋下來。
    """
    block = html[html.index("function renderRegime"):html.index("function checkRegime")]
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
    assert not touched, f"體制層碰到了核心讀數節點:{touched}"

    for fn in ("momCash", "vixCash", "compute(", "paintLadder", "renderTemp"):
        assert fn not in block, f"體制層呼叫了核心計算 {fn}"


def test_core_ladder_constants_are_untouched(html: str) -> None:
    """順手把兩腿階梯抄一份在這裡當金絲雀。改到它們的人會先撞到這條。"""
    assert "function momCash(mom){let c=0; if(mom<0)c=.30; if(mom<-.03)c=.60; " \
           "if(mom<-.08)c=.90; if(mom<-.13)c=1.0; return c;}" in html
    assert "function vixCash(r){let c=0; if(r>.5)c=.24; if(r>1.0)c=.42; " \
           "if(r>1.8)c=.66; if(r>2.6)c=.90; if(r>3.4)c=1.0; return c;}" in html


# ── 來源狀態:「沒得判斷」和「也壞了」不可以長得一樣 ─────────────────────


def _fake_sources(monkeypatch, series: dict[str, dict[int, float]]) -> None:
    """只讓 `series` 裡的市場有回應,其餘市場拋例外;CNN / NDC 一律失敗。

    `series` 的鍵是 MARKETS 的顯示名。回 `{}` 代表**抓成功但沒有可用收盤**
    —— 那是這幾條測試的重點之一,不能和拋例外混在一起。
    """
    by_symbol = {fetch_signals.MARKETS[n]: v for n, v in series.items()}

    def fake_market(symbol: str) -> dict[int, float]:
        if symbol in by_symbol:
            return by_symbol[symbol]
        raise RuntimeError("這個市場今天抓不到")

    def boom() -> dict:
        raise RuntimeError("來源掛了")

    monkeypatch.setattr(fetch_signals, "fetch_market", fake_market)
    monkeypatch.setattr(fetch_signals, "fetch_cnn", boom)
    monkeypatch.setattr(fetch_signals, "fetch_ndc", boom)


def _series(n: int) -> dict[int, float]:
    return {1_900_000 + i: 100.0 + (i % 7) for i in range(n)}


def test_markets_ok_uses_the_same_threshold_dominance_uses(monkeypatch) -> None:
    """兩個市場各回 10 天 → 主體判定算不出來,來源狀態就不可以是 ok。

    原本的 `ok: len(rets) >= 2` 數的是「抓到任何一筆」的市場,而
    `dominance()` 只收重疊樣本 >= MIN_OVERLAP(60)的市場。於是
    **`ok: true` 會和 `n_markets: 0` / `leader: null` 同時成立** ——
    一行綠色的來源狀態配一塊空白的面板,而這個專案的紀律是
    「沒得判斷」和「正常」在報告上必須長得不一樣。
    """
    names = list(fetch_signals.MARKETS)[:2]
    _fake_sources(monkeypatch, {n: _series(10) for n in names})

    payload = fetch_signals.build_signals()
    dom, mk = payload["dominance"], payload["sources"]["markets"]

    assert dom["n_markets"] == 0 and dom["leader"] is None, (
        "前提變了:10 天的樣本竟然進得了主體判定,這條測試要重寫"
    )
    assert mk["ok"] is False, (
        f"主體判定採用了 {dom['n_markets']} 個市場、leader 是 "
        f"{dom['leader']!r},來源狀態卻是 ok:{mk['ok']}"
    )
    assert mk["n_counted"] == dom["n_markets"], (
        "來源狀態自己數了一份市場數,和 dominance() 真的採用的那個不同 —— "
        "平行計數就是兩個門檻分家的起點"
    )
    for n in names:
        assert "不計入主體判定" in mk["detail"][n], (
            f"{n} 的樣本不足 {regime.MIN_OVERLAP} 天、已被 dominance() 排除,"
            f"報告那一格卻寫成 {mk['detail'][n]!r} —— 和一個正常市場長得一樣"
        )


def test_markets_with_enough_history_still_report_ok(monkeypatch) -> None:
    """控制組:夠長的兩個市場必須還是 ok。

    沒有這一條的話,把 `ok` 寫死成 `False` 也能讓上面那條綠。
    """
    names = list(fetch_signals.MARKETS)[:2]
    _fake_sources(monkeypatch, {names[0]: _series(200),
                                names[1]: {1_900_000 + i: 100.0 + i * 0.5
                                           for i in range(200)}})

    payload = fetch_signals.build_signals()
    dom, mk = payload["dominance"], payload["sources"]["markets"]

    assert dom["n_markets"] == 2, f"前提變了:n_markets 是 {dom['n_markets']}"
    assert mk["ok"] is True, f"兩個夠長的市場卻回 ok:{mk['ok']}"
    assert mk["n_counted"] == 2


def test_a_successful_but_empty_response_is_not_reported_as_a_failure(
        monkeypatch) -> None:
    """抓成功但沒有可用收盤 ≠ 抓不到。

    原本走 `st.get("error", "失敗")`:沒有 error 鍵時回**裸的「失敗」**,
    於是一個 HTTP 200、`close` 全是 null 的回應(改代號、下市、整段都是假日
    時真的會這樣)會被記成和斷線一模一樣的字。而 `_try` 自己回的是 ok:True
    —— 那個判斷被丟掉了。
    """
    names = list(fetch_signals.MARKETS)
    _fake_sources(monkeypatch, {names[0]: {}})

    detail = fetch_signals.build_signals()["sources"]["markets"]["detail"]
    empty, broken = detail[names[0]], detail[names[1]]

    assert empty != "失敗", "成功但空的回應被記成裸的「失敗」,和斷線分不開"
    assert "0 天" in empty, f"空回應那一格應該說清楚拿到 0 天:{empty!r}"
    assert "Error" in broken, f"真的失敗那一格應該帶例外類別:{broken!r}"
    assert empty != broken, "兩種狀態在報告上長得一樣"


def test_fetch_ndc_parses_quoted_fields_with_commas(monkeypatch) -> None:
    """NDC CSV 若含引號與逗號(例如備註欄或表頭),必須用標準庫 csv 正確解析。

    裸 `split(",")` 會把引號裡的逗號切斷,造成該列欄數不等於表頭而被靜默丟棄 ——
    最新一個月若是那一列,就會默默退回上個月而不報錯。
    """
    csv_text = (
        '\ufeff"Date","景氣對策信號綜合分數","景氣對策信號","領先指標不含趨勢指數","備註,說明"\n'
        '202606,32,黃紅,100.5,正常\n'
        '"202607","35","黃紅","101.2","出口,消費回溫"\n'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(fetch_signals.NDC_MEMBER, csv_text.encode("utf-8"))
    zip_bytes = buf.getvalue()
    meta_bytes = json.dumps(
        {"result": {"distribution": [{"resourceDownloadUrl": "https://ndc.example/data.zip"}]}}
    ).encode("utf-8")

    def fake_get(url: str, headers=None, retries: int = 3) -> bytes:
        if url == fetch_signals.NDC_META:
            return meta_bytes
        if url == "https://ndc.example/data.zip":
            return zip_bytes
        raise AssertionError(f"非預期網址:{url}")

    monkeypatch.setattr(fetch_signals, "_get", fake_get)
    got = fetch_signals.fetch_ndc()
    assert got["month"] == "2026-07", f"含引號逗號的最新列被丟掉了:{got}"
    assert got["score"] == 35.0
    assert got["light"] == "黃紅"
    assert got["leading_ex_trend"] == 101.2
    assert got["leading_mom"] == 0.7
    assert got["n_months"] == 2
