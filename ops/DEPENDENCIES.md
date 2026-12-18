# 相依治理決策記錄(2026-10-19)

這份文件記錄的是**已經做出的決策與它的證據**,不是一份選項清單。
每一條都標了證據等級:

| 標記 | 意思 |
|---|---|
| `實測` | 真的跑過一次,指令與輸出可重現 |
| `靜態檢查` | 讀檔案/解析 YAML 得到的,沒有實跑那條路徑 |
| `推論` | 從前兩類推導出來的,沒有被直接驗證 |

⚠ 這個區分不是形式。2026-10-19 的交接文件把一條**沒驗過的機制**
(「被 yank 的版本會讓 `pip install` 失敗」)用跟實測相同的語氣寫進前提,
而它是**反的** —— 審閱者照單全收的話,會因為一個錯的理由否決一整條路。
實測:`pip download "packaging==20.6"`(20.6 是 PyPI 上真的被 yank 的版本)
**裝得起來**;`pip download "packaging>=20.5,<20.7"` 則**跳過它**拿到 20.5。
PEP 592 的行為是「精確釘住照裝、只給警告;範圍會跳過」。

---

## 決策總覽

| 層 | 裝什麼 | 為什麼 |
|---|---|---|
| **L1 每日健檢** | `requirements.txt`(runtime 範圍) | 它的工作是每天把資料生出來;要的是「裝得起來」 |
| **L2 CI** | `requirements-ci.lock`(精確 pin + hash) | 它的工作是當一把不會自己變動的量尺 |
| **canary** | 乾淨解析最新相容版本 | 讓「升上去會不會出事」變成被觀測的,而不是被信任的 |
| **autofix** | runtime + test 範圍 | 唯一需要跑 pytest 的 job |
| **執行環境**(2026-11-03 補) | `ubuntu-26.04` + action 主版本釘在 node24 那一代 | 遷移期間 `ubuntu-latest` 是不確定的;見 D5 |

**不做的事:不自動合併、不直推 `main`、不放寬黃金基準。**

---

## D1 · L1 不使用會阻塞每日健檢的精確鎖定

L1 只安裝 `requirements.txt`(有界範圍),**不安裝 pytest / pytest-cov**。

### 證據:原本的故障路徑

`靜態檢查`(讀 `daily-health.yml`,沒有實跑一次真的安裝失敗):

```
pip install 失敗 → job 紅
                 → 「執行健檢」被跳過 → steps.check.outputs.code 是空字串
                 → 開 Issue 那一步的條件不含 always() → 被跳過,不開 Issue
                 → 心跳有 always() 會跑,但沒有新資料
                    → git diff --cached --quiet → 跳過 commit → 沒有推送
```

`實測`:L1 確實安裝同一份宣告檔 —— `daily-health.yml:58`、`ci.yml:51`、
`annual-review.yml:37`、autofix job。所以在拆開之前,**pytest 的一次解析失敗
有能力讓每日資料供應停擺**,而且 Issue 通道會完全安靜。

`推論`:連續多天的安裝失敗會讓 GitHub 的 60 天排程停用計時器開始跑
(心跳在沒有新資料時不會 commit)。這一點已經由「把依賴 manifest 納入心跳」
處理掉 —— 安裝失敗那天 manifest 會變動,所以心跳仍然有東西可以 commit。

### 為什麼不是「L1 也用 lock」

`推論`:這個 repo 的前提是**沒有人定期維護它**。精確鎖定放在每日關鍵路徑上,
會把「鎖定檔過期」這件事變成**資料供應故障**。而鎖定檔真正的腐爛機制
(`實測` + 規格閱讀)是:

1. 檔案被**刪除**(不是 yank —— yank 對精確釘住無效,見上面)
2. 固定版本在未來的 Python / 平台上**沒有可用的 wheel**
3. 只剩原始碼而**建置失敗**

這三件都會讓 `pip install` 直接失敗,而不是退回舊版。所以 L1 要的是範圍。

### 範圍的紀律

下界是一句**支援承諾**,只能寫進真的驗過的 major(`實測`,2026-10-19):

