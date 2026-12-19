"""真瀏覽器檢查(ops/e2e/)的契約 —— 確認它真的在 CI 裡跑,而且不會安靜地失效。

這裡不開瀏覽器(L2 的 pytest 不依賴 Chromium);開瀏覽器的是 ci.yml 的 `browser` job。
這幾條釘的是「那個 job 存在、真的在量東西」:

* 兩步(一般檢查 + self-test)都在,而且都不准 continue-on-error ——
  否則 Chromium 裝不起來或 axe 抓到違規時,job 照樣綠。
* make_data.py 用的是正式的發布函式,不是另外捏的 JSON(捏的會和真的發布物漂開)。
* browser_check.mjs 攔下所有對外請求(L2 必須離線)。
* 它服務的 ops-data 檔名,和 index.html 真的去抓的網址對得上 ——
  對不上的話頁面拿到 404、面板隱藏,而「失敗即靜默」會讓檢查掃一個空殼照樣綠。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECK = REPO_ROOT / "ops/e2e/browser_check.mjs"
MAKE = REPO_ROOT / "ops/e2e/make_data.py"


def _js_code(path: Path) -> str:
    """去掉 // 與 /* */ 註解的 JS。判準要對準程式做了什麼,不是說明文字裡出現過哪些字 ——
    註解裡寫著 `route.abort()` 而程式碼沒呼叫,掃整檔會照樣綠(Antigravity 2026-12-19 審查)。"""
    src = path.read_text(encoding="utf-8")
    # 區塊註解只認行首或空白後的 /*:字串 "**/*" 裡的 /* 不是註解(Antigravity 2026-12-19)
    src = re.sub(r"(^|(?<=\s))/\*.*?\*/", "", src, flags=re.S | re.M)
    return re.sub(r"(?m)(^|[^:\"'])//.*$", r"\1", src)


def _browser_job() -> dict:
    doc = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    job = (doc.get("jobs") or {}).get("browser")
    assert job, "ci.yml 沒有 browser job —— 真瀏覽器檢查不會跑"
    return job


def test_the_browser_job_runs_both_the_check_and_its_self_test() -> None:
    runs = [(str(s.get("run", "")), s) for s in _browser_job()["steps"]]
    check = [s for r, s in runs if "browser_check.mjs" in r and "--self-test" not in r]
    selftest = [s for r, s in runs if "browser_check.mjs" in r and "--self-test" in r]
    make = [s for r, s in runs if "make_data.py" in r]
    install = [s for r, s in runs if "playwright install" in r]
    assert make and check and selftest and install, (
        f"browser job 缺步驟:make_data={bool(make)} check={bool(check)} "
        f"self-test={bool(selftest)} playwright install={bool(install)}")
    soft = [r.strip().splitlines()[0] for r, s in runs if s.get("continue-on-error")]
    assert not soft, f"這些步驟是 continue-on-error,失敗也不會紅:{soft}"
    assert not _browser_job().get("continue-on-error"), "整個 browser job 是 continue-on-error"


def test_make_data_uses_the_real_publishers() -> None:
    """用 AST 找真的呼叫,不是字串 —— 模組 docstring 本身就寫著這些函式名。"""
    tree = ast.parse(MAKE.read_text(encoding="utf-8"))
    called = {f"{n.func.value.id}.{n.func.attr}" for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and isinstance(n.func.value, ast.Name)}
    for fn in ("publish_pwa.sp_monthly_payload", "publish_pwa.vix_payload",
               "publish_pwa.weekly_chart_payload", "fetch_signals.build_signals"):
        assert fn in called, f"make_data.py 沒有呼叫 {fn} —— 瀏覽器檢查吃的資料會和真的發布物漂開"


def test_the_check_blocks_every_outside_request() -> None:
    src = _js_code(CHECK)
    assert 'page.route("**/*"' in src, "沒有攔下全部請求"
    assert "route.abort()" in src, "沒列出的請求沒有被中止 —— L2 會出網"


def test_served_files_match_what_index_html_fetches() -> None:
    """browser_check 回應的 ops-data 路徑(完整路徑),必須都是 index.html 真的會抓的;
    index.html 抓的(除了刻意回 404 的那一個)也都要有人回應。"""
    html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
    src = _js_code(CHECK)
    prefix = re.search(r'const OPS_DATA = "([^"]+)"', src).group(1)
    fetched = {u[len(prefix):] for u in re.findall(re.escape(prefix) + r'[^"]+', html)}
    block = re.search(r"const SERVED = new Map\(\[(.*?)\]\);", src, re.S).group(1)
    served = set(re.findall(r'\[\s*"([^"]+)"\s*,', block))
    expected_404 = re.search(r'const EXPECTED_404 = "([^"]+)"', src).group(1)
    assert len(fetched) >= 6, f"只從 index.html 找到 {fetched} —— 掃描可能壞了"
    assert len(served) >= 6, f"只從 SERVED 找到 {served} —— 掃描可能壞了"
    assert served <= fetched, f"browser_check 回應了 index.html 不會抓的路徑:{served - fetched}"
    assert expected_404 in fetched, f"刻意回 404 的 {expected_404} 不是 index.html 會抓的路徑"
    missing = fetched - served - {expected_404}
    assert not missing, (f"index.html 會抓 {missing},但 browser_check 沒回應 —— "
                         "那一塊會因為 404 而隱藏,檢查等於掃一個空殼")
