"""週線互動圖資料管線 —— publish_pwa._publish_weekly / weekly_chart_payload。

釘住階段 3 規格的六個不變量:
  1. 結構緊湊(陣列的陣列 + columns 表頭 + generated_at + note)且嚴格 JSON(allow_nan=False),大小 < 150 KB
  2. 週界以 UTC 週一到週日分組:跨年不拆週、週中/週五假日取最後交易日、不出現週六/週日
  3. VIX 該週高點取日內 HIGH,不是最高收盤(HIGH 缺漏才退回 CLOSE)
  4. monthly 現金水位直接呼叫 engine.py 且不 shift,與 engine 對 fixtures 逐月完全相等
  5. 截斷未來資料不改變過去週與月(無前視)
  6. weekly 失敗時 sp/vix 兩份既有鏡像照樣發布,且 main() 只有在全敗時才回非零
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

import engine
import publish_pwa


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

    assert data["weekly"]["columns"] == ["date", "sp_close", "vix_close", "vix_high"]
    assert data["monthly"]["columns"] == ["ym", "cash", "mom_cash", "vix_cash"]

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
            "columns": ["date", "sp_close", "vix_close", "vix_high"],
            "rows": [["2026-08-05", float("nan"), 16.5, 16.65]],
        },
        "monthly": {
            "columns": ["ym", "cash", "mom_cash", "vix_cash"],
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