| 宣告 | 原本跨幾個 major | 收成 |
|---|---|---|
| `numpy>=1.26,<3` | 2(1.x / 2.x) | `>=2.1,<3` |
| `packaging>=23,<27` | 4(23/24/25/26) | `>=26,<27` |
| `pytest-cov>=5.0,<8` | 3(5/6/7) | `>=7,<8` |
| `pytest>=8.0,<10` | 2(8/9)—— **兩個都實測全綠** | 不動 |

⚠ **證據不能轉讓。** `pytest` 的 `<10` 有「測試在 8.x 與 9.1.1 都全綠」當依據;
把那個依據挪用到 `pytest-cov` 不成立,它們是不同的套件。

`實測`:下界幾乎不影響 CI 實際裝什麼(`pip install -r` 永遠解析到範圍內的
最新版),所以收緊下界的目的**不是**改變 resolver 結果,是讓宣告變成真的。
由 `tests/test_reporting.py::test_the_running_environment_matches_requirements`
硬失敗把關(反向驗證過:把 numpy 改成 `>=2.9,<3` → 立刻紅)。

---

## D2 · L2 使用固定、帶 hash 的測試鎖定

`ops/requirements-ci.lock` —— 19 個套件,全部 `==` 精確釘住 + sha256,
由 runtime 與 test 兩份宣告一起解析產生。

### 生成指令(釘死工具版本)

```bash
cd ops
python -m pip install "uv==0.9.9"
python -m uv pip compile requirements.txt requirements-test.txt \
  --generate-hashes --python-version 3.12 --python-platform linux \
  --output-file requirements-ci.lock
```

`實測`:重新產生一次,**本體逐位元相同**(只有標頭那一行會記錄輸出路徑,
所以重新產生時要用同一個相對路徑,否則會出現一行假 diff)。

`實測`:解析結果是 `pandas 2.3.3 / numpy 2.5.4 / pytest 9.1.1` ——
**正好就是先前拿凍結黃金基準測過零漂移的那個組合**
(440 個月、`abs=1e-9`、`test_golden` 16 passed / `test_invariants` 34 /
`test_parity` 10)。所以這份鎖定不是一個沒人驗過的新組合。

⚠ `靜態檢查`:那次測量是在 Windows / Python 3.13 上做的,而這份鎖定是
Linux / Python 3.12 的解析結果。**版本組合相同,平台不同。** 真正的
Linux/3.12 驗證來自這個分支的 L2 run。

⚠ 鎖定 Python 套件**不等於**鎖定運算環境:作業系統、Python ABI、CPU 架構、
BLAS 都還是浮動的,而同一個版本在不同平台可能拿到不同的二進位輪子。
這份鎖定買到的是「套件版本不會自己變」,不是「逐位元相同的運算環境」。

### ⚠ 宣告的範圍 vs 真的跑過的組合(2026-10-20)

上面那些範圍是**支援承諾**,不是測試紀錄。把兩件事分開講清楚:

| | 內容 |
|---|---|
| **宣告支援** | `numpy>=2.1,<3` · `pandas>=2.2,<3` · `pytest>=8.0,<10` · `pytest-cov>=7,<8` · `packaging>=26,<27` —— 每一條都是一段連續區間,未來還會有新版本落進來 |
| **真的跑過黃金基準的組合** | **一個**:`requirements-ci.lock` 釘住的那一組(`pandas 2.3.3 / numpy 2.5.4 / pytest 9.1.1`) |
| **另外跑過的部分證據** | `pytest` 8.x 與 9.1.1 都全綠(但那只驗「測試跑得起來」,不驗數值);開發機 Windows/3.13 與 CI Linux/3.12 各跑過一次 |

也就是說:**區間裡除了被釘住的那一點之外,沒有任何一點被驗證過數值不漂移。**
這不是缺陷,是範圍宣告的本質 —— 但它必須被寫出來,否則「CI 全綠 +
宣告 `numpy>=2.1,<3`」會被讀成「numpy 2.x 全系列都驗過」。

**這正是 dependency canary 存在的理由**:它每週把範圍解析到最新、裝起來、
跑完整測試集,然後才提議更新鎖定檔。沒有 canary 的話,「下一個 numpy 版本
會不會讓黃金基準漂移」只會在某次有人手動升級時才知道 ——
而那時沒有人會記得去比對 440 個月。

