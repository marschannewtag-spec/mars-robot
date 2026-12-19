"""週線互動圖資料管線 —— publish_pwa._publish_weekly / weekly_chart_payload 與線上健檢。

釘住週線管線規格的核心不變量:
  - 結構緊湊(陣列的陣列 + columns 表頭 + generated_at + note)且嚴格 JSON(allow_nan=False),大小 < 150 KB,欄位與 index.html 對帳
  - 週界以 UTC 週一到週日分組並取 S&P 與 VIX 共同交易日:跨年不拆週、假日不混入隔日 VIX、不出現週六/週日
  - VIX 該週高點取截至該共同交易日的日內 HIGH,不是最高收盤(HIGH 缺漏才退回 CLOSE)
  - monthly 現金水位直接呼叫 engine.py 且不 shift,與 engine 對 fixtures 逐月完全相等
  - 截斷未來資料不改變過去週與月(無前視)
  - weekly 失敗時 sp/vix 兩份既有鏡像照樣發布,且 main() 只有在全敗時才回非零
  - check_published_weekly 以消費端嚴格判準驗證並接入 run_all(),獨立於 mirror_is_serving()
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import yaml

import engine
import health_check as hc
import publish_pwa
from conftest import INDEX, OPS_ROOT


def _strict_loads(text: str) -> dict:
    """用嚴格 JSON 解析,遇到 NaN / Infinity / -Infinity 直接拋例外。"""

    def _reject(token: str) -> None:
        raise ValueError(f"非嚴格 JSON 常數:{token}")

    return json.loads(text, parse_constant=_reject)


def _pair_frames(
    rows: list[tuple[str, float, float, float | None]],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """造一對 (sp_daily, vix_daily),每筆為 (date, sp_close, vix_close, vix_high)。"""
    sp = pd.DataFrame({
        "date": [r[0] for r in rows],
        "close": [r[1] for r in rows],
    })
    vix = pd.DataFrame({
        "DATE": [r[0] for r in rows],
        "CLOSE": [r[2] for r in rows],
        "HIGH": [r[3] for r in rows],
    })
    return sp, vix


# --------------------------------------------------------------------------
# 1. 結構、嚴格 JSON、1990-01 起點與檔案大小
# --------------------------------------------------------------------------

def test_weekly_chart_structure_strict_json_and_size(
    tmp_path: Path, monkeypatch, sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """發布檔必須是緊湊且嚴格的 JSON,含必要表頭與誠實度說明,且 < 150 KB。"""
    monkeypatch.setattr(
        publish_pwa.fetch_data,
        "load",
        lambda name, **kw: {"sp_daily": sp_daily, "vix": vix_daily}[name],
    )
    now = datetime(2026, 8, 5, 12, 0, 0, tzinfo=timezone.utc)
    summary = publish_pwa.publish(out_dir=tmp_path, now=now)

    path = tmp_path / publish_pwa.WEEKLY_CHART
    assert path.exists()
    raw = path.read_text(encoding="utf-8")
    raw_bytes = raw.encode("utf-8")
    assert len(raw_bytes) < 150 * 1024, (
        f"weekly_chart.json 為 {len(raw_bytes)} bytes,超過 150 KB 目標"
    )
    assert summary["weekly_bytes"] == len(raw_bytes)

    data = _strict_loads(raw)
    # 嚴格序列化驗證(allow_nan=False)
    json.dumps(data, ensure_ascii=False, allow_nan=False)

    assert data["generated_at"] == "2026-08-05T12:00:00+00:00"
    assert "月水位由月頻引擎算出，週線只供圖表脈絡，不改變現金水位" in data["note"]

    assert data["weekly"]["columns"] == list(publish_pwa.WEEKLY_COLUMNS)
    assert data["monthly"]["columns"] == list(publish_pwa.MONTHLY_COLUMNS)

    w_rows = data["weekly"]["rows"]
    m_rows = data["monthly"]["rows"]
    assert len(w_rows) == summary["weekly_rows"] > 1500
    assert len(m_rows) == summary["weekly_months"] == 440
    assert w_rows[-1][0] == summary["weekly_last"]

    w_dates = [r[0] for r in w_rows]
    assert w_dates == sorted(w_dates)
    assert len(w_dates) == len(set(w_dates)), "同一週日期重複出現"
    assert w_dates[0] >= "1990-01-01"
    for r in w_rows:
        assert len(r) == 4
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[0])
        assert all(isinstance(x, (int, float)) and math.isfinite(x) for x in r[1:])

    m_yms = [r[0] for r in m_rows]
    assert m_yms == sorted(m_yms)
    assert len(m_yms) == len(set(m_yms))
    assert m_yms[0] == "1990-01"
    for r in m_rows:
        assert len(r) == 4
        assert re.fullmatch(r"\d{4}-\d{2}", r[0])
        assert all(
            isinstance(x, (int, float)) and math.isfinite(x) and 0.0 <= x <= 1.0
            for x in r[1:]
        )


def test_publish_weekly_rejects_nan_with_allow_nan_false(
    tmp_path: Path, monkeypatch, sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """序列化必須開 allow_nan=False:payload 若含 NaN 必須拒絕寫檔。"""
    monkeypatch.setattr(
        publish_pwa.fetch_data,
        "load",
        lambda name, **kw: {"sp_daily": sp_daily, "vix": vix_daily}[name],
    )
    bad = {
        "generated_at": "2026-08-05T00:00:00+00:00",
        "note": publish_pwa.WEEKLY_NOTE,
        "weekly": {
            "columns": list(publish_pwa.WEEKLY_COLUMNS),
            "rows": [["2026-08-05", float("nan"), 16.5, 16.65]],
        },
        "monthly": {
            "columns": list(publish_pwa.MONTHLY_COLUMNS),
            "rows": [["2026-08", 0.0, 0.0, 0.0]],
        },
    }
    monkeypatch.setattr(publish_pwa, "weekly_chart_payload", lambda *a, **kw: bad)

    with pytest.raises(ValueError):
        publish_pwa._publish_weekly(tmp_path, now=None)
    assert not (tmp_path / publish_pwa.WEEKLY_CHART).exists()


def test_starts_from_1990_01_even_when_earlier_data_exists() -> None:
    """兩邊都有 1989 年資料時,輸出仍從 1990-01 起,但動能腿暖機仍用完整歷史。"""
    # 造 1988-12 .. 1990-02 每週一筆(週五)
    dates = pd.date_range("1988-12-02", "1990-02-23", freq="W-FRI")
    rows = [(d.strftime("%Y-%m-%d"), 300.0 + i, 18.0, 20.0) for i, d in enumerate(dates)]
    sp, vix = _pair_frames(rows)

    payload = publish_pwa.weekly_chart_payload(sp, vix)
    w_dates = [r[0] for r in payload["weekly"]["rows"]]
    m_yms = [r[0] for r in payload["monthly"]["rows"]]

    assert w_dates and w_dates[0] == "1990-01-05"
    assert all(d >= "1990-01-01" for d in w_dates)
    assert m_yms == ["1990-01", "1990-02"]


# --------------------------------------------------------------------------
# 2. 週界:跨年、週中假日、週六日不出現、UTC 分組
# --------------------------------------------------------------------------

def test_cross_year_week_stays_one_week() -> None:
    """跨年那一週(12/30 週一..01/03 週五,01/01 休市)必須合成單一週,不拆成兩週。"""
    sp, vix = _pair_frames([
        ("2024-12-30", 5906.94, 17.40, 18.20),  # Mon
        ("2024-12-31", 5881.63, 17.35, 33.50),  # Tue (該週最高 HIGH 在年底)
        # 2025-01-01 Wed 休市
        ("2025-01-02", 5868.55, 17.93, 19.10),  # Thu
        ("2025-01-03", 5942.47, 16.13, 17.00),  # Fri
    ])
    payload = publish_pwa.weekly_chart_payload(sp, vix)
    assert payload["weekly"]["rows"] == [
        ["2025-01-03", 5942.47, 16.13, 33.5],
    ]


def test_midweek_and_friday_holidays_use_actual_last_trading_day() -> None:
    """週五休市(耶穌受難日)取週四,週中休市仍維持單一週並取週五。"""
    sp, vix = _pair_frames([
        # Week 1: 2025-04-14 (Mon) .. 2025-04-17 (Thu), 2025-04-18 (Fri) 休市
        ("2025-04-14", 5405.97, 30.89, 34.00),
        ("2025-04-15", 5396.63, 30.12, 31.50),
        ("2025-04-16", 5275.70, 32.64, 35.10),
        ("2025-04-17", 5282.70, 29.65, 33.00),
        # Week 2: 2025-06-16 (Mon) .. 2025-06-20 (Fri), 2025-06-19 (Thu) 休市
        ("2025-06-16", 6033.11, 19.11, 20.50),
        ("2025-06-17", 5982.72, 21.60, 22.80),
        ("2025-06-18", 5980.87, 20.14, 21.00),
        ("2025-06-20", 5967.84, 20.62, 21.40),
    ])
    payload = publish_pwa.weekly_chart_payload(sp, vix)
    assert payload["weekly"]["rows"] == [
        ["2025-04-17", 5282.7, 29.65, 35.1],
        ["2025-06-20", 5967.84, 20.62, 22.8],
    ]


def test_no_saturday_or_sunday_dates_appear_on_fixtures(
    sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """整段 1990 起資料的週末日期不得出現週六或週日(擋住 resample('W') 寫成週日)。"""
    payload = publish_pwa.weekly_chart_payload(sp_daily, vix_daily)
    rows = payload["weekly"]["rows"]
    assert len(rows) > 1500
    weekends = [
        r[0] for r in rows if datetime.strptime(r[0], "%Y-%m-%d").weekday() >= 5
    ]
    assert weekends == [], f"週線日期出現週六/週日:{weekends[:5]}"


def test_week_boundary_uses_utc_not_local_time() -> None:
    """分週與輸出日期必須用 UTC。

    2026-01-03T07:00:00+08:00 的 UTC 時刻是 2026-01-02 23:00(週五),
    但本地 +08 是 2026-01-03(週六);
    2026-01-05T07:00:00+08:00 的 UTC 時刻是 2026-01-04 23:00(週日,仍屬 12/29 那週),
    但本地 +08 是 2026-01-05(下週一)—— 不用 UTC 會多拆出一週且出現週六日期。
    """
    sp1, vix1 = _pair_frames([
        ("2025-12-30T05:00:00+08:00", 5800.0, 15.0, 16.0),  # UTC Mon 2025-12-29
        ("2026-01-03T07:00:00+08:00", 5900.0, 16.5, 19.0),  # UTC Fri 2026-01-02 (+08 Sat)
    ])
    rows1 = publish_pwa.weekly_chart_payload(sp1, vix1)["weekly"]["rows"]
    assert rows1 == [["2026-01-02", 5900.0, 16.5, 19.0]]
    assert datetime.strptime(rows1[0][0], "%Y-%m-%d").weekday() == 4

    sp2, vix2 = _pair_frames([
        ("2025-12-30T05:00:00+08:00", 5800.0, 15.0, 16.0),  # UTC Mon 2025-12-29
        ("2026-01-05T07:00:00+08:00", 5910.0, 17.0, 21.0),  # UTC Sun 2026-01-04 (+08 Mon)
    ])
    rows2 = publish_pwa.weekly_chart_payload(sp2, vix2)["weekly"]["rows"]
    assert len(rows2) == 1, "UTC 週日 23:00 仍屬同一週(週一到週日),不該被本地 +08 拆成兩週"
    assert rows2[0][1:] == [5910.0, 17.0, 21.0]


# --------------------------------------------------------------------------
# 3. HIGH 取日內最高,不是最高收盤
# --------------------------------------------------------------------------

def test_vix_high_takes_intraday_high_not_max_close(
    sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """造一個盤中高點 > 全週所有收盤的週,並回驗 2024-08-05 真實事件。"""
    sp, vix = _pair_frames([
        ("2024-08-05", 5186.33, 38.57, 65.73),  # 盤中衝到 65.73,遠高於所有收盤
        ("2024-08-06", 5240.03, 27.71, 39.12),
        ("2024-08-07", 5199.50, 27.85, 28.50),
        ("2024-08-08", 5319.31, 23.79, 29.20),
        ("2024-08-09", 5344.16, 20.37, 24.10),
    ])
    rows = publish_pwa.weekly_chart_payload(sp, vix)["weekly"]["rows"]
    assert rows == [["2024-08-09", 5344.16, 20.37, 65.73]]

    # 實資料對照:2024-08-05 那一週的日內最高就是 65.73,不是最高收盤 38.57
    real_rows = publish_pwa.weekly_chart_payload(sp_daily, vix_daily)["weekly"]["rows"]
    aug24 = [r for r in real_rows if r[0] == "2024-08-09"]
    assert len(aug24) == 1
    assert aug24[0][3] == pytest.approx(65.73, abs=1e-2)
    assert aug24[0][3] > 38.57

    # HIGH 缺漏時退回 CLOSE(對齊 engine.build_vix_monthly / vix_payload)
    sp_fb, vix_fb = _pair_frames([
        ("2024-08-05", 5186.33, 38.57, None),
        ("2024-08-09", 5344.16, 20.37, 24.10),
    ])
    fb_rows = publish_pwa.weekly_chart_payload(sp_fb, vix_fb)["weekly"]["rows"]
    assert fb_rows == [["2024-08-09", 5344.16, 20.37, 38.57]]


# --------------------------------------------------------------------------
# 4. monthly 現金水位與 engine 對 fixtures 逐月完全相等(不 shift,不重寫公式)
# --------------------------------------------------------------------------

def test_monthly_cash_matches_engine_exactly_on_fixtures(
    monkeypatch, sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """逐月比對 440 個月的 cash / mom_cash / vix_cash,並確認真的呼叫 engine.py。"""
    calls: list[str] = []
    orig_sp = engine.sp_monthly
    orig_vix = engine.build_vix_monthly
    orig_sig = engine.signal_frame

    def spy_sp(df):
        calls.append("sp_monthly")
        return orig_sp(df)

    def spy_vix(df):
        calls.append("build_vix_monthly")
        return orig_vix(df)

    def spy_sig(sp_m, vix_m):
        calls.append("signal_frame")
        return orig_sig(sp_m, vix_m)

    monkeypatch.setattr(engine, "sp_monthly", spy_sp)
    monkeypatch.setattr(engine, "build_vix_monthly", spy_vix)
    monkeypatch.setattr(engine, "signal_frame", spy_sig)

    payload = publish_pwa.weekly_chart_payload(sp_daily, vix_daily)
    assert calls == ["sp_monthly", "build_vix_monthly", "signal_frame"], (
        f"必須直接呼叫 engine.py 現有函式,實際呼叫:{calls}"
    )

    expected = orig_sig(orig_sp(sp_daily), orig_vix(vix_daily))
    expected = expected[expected["ym"] >= "1990-01"].reset_index(drop=True)
    got = payload["monthly"]["rows"]

    assert len(got) == len(expected) == 440
    for row, (_, exp) in zip(got, expected.iterrows()):
        ym, cash, mc, vc = row
        assert ym == exp["ym"]
        assert cash == exp["cash"], f"{ym}: cash {cash} != {exp['cash']}"
        assert mc == exp["mom_cash"], f"{ym}: mom_cash {mc} != {exp['mom_cash']}"
        assert vc == exp["vix_cash"], f"{ym}: vix_cash {vc} != {exp['vix_cash']}"
        assert cash == max(mc, vc)

    # 關鍵歷史時點不 shift(與黃金基準訊號錨一致)
    by_ym = {r[0]: r[1] for r in got}
    assert by_ym["2008-10"] == 1.0
    assert by_ym["2015-08"] == 0.66
    assert by_ym["2020-03"] == 1.0
    assert by_ym["2022-06"] == 1.0


# --------------------------------------------------------------------------
# 5. 無前視:截斷未來資料不得改變過去週與月
# --------------------------------------------------------------------------

def test_truncating_future_data_does_not_change_past_weeks_or_months(
    sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """砍掉 2015-12-31 之後的資料,之前每一週與每一個月的輸出必須完全相等。"""
    full = publish_pwa.weekly_chart_payload(sp_daily, vix_daily)

    cut = "2015-12-31"  # 週四,且 2016-01-01 休市 -> 同時是該週與該月最後交易日
    sp_cut = sp_daily[sp_daily["date"] <= cut].copy()
    vix_cut = vix_daily[vix_daily["DATE"] <= cut].copy()
    trunc = publish_pwa.weekly_chart_payload(sp_cut, vix_cut)

    full_w = {r[0]: r for r in full["weekly"]["rows"]}
    trunc_w = trunc["weekly"]["rows"]
    assert len(trunc_w) > 1300
    for row in trunc_w:
        assert row[0] in full_w
        assert row == full_w[row[0]], (
            f"截斷未來資料改變了過去的週 {row[0]}: {row} != {full_w[row[0]]}"
        )

    full_m = {r[0]: r for r in full["monthly"]["rows"]}
    trunc_m = trunc["monthly"]["rows"]
    assert len(trunc_m) > 300
    for row in trunc_m:
        assert row[0] in full_m
        assert row == full_m[row[0]], (
            f"截斷未來資料改變了過去的月 {row[0]}: {row} != {full_m[row[0]]}"
        )


# --------------------------------------------------------------------------
# 6. 獨立容錯:weekly 壞掉時 sp / vix 兩份既有鏡像照樣發布
# --------------------------------------------------------------------------

def test_weekly_failure_does_not_affect_sp_and_vix_mirrors(
    tmp_path: Path, monkeypatch, sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """_publish_weekly 失敗時,sp_monthly.json 與 vix_daily.csv 必須照常更新。"""
    monkeypatch.setattr(
        publish_pwa.fetch_data,
        "load",
        lambda name, **kw: {"sp_daily": sp_daily, "vix": vix_daily}[name],
    )

    def boom(*args, **kwargs):
        raise RuntimeError("週線聚合爆炸")

    monkeypatch.setattr(publish_pwa, "_publish_weekly", boom)
    summary = publish_pwa.publish(out_dir=tmp_path)

    assert (tmp_path / publish_pwa.SP_MONTHLY).exists()
    assert (tmp_path / publish_pwa.VIX_DAILY).exists()
    assert not (tmp_path / publish_pwa.WEEKLY_CHART).exists()
    assert summary["sp_months"] > 100
    assert summary["vix_rows"] > 1000
    assert summary["errors"].keys() == {"weekly"}
    assert "RuntimeError" in summary["errors"]["weekly"]


def test_weekly_failure_leaves_previous_weekly_file_untouched(
    tmp_path: Path, monkeypatch, sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """weekly 失敗時既有的 weekly_chart.json 不得被截斷或覆寫,且 sp/vix 仍成功。"""
    monkeypatch.setattr(
        publish_pwa.fetch_data,
        "load",
        lambda name, **kw: {"sp_daily": sp_daily, "vix": vix_daily}[name],
    )
    publish_pwa.publish(out_dir=tmp_path)
    before = (tmp_path / publish_pwa.WEEKLY_CHART).read_text(encoding="utf-8")
    assert len(before) > 1000

    monkeypatch.setattr(
        publish_pwa,
        "weekly_chart_payload",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("暫時失敗")),
    )
    summary = publish_pwa.publish(out_dir=tmp_path)

    after = (tmp_path / publish_pwa.WEEKLY_CHART).read_text(encoding="utf-8")
    assert after == before
    assert summary["errors"].keys() == {"weekly"}
    assert summary["sp_months"] > 100
    assert summary["vix_rows"] > 1000


def test_main_exit_code_reflects_three_independent_artifacts(
    tmp_path: Path, monkeypatch, sp_daily: pd.DataFrame
) -> None:
    """只有三份全敗才回 1;vix 與 weekly 同時失敗但 sp 成功仍須回 0。"""
    def vix_dead(name, **kw):
        if name == "vix":
            raise FileNotFoundError("vix 不在")
        return sp_daily

    monkeypatch.setattr(publish_pwa.fetch_data, "load", vix_dead)
    monkeypatch.setattr(publish_pwa.sys, "argv", ["publish_pwa.py", "--out", str(tmp_path)])
    assert publish_pwa.main() == 0
    assert (tmp_path / publish_pwa.SP_MONTHLY).exists()

    def all_dead(name, **kw):
        raise FileNotFoundError(f"{name} 不在")

    monkeypatch.setattr(publish_pwa.fetch_data, "load", all_dead)
    assert publish_pwa.main() == 1


# --------------------------------------------------------------------------
# 7. 4-C: 週資料截到 min(S&P 最後日, VIX 最後日) 且擋掉 VIX CLOSE <= 0
# --------------------------------------------------------------------------

def test_weekly_truncates_to_min_end_date_when_sp_is_ahead_of_vix() -> None:
    """S&P 比 VIX 多一天(例如 Yahoo 已有盤中/當日、VIX 停在前一日)時,最後一列日期必須對齊 VIX 最後日。"""
    sp = pd.DataFrame({
        "date": ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"],
        "close": [7200.0, 7210.0, 7220.0, 7250.5, 7285.87],
    })
    vix = pd.DataFrame({
        "DATE": ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"],
        "CLOSE": [18.5, 19.0, 21.0, 20.38],
        "HIGH": [19.2, 20.1, 25.57, 22.0],
    })
    rows = publish_pwa.weekly_chart_payload(sp, vix)["weekly"]["rows"]
    assert rows == [["2026-12-17", 7250.5, 20.38, 25.57]], (
        f"S&P 多出 12-18 時,週列必須截到 VIX 最後日 2026-12-17 且 S&P 取 12-17 收盤:{rows}"
    )

    # 對稱情境:VIX 比 S&P 多一天 → 截到 S&P 最後日
    sp2 = sp.iloc[:-2].copy()  # 2026-12-14..2026-12-16
    rows2 = publish_pwa.weekly_chart_payload(sp2, vix)["weekly"]["rows"]
    assert rows2 == [["2026-12-16", 7220.0, 21.0, 25.57]]


def test_weekly_drops_non_positive_vix_close_and_clamps_high_to_close() -> None:
    """VIX CLOSE <= 0 必須被擋掉;HIGH 缺漏或 < CLOSE 時不得出現 vix_high < vix_close。"""
    sp = pd.DataFrame({
        "date": ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"],
        "close": [7200.0, 7210.0, 7220.0, 7250.0],
    })
    vix = pd.DataFrame({
        "DATE": ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"],
        "CLOSE": [18.0, 0.0, -3.5, 20.5],
        "HIGH": [17.0, 22.0, 25.0, 19.0],  # 12-14 與 12-17 的 HIGH < CLOSE;12-15/16 應被整列剔除
    })
    rows = publish_pwa.weekly_chart_payload(sp, vix)["weekly"]["rows"]
    assert rows == [["2026-12-17", 7250.0, 20.5, 20.5]], (
        f"非正 CLOSE 未剔除或 HIGH < CLOSE 未夾回 CLOSE:{rows}"
    )


def test_weekly_uses_common_trading_day_on_holiday_and_all_weeks_match_daily_closes(
    sp_daily: pd.DataFrame, vix_daily: pd.DataFrame
) -> None:
    """A1: 每週只取 S&P 與 VIX 共同交易日;2026-06-18/19 假日截斷不變,且全段 1900+ 週逐日對帳。"""
    full = publish_pwa.weekly_chart_payload(sp_daily, vix_daily)["weekly"]["rows"]
    assert len(full) > 1900, f"預期超過 1900 週,實際 {len(full)}"

    # 1) 2026-06-18/19 Juneteenth 情境:06-19 美股休市但 VIX 有 16.78,該週收盤必須是 06-18 的 16.4
    cut = "2026-06-18"
    sp_cut = sp_daily[sp_daily["date"] <= cut].copy()
    vix_cut = vix_daily[vix_daily["DATE"] <= cut].copy()
    trunc = publish_pwa.weekly_chart_payload(sp_cut, vix_cut)["weekly"]["rows"]

    full_by_date = {r[0]: r for r in full}
    trunc_by_date = {r[0]: r for r in trunc}
    assert "2026-06-18" in full_by_date and "2026-06-18" in trunc_by_date
    assert full_by_date["2026-06-18"] == trunc_by_date["2026-06-18"], (
        f"截斷至 2026-06-18 前後該週竟不一致: full={full_by_date['2026-06-18']} "
        f"vs trunc={trunc_by_date['2026-06-18']}"
    )
    assert full_by_date["2026-06-18"][2] == pytest.approx(16.4, abs=1e-2)

    # 2) 全段每一週(1900+ 週)逐一對帳:sp_close == sp_daily[date].close, vix_close == vix_daily[date].CLOSE
    sp_map = (
        sp_daily.assign(d=pd.to_datetime(sp_daily["date"], utc=True).dt.strftime("%Y-%m-%d"))
        .groupby("d")["close"]
        .last()
        .round(2)
        .to_dict()
    )
    vix_map = (
        vix_daily.assign(d=pd.to_datetime(vix_daily["DATE"], utc=True).dt.strftime("%Y-%m-%d"))
        .groupby("d")["CLOSE"]
        .last()
        .round(2)
        .to_dict()
    )
    for dt, sc, vc, vh in full:
        assert dt in sp_map, f"週線日期 {dt} 不在 sp_daily 裡"
        assert dt in vix_map, f"週線日期 {dt} 不在 vix_daily 裡"
        assert sc == pytest.approx(sp_map[dt], abs=1e-6), f"{dt} sp_close {sc} != {sp_map[dt]}"
        assert vc == pytest.approx(vix_map[dt], abs=1e-6), f"{dt} vix_close {vc} != {vix_map[dt]}"
        assert vh >= vc, f"{dt} vix_high {vh} < vix_close {vc}"

    # 3) 合成假日情境:週五 S&P 休市但 VIX 有更高盤中高點 → 不得混入週五的 CLOSE 或 HIGH
    sp_h = pd.DataFrame({
        "date": ["2026-06-15", "2026-06-18"],
        "close": [7550.0, 7500.58],
    })
    vix_h = pd.DataFrame({
        "DATE": ["2026-06-15", "2026-06-18", "2026-06-19"],
        "CLOSE": [16.2, 16.4, 16.78],
        "HIGH": [18.84, 17.6, 25.0],
    })
    assert publish_pwa.weekly_chart_payload(sp_h, vix_h)["weekly"]["rows"] == [
        ["2026-06-18", 7500.58, 16.4, 18.84]
    ]


# --------------------------------------------------------------------------
# 8. 4-A: 線上健檢 check_published_weekly(獨立、不併入 mirror_is_serving)
# --------------------------------------------------------------------------

class _WeeklyResp:
    def __init__(self, status: int, body: str):
        self.status_code = status
        self.text = body


def _weekly_cfg() -> dict:
    return yaml.safe_load((OPS_ROOT / "config.yml").read_text(encoding="utf-8"))


def _shift_ym(ym: str, delta_months: int) -> str:
    y, m = (int(p) for p in ym.split("-"))
    total = y * 12 + (m - 1) + delta_months
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _healthy_weekly_payload(
    days_old: int = 0,
    *,
    n_weekly: int | None = None,
    n_monthly: int | None = None,
    wk_cols: list[str] | None = None,
    mo_cols: list[str] | None = None,
    last_date_override: str | None = None,
    last_ym_override: str | None = None,
) -> dict:
    wcfg = _weekly_cfg()["pwa"]["weekly"]
    nw = wcfg["min_weekly_rows"] if n_weekly is None else n_weekly
    nm = wcfg["min_monthly_rows"] if n_monthly is None else n_monthly
    base_day = hc.today_utc() - timedelta(days=days_old)
    last_day = base_day.isoformat()
    last_str = last_date_override if last_date_override is not None else last_day
    w_rows = [
        [(base_day - timedelta(days=7 * (nw - 1 - i))).isoformat(), 1400.0, 21.0, 23.0]
        for i in range(max(0, nw - 1))
    ]
    if nw > 0:
        w_rows.append([last_str, 6500.0, 18.0, 20.0])
    end_ym = last_ym_override if last_ym_override is not None else base_day.strftime("%Y-%m")
    m_rows = [
        [_shift_ym(end_ym, -(nm - 1 - i)), 0.0, 0.0, 0.0]
        for i in range(nm)
    ]
    return {
        "generated_at": f"{last_day}T03:00:00+00:00",
        "note": publish_pwa.WEEKLY_NOTE,
        "weekly": {
            "columns": list(publish_pwa.WEEKLY_COLUMNS) if wk_cols is None else wk_cols,
            "rows": w_rows,
        },
        "monthly": {
            "columns": list(publish_pwa.MONTHLY_COLUMNS) if mo_cols is None else mo_cols,
            "rows": m_rows,
        },
    }


def _run_weekly_hc(monkeypatch, cfg: dict, resp: _WeeklyResp) -> hc.Result:
    monkeypatch.setattr(hc, "_LIVE_BACKOFF", 0)
    monkeypatch.setattr(hc.requests, "get", lambda url, **kw: resp)
    out = hc.check_published_weekly(cfg)
    assert len(out) == 1
    return out[0]


def test_weekly_health_check_ok_control(monkeypatch) -> None:
    """控制組:結構完整且新鮮的 weekly_chart.json 必須回 OK。"""
    cfg = _weekly_cfg()
    r = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0))))
    assert r.status == hc.OK, r.detail
    assert str(hc.today_utc()) in r.detail


def test_weekly_health_check_age_boundary_and_stale(monkeypatch) -> None:
    """age == max_age_days 算正常,age == max_age_days + 1 必須 FAIL。"""
    cfg = _weekly_cfg()
    limit = cfg["pwa"]["weekly"]["max_age_days"]
    ok_res = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(limit))))
    assert ok_res.status == hc.OK, ok_res.detail
    fail_res = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(limit + 1))))
    assert fail_res.failed and f"{limit + 1} 天" in fail_res.detail


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_weekly_health_check_rejects_non_strict_json(monkeypatch, token: str) -> None:
    """用瀏覽器 JSON.parse 判準:NaN / Infinity 必須 FAIL(對照組為合法 JSON 回 OK)。"""
    cfg = _weekly_cfg()
    good = json.dumps(_healthy_weekly_payload(0))
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, good)).status == hc.OK
    bad = good.replace("6500.0", token, 1)
    assert token in bad
    r = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, bad))
    assert r.failed and (token in r.detail or "JSON" in r.detail)


def test_weekly_health_check_fails_on_http_error_bad_schema_truncation_and_network(monkeypatch) -> None:
    """HTTP 非 200、缺欄、列數截斷、壞日期、網路錯誤皆須 FAIL,配好資料對照組為 OK。"""
    cfg = _weekly_cfg()
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0)))).status == hc.OK

    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(404, "Not Found")).failed
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, "{broken")).failed
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(wk_cols=["date", "bad"])))).failed
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(mo_cols=["ym", "bad"])))).failed
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(n_weekly=10)))).failed
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(n_monthly=10)))).failed
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(last_date_override="not-a-date")))).failed

    monkeypatch.setattr(hc, "_LIVE_BACKOFF", 0)
    monkeypatch.setattr(hc.requests, "get", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("offline")))
    net = hc.check_published_weekly(cfg)
    assert len(net) == 1 and net[0].failed and "讀取失敗" in net[0].detail


def test_weekly_health_check_validates_rows_with_consumer_rules_and_future_date(monkeypatch) -> None:
    """A2: check_published_weekly 必須用消費端 parseWeeklyChart 的尺逐列驗證,並擋未來日期(> today+1)。"""
    cfg = _weekly_cfg()
    # 控制組:好資料回 OK
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0)))).status == hc.OK

    # 1) 緊湊日期 "20261218" 與無效日曆日期 "2026-02-30" → FAIL(對照組為標準 YYYY-MM-DD)
    compact_today = hc.today_utc().strftime("%Y%m%d")
    assert _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(last_date_override=compact_today)))
    ).failed
    assert _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(last_date_override="2026-02-30")))
    ).failed

    # 2) 非最後一列(中間舊列)壞日期 / 壞數值 / bool → FAIL(壞數值沿用原列日期以免被遞增檢核先截走)
    for bad_w_row in (
        ["2026-99-99", 5000.0, 18.0, 20.0],
        [None, None, 18.0, 20.0],
        [None, True, 18.0, 20.0],
        [None, 5000.0, 0.0, 20.0],
        [None, 5000.0, 18.0, -5.0],
        [None, "5000", 18.0, 20.0],
    ):
        p = _healthy_weekly_payload(0)
        row = list(bad_w_row)
        if row[0] is None:
            row[0] = p["weekly"]["rows"][5][0]
        p["weekly"]["rows"][5] = row
        res = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(p)))
        assert res.failed, f"壞週線列 {row!r} 竟回 {res.status}: {res.detail}"

    # 3) monthly.rows 壞月份(00/13/無連字號)與壞數值(None/bool/<0/>1/str) → FAIL
    for bad_m_row in (
        ["2026-13", 0.3, 0.3, 0.0],
        ["2026-00", 0.3, 0.3, 0.0],
        ["202608", 0.3, 0.3, 0.0],
        [None, None, 0.0, 0.0],
        [None, False, 0.0, 0.0],
        [None, -0.1, 0.0, 0.0],
        [None, 0.3, 1.2, 0.0],
        [None, "0.3", 0.0, 0.0],
    ):
        p = _healthy_weekly_payload(0)
        row = list(bad_m_row)
        if row[0] is None:
            row[0] = p["monthly"]["rows"][5][0]
        p["monthly"]["rows"][5] = row
        res = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(p)))
        assert res.failed, f"壞月列 {row!r} 竟回 {res.status}: {res.detail}"

    # 4) 未來日期邊界:today + 1 天允許(OK),today + 2 天與遠未來必須 FAIL
    tomorrow = (hc.today_utc() + timedelta(days=1)).isoformat()
    day_after = (hc.today_utc() + timedelta(days=2)).isoformat()
    assert _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(last_date_override=tomorrow)))
    ).status == hc.OK
    fut2 = _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(last_date_override=day_after)))
    )
    assert fut2.failed and "未來" in fut2.detail
    fut99 = _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(last_date_override="2099-01-01")))
    )
    assert fut99.failed and "未來" in fut99.detail


def test_weekly_health_check_requires_monthly_to_cover_within_one_month_of_weekly(monkeypatch) -> None:
    """G-1: monthly 最後月份必須 >= weekly 最後一週所在月份的前一個月(含跨年與對照組)。"""
    from datetime import date as _date

    cfg = _weekly_cfg()

    # 1) 一般月份(2026-12-18):同月 OK、前一個月(2026-11)容許 OK、差兩個月(2026-10)與凍結(2023-05) FAIL
    monkeypatch.setattr(hc, "today_utc", lambda: _date(2026, 12, 18))
    assert _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0, last_ym_override="2026-12")))
    ).status == hc.OK
    assert _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0, last_ym_override="2026-11")))
    ).status == hc.OK
    lag2 = _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0, last_ym_override="2026-10")))
    )
    assert lag2.failed and "2026-11" in lag2.detail, lag2.detail
    frozen = _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0, last_ym_override="2023-05")))
    )
    assert frozen.failed and "2023-05" in frozen.detail, frozen.detail

    # 2) 跨年邊界(2027-01-05):2027-01 與 2026-12 皆 OK,2026-11 FAIL
    monkeypatch.setattr(hc, "today_utc", lambda: _date(2027, 1, 5))
    assert _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0, last_ym_override="2027-01")))
    ).status == hc.OK
    assert _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0, last_ym_override="2026-12")))
    ).status == hc.OK
    jan_lag = _run_weekly_hc(
        monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0, last_ym_override="2026-11")))
    )
    assert jan_lag.failed and "2026-12" in jan_lag.detail, jan_lag.detail


def test_weekly_health_check_requires_strictly_increasing_dates_and_months(monkeypatch) -> None:
    """G-1: weekly 日期與 monthly 月份皆須嚴格遞增(擋亂序、重複與中間夾帶未來日期)。"""
    cfg = _weekly_cfg()
    assert _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(_healthy_weekly_payload(0)))).status == hc.OK

    # weekly 重複日期 → FAIL
    p_wdup = _healthy_weekly_payload(0)
    p_wdup["weekly"]["rows"][5][0] = p_wdup["weekly"]["rows"][4][0]
    r_wdup = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(p_wdup)))
    assert r_wdup.failed and "嚴格遞增" in r_wdup.detail, r_wdup.detail

    # weekly 開頭夾帶未來日期(尾列正常)→ 遞增檢查必須抓到 FAIL
    p_wfut = _healthy_weekly_payload(0)
    p_wfut["weekly"]["rows"][0][0] = "2099-01-01"
    r_wfut = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(p_wfut)))
    assert r_wfut.failed and "嚴格遞增" in r_wfut.detail, r_wfut.detail

    # monthly 重複月份 → FAIL
    p_mdup = _healthy_weekly_payload(0)
    p_mdup["monthly"]["rows"][5][0] = p_mdup["monthly"]["rows"][4][0]
    r_mdup = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(p_mdup)))
    assert r_mdup.failed and "嚴格遞增" in r_mdup.detail, r_mdup.detail

    # monthly 亂序(兩列對調)→ FAIL
    p_mrev = _healthy_weekly_payload(0)
    p_mrev["monthly"]["rows"][5], p_mrev["monthly"]["rows"][6] = (
        p_mrev["monthly"]["rows"][6], p_mrev["monthly"]["rows"][5]
    )
    r_mrev = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(200, json.dumps(p_mrev)))
    assert r_mrev.failed and "嚴格遞增" in r_mrev.detail, r_mrev.detail


def test_weekly_health_check_is_independent_of_mirror_is_serving_and_wired_in_run_all(monkeypatch) -> None:
    """C4: 行為測試 run_all() 確實納入 check_published_weekly 結果,且 weekly FAIL 不影響 mirror_ok。"""
    cfg = _weekly_cfg()
    broken = _run_weekly_hc(monkeypatch, cfg, _WeeklyResp(500, "boom"))
    assert broken.failed
    assert hc.mirror_is_serving([broken]), "週線圖失敗竟讓 mirror_is_serving() 回 False"
    assert not broken.name.startswith("PWA 資料鏡像"), f"名稱撞進鏡像族:{broken.name!r}"

    sentinel = hc.Result("PWA 週線圖", hc.FAIL, "weekly-sentinel")
    seen_mirror_ok: list[bool] = []
    monkeypatch.setattr(hc, "load_config", lambda: cfg)
    monkeypatch.setattr(hc, "check_sources_reachable", lambda c: [])
    monkeypatch.setattr(hc, "check_freshness", lambda c, down: [])
    monkeypatch.setattr(hc, "check_sanity", lambda c, down: [])
    monkeypatch.setattr(hc, "check_column_degradation", lambda c: [])
    monkeypatch.setattr(
        hc,
        "check_published_mirror",
        lambda c: [hc.Result("PWA 資料鏡像 · S&P", hc.OK, "ok")],
    )
    monkeypatch.setattr(hc, "check_published_signals", lambda c: [])
    monkeypatch.setattr(hc, "check_published_weekly", lambda c: [sentinel])

    def _spy_proxies(c, *, mirror_ok: bool):
        seen_mirror_ok.append(mirror_ok)
        return []

    monkeypatch.setattr(hc, "check_proxies", _spy_proxies)
    monkeypatch.setattr(hc, "check_pwa_deploy", lambda c: [])
    monkeypatch.setattr(hc, "check_worker", lambda c: [])

    all_results = hc.run_all()
    assert sentinel in all_results, f"run_all() 未把 check_published_weekly 的結果併入回傳清單:{all_results}"
    assert seen_mirror_ok == [True], f"weekly FAIL 不得把 check_proxies 的 mirror_ok 推成 False:{seen_mirror_ok}"


def test_index_html_parse_weekly_columns_match_publish_pwa() -> None:
    """B3: index.html parseWeeklyChart() 驗證的欄位名必須與 publish_pwa.WEEKLY_COLUMNS/MONTHLY_COLUMNS 一致。"""
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r"function parseWeeklyChart\([^)]*\)\{(.*?)\n\}", html, re.S)
    assert m, "index.html 找不到 parseWeeklyChart()"
    body = m.group(1)

    wk_got = [
        col
        for idx, col in sorted(
            ((int(i), c) for i, c in re.findall(r'wk\.columns\[(\d+)\]\s*!==\s*"([^"]+)"', body))
        )
    ]
    mo_got = [
        col
        for idx, col in sorted(
            ((int(i), c) for i, c in re.findall(r'mo\.columns\[(\d+)\]\s*!==\s*"([^"]+)"', body))
        )
    ]
    assert tuple(wk_got) == publish_pwa.WEEKLY_COLUMNS, (
        f"index.html parseWeeklyChart weekly 欄位 {wk_got} != publish_pwa {publish_pwa.WEEKLY_COLUMNS}"
    )
    assert tuple(mo_got) == publish_pwa.MONTHLY_COLUMNS, (
        f"index.html parseWeeklyChart monthly 欄位 {mo_got} != publish_pwa {publish_pwa.MONTHLY_COLUMNS}"
    )


def test_config_weekly_url_matches_index_html() -> None:
    """config.yml pwa.weekly.url 必須等於 index.html 的 OPS_WEEKLY。"""
    cfg = _weekly_cfg()
    html = INDEX.read_text(encoding="utf-8")
    m = re.search(r'const OPS_WEEKLY\s*=\s*"([^"]+)"', html)
    assert m, "index.html 找不到 OPS_WEEKLY"
    assert cfg["pwa"]["weekly"]["url"] == m.group(1)
