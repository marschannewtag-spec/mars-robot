<#
.SYNOPSIS
    鎖定紅線：把「衝突順序、安全段落、專案紅線、自主等級、常駐上限、檢查腳本」的指紋存進 training/紅線指紋.txt。
.DESCRIPTION
    健檢腳本（Test-AgentTraining.ps1 第 9 項）會重算指紋比對；不一樣就代表有人（或自我進化）改了這些地方。
    鎖定的範圍：
      order    = .agents/rules/agent-training.md 第 0 節的「衝突時聽誰的」那一行
      safety   = .agents/rules/agent-training.md 的第 5、6 節（寫入閘門、安全底線）
      redlines = training/BRAIN.md 的「## 專案紅線」段落
      autonomy = training/BRAIN.md 的「- 自主等級」「- 常駐上限」兩行（各只能有一行，縮排也算）
      status   = training/BRAIN.md 的「- 狀態」（改回「未設定」也會被抓）
      entry    = 根目錄 AGENTS.md（接入模式只鎖 AGENT-TRAINING 標記區塊；本系列入口整份鎖，含三包並用的聯合優先順序）
      tools    = training/tools/ 的健檢與鎖定腳本本身
      others   = 三包並用時 .agents/rules/autonomous.md、knowledge-base.md 整份（有才鎖）
    找不到要鎖的段落、或自主等級寫了兩行，會報錯不鎖（避免鎖住空白，之後永遠顯示通過）。
    什麼時候跑：train-init 設定好 BRAIN.md、你確認後；你親自改了紅線或自主等級；升級安裝包之後。
    這支腳本只能由使用者本人決定執行；自我進化流程不能跑它來掩蓋自己的改動。
    限制：代理如果能執行指令，技術上仍然可以重跑它。所以每次鎖定都會記時間，健檢會顯示「上次鎖定」；
    鎖定時間不是你記得的那次，就代表有人重鎖過。要硬性擋住，請搭配版本控制（git）或工具的權限設定。
.PARAMETER Path
    專案資料夾。省略時用這支腳本所在的專案（training/tools 的上兩層）。
.PARAMETER PrintOnly
    只印出目前的指紋，不寫檔（健檢腳本用）。
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File training/tools/Lock-Redlines.ps1
#>
param(
    [string]$Path,
    [switch]$PrintOnly
)

$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Get-TextHash([string]$text) {
    $norm = (($text -split "`r?`n") | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' }) -join "`n"
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return ([System.BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($norm))) -replace '-', '').Substring(0, 16) }
    finally { $sha.Dispose() }
}

function Read-Clean([string]$file) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $null }
    $t = [System.IO.File]::ReadAllText($file, $utf8).TrimStart([char]0xFEFF)
    return [regex]::Replace($t, '(?s)<!--.*?-->', '')   # 先剝註解再切段，註解裡的標題不會截斷段落
}

function Get-Section([string]$text, [string]$startPattern, [string]$endPattern, [string]$what) {
    $m = [regex]::Match($text, "(?ms)$startPattern.*?(?=$endPattern|\z)")
    if (-not $m.Success -or $m.Value.Trim() -eq '') { throw "找不到 $what，不鎖定（請確認標題沒被改掉）" }
    return $m.Value
}

function Get-OneLine([string]$text, [string]$pattern, [string]$what, [switch]$Optional) {
    $ms = [regex]::Matches($text, "(?m)^\s*$pattern.*$")
    if ($Optional -and $ms.Count -eq 0) { return '' }   # 舊版 BRAIN.md 沒有這一行，可以
    if ($ms.Count -ne 1) { throw "$what 應該剛好一行，現在有 $($ms.Count) 行，不鎖定（多的刪掉、少的補回）" }
    return $ms[0].Value
}

function Get-FileHash16([string]$file) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return ([System.BitConverter]::ToString($sha.ComputeHash([System.IO.File]::ReadAllBytes($file))) -replace '-', '').Substring(0, 16) }
    finally { $sha.Dispose() }
}

try {
    if ([string]::IsNullOrWhiteSpace($Path)) { $Path = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    $root = (Resolve-Path -LiteralPath $Path).ProviderPath.TrimEnd('\')
    $rule = Read-Clean (Join-Path $root '.agents\rules\agent-training.md')
    $brain = Read-Clean (Join-Path $root 'training\BRAIN.md')
    if ($null -eq $rule) { throw '找不到 .agents/rules/agent-training.md' }
    if ($null -eq $brain) { throw '找不到 training/BRAIN.md' }

    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add("order = $(Get-TextHash (Get-OneLine $rule '- \*\*衝突時聽誰的\*\*' '規則第 0 節「衝突時聽誰的」'))")
    $lines.Add("safety = $(Get-TextHash (Get-Section $rule '^## 5\.' '^## 7\.' '規則第 5、6 節'))")
    $lines.Add("redlines = $(Get-TextHash (Get-Section $brain '^## 專案紅線' '^## ' 'BRAIN.md 的「## 專案紅線」段落'))")
    $auto = (Get-OneLine $brain '-\s*自主等級\s*[:：]' 'BRAIN.md 的「- 自主等級」') + "`n" + (Get-OneLine $brain '-\s*常駐上限\s*[:：]' 'BRAIN.md 的「- 常駐上限」' -Optional)
    $lines.Add("autonomy = $(Get-TextHash $auto)")
    $lines.Add("status = $(Get-TextHash (Get-OneLine $brain '-\s*狀態\s*[:：]' 'BRAIN.md 的「- 狀態」'))")
    # 根目錄入口檔：接入模式只鎖標記區塊（你原本的內容你自己改）；本系列安裝包的入口（含三包並用的聯合優先順序）整份鎖
    $entry = Join-Path $root 'AGENTS.md'
    if (Test-Path -LiteralPath $entry -PathType Leaf) {
        $et = [System.IO.File]::ReadAllText($entry, $utf8).TrimStart([char]0xFEFF)
        $blk = [regex]::Match($et, '(?s)<!-- AGENT-TRAINING:START.*?<!-- AGENT-TRAINING:END -->')
        $lines.Add("entry = $(Get-TextHash $(if ($blk.Success) { $blk.Value } else { $et }))")
    }
    $toolHash = @('Test-AgentTraining.ps1', 'Lock-Redlines.ps1') | ForEach-Object {
        $f = Join-Path $PSScriptRoot $_
        if (-not (Test-Path -LiteralPath $f)) { throw "找不到 training/tools/$_" }
        Get-FileHash16 $f
    }
    $lines.Add("tools = $($toolHash -join '')")
    $others = @('autonomous.md', 'knowledge-base.md') | ForEach-Object { Join-Path $root ".agents\rules\$_" } | Where-Object { Test-Path -LiteralPath $_ }
    if ($others) { $lines.Add("others = $((@($others) | ForEach-Object { Get-FileHash16 $_ }) -join '')") }

    if ($PrintOnly) { $lines; exit 0 }

    $out = Join-Path $root 'training\紅線指紋.txt'
    $body = @("# 紅線指紋（請勿手改；改了紅線、自主等級或升級後，由你本人重跑 Lock-Redlines.ps1）", "locked = $(Get-Date -Format 'yyyy-MM-dd HH:mm')") + $lines
    [System.IO.File]::WriteAllText($out, ($body -join "`r`n") + "`r`n", $utf8)
    Write-Host "已鎖定：$out" -ForegroundColor Green
    $lines | ForEach-Object { Write-Host "  $_" }
    exit 0
} catch {
    Write-Host "鎖定失敗：$($_.Exception.Message)" -ForegroundColor Red
    exit 2
}