⚠ 歷史附註(2026-10 撰寫當時):canary 最初只存在於功能分支尚未合併;現已合併至
`main` 並排程於 `.github/workflows/dependency-canary.yml`,實際執行紀錄以 GitHub Actions 為準。

### 為什麼 L2 要跟 L1 不一樣

L2 的工作是回答「邏輯有沒有被改壞」。它必須是一把不會自己變動的尺 ——
否則某天 pip 裝到新版、基準漂了 `1e-9`,紅燈的真正原因是「裝到新版」,
而它會偽裝成「程式被改壞了」。那是最難歸因的一類紅燈。

---

## D3 · canary 是獨立的最新版驗證管線

`.github/workflows/dependency-canary.yml`,每週一次 + 可手動觸發。

`靜態檢查`:它**不是** health job 的 `needs`、不讀也不寫 health 的 output、
不碰 `ops-data` 分支。由 `tests/test_dependency_policy.py` 釘住。

- **順序:產生候選鎖定檔 → 用 `pip install --require-hashes` 裝它 → 測它。**
  反過來(用範圍裝 → 測 → 事後重新產生鎖定檔)會留下一個洞:pip 與 uv 是
  兩個解析器,**被測的組合和被釘住的組合可能不是同一個**,而 PR 說明會寫著
  「全綠組合」。`實測`(2026-10-19,同平台):兩者解析結果**完全相同**
  —— 20 個套件、零版本差異、零套件差異。所以這不是正在發作的故障,
  但它是在賭兩個第三方工具永遠一致。換成現在的順序之後,「全綠」字面上就指
  那份鎖定檔,而且順便驗到了 hash 與 wheel 的可用性(L2 將來會做的事)。
  由 `test_the_canary_tests_the_lock_it_would_propose` 釘住順序。
- 乾淨環境解析最新相容版本(**刻意不開 pip cache** —— 快取會讓它量到
  「上週的最新版」)
- 跑**與 L2 同一個入口**(`ops/scripts/ci_checks.sh`)。兩邊各寫一套 pytest
  指令的話,canary 遲早會在測一組不同的檢查,而那是一個看起來在把關、
  實際上在量別的東西的閘門
- 全綠且鎖定檔有差異 → 開 PR(**不合併**)
- 失敗 → 開/更新 `dependency-canary` 標籤的 Issue,**按版本組合去重**

### 去重 key 的定義

`實測`(`tests/test_dep_manifest.py`):

```
combination_key   = sha256(sorted(name==version) + python + platform + resolver)
incomplete_key    = sha256(input file hashes + python + platform + 正規化錯誤類別)
```

⚠ commit SHA 與 run ID **刻意不在** key 裡面。放進去的話每次執行都會算出新的
key,於是「同一個壞掉的版本組合」每週都會被當成新發現 —— 那就是這個 repo
實測過的 52 則留言的狼來了。manifest 本身仍然記錄 commit 與 run ID。

---

## D4 · 安裝失敗本身是一個看得見的健康事件

`ops/src/dep_manifest.py` —— **只用標準庫**(`實測`:AST 掃描確認 0 個
第三方 import)。它必須在「pandas 裝不起來」的那一刻跑得動。

| 路徑 | 會留下什麼 |
|---|---|
| 安裝成功 | manifest,完整版本集合,`resolution_complete=true` |
| 安裝失敗 | manifest,**已落地的部分**,`resolution_complete=false`、錯誤類別、遮蔽後的 log 尾段 |
| 兩者 | artifact `dependency-manifest`(保留 30 天)+ 心跳推到 `ops-data` |

- **健康碼**:安裝失敗 → `90`(health_check.py 的 exit code 是失敗項目數,
  目前最多約 19 項,不會混淆)。由一個 `if: always()` 的步驟寫出來,
  而不是讓下游條件去讀一個空字串。
- **Issue**:安裝失敗那條路徑自己開/更新 `health-fail` Issue,內文帶
  `<!-- failset: 依賴安裝 -->`,所以恢復正常那天會被既有的「關閉 Issue」
  步驟自動關掉,不會變成孤兒。
