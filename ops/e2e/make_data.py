"""把 tests/fixtures/ 的凍結快照轉成 PWA 會讀的那幾個發布物,給瀏覽器檢查離線用。

為什麼不直接抓線上的 ops-data:L2 必須完全離線可跑(ops/CLAUDE.md〈分層與紀律〉)。
瀏覽器檢查也是 L2 的一部分,Yahoo 或 GitHub 某天抽風不該讓它變紅。

產生的檔案用的是**正式的發布函式**(`publish_pwa` 的三個 payload 函式、
`fetch_signals.build_signals`),不是另外捏一份長得像的 JSON ——
捏的那份會和真正的發布物慢慢漂開,而那正是本 repo 最常出的 bug 家族。

用法:python ops/e2e/make_data.py <輸出資料夾>
時間凍結在 FROZEN_NOW,瀏覽器那一側用同一個時間(browser_check.mjs 讀 now.txt)。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

OPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OPS / "src"))

import fetch_signals  # noqa: E402
from console import force_utf8  # noqa: E402
import publish_pwa  # noqa: E402

FIXTURES = OPS / "tests" / "fixtures"
# 快照最後一個交易日是 2026-08-05;凍結在隔天美東盤中,讓所有新鮮度判準都是「新鮮」。
FROZEN_NOW = datetime(2026, 8, 6, 15, 0, tzinfo=timezone.utc)


def _signals() -> dict:
    """用真的 build_signals() 組,只把三個網路函式換成固定輸入。

    CNN 數值刻意挑成「有兩條觸發」,讓畫面上同時出現已觸發與未觸發的警訊列,
    axe 才掃得到兩種樣式。
    """
    cnn = {
        "fear_and_greed": {"score": 78, "rating": "extreme greed"},
        "stock_price_breadth": {"score": 30},
        "stock_price_strength": {"score": 55},
        "safe_haven_demand": {"score": 45},
        "junk_bond_demand": {"score": 50, "data": [{"y": 50}] * 21},
        "as_of": 1785888000000,
    }
    ndc = {"month": "2026-06", "score": 30, "light": "綠燈", "leading_ex_trend": 101.2,
           "leading_mom": 0.1, "n_months": 530}
    base = 20000

    def market(symbol: str) -> dict[int, float]:
        # 六個市場各給 300 天、彼此略有差異的確定性序列
        k = sum(map(ord, symbol)) % 7 + 1
        return {base + d: 100 + ((d * k) % 13) + d * 0.01 for d in range(300)}

    fetch_signals.fetch_cnn = lambda: cnn
    fetch_signals.fetch_ndc = lambda: ndc
    fetch_signals.fetch_market = market
    payload = fetch_signals.build_signals()
    payload["generated_at"] = FROZEN_NOW.isoformat(timespec="seconds")
    return payload


def main(out: Path) -> int:
    force_utf8()  # Windows 的 cp950 印不出 ✓,不設會 UnicodeEncodeError
    out.mkdir(parents=True, exist_ok=True)
    sp = pd.read_csv(FIXTURES / "sp500_daily.csv")
    vix = pd.read_csv(FIXTURES / "vix_daily.csv")

    def dump(name: str, obj) -> None:
        text = obj if isinstance(obj, str) else json.dumps(
            obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        (out / name).write_text(text, encoding="utf-8", newline="\n")

    dump("sp_monthly.json", publish_pwa.sp_monthly_payload(sp, FROZEN_NOW))
    dump("vix_daily.csv", publish_pwa.vix_payload(vix, now=FROZEN_NOW))
    dump("weekly_chart.json", publish_pwa.weekly_chart_payload(sp, vix, now=FROZEN_NOW))
    dump("signals.json", _signals())
    stamp = FROZEN_NOW.isoformat(timespec="seconds").replace("+00:00", "Z")
    dump("heartbeat.txt", stamp + "\n")
    dump("manifest.json", {"sp_daily": {"fetched_at": stamp}, "vix": {"fetched_at": stamp}})
    dump("now.txt", stamp)
    print(f"✓ 瀏覽器檢查用資料寫到 {out}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("用法: python ops/e2e/make_data.py <輸出資料夾>", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main(Path(sys.argv[1])))
