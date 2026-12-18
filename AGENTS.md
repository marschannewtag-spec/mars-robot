# 入口(給 Codex、Antigravity 等非 Claude 代理)

**開工前先讀 [`CODEX.md`](CODEX.md)。** 它是你在這個 repo 的圍欄:哪些檔可以改(綠區)、
要先問(黃區)、絕對不能碰(紅區),以及改完要跑的測試。它跟下面的訓練規則衝突時,**`CODEX.md` 優先**。

Claude Code 讀的是 `CLAUDE.md`;`CODEX.md` 是它的子集。你不需要讀 `CLAUDE.md`。

<!-- AGENT-TRAINING:START（Agent-Training 安裝腳本加的；不要了就刪掉整段） -->
## 代理訓練模式（Agent-Training：讓專案自己學、自己進化）
開工時一併遵守 `.agents/rules/agent-training.md` 與 `training/BRAIN.md`；`training/BRAIN.md` 還沒設定就先用 `train-init`（唯讀掃描、一次問完）。本專案原有的規則、紅線與檔案位置優先；安全底線兩邊取較嚴的。
<!-- AGENT-TRAINING:END -->