- **原子寫入**:先寫 `.tmp` 再 `os.replace`。**不成功就不碰目的檔** ——
  shell 的重導向會在命令執行之前就把目的檔清空,這個 repo 被那件事咬過一次
  (`health_log.csv` 變成一張沒有表頭的空表)。
- **祕密遮蔽**:URL 帳密、token 前綴、query string 憑證、`Authorization`
  標頭,以及**實際環境變數的值**(名稱含 TOKEN/SECRET/PASSWORD/API_KEY/PAT
  且長度 ≥ 8)。後者才擋得住「某個 secret 剛好不符合任何已知樣式」。
- **schema 分離**:寫 `ops/data/deps/install.json`,**不寫**
  `ops/data/manifest.json`。後者與 `ops/data/heartbeat.txt` 是 PWA 心跳檢查在讀的檔案,
  把依賴診斷塞進去等於讓一個與使用者無關的欄位有機會改變 PWA 的心跳判斷。

---

## 一個被引進來的副作用:心跳從此每天都會 commit

`install.json` 裡有 `generated_at`,而它每次執行都不一樣。心跳的
`git diff --cached --quiet` 於是**幾乎永遠**會看到差異,所以
「資料無變化,跳過 commit」那條分支實際上走不到了(除非 manifest 那一步本身
沒有執行)。

這是刻意接受的,因為它正好解掉這個 repo 最大的一個未驗證風險:
**心跳到底有沒有在製造 repo 活動**(`CLAUDE.md` 寫著「這個機制沒有被驗證過,
而且短期內也無法驗證」)。現在每天一定有一個 commit,包含**安裝失敗那天** ——
而那天原本是最可能完全沒有活動的一天。

代價寫出來:`install.json` 約 2–3 KB,一年約 1 MB 的 `ops-data` 歷史。

⚠ 不會造成假的新鮮度:2026-10-20 起 PWA 的 `checkOpsHeartbeat()` 先讀
`ops/data/heartbeat.txt`(判斷排程有沒有來報到),再讀 `ops/data/manifest.json` 的
`fetched_at` 最大值(判斷資料有沒有前進),**兩者都不看 commit 時間**。
所以「每天有 commit」不會讓一份停更的資料看起來很新。

⚠ 歷史附註(2026-10-20 更新):原本的「無差異就跳過 commit」分支已於 `daily-health.yml`
改為 `git commit --allow-empty`(並印 `::warning::`),確保即使 `heartbeat.txt` 沒有變化仍會
送出心跳以維持 repo 活動。

## D5 · Actions 的版本與執行環境也要釘(2026-11-03)

這份文件原本只管 Python 與 Node 套件。但每次 workflow 執行還有兩個相依
是沒有人在管的:**它跑在哪一版作業系統**,以及**每個 action 跑在哪一版
Node**。2026-11-02 的執行紀錄同時出現這兩條告示:

```
Node.js 20 is deprecated. The following actions target Node.js 20 but are
being forced to run on Node.js 24: actions/checkout@v4, actions/setup-node@v4,
actions/setup-python@v5
The ubuntu-latest label will migrate to Ubuntu 26 beginning October 19, 2026
```

### 為什麼不用 `ubuntu-latest`

直覺是「latest 最安全」。這裡不成立,而且理由是反過來的:
`actions/runner-images#14748` 說這次遷移「**rolled out over a period of
several weeks**,2026-10-19 開始、預計 2026-11-19 完成」。也就是說在這
三到四週裡,**同一個 commit 的兩次執行可能拿到不同的作業系統**,而沒有
任何東西會告訴你這次拿到的是哪一個。

那正是這個 repo 最常出事的形狀:**同一份事實有 N 個定義,而沒有人對帳。**
一個每天跑、而且會把資料推出去的管線,不該讓它的作業系統是擲骰子決定的。

所以六個 job 全部改成 `runs-on: ubuntu-26.04`:遷移的終點就是它,與其被
動地在某一次執行裡被換掉,不如自己換、而且由 CI 當場證明它能跑。

⚠ **這個釘子有保存期限。** Ubuntu 26.04 的 runner image 總有一天會下架,
而「釘死之後沒有人再想起它」是這條決策自己的失效模式。
`test_dependency_policy.py::test_no_workflow_runs_on_a_floating_runner_label`
的失敗訊息裡寫了下一步該怎麼做。

