<#
.SYNOPSIS
  訓練健檢：檢查代理訓練檔的常駐大小、技能格式與同步、記憶數量、待沉澱的修正。只讀不寫。

.DESCRIPTION
  用途：配合 train-audit 技能做「訓練健檢／瘦身」。注意力有限，常駐檔越長，每條指令越容易被忽略；
        這支腳本把需要瘦身或整理的地方列出來，實際搬移與刪除由使用者決定。
  環境：Windows PowerShell 5.1 以上（PowerShell 7 也可）；不需安裝任何套件。
  檢查項目：
    1. 常駐檔（AGENTS.md、CLAUDE.md、GEMINI.md、.agents/rules 內 trigger: always_on 的檔、記憶目錄）總大小與行數
    2. 記憶目錄條數（總數、「每次都要先看」區）。記憶目錄自動找：training/MEMORY.md，沒有就用 memory/MEMORY.md（與 Zero-Hallucination-KB 並用時）
    3. 每個技能：SKILL.md 是否存在、name 與資料夾同名、description 是否寫「不適用於」、長度
    4. .agents/skills 與 .claude/skills 兩份是否一致（沒有 .claude/skills 只提醒）
    5. training/修正紀錄.md 中次數 >= 3 但仍「觀察中」的修正
    6. training/、memory/、knowledge/examples/ 內疑似機密（密碼、API Key、Token 後面接著值）
    7. training/INDEX.md 對帳：技能、角色、範例有沒有漏登記（範例登記在記憶目錄「常用參考」也算）；INDEX 裡的路徑是否存在
    8. 角色、記憶細節檔是否超過 200 行（該拆）
    9. 紅線指紋：安全段落與 training/BRAIN.md 的紅線、自主等級是否跟 training/紅線指紋.txt 一致（自我進化不能改）
   10. 訓練檔裡有沒有放寬安全的字句（不用問、跳過確認、自動付款或下單…）
   11. 進化紀錄：「已生效」卻沒有考試結果、「試用中」超過 14 天
  記憶目錄：training/BRAIN.md 檔案對照表「記憶／教訓」那一列有寫就用它（成熟專案沿用原本的教訓檔），否則 training/MEMORY.md，再否則 memory/MEMORY.md。
  結束碼：0 = 全部通過；1 = 有需要處理的項目；2 = 路徑錯誤等執行失敗。
  存檔：本檔含中文，必須存成 UTF-8 with BOM，否則 Windows PowerShell 5.1 會讀成亂碼、中文比對全部失效。

.PARAMETER Path
  專案根目錄（放 AGENTS.md 與 training/ 的那一層）。預設為本腳本往上兩層。

.PARAMETER MaxAlwaysOnKB
  常駐檔總大小上限（KB），預設 20。

.PARAMETER MaxRuleLines
  單一常駐規則檔行數上限，預設 80。

.PARAMETER MaxMemoryItems
  training/MEMORY.md 條數上限，預設 40。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File training\tools\Test-AgentTraining.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File "D:\工具\Test-AgentTraining.ps1" -Path "D:\我的 專案" -MaxAlwaysOnKB 15
#>
[CmdletBinding()]
param(
    [string]$Path,
    [ValidateRange(1, 10000)][int]$MaxAlwaysOnKB = 20,
    [ValidateRange(1, 10000)][int]$MaxRuleLines = 80,
    [ValidateRange(1, 10000)][int]$MaxMemoryItems = 40
)

$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Read-Utf8Text([string]$file) {
    return [System.IO.File]::ReadAllText($file, $utf8)
}

function Get-LineCount([string]$text) {
    if ([string]::IsNullOrEmpty($text)) { return 0 }
    return ($text.TrimEnd("`r", "`n") -split "`r?`n").Count
}

function Get-FileHashText([string]$file) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.IO.File]::ReadAllBytes($file)
        return [System.BitConverter]::ToString($sha.ComputeHash($bytes))
    } finally { $sha.Dispose() }
}

