"""核心 load(force) 請求序號競態測試(B-2)。

為什麼有這組測試
----------------
開頁自動發出的 `load(false)` 若卡在慢網路,使用者隨後按「更新」或儲存設定
觸發 `load(true)` 並快速成功後,較早那次慢請求一旦逾時或晚到:
- 失敗時會走進 `catch`,把剛成功的線上頁打回「離線快取」與紅字 `#err`;
- 成功時會用舊資料覆寫 `localStorage` 與畫面;
- `finally` 會提前解除進行中新請求的 `#refresh.spin`。

和 `checkWeekly()` 的 `st.reqId` 一致,`load()` 改用模組級 `_loadReqId` 遞增序號:
每個 `await` 之後與 `catch` 內過期即 return,`finally` 只在最新請求時解除 `.spin`。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import INDEX, OPS_ROOT, require_js_bridge

BRIDGE = Path(__file__).resolve().parent / "load_race_bridge.mjs"


@pytest.fixture(scope="module")
def race() -> dict:
    require_js_bridge(
        "跑線上真的那支 load(force) 驗證請求序號競態:慢的舊請求失敗或晚到時"
        "不得把剛成功的線上畫面打回離線快取與紅字 #err,也不得提前解除 .spin。"
    )
    proc = subprocess.run(
        ["node", str(BRIDGE), str(INDEX)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=OPS_ROOT, timeout=120,
    )
    if proc.returncode != 0:
        pytest.fail(f"load_race 橋接器失敗:\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout)


def test_stale_failed_load_does_not_clobber_fresh_online_screen(race: dict) -> None:
    """慢的舊請求失敗不得蓋掉新請求的成功畫面(#err、#sfresh、#asof)。"""
    s = race["stale_fail_after_fresh_ok"]
    assert s["afterNew"]["errDisplay"] == "none", s["afterNew"]
    assert s["afterNew"]["sfresh"] == "剛剛", s["afterNew"]
    assert "離線" not in s["afterNew"]["asof"], s["afterNew"]

    after = s["afterOldFail"]
    assert after["errDisplay"] == "none", f"過期舊請求失敗竟然亮起 #err:{after}"
    assert after["sfresh"] == "剛剛", f"過期舊請求失敗竟然把 #sfresh 打回離線:{after}"
    assert "離線" not in after["asof"], f"過期舊請求失敗竟然在 #asof 加上離線:{after}"
    assert after["bigpct"] == "60%", after
    assert not after["spin"], after


def test_stale_success_does_not_overwrite_newer_screen_or_cache(race: dict) -> None:
    """慢的舊請求晚到成功不得覆寫新請求已渲染的水位與 localStorage。"""
    s = race["stale_ok_after_fresh_ok"]
    assert s["afterNew"]["bigpct"] == "60%", s["afterNew"]
    assert s["afterNew"]["cachedLastSp"] == 958, s["afterNew"]

    after = s["afterOldOk"]
    assert after["bigpct"] == "60%", f"過期舊請求成功把畫面蓋回舊水位:{after}"
    assert after["cachedLastSp"] == 958, f"過期舊請求成功覆寫了 localStorage:{after}"
    assert s["staleComputeCalls"] == 0, (
        f"過期舊請求在 Promise.all 返回後沒立刻中止,仍多跑了 {s['staleComputeCalls']} 次 compute()"
    )


def test_stale_load_expiring_during_crosscheck_is_discarded(race: dict) -> None:
    """舊請求在 await crossCheckSP() 期間過期時,也不得覆寫新請求的結果。"""
    s = race["stale_crosscheck_after_fresh_ok"]
    assert s["mirrorCallsAtHandover"] >= 1, f"前置條件失敗:舊請求沒有進入 crossCheckSP:{s}"
    assert s["afterNew"]["bigpct"] == "60%", s["afterNew"]
    assert s["afterOldCrossCheck"]["bigpct"] == "60%", (
        f"過期舊請求從 crossCheckSP 返回後把畫面蓋回舊水位:{s['afterOldCrossCheck']}"
    )
    assert s["afterOldCrossCheck"]["cachedLastSp"] == 958, s["afterOldCrossCheck"]


def test_stale_load_finishing_early_does_not_clear_active_spin(race: dict) -> None:
    """新請求仍在載入中時,先結束的舊請求不得在 finally 提前解除 #refresh.spin。"""
    s = race["stale_finish_keeps_spin"]
    assert s["whileNewPending"]["spin"], (
        f"舊請求先結束竟然把仍在進行的新請求 .spin 拿掉了:{s['whileNewPending']}"
    )
    assert s["whileNewPending"]["errDisplay"] == "none", s["whileNewPending"]
    assert not s["afterNewDone"]["spin"], f"最新請求完成後 .spin 未解除:{s['afterNewDone']}"


def test_latest_failed_load_still_shows_error_and_offline_cache(race: dict) -> None:
    """對照組:最新請求失敗時仍必須顯示 #err、離線快取並解除 .spin。"""
    s = race["single_fail_control"]
    assert s["errDisplay"] == "block", f"最新請求失敗未顯示 #err:{s}"
    assert "離線" in s["errText"], s
    assert s["sfresh"] == "離線快取", s
    assert "離線" in s["asof"], s
    assert not s["spin"], s