### 為什麼 action 一次升到最新的主版本

`實測`(2026-11-02,逐一讀 `action.yml` 的 `runs.using`):

| action | 原本 | `using` | 改成 | `using` |
|---|---|---|---|---|
| `actions/checkout` | v4 | `node20` | **v7** | `node24` |
| `actions/setup-python` | v5 | `node20` | **v7** | `node24` |
| `actions/setup-node` | v4 | `node20` | **v7** | `node24` |
| `actions/upload-artifact` | v4 | `node20` | **v7** | `node24` |
| `actions/download-artifact` | v4 | `node20` | **v8** | `node24` |

`anthropics/claude-code-action` 不在表上:它是 composite action
(`using: composite`),沒有 Node 執行期,這條告示碰不到它。它維持
**釘在完整 SHA**,那是安全邊界的一部分,不隨這次一起動。

跨三個主版本一次升上去,逐一讀過與我們用法相關的 breaking change:

- **`setup-node` v5** 會在 `package.json` 有 `packageManager` 欄位時自動開快取。
  `實測`:這個 repo 的 `ops/package.json` **沒有**那個欄位,根目錄也沒有
  `package.json`,而三處用到的地方都已經明寫 `cache: npm` 或完全不給。無影響。
- **`download-artifact` v5** 改的是 `artifact-ids` 的解壓路徑;我們用的是 `name`。無影響。
- **`download-artifact` v8** 把 digest 不符從警告改成**錯誤**。這是往嚴格的方向走,
  正是想要的。
- **`checkout` v7** 擋掉 `pull_request_target` / `workflow_run` 檢出 fork PR;
  我們沒有任何 workflow 用這兩個觸發器。無影響。
- **`checkout` v6** 把憑證改存到另一個檔案。這是唯一真的有風險的一條 ——
  `daily-health` 與 `intraday-vix` 都靠 checkout 留下來的憑證 `git push`
  到 `ops-data`。⚠ **CI 全綠證明不了這一條**:`ci.yml` 不推任何東西。
  判準要對準那個宣稱,所以驗證方式是**真的 dispatch 一次會推送的 workflow**。

---

## 已知的限制(沒有被這次改造解決)

`靜態檢查` / `推論`,誠實列出:

1. **沒有真的在 GitHub Actions 上跑過一次安裝失敗。** 失敗路徑的驗證是
   「`dep_manifest.py` 的真實執行 + 解析 YAML 的條件」,不是一次真實的
   紅燈演練。要實跑需要刻意推一個壞掉的宣告檔,代價是一次真的 Issue。
2. **鎖定檔不保證三年後裝得起來。** 檔案被刪除、未來平台沒有 wheel、
   只剩原始碼而建置失敗 —— 這三種都會讓 L2 直接壞掉。L2 壞掉不影響 L1
   的資料供應(這正是 D1 的目的),但會讓 PR 無法合併。
3. **Python 3.12 的官方支援到 2028-10。** 在那之後繼續釘 3.12 意味著
   解譯器本身不再拿到安全更新。這是環境生命週期問題,鎖定套件版本解決不了。
4. **canary 全綠不代表升級安全,只代表「這一次沒看到問題」。** 黃金基準
   440 個月 `1e-9` 是目前最強的閘門,但它量的是這個策略的輸出,
   不是套件的全部行為。
5. **「環境符合宣告」不等於「開發機與 CI 相同」。** 在 `pytest>=8.0,<10`
   之下,8.x 與 9.1.1 都會通過那條測試。那是宣告允許的結果,不是環境相同。
6. **L2 的安裝失敗不寫 manifest。** canary 寫(`if: always()`),L1 寫,
   L2 不寫 —— 因為 L2 是 PR 的閘門,失敗時本來就有人在看那個紅燈。
   刻意不為了一致性而在三個地方各長一套機制。
7. **canary 的 lock-refresh PR 會強制推同一個日期分支。** 同一天跑兩次
   (排程 + 手動)會覆蓋前一次的分支內容;PR 本身會被更新而不是新開一張。
