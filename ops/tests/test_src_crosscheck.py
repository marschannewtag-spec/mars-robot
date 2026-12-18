"""使用者設定的 S&P 來源和本專案鏡像對帳(2026-12-18)。

為什麼有這組測試
----------------
`實測` 2026-12-18:同一個使用者,手機設了自有 Worker、電腦沒設,同一天兩邊
顯示 42% 與 60%。手機的 Worker 算出乖離 -1.4%、鏡像是 -4.2%,趨勢腿一個 30%、
一個 60%。`fetchSP()` 的順序是「Worker 成功就不看鏡像」,所以畫面上沒有任何
一處看得出兩個來源在各說各話 —— 同一份事實兩個定義,沒有人對帳。

修法是在用到使用者自己的來源時,另外抓鏡像、用**同一支 `compute()`** 重算
趨勢腿,水位不同就在 `#srcnote` 說出來。只提示,不改上方的現金水位。

這組測試只問使用者看得到的東西:跑線上真的那支 `load()`(srccheck_bridge.mjs),
看 `#srcnote` 有沒有亮、說的對不對、上方數字有沒有被動到、離線時回不回得來。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import INDEX, require_js_bridge

BRIDGE = Path(__file__).resolve().parent / "srccheck_bridge.mjs"


def _run(scenario: str) -> dict:
    require_js_bridge(
        "跑線上真的那支 load():使用者設定的 S&P 來源 vs 本專案鏡像的對帳 → "
        "#srcnote → localStorage → 離線重畫。失去它,兩個來源給出不同水位時"
        "畫面上會再次沒有任何提示。")
    proc = subprocess.run(
        ["node", str(BRIDGE), str(INDEX), scenario],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180)
    if proc.returncode != 0:
        pytest.fail(f"srccheck 橋接器失敗(情境 {scenario}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def test_disagreeing_sources_light_the_note_with_both_numbers() -> None:
    """Worker 算 30%、鏡像算 60% → 警示列亮,兩個水位、兩個乖離都寫出來。"""
    got = _run("differ")
    note = got["online"]["note"]
    assert note["on"], got
    assert "30%" in note["text"] and "60%" in note["text"], note
    assert "-1.3%" in note["text"] and "-3.9%" in note["text"], note
    assert "自有Worker" in note["text"], note


def test_the_note_does_not_change_the_cash_level() -> None:
    """只提示,不替使用者選來源:上方水位與趨勢腿仍是使用者設定的來源算的。"""
    got = _run("differ")
    assert got["online"]["bigpct"] == "30%", got["online"]
    assert got["online"]["momcash"] == "30%", got["online"]
    assert "自有Worker" in got["online"]["src"], got["online"]


def test_agreeing_sources_stay_quiet() -> None:
    """兩邊同一級 → 不亮。一個會亂叫的警示列幾天後就會被無視。"""
    got = _run("agree")
    assert not got["online"]["note"]["on"], got
    assert got["cacheSrcCheck"]["state"] == "agree", got


def test_an_unreachable_mirror_says_it_was_not_checked() -> None:
    """鏡像抓不到 → 說「沒對帳」,不可以跟「對過了、一致」長得一樣。"""
    got = _run("mirror_dead")
    note = got["online"]["note"]
    assert note["on"], got
    assert "沒有和本專案鏡像對帳" in note["text"], note
    assert got["online"]["bigpct"] == "30%", "鏡像掛了不該影響使用者來源算出的水位"


@pytest.mark.parametrize("scenario", ["no_worker", "worker_dead"])
def test_nothing_to_check_when_the_screen_already_uses_the_mirror(scenario: str) -> None:
    """沒設 Worker、或 Worker 掛了退回鏡像 → 畫面用的就是鏡像,不亮,也不多抓一次。"""
    got = _run(scenario)
    assert not got["online"]["note"]["on"], got
    assert "本專案鏡像" in got["online"]["src"], got["online"]
    assert got["mirrorCalls"] == 1, f"鏡像被抓了 {got['mirrorCalls']} 次,預設路徑不該多一次請求"


@pytest.mark.parametrize("scenario,on", [("differ", True), ("mirror_dead", True), ("agree", False)])
def test_the_note_survives_the_offline_cache_path(scenario: str, on: bool) -> None:
    """存進快取、離線重畫 → 警示列跟線上一模一樣。"""
    got = _run(scenario)
    assert got["offline"]["painted"], got
    assert got["offline"]["note"] == got["online"]["note"], got
    assert got["offline"]["note"]["on"] is on, got


def test_twelvedata_user_source_triggers_crosscheck() -> None:
    """設了 TwelveData key(沒設 Worker)→ 同樣是 user:true,必須與鏡像對帳。

    只測 Worker 的話,TwelveData 分支漏掉 `user:true` 不會被任何測試抓到。
    """
    got = _run("twelvedata")
    note = got["online"]["note"]
    assert got["mirrorCalls"] == 1, f"TwelveData 路徑沒有抓鏡像對帳:mirrorCalls={got['mirrorCalls']}"
    assert note["on"], got
    assert "SPY/TwelveData" in note["text"], note
    assert "30%" in note["text"] and "60%" in note["text"], note
    assert got["online"]["bigpct"] == "30%", "對帳只提示,不得改寫 TwelveData 算出的水位"
    assert got["online"]["momcash"] == "30%", got["online"]
    assert "SPY/TwelveData" in got["online"]["src"], got["online"]
    assert got["cacheSrcCheck"]["state"] == "differ", got
    assert got["offline"]["painted"] and got["offline"]["note"] == note, got


@pytest.mark.parametrize("scenario", ["differ", "no_worker", "twelvedata"])
def test_load_parses_vix_csv_only_once(scenario: str) -> None:
    """load() 取得 VIX CSV 後只解析一次,compute() 與 crossCheckSP() 共用結果。"""
    got = _run(scenario)
    assert got["parseCsvCalls"] == 1, (
        f"[{scenario}] load() 呼叫了 {got['parseCsvCalls']} 次 parseCSV(),預期 1 次"
    )