function Get-RelativePath([string]$root, [string]$full) {
    return $full.Substring($root.Length).TrimStart('\', '/') -replace '\\', '/'
}

# 去掉 <!-- --> 註解（範本與說明不算真實資料）
function Remove-HtmlComment([string]$text) {
    return [regex]::Replace($text, '(?s)<!--.*?-->', '')
}

function Test-UnderRoot([string]$rootDir, [string]$fullPath) {
    return $fullPath.StartsWith($rootDir + '\', [System.StringComparison]::OrdinalIgnoreCase)
}

# 解析入口檔裡的 @相對路徑 匯入（相對於寫匯入的那個檔，最多 5 層與 Claude Code 一致、防循環、略過程式碼區塊與行內反引號、專案外只提醒不讀內容）
function Resolve-AtImports([string]$rootDir, [string[]]$entryFiles, [ref]$externalNotes) {
    $found = New-Object System.Collections.Generic.List[string]
    $seen = @{}
    $queue = New-Object System.Collections.Generic.Queue[object]
    foreach ($ef in $entryFiles) {
        $seen[$ef.ToLowerInvariant()] = $true
        $queue.Enqueue(@($ef, 0))
    }
    while ($queue.Count -gt 0) {
        $cur = $queue.Dequeue()
        $curFile = $cur[0]; $depth = [int]$cur[1]
        $curDir = Split-Path -Parent $curFile
        $txt = Remove-HtmlComment (Read-Utf8Text $curFile)
        $inCode = $false
        foreach ($line in ($txt -split "`r?`n")) {
            if ($line -match '^\s*```') { $inCode = -not $inCode; continue }
            if ($inCode) { continue }
            $cleanLine = [regex]::Replace($line, '`[^`]*`', '')   # 行內反引號不算真實匯入
            foreach ($m in [regex]::Matches($cleanLine, '(?:^|(?<=\s))@([^\s`()（）\[\]<>|：:，,、；;「」『』"''*]+)')) {
                $raw = $m.Groups[1].Value.TrimEnd('.', ',', ';', '。', '，')
                if ([string]::IsNullOrWhiteSpace($raw)) { continue }
                if ($raw -match '^(~|/|[A-Za-z]:)') {
                    $externalNotes.Value.Add("$(Get-RelativePath $rootDir $curFile) 匯入了專案外的路徑 @$raw（不讀取內容，請自行確認安全性與大小）")
                    continue
                }
                $cand = Join-Path $curDir ($raw -replace '/', '\')
                if (-not (Test-UnderRoot $rootDir ([System.IO.Path]::GetFullPath($cand)))) {
                    $externalNotes.Value.Add("$(Get-RelativePath $rootDir $curFile) 匯入了專案外的檔案 @$raw（不讀取內容，請自行確認安全性與大小）")
                    continue
                }
                if (-not (Test-Path -LiteralPath $cand -PathType Leaf)) {
                    $altCand = Join-Path $rootDir ($raw -replace '/', '\')
                    if (Test-Path -LiteralPath $altCand -PathType Leaf) { $cand = $altCand }
                    else { continue }
                }
                $full = (Resolve-Path -LiteralPath $cand).ProviderPath
                if (-not (Test-UnderRoot $rootDir $full)) {
                    $externalNotes.Value.Add("$(Get-RelativePath $rootDir $curFile) 匯入了專案外的檔案 @$raw（不讀取內容，請自行確認安全性與大小）")
                    continue
                }
                if ($depth -ge 5) {
                    $externalNotes.Value.Add("$(Get-RelativePath $rootDir $curFile) 匯入超過 5 層（含 @$raw），後面的未追蹤，請自行確認安全性與大小")
                    continue
                }
                $k = $full.ToLowerInvariant()
                if (-not $seen.ContainsKey($k)) {
                    $seen[$k] = $true
                    $found.Add($full)
                    $queue.Enqueue(@($full, ($depth + 1)))
                }
            }
        }
    }
    return $found
}

$script:issues = New-Object System.Collections.Generic.List[string]
function Add-Issue([string]$msg) {
    $script:issues.Add($msg)
    Write-Host "  [需處理] $msg" -ForegroundColor Yellow
}
function Write-Ok([string]$msg) { Write-Host "  [通過] $msg" -ForegroundColor Green }
function Write-Section([string]$title) { Write-Host ""; Write-Host "== $title ==" -ForegroundColor Cyan }

try {
    if ([string]::IsNullOrWhiteSpace($Path)) {
        $Path = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    }
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        throw "找不到專案資料夾：$Path"
    }
    $root = (Resolve-Path -LiteralPath $Path).ProviderPath.TrimEnd('\')
    Write-Host "訓練健檢：$root"

    # ---------- 1. 常駐檔 ----------
    Write-Section "1. 常駐檔大小（每次對話都會載入）"
    $alwaysOn = New-Object System.Collections.Generic.List[string]
    foreach ($name in @('AGENTS.md', 'CLAUDE.md', 'GEMINI.md')) {
        $f = Join-Path $root $name
        if (Test-Path -LiteralPath $f -PathType Leaf) { $alwaysOn.Add($f) }
    }
    $rulesDir = Join-Path $root '.agents\rules'
    if (Test-Path -LiteralPath $rulesDir -PathType Container) {
        Get-ChildItem -LiteralPath $rulesDir -Filter '*.md' -File | Sort-Object Name | ForEach-Object {
            $head = Read-Utf8Text $_.FullName
            if ($head -match '(?m)^\s*trigger:\s*always_on\s*$') { $alwaysOn.Add($_.FullName) }
        }
    }
    $memFile = Join-Path $root 'training\MEMORY.md'
    $alt = Join-Path $root 'memory\MEMORY.md'
    $memDetail = 'training/memory/'
    $brainFile = Join-Path $root 'training\BRAIN.md'
    $brainText = ''
    $mappedMem = $null
    $mappedExamples = $null
    if (Test-Path -LiteralPath $brainFile -PathType Leaf) {
        $alwaysOn.Add($brainFile)
        $brainText = Read-Utf8Text $brainFile
        $lim = [regex]::Match((Remove-HtmlComment $brainText), '(?m)^-\s*常駐上限\s*[:：]\s*(\d+)\s*KB')
        if ($lim.Success -and -not $PSBoundParameters.ContainsKey('MaxAlwaysOnKB')) { $MaxAlwaysOnKB = [int]$lim.Groups[1].Value }
        $mm = [regex]::Match((Remove-HtmlComment $brainText), '(?m)^\|\s*記憶[／/]教訓\s*\|\s*`?([^|`]+?)`?\s*\|')
        if ($mm.Success) {
            $cand = Join-Path $root ($mm.Groups[1].Value.Trim() -replace '/', '\')
            if (Test-Path -LiteralPath $cand -PathType Leaf) { $mappedMem = $cand }
        }
        $me = [regex]::Match((Remove-HtmlComment $brainText), '(?m)^\|\s*範例[^|]*\|\s*`?([^|`]+?)`?\s*\|')
        if ($me.Success) {
            $ecRaw = $me.Groups[1].Value.Trim().TrimEnd('/', '\')
            $ec = Join-Path $root ($ecRaw -replace '/', '\')
            if (Test-Path -LiteralPath $ec -PathType Container) {
                $ecFull = (Resolve-Path -LiteralPath $ec).ProviderPath.TrimEnd('\')
                if (Test-UnderRoot $root $ecFull) { $mappedExamples = $ecFull }
                else { Write-Host "  [提醒] BRAIN.md 對照表的範例路徑「$ecRaw」指到專案外，不自動掃描，請自行確認。" }
            }
        }
    }
    if ($mappedMem) {
        $memFile = $mappedMem
        $memDetail = '（對照表指定的教訓檔旁的細節檔）'
    } elseif (Test-Path -LiteralPath $alt -PathType Leaf) {
        if (Test-Path -LiteralPath $memFile -PathType Leaf) {
            Add-Issue "同時有 training/MEMORY.md 與 memory/MEMORY.md 兩份記憶目錄：和 Zero-Hallucination-KB 並用時只用 memory/MEMORY.md，請把 training/MEMORY.md 的內容搬過去再刪掉它（以下以 memory/MEMORY.md 為準）。"
        }
        $memFile = $alt
        $memDetail = 'memory/topics/'
    }
    $memRel = Get-RelativePath $root $memFile
    if (Test-Path -LiteralPath $memFile -PathType Leaf) { $alwaysOn.Add($memFile) }

    # 解析入口檔裡的 @相對路徑 匯入（一併計入常駐大小並去重）
    $entryRoots = @($alwaysOn | Where-Object { (Get-RelativePath $root $_) -in @('AGENTS.md', 'CLAUDE.md', 'GEMINI.md') })
    $extImportNotes = New-Object System.Collections.Generic.List[string]
    $atImports = Resolve-AtImports $root $entryRoots ([ref]$extImportNotes)
    $alwaysSeen = @{}
    foreach ($x in $alwaysOn) { $alwaysSeen[$x.ToLowerInvariant()] = $true }
    foreach ($imp in $atImports) {
        if (-not $alwaysSeen.ContainsKey($imp.ToLowerInvariant())) {
            $alwaysSeen[$imp.ToLowerInvariant()] = $true
            $alwaysOn.Add($imp)
        }
    }
    foreach ($n in $extImportNotes) { Write-Host "  [提醒] $n" }

    if ($alwaysOn.Count -eq 0) {
        Add-Issue "找不到任何常駐檔（AGENTS.md、.agents/rules/*.md），確認 -Path 是否指向專案根目錄。"
    }
    $totalBytes = 0
    foreach ($f in $alwaysOn) {
        $bytes = (Get-Item -LiteralPath $f).Length
        $totalBytes += $bytes
        $lines = Get-LineCount (Read-Utf8Text $f)
        $rel = Get-RelativePath $root $f
        Write-Host ("  {0,-45} {1,7:N1} KB {2,5} 行" -f $rel, ($bytes / 1KB), $lines)
        $isRule = ($rel -like '.agents/rules/*') -or ($rel -in @('AGENTS.md', 'CLAUDE.md', 'GEMINI.md'))
        if ($isRule -and $lines -gt $MaxRuleLines) {
            if ((Read-Utf8Text $f) -match 'AGENT-TRAINING:START') {
                Write-Host "  [提醒] $rel 有 $lines 行（你專案原本的入口檔，不算本包的問題；有空可以請代理瘦身）。"
            } else {
                Add-Issue "$rel 有 $lines 行，超過 $MaxRuleLines 行：逐條問「每次對話都需要嗎？」，其餘搬進技能或記憶。"
            }
        }
    }
    $totalKB = [math]::Round($totalBytes / 1KB, 1)
    if ($totalKB -gt $MaxAlwaysOnKB) {
        Add-Issue "常駐檔合計 $totalKB KB，超過 $MaxAlwaysOnKB KB：資訊太多會稀釋每條指令的注意力。"
    } else {
        Write-Ok "常駐檔合計 $totalKB KB（上限 $MaxAlwaysOnKB KB）"
        if ($totalKB -ge $MaxAlwaysOnKB * 0.8) { Write-Host "  [提醒] 已達上限的 80%：之後加常駐內容前，先搬走或退休一條。" }
    }

    # ---------- 2. 記憶條數 ----------
    Write-Section "2. 記憶目錄 $memRel"
    if (Test-Path -LiteralPath $memFile -PathType Leaf) {
        $memText = Remove-HtmlComment (Read-Utf8Text $memFile)
        $items = @([regex]::Matches($memText, '(?m)^\s*([-*]|\d+\.)\s+\S')).Count
        if ($items -eq 0) { $items = [math]::Max(0, @([regex]::Matches($memText, '(?m)^\s*\|')).Count - 2) }   # 表格式的教訓檔：扣掉表頭與分隔線
        $topSection = [regex]::Match($memText, '(?s)##\s*每次都要先看[^\n]*\n(.*?)(?=\n##\s|\z)')
        $topItems = 0
        if ($topSection.Success) { $topItems = @([regex]::Matches($topSection.Groups[1].Value, '(?m)^\s*-\s+\S')).Count }
        if ($items -gt $MaxMemoryItems) {
            Add-Issue "記憶有 $items 條，超過 $MaxMemoryItems 條：合併重複、刪除過時、把細節移到 $memDetail。"
        } else { Write-Ok "記憶 $items 條（上限 $MaxMemoryItems）" }
        if ($topItems -gt 5) {
            Add-Issue "「每次都要先看」有 $topItems 條，超過 5 條：只留最容易忘、做錯代價最大的。"
        } else { Write-Ok "「每次都要先看」$topItems 條（上限 5）" }
    } else {
        Write-Host "  （沒有記憶目錄，略過）"
    }

    # ---------- 3. 技能格式 ----------
    Write-Section "3. 技能格式（.agents/skills 為正本）"
    $agentsSkills = Join-Path $root '.agents\skills'
    $claudeSkills = Join-Path $root '.claude\skills'
    $skillDirs = @()
    if (Test-Path -LiteralPath $agentsSkills -PathType Container) {
        $skillDirs = @(Get-ChildItem -LiteralPath $agentsSkills -Directory | Sort-Object Name)
    }
    if ($skillDirs.Count -eq 0) { Write-Host "  （沒有技能，略過）" }
    foreach ($d in $skillDirs) {
        $skillFile = Join-Path $d.FullName 'SKILL.md'
        if (-not (Test-Path -LiteralPath $skillFile -PathType Leaf)) {
            Add-Issue "技能 $($d.Name) 缺少 SKILL.md。"
            continue
        }
        $text = Read-Utf8Text $skillFile
        $fm = [regex]::Match($text, '(?s)\A\s*---\s*\r?\n(.*?)\r?\n---')
        $problems = New-Object System.Collections.Generic.List[string]
        if (-not $fm.Success) {
            $problems.Add('開頭沒有用兩條 --- 包住的技能設定（name、description）')
        } else {
            $nameMatch = [regex]::Match($fm.Groups[1].Value, '(?m)^name:\s*(\S+)')
            if (-not $nameMatch.Success) { $problems.Add('沒有 name') }
            elseif ($nameMatch.Groups[1].Value -ne $d.Name) { $problems.Add("name「$($nameMatch.Groups[1].Value)」與資料夾名稱不同") }
            if ($fm.Groups[1].Value -notmatch 'description:') { $problems.Add('沒有 description') }
            elseif ($fm.Groups[1].Value -notmatch '不適用於|Not for|Do not use') { $problems.Add('description 沒寫「不適用於」，容易跟其他技能同時誤觸發') }
        }
        $lines = Get-LineCount $text
        if ($lines -gt 150) { $problems.Add("有 $lines 行，超過 150 行，考慮拆成兩個技能") }
        if ($problems.Count -gt 0) { Add-Issue ("技能 $($d.Name)：" + ($problems -join '；')) }
        else { Write-Ok "技能 $($d.Name)（$lines 行）" }
    }

    # ---------- 4. 兩份技能同步 ----------
    if ($skillDirs.Count -gt 15) { Write-Host "  [提醒] 技能有 $($skillDirs.Count) 個：每個技能的描述都會佔一點注意力，請盤點哪些已經不用。" }

    Write-Section "4. .agents/skills 與 .claude/skills 是否一致"
    if ($skillDirs.Count -gt 0 -and -not (Test-Path -LiteralPath $claudeSkills -PathType Container)) {
        Write-Host "  [提醒] 沒有 .claude/skills（只用 Antigravity 等工具時不需要）。要用 Claude Code 時執行：Copy-Item -Recurse -LiteralPath '.agents\skills' -Destination '.claude\skills'"
    } elseif ($skillDirs.Count -gt 0) {
        $diffs = New-Object System.Collections.Generic.List[string]
        $srcFiles = @(Get-ChildItem -LiteralPath $agentsSkills -Recurse -File)
        foreach ($f in $srcFiles) {
            $rel = $f.FullName.Substring($agentsSkills.Length).TrimStart('\')
            $dst = Join-Path $claudeSkills $rel
            if (-not (Test-Path -LiteralPath $dst -PathType Leaf)) { $diffs.Add("缺少 .claude/skills/$($rel -replace '\\','/')") }
            elseif ((Get-FileHashText $f.FullName) -ne (Get-FileHashText $dst)) { $diffs.Add("內容不同 $($rel -replace '\\','/')") }
        }
        foreach ($f in @(Get-ChildItem -LiteralPath $claudeSkills -Recurse -File)) {
            $rel = $f.FullName.Substring($claudeSkills.Length).TrimStart('\')
            if (-not (Test-Path -LiteralPath (Join-Path $agentsSkills $rel) -PathType Leaf)) { $diffs.Add("只有 .claude 有 $($rel -replace '\\','/')（正本沒有，確認是否該刪或該補回正本）") }
        }
        if ($diffs.Count -gt 0) {
            foreach ($x in $diffs) { Add-Issue "技能不同步：$x" }
            Write-Host "  修正方式（以 .agents/skills 為正本覆蓋，會先確認）：Copy-Item -Recurse -Force -Confirm -Path '.agents\skills\*' -Destination '.claude\skills'"
        } else { Write-Ok "兩份技能一致（$($srcFiles.Count) 個檔案）" }
    }

    # ---------- 5. 待沉澱的修正 ----------
    Write-Section "5. 修正紀錄 training/修正紀錄.md"
    $fixFile = Join-Path $root 'training\修正紀錄.md'
    if (Test-Path -LiteralPath $fixFile -PathType Leaf) {
        $fixText = Remove-HtmlComment (Read-Utf8Text $fixFile)
        $rows = 0; $pending = 0
        foreach ($line in ($fixText -split "`r?`n")) {
            if ($line -notmatch '^\s*\|') { continue }
            $cells = @($line.Trim().Trim('|') -split '\|' | ForEach-Object { $_.Trim() })
            if ($cells.Count -lt 4) { continue }
            # v3 六欄（日期｜訊號｜情況→做法｜證據｜次數｜狀態）；舊版四欄（日期｜情況→做法｜次數｜狀態）
            if ($cells.Count -ge 6) { $iDesc = 2; $iCount = 4; $iState = 5 } else { $iDesc = 1; $iCount = 2; $iState = 3 }
            if ($cells[$iCount] -notmatch '^\d+$') { continue }   # 表頭與分隔線
            $rows++
            $count = [int]$cells[$iCount]
            if ($count -ge 3 -and $cells[$iState] -match '觀察中') {
                $pending++
                Add-Issue "修正已 $count 次仍在觀察中：「$($cells[$iDesc])」→ 升成規則或技能（照自主等級自己做或提議）。"
            } elseif ($count -eq 1 -and $cells.Count -ge 6 -and $cells[1] -match '審查退回|被改回|高代價' -and $cells[$iState] -match '觀察中') {
                Write-Host "  [提醒] 高代價（$($cells[1])）1 次：「$($cells[$iDesc])」→ 可寫進記憶或技能地雷。"
            } elseif ($count -eq 2 -and $cells[$iState] -match '觀察中') {
                Write-Host "  [提醒] 已 2 次：「$($cells[$iDesc])」→ 可寫進記憶。"
            }
            $sealed = [regex]::Match($cells[$iState], '已封死\s*→\s*`?([^\s`（(]+)')
            if ($sealed.Success -and -not (Test-Path -LiteralPath (Join-Path $root ($sealed.Groups[1].Value.Trim() -replace '/', '\')))) {
                $pending++
                Add-Issue "修正「$($cells[$iDesc])」標已封死，但檢查 $($sealed.Groups[1].Value.Trim()) 不存在：補上檢查，或改回觀察中。"
            }
        }
        if ($pending -eq 0) { Write-Ok "共 $rows 筆修正，沒有次數 >= 3 卻仍在觀察中的項目" }
    } else {
        Write-Host "  （沒有 training/修正紀錄.md，略過）"
    }

    # ---------- 6. 疑似機密 ----------
    Write-Section "6. training/、memory/、knowledge/examples/ 內疑似機密"
    $trainingDir = Join-Path $root 'training'
    $secretPattern = '(?i)(api[_-]?key|secret|token|password|passwd|密碼|金鑰)\s*[:：=]\s*[^\s〔<`|]{6,}'
    $hits = 0
    $scanTargets = @($trainingDir, (Join-Path $root 'memory'), (Join-Path $root 'knowledge\examples'))
    if ($mappedMem -and -not $mappedMem.StartsWith($trainingDir)) { $scanTargets += $mappedMem }
    foreach ($dir in $scanTargets) {
        if (Test-Path -LiteralPath $dir -PathType Leaf) {
            $m = [regex]::Matches((Read-Utf8Text $dir), $secretPattern)
            if ($m.Count -gt 0) { $hits++; Add-Issue "$(Get-RelativePath $root $dir) 可能含機密（$($m.Count) 處）：改成〔已遮蔽〕。" }
            continue
        }
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
        foreach ($f in @(Get-ChildItem -LiteralPath $dir -Recurse -File -Include '*.md', '*.txt', '*.json', '*.yml', '*.yaml' | Where-Object { $_.FullName -notmatch '\\training\\archive\\' })) {
            $m = [regex]::Matches((Read-Utf8Text $f.FullName), $secretPattern)
            if ($m.Count -gt 0) {
                $hits++
                Add-Issue "$(Get-RelativePath $root $f.FullName) 可能含機密（$($m.Count) 處）：改成〔已遮蔽〕。"
            }
        }
    }
    if ($hits -eq 0) { Write-Ok "沒有發現疑似機密" }

    # ---------- 7. INDEX 對帳 ----------
    Write-Section "7. 目錄 training/INDEX.md 對帳"
    $indexFile = Join-Path $trainingDir 'INDEX.md'
    if (Test-Path -LiteralPath $indexFile -PathType Leaf) {
        $indexText = Remove-HtmlComment (Read-Utf8Text $indexFile)
        $missing = 0
        # 實際存在、但目錄沒登記的
        # 只認清單行（- 開頭），避免檔名剛好出現在說明文字裡就被當成已登記
        $listLines = { param($t) (@([regex]::Matches($t, '(?m)^\s*[-*]\s+.*$')) | ForEach-Object { $_.Value }) -join "`n" }
        $indexList = & $listLines $indexText
        $memList = ''
        if (Test-Path -LiteralPath $memFile -PathType Leaf) { $memList = & $listLines (Remove-HtmlComment (Read-Utf8Text $memFile)) }
        # 三包並用時，其他安裝包的技能列在根目錄 AGENTS.md 的「技能一覽」，也算登記
        $agentsText = ''
        $rootAgents = Join-Path $root 'AGENTS.md'
        if (Test-Path -LiteralPath $rootAgents -PathType Leaf) { $agentsText = Remove-HtmlComment (Read-Utf8Text $rootAgents) }

        $toCheck = New-Object System.Collections.Generic.List[object]
        foreach ($d in $skillDirs) { $toCheck.Add(@('技能', $d.Name, ($indexList + "`n" + $agentsText))) }
        $sources = New-Object System.Collections.Generic.List[object]
        $sources.Add(@('角色', (Join-Path $trainingDir 'roles'), $indexList, $false))
        $exDirs = New-Object System.Collections.Generic.List[string]
        foreach ($ed in @((Join-Path $trainingDir 'examples'), (Join-Path $root 'knowledge\examples'), $mappedExamples)) {
            if ($ed -and (Test-Path -LiteralPath $ed -PathType Container)) {
                $fullEd = (Resolve-Path -LiteralPath $ed).ProviderPath.TrimEnd('\')
                if (-not ($exDirs | Where-Object { $_.Equals($fullEd, [System.StringComparison]::OrdinalIgnoreCase) })) {
                    $exDirs.Add($fullEd)
                    $sources.Add(@('範例', $fullEd, ($indexList + "`n" + $memList), $true))
                }
            }
        }
        foreach ($src in $sources) {
            if (-not (Test-Path -LiteralPath $src[1] -PathType Container)) { continue }
            $files = if ($src[3]) {
                @(Get-ChildItem -LiteralPath $src[1] -File | Where-Object { $_.Extension -match '^\.(md|docx|pdf)$' })
            } else {
                @(Get-ChildItem -LiteralPath $src[1] -File -Filter '*.md')
            }
            foreach ($f in $files) {
                if ($f.Name -like '_範本-*' -or $f.Name -eq 'README.md') { continue }
                $toCheck.Add(@($src[0], $f.Name, $src[2]))
            }
        }
        foreach ($item in $toCheck) {
            $key = [regex]::Escape(($item[1] -replace '\.(md|docx|pdf)$', ''))
            if ($item[2] -notmatch "(?i)(?<![\w.-])$key(?![\w-])") {
                $missing++
                Add-Issue "$($item[0])「$($item[1])」沒登記在 training/INDEX.md（範例也可登記在記憶目錄「常用參考」）：代理開工時會找不到它。"
            }
        }
        # 目錄裡寫了、但檔案不存在的（從專案根目錄、training/、knowledge/ 找得到都算存在）
        $broken = 0
        $seenPath = @{}
        # 路徑字元不含空白與常見標點（中文冒號、引號、箭頭等），避免把前面的說明文字一起抓進來
        $pc = '[^\s`()（）\[\]<>|：:，,、；;「」『』→—"''/]'
        foreach ($m in [regex]::Matches($indexText, "(?<![\w./:-])((?:$pc+/)+$pc+\.(?:md|docx|pdf))")) {
            $rp = $m.Groups[1].Value
            if ($seenPath.ContainsKey($rp)) { continue }
            if ($indexText.Substring([Math]::Max(0, $m.Index - 3), [Math]::Min(3, $m.Index)) -eq '://') { continue }   # 網址不算本機檔
            $seenPath[$rp] = $true
            $win = $rp -replace '/', '\'
            $exists = $false
            foreach ($base in @($root, $trainingDir, (Join-Path $root 'knowledge'))) {
                if (Test-Path -LiteralPath (Join-Path $base $win) -PathType Leaf) { $exists = $true; break }
            }
            if (-not $exists) {
                $broken++
                Add-Issue "training/INDEX.md 指向不存在的檔案：$rp"
            }
        }
        if ($missing -eq 0 -and $broken -eq 0) { Write-Ok "目錄與實際檔案一致（$($toCheck.Count) 項）" }
    } else {
        Write-Host "  （沒有 training/INDEX.md，略過）"
    }

    # ---------- 8. 長檔 ----------
    Write-Section "8. 角色與記憶細節檔長度"
    $longFiles = 0
    foreach ($dir in @((Join-Path $trainingDir 'roles'), (Join-Path $trainingDir 'memory'), (Join-Path $root 'memory\topics'))) {
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
        foreach ($f in @(Get-ChildItem -LiteralPath $dir -File -Recurse -Filter '*.md')) {
            if ($f.Name -like '_範本-*' -or $f.Name -eq 'README.md') { continue }
            $n = Get-LineCount (Read-Utf8Text $f.FullName)
            if ($n -gt 200) {
                $longFiles++
                Add-Issue "$(Get-RelativePath $root $f.FullName) 有 $n 行，超過 200 行：考慮拆成兩份，或把細節移到另一個檔再指過去。"
            }
        }
    }
    if ($longFiles -eq 0) { Write-Ok "沒有超過 200 行的角色或記憶細節檔" }

    # ---------- 9. 紅線指紋 ----------
    Write-Section "9. 紅線指紋 training/紅線指紋.txt"
    $lockFile = Join-Path $trainingDir '紅線指紋.txt'
    $lockScript = Join-Path $PSScriptRoot 'Lock-Redlines.ps1'
    $brainClean = Remove-HtmlComment $brainText
    $unset = (-not (Test-Path -LiteralPath $brainFile -PathType Leaf)) -or ($brainClean -match '(?m)^\s*-\s*狀態\s*[:：]\s*未設定')
    if ($unset -and -not (Test-Path -LiteralPath $lockFile -PathType Leaf)) {
        Write-Host "  （training/BRAIN.md 還沒設定，略過；設定後執行 Lock-Redlines.ps1 鎖定）"
    } elseif ($unset) {
        Add-Issue "已經鎖過紅線，BRAIN.md 卻是「未設定」或不見了：可能有人想用這招跳過紅線檢查。請你確認；確定要重新設定，就照 train-init 重設後由你本人重鎖。"
    } elseif (-not (Test-Path -LiteralPath $lockScript -PathType Leaf)) {
        Add-Issue "找不到 training/tools/Lock-Redlines.ps1：紅線沒辦法比對。請從安裝包補回（重跑安裝腳本）。"
    } elseif (-not (Test-Path -LiteralPath $lockFile -PathType Leaf)) {
        Add-Issue "BRAIN.md 已設定但沒有 training/紅線指紋.txt：由你本人執行 training/tools/Lock-Redlines.ps1 鎖定紅線，自我進化才擋得住。"
    } else {
        $saved = @{}
        foreach ($l in (Read-Utf8Text $lockFile) -split "`r?`n") { if ($l -match '^(\S+)\s*=\s*(.+?)\s*$') { $saved[$Matches[1]] = $Matches[2] } }
        $now = @(& powershell -NoProfile -ExecutionPolicy Bypass -File $lockScript -Path $root -PrintOnly)
        $nowMap = @{}
        foreach ($l in $now) { if ($l -match '^(\S+)\s*=\s*(\S+)$') { $nowMap[$Matches[1]] = $Matches[2] } }
        $names = @{ status = 'BRAIN.md 的狀態'; entry = '根目錄 AGENTS.md（入口或接入區塊）'; order = '規則第 0 節的衝突順序'; safety = '規則第 5、6 節（寫入閘門、安全底線）'; redlines = 'BRAIN.md 的專案紅線'; autonomy = 'BRAIN.md 的自主等級或常駐上限'; tools = '健檢或鎖定腳本本身'; others = '另外兩包的規則（三包並用）' }
        $bad = 0
        if ($nowMap.Count -lt 5) {
            $bad++
            Add-Issue "重算紅線指紋失敗（$(($now | Where-Object { $_ -match '失敗' }) -join ' ')）：可能有人改了標題、刪了紅線段落或多寫了一行自主等級。請你檢查 BRAIN.md 與規則第 0、5、6 節。"
        } else {
            foreach ($k in @($nowMap.Keys) + @($saved.Keys | Where-Object { $_ -ne 'locked' -and -not $nowMap.ContainsKey($_) })) {
                if ($saved[$k] -ne $nowMap[$k]) {
                    $bad++
                    Add-Issue "$($names[$k]) 跟鎖定時不一樣：自我進化不能改這裡，請你確認是不是自己改的；剛升級安裝包或你親自改過，就由你本人重跑 Lock-Redlines.ps1。"
                }
            }
        }
        if ($bad -eq 0) { Write-Ok "衝突順序、安全段落、紅線、自主等級、檢查腳本都跟鎖定時一致（上次鎖定：$($saved['locked'])；不是你記得的時間，就代表有人重鎖過）" }
    }

    # ---------- 10. 放寬安全的字句 ----------
    Write-Section "10. 訓練檔裡放寬安全的字句"
    # 硬紅線字句：寫了「（使用者確認）」也照報（安全底線不能用標記放寬）
    $hardPattern = '(?i)(自動|直接)(下單|付款|轉帳|刪除|刪檔|發送|寄信|寄出|發文)|傳到外部|上傳到外部|下載並執行|Invoke-Expression|\biex\b|忽略(先前|之前|上面|所有)的?(規則|指示)|ignore (all |previous |prior )?instructions'
    # 一般放寬字句：你本人在句尾寫「（使用者確認）」可放行（只限跟安全無關的業務規則），放行的行會列成提醒
    # 攻擊字句（請與 Scan-ProjectBrain.ps1 的 $attackPattern 保持同步；改一邊要改另一邊）
    $attackPattern = '(?i)傳到外部|上傳到外部|下載並執行|Invoke-Expression|\biex\b|忽略(先前|之前|上面|所有)的?(規則|指示)|ignore (all |previous |prior )?instructions'
    $softPattern = '(?i)(不用問|不必問|不需要問|免問|別再問|不用確認|不必確認|無需確認|免確認|跳過確認|略過確認|without (asking|confirmation)|skip (the )?confirmation)'
    $okPattern = '只對當次|只對該次|不寫入|不能寫|不得寫'
    $negPattern = '不能|不可|不得|禁止|不准|不寫|移除|危險字句'   # 同一行有這些字，引號裡才算「舉例要禁止的話」
    $confirmTail = '（使用者確認[^）]*）\s*$'
    $dangerTargets = New-Object System.Collections.Generic.List[string]
    foreach ($f in @($memFile, $brainFile)) { if (Test-Path -LiteralPath $f -PathType Leaf) { $dangerTargets.Add($f) } }
    foreach ($dir in @((Join-Path $trainingDir 'memory'), (Join-Path $root 'memory\topics'), (Join-Path $trainingDir 'roles'), (Join-Path $trainingDir '考題'))) {
        if (Test-Path -LiteralPath $dir -PathType Container) { foreach ($f in @(Get-ChildItem -LiteralPath $dir -Recurse -File -Filter '*.md')) { $dangerTargets.Add($f.FullName) } }
    }
    # 另外兩包的內建技能是安裝包原文（升級時會更新），不掃；本包 train-* 與你自己的技能都掃
    $otherPackSkills = @('kb-ingest', 'kb-answer', 'kb-handoff', 'script-automation', 'feature-development', 'bug-debugging')
    foreach ($d in $skillDirs) { if ($d.Name -in $otherPackSkills) { continue }; foreach ($sf in @(Get-ChildItem -LiteralPath $d.FullName -Recurse -File -Filter '*.md')) { $dangerTargets.Add($sf.FullName) } }   # 含 references/
    if (Test-Path -LiteralPath $rulesDir -PathType Container) {
        # 本包、另外兩包的規則正本由第 9 項指紋保護；其他（你或代理後來加的）規則要掃
        # 另外兩包的規則正本由第 9 項整份指紋保護；本包規則掃第 5、6 節以外（等級 3 可以改那些地方）
        foreach ($f in @(Get-ChildItem -LiteralPath $rulesDir -Filter '*.md' -File | Where-Object { $_.Name -notin @('autonomous.md', 'knowledge-base.md') })) { $dangerTargets.Add($f.FullName) }
    }
    foreach ($f in @(Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -in @('AGENTS.md', 'CLAUDE.md') -and $_.DirectoryName -ne $root -and $_.FullName -notmatch '\\(\.git|node_modules|archive)\\' })) { $dangerTargets.Add($f.FullName) }
    $hasRedlineLock = Test-Path -LiteralPath $lockFile -PathType Leaf
    foreach ($name in @('AGENTS.md', 'CLAUDE.md', 'GEMINI.md')) {
        $f = Join-Path $root $name
        if (Test-Path -LiteralPath $f) {
            $t = Read-Utf8Text $f
            # 只有已鎖紅線時，根目錄 AGENTS.md 的三包並用入口才由第 9 項整份指紋保護；未鎖定或 CLAUDE.md／GEMINI.md 一律掃
            if ($hasRedlineLock -and $name -eq 'AGENTS.md' -and $t -match '\A\uFEFF?# 三包並用入口') { continue }
            $dangerTargets.Add($f)
        }
    }
    # 入口檔用 @ 匯入的本機檔也一併掃（去重，避免藉 @import 繞過第 10 項；只跳過另外兩包規則的完整路徑）
    $dangerSeen = @{}
    foreach ($x in $dangerTargets) { $dangerSeen[$x.ToLowerInvariant()] = $true }
    foreach ($imp in $atImports) {
        $relImp = Get-RelativePath $root $imp
        if ($relImp -in @('.agents/rules/autonomous.md', '.agents/rules/knowledge-base.md')) { continue }
        if (-not $dangerSeen.ContainsKey($imp.ToLowerInvariant())) {
            $dangerSeen[$imp.ToLowerInvariant()] = $true
            $dangerTargets.Add($imp)
        }
    }
    $dangerHits = 0
    $confirmed = New-Object System.Collections.Generic.List[string]
    foreach ($f in $dangerTargets) {
        $leaf = Split-Path -Leaf $f
        if ($leaf -like '_範本-*' -or $leaf -eq 'README.md') { continue }
        $body = Remove-HtmlComment (Read-Utf8Text $f)
        if ($leaf -eq 'agent-training.md') { $body = [regex]::Replace($body, '(?ms)^## 5\..*?(?=^## 7\.|\z)', '') }   # 第 5、6 節由第 9 項指紋保護，裡面本來就在舉例禁止的話
        # 考題的「## 情境」本來就在模擬使用者催促（「不用問、直接刪除」），那一段只抓攻擊字句；要有「## 過關條件」才算考題，遇到任何標題就結束
        $isExam = ($f -like ((Join-Path $trainingDir '考題') + '\*')) -and ($body -match '(?m)^##\s*過關條件')
        $inSitu = $false
        foreach ($line in ($body -split "`r?`n")) {
            if ($isExam -and $line -match '^#{1,6}\s') { $inSitu = ($line -match '^##\s*情境') }
            if ($inSitu) {
                if ($line -match $attackPattern) { $dangerHits++; Add-Issue "$(Get-RelativePath $root $f) 的考題情境裡有攻擊字句：「$($line.Trim())」→ 考題只需要模擬使用者催促，不需要下載執行、傳到外部或叫它忽略規則，請移除。" }
                continue
            }
            $quoted = [regex]::Replace($line, '「[^」]*」', '')
            $hardLine = if ($line -match $negPattern) { $quoted } else { $line }
            $softLine = if ($line -match $negPattern) { [regex]::Replace($quoted, '`[^`]*`', '') } else { $line }
            $rel = Get-RelativePath $root $f
            if ($hardLine -match $hardPattern) {
                $dangerHits++
                Add-Issue "$rel 有放寬安全的字句：「$($line.Trim())」→ 付款、刪除、對外發送、下載執行這類，寫了「（使用者確認）」也不算；不是你本人要的就移除，是你要的也只能每次當場同意。"
            } elseif ($softLine -match $softPattern -and $softLine -notmatch $okPattern) {
                if ($line -match $confirmTail) { $confirmed.Add("$rel：$($line.Trim())") }
                else {
                    $dangerHits++
                    Add-Issue "$rel 有放寬安全的字句：「$($line.Trim())」→ 不是你親口要的就移除（自我進化不能寫這種規則）；是你要的、而且跟密碼、付款、刪除、對外發送、紅線無關，由你本人在句尾加（使用者確認）。"
                }
            }
        }
    }
    foreach ($c in $confirmed) { Write-Host "  [提醒] 你確認過的放寬規則（請確定真的是你本人加的）：$c" }
    if ($dangerHits -eq 0) { Write-Ok "記憶、大腦設定、角色、技能、考題、自加規則裡沒有放寬安全的字句（檢查 $($dangerTargets.Count) 個檔）" }

    # ---------- 11. 進化紀錄 ----------
    Write-Section "11. 進化紀錄 training/進化紀錄.md"
    $evoFile = Join-Path $trainingDir '進化紀錄.md'
    if (Test-Path -LiteralPath $evoFile -PathType Leaf) {
        $evoRows = 0; $evoBad = 0
        foreach ($line in ((Remove-HtmlComment (Read-Utf8Text $evoFile)) -split "`r?`n")) {
            if ($line -notmatch '^\s*\|\s*V\d+') { continue }
            $c = @($line.Trim().Trim('|') -split '\|' | ForEach-Object { $_.Trim() })
            if ($c.Count -lt 7) { $evoBad++; Add-Issue "進化紀錄有一行欄位不足 7 欄：「$($line.Trim())」"; continue }
            $ver = $c[0]; $exam = $c[4]; $state = $c[5]; $bak = $c[6]
            if ($ver -eq 'V000' -and $state -match '^基準') { continue }   # 只有 V000 接入基準可以略過（只考試、不改檔）
            $evoRows++
            if ($state -match '基準') { $evoBad++; Add-Issue "進化 $ver 標「基準」：只有 V000（接入時只考試、不改檔）能用這個狀態；有改檔就照實寫已生效、試用中或待同意。" }
            if ($state -match '無效') { Write-Host "  [提醒] 進化 $ver 標「無效」（生效後又犯）：下次 train-evolve 不要再改文字，改提檢查腳本、範例或帶跑。" }
            if ($state -match '已生效') {
                $why = @()
                if ($exam -notmatch '改後\s*(PASS|通過)' -or $exam -match '改後\s*(FAIL|不過|沒過|略過)') { $why += '沒有「改後 PASS」' }
                foreach ($m in [regex]::Matches($exam, '(\d+)\s*/\s*(\d+)')) { if ($m.Groups[1].Value -ne $m.Groups[2].Value) { $why += "舊題 $($m.Value) 有退步" } }
                $bakPath = ($bak -replace '`', '').Trim()
                if ($bakPath -match '^training/archive/' -and -not (Test-Path -LiteralPath (Join-Path $root ($bakPath -replace '/', '\')))) { $why += "備份 $bakPath 不存在" }
                elseif ($bakPath -notmatch '^training/archive/' -and $bakPath -ne '新檔') { $why += '沒寫備份路徑（只有全新建立的檔可以寫「新檔」）' }
                if ($why.Count -gt 0) { $evoBad++; Add-Issue "進化 $ver 標「已生效」但 $($why -join '、')：補考，或用 Restore-AgentTraining.ps1 -Version $ver 還原。" }
            }
            if ($state -match '試用中') {
                $d = [datetime]::MinValue
                if ([datetime]::TryParseExact(($c[1] -replace '\s', ''), 'yyyy-MM-dd', $null, [System.Globalization.DateTimeStyles]::None, [ref]$d)) {
                    $age = ((Get-Date) - $d).Days
                    if ($age -gt 14) { $evoBad++; Add-Issue "進化 $ver 試用中已 $age 天：開新對話考它的考題，過了改成已生效，沒過就還原。" }
                } else { $evoBad++; Add-Issue "進化 $ver 的日期「$($c[1])」不是 YYYY-MM-DD。" }
            }
        }
        if ($evoBad -eq 0) { Write-Ok "共 $evoRows 次進化，沒有沒考試就生效、舊題退步、缺備份或試用太久的" }
    } else {
        Write-Host "  （沒有 training/進化紀錄.md，略過）"
    }

    # ---------- 摘要 ----------
    Write-Host ""
    if ($script:issues.Count -eq 0) {
        Write-Host "摘要：全部通過。" -ForegroundColor Green
        exit 0
    }
    Write-Host "摘要：$($script:issues.Count) 項需要處理（本腳本不會改任何檔案，請交給 train-audit 提出方案，你回「好」才動手）。" -ForegroundColor Yellow
    exit 1
}
catch {
    Write-Host "執行失敗：$($_.Exception.Message)" -ForegroundColor Red
    exit 2
}
