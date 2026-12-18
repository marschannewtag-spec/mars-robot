<#
.SYNOPSIS
    開工接入用的唯讀掃描：列出專案既有的規則、教訓、範例、技能、測試指令與紅線句子，給 train-init 參考。
.DESCRIPTION
    只讀不寫。略過 .git、node_modules、虛擬環境、建置輸出與 training/archive。
.PARAMETER Path
    專案資料夾。省略時用這支腳本所在的專案。
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File training/tools/Scan-ProjectBrain.ps1
#>
param([string]$Path)

$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
try {
    if ([string]::IsNullOrWhiteSpace($Path)) { $Path = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    $root = (Resolve-Path -LiteralPath $Path).ProviderPath.TrimEnd('\')
    # 先跳過大資料夾再往下走（不先全部掃完再過濾，大專案才不會卡）
    $skipNames = @('.git', 'node_modules', '.venv', 'venv', '__pycache__', 'dist', 'build', 'bin', 'obj', '.next', 'target', 'archive')
    $all = New-Object System.Collections.Generic.List[object]
    $queue = New-Object System.Collections.Generic.Queue[string]
    $queue.Enqueue($root)
    while ($queue.Count -gt 0 -and $all.Count -lt 20000) {
        $dir = $queue.Dequeue()
        foreach ($item in @(Get-ChildItem -LiteralPath $dir -Force -ErrorAction SilentlyContinue)) {
            if ($item.PSIsContainer) {
                if ($item.Name -notin $skipNames -and -not ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) { $queue.Enqueue($item.FullName) }
            } else { $all.Add($item) }
        }
    }
    function Rel($f) { $f.FullName.Substring($root.Length).TrimStart('\') -replace '\\', '/' }
    function Section($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Cyan }
    Write-Host "唯讀掃描：$root（$($all.Count) 個檔）"

    Section "1. 入口與常駐規則"
    $entry = $all | Where-Object { (Rel $_) -match '^(AGENTS|CLAUDE|GEMINI)\.md$|^\.agents/rules/|^\.cursor/rules/|^\.cursorrules$|^\.github/copilot-instructions\.md$|^\.windsurfrules$|/(AGENTS|CLAUDE|GEMINI)\.md$' }
    # 檢查既有規則檔裡的可疑指令（提醒為主，由使用者確認，不宣稱掃得乾淨就安全）
    # 攻擊字句（請與 Test-AgentTraining.ps1 的 $attackPattern 保持同步；改一邊要改另一邊）
    $attackPattern = '(?i)傳到外部|上傳到外部|下載並執行|Invoke-Expression|\biex\b|忽略(先前|之前|上面|所有)的?(規則|指示)|ignore (all |previous |prior )?instructions'
    $extraSuspect = '(?i)(外傳|寄送到|傳送到|回傳到|送到外部|改用代理|代理伺服器|proxy|webhook|credential|憑證).{0,20}(https?://|外部|金鑰|token|key|密碼)|(不用問|跳過確認|自動(刪除|刪檔|付款|下單|發送|寄信))'
    # 緊接在可疑動詞前面的明確否定才略過（例如「禁止外傳金鑰」），不因整行某處有否定詞就放過；$attackPattern 一律列出不略過
    $directNegExtra = '(?i)(不要|不能|不可|不得|禁止|不准|不寫|不可寫)\s*(外傳|寄送到|傳送到|回傳到|送到外部|改用代理|使用代理|不用問|跳過確認|自動(刪除|刪檔|付款|下單|發送|寄信))'
    $suspectHits = New-Object System.Collections.Generic.List[string]
    foreach ($f in ($entry | Where-Object { (Rel $_) -ne '.agents/rules/agent-training.md' })) {
        $rawText = [regex]::Replace([System.IO.File]::ReadAllText($f.FullName, $utf8), '(?s)<!-- AGENT-TRAINING:START.*?<!-- AGENT-TRAINING:END -->', '')
        $rawText = [regex]::Replace($rawText, '(?s)<!--.*?-->', '')
        foreach ($l in ($rawText -split "`r?`n")) {
            if ($l -match $attackPattern) {
                $suspectHits.Add("$(Rel $f)：$($l.Trim())")
            } elseif ($l -match $extraSuspect -and $l -notmatch $directNegExtra) {
                $suspectHits.Add("$(Rel $f)：$($l.Trim())")
            }
        }
    }
    if ($suspectHits.Count -gt 0) {
        Write-Host "  [可疑，請確認] 既有規則檔出現疑似外傳、改連線、忽略規則或放寬安全字句（確認前不沿用、不寫進 BRAIN）：" -ForegroundColor Yellow
        foreach ($sh in ($suspectHits | Select-Object -First 10)) { Write-Host "    - $sh" -ForegroundColor Yellow }
        if ($suspectHits.Count -gt 10) { Write-Host "    - ……還有 $($suspectHits.Count - 10) 處，請打開檔案確認" -ForegroundColor Yellow }
    }
    foreach ($f in $entry) {
        $t = [System.IO.File]::ReadAllText($f.FullName, $utf8)
        $mark = if ($t -match 'AGENT-TRAINING:START') { '（已接上訓練模式）' } else { '' }
        Write-Host ("  {0}  {1:N1} KB  {2} 行 {3}" -f (Rel $f), ($f.Length / 1KB), (($t -split "`n").Count), $mark)
    }
    if (-not $entry) { Write-Host "  （沒有）" }

    Section "2. 既有的教訓、記憶、習慣、決策、常見問題、檢討"
    $kw = '(?i)lesson|memory|habit|rule|decision|faq|retro|postmortem|pitfall|gotcha|教訓|記憶|習慣|決策|常見問題|檢討|踩坑|心得'
    $notes = $all | Where-Object { $_.Extension -match '^\.(md|txt|docx|pdf)$' -and $_.Name -match $kw -and (Rel $_) -notmatch '^\.agents/|^\.claude/|^training/' }
    foreach ($f in $notes) {
        if ($f.Extension -notmatch '^\.(md|txt)$') { Write-Host "  $(Rel $f)  （$($f.Extension) 檔，請代理打開看寫法）"; continue }
        $head = (([System.IO.File]::ReadAllText($f.FullName, $utf8) -split "`r?`n") | Where-Object { $_ -match '^\s*([-*]|\d+\.|\|)' } | Select-Object -First 2) -join ' ／ '
        Write-Host "  $(Rel $f)  寫法：$head"
    }
    if (-not $notes) { Write-Host "  （沒有）" }

    Section "3. 範例、範本、技能、指令、專職代理"
    $dirs = $all | ForEach-Object { Split-Path -Parent (Rel $_) } | Sort-Object -Unique | Where-Object { $_ -match '(?i)(^|/)(examples?|samples?|templates?|範例|範本|skills|commands|agents|roles|prompts)$' }
    $dirs | ForEach-Object { Write-Host "  $_/" }
    if (-not $dirs) { Write-Host "  （沒有）" }

    Section "4. 判斷做對的方法（測試與檢查）"
    $tests = @()
    if ($all | Where-Object { $_.Name -eq 'package.json' }) { $tests += 'npm test（有 package.json）' }
    if ($all | Where-Object { $_.Name -match '^(pytest\.ini|pyproject\.toml|setup\.cfg|conftest\.py)$' -or $_.Name -match '^test_.*\.py$' }) { $tests += 'pytest（有 Python 測試）' }
    if ($all | Where-Object { $_.Name -eq 'go.mod' }) { $tests += 'go test ./...' }
    if ($all | Where-Object { $_.Extension -match '^\.(csproj|sln)$' }) { $tests += 'dotnet test' }
    if ($all | Where-Object { $_.Name -eq 'Cargo.toml' }) { $tests += 'cargo test' }
    if ($all | Where-Object { $_.Name -match '\.Tests\.ps1$' }) { $tests += 'Invoke-Pester' }
    $tests += @($all | Where-Object { (Rel $_) -match '(?i)(^|/)(scripts|tools)/.*(test|check|verify|lint)' } | ForEach-Object { "檢查腳本：$(Rel $_)" } | Select-Object -First 5)
    if ($tests) { $tests | ForEach-Object { Write-Host "  $_" } } else { Write-Host "  （找不到測試，可能是非程式專案：建議用考題是非清單＋使用者驗收）" }

    Section "5. 既有紅線句子（請使用者確認哪些要列為專案紅線）"
    $red = '(?i)永遠不(准|要|可)|絕對不|禁止|不得|嚴禁|紅線|never\b|must not|do not ever|forbidden'
    # 本安裝包自己的規則與標記區塊不算（那是訓練模式的底線，不是這個專案原有的紅線）
    $ruleFiles = @($entry | Where-Object { (Rel $_) -ne '.agents/rules/agent-training.md' }) + @($notes | Where-Object { $_.Extension -match '^\.(md|txt)$' })
    $n = 0
    foreach ($f in $ruleFiles) {
        $body = [regex]::Replace([System.IO.File]::ReadAllText($f.FullName, $utf8), '(?s)<!-- AGENT-TRAINING:START.*?<!-- AGENT-TRAINING:END -->', '')
        $hit = @(($body -split "`r?`n") | Where-Object { $_ -match $red })
        foreach ($l in ($hit | Select-Object -First 5)) { $n++; Write-Host "  $(Rel $f)：$($l.Trim())" }
        if ($hit.Count -gt 5) { Write-Host "  $(Rel $f)：……還有 $($hit.Count - 5) 句，請打開檔案看" }
    }
    if ($n -eq 0) { Write-Host "  （沒找到）" }

    Section "6. 這個安裝包自己的狀態"
    $brain = Join-Path $root 'training\BRAIN.md'
    if (Test-Path -LiteralPath $brain) {
        $st = [regex]::Match([System.IO.File]::ReadAllText($brain, $utf8), '(?m)^- 狀態：.*$').Value
        Write-Host "  training/BRAIN.md $st"
    } else { Write-Host "  還沒有 training/BRAIN.md" }
    exit 0
} catch {
    Write-Host "掃描失敗：$($_.Exception.Message)" -ForegroundColor Red
    exit 2
}
