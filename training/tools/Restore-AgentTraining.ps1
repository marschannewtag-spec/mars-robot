<#
.SYNOPSIS
    撤回一次自我進化：把 training/archive/<版本>/ 裡的備份還原回原位。預設只演練，加 -Execute 才動手。
.DESCRIPTION
    train-evolve 每次改檔前，會把要改的檔照原本的相對路徑複製到 training/archive/<版本>/
    （例：training/archive/V003/training/MEMORY.md）。這支腳本把它們放回去。
    還原前會先把「現在的版本」備份到 training/archive/<版本>-還原前-<時間>/，所以還原本身也能撤回。
    不會刪除任何檔案；進化時新建的檔不會被刪，只會列出來請你決定。
.PARAMETER Version
    進化紀錄裡的版本編號，例如 V003。
.PARAMETER Path
    專案資料夾。省略時用這支腳本所在的專案。
.PARAMETER Execute
    真的還原。沒加就只列出會還原哪些檔。
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File training/tools/Restore-AgentTraining.ps1 -Version V003
#>
param(
    [Parameter(Mandatory = $true)][ValidatePattern('^V\d+$')][string]$Version,
    [string]$Path,
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
try {
    if ([string]::IsNullOrWhiteSpace($Path)) { $Path = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    $root = (Resolve-Path -LiteralPath $Path).ProviderPath.TrimEnd('\')
    $backup = Join-Path $root "training\archive\$Version"
    if (-not (Test-Path -LiteralPath $backup -PathType Container)) { throw "找不到備份資料夾：$backup" }

    if ((Get-Item -LiteralPath $backup -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "備份資料夾是捷徑連結：$backup" }
    $files = @(Get-ChildItem -LiteralPath $backup -Recurse -File -Attributes !ReparsePoint)
    if ($files.Count -eq 0) { throw "$backup 裡沒有檔案（這次進化可能只新增檔案；新增的檔請自己決定要不要移走）" }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $safe = Join-Path $root "training\archive\$Version-還原前-$stamp"
    Write-Host ($(if ($Execute) { "還原 $Version" } else { "演練（沒有改任何檔；加 -Execute 才還原）：$Version" })) -ForegroundColor Cyan

    # 第一段：全部檢查完才動手（避免檢查到一半出錯時，前面的檔已經被覆蓋）
    $todo = New-Object System.Collections.Generic.List[object]
    foreach ($f in $files) {
        $src = Split-Path -Parent $f.FullName
        while ($src.Length -gt $backup.Length) {
            if ((Get-Item -LiteralPath $src -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw "備份裡有捷徑連結資料夾：$src" }
            $src = Split-Path -Parent $src
        }
        $rel = $f.FullName.Substring($backup.Length).TrimStart('\')
        if ($rel -match '(^|\\)\.\.(\\|$)') { throw "備份裡有不合法的路徑：$rel" }
        if ($rel -match '^training\\(tools\\|紅線指紋\.txt$)') { throw "備份裡有 $rel：自我進化不能動檢查腳本與紅線指紋，這份備份可疑，請你自己檢查。" }
        $dest = [System.IO.Path]::GetFullPath((Join-Path $root $rel))
        if (-not $dest.StartsWith($root + '\', [System.StringComparison]::OrdinalIgnoreCase)) { throw "還原目標跑到專案外面：$dest" }
        # 一路檢查每層資料夾不是捷徑連結（junction／symlink），避免寫到專案外面
        $probe = $dest
        while ($probe.Length -gt $root.Length) {
            if ((Test-Path -LiteralPath $probe) -and ((Get-Item -LiteralPath $probe -Force).Attributes -band [System.IO.FileAttributes]::ReparsePoint)) { throw "還原路徑經過捷徑連結：$probe" }
            $probe = Split-Path -Parent $probe
        }
        $todo.Add([pscustomobject]@{ Src = $f.FullName; Rel = $rel; Dest = $dest })
    }
    # 第二段：列出並（加 -Execute 時）還原
    foreach ($t in $todo) {
        $rel = $t.Rel; $dest = $t.Dest
        $state = if (Test-Path -LiteralPath $dest) { '覆蓋目前版本' } else { '原位不存在，放回去' }
        Write-Host "  $rel （$state）"
        if ($Execute) {
            if (Test-Path -LiteralPath $dest) {
                $keep = Join-Path $safe $rel
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $keep) | Out-Null
                Copy-Item -LiteralPath $dest -Destination $keep -Force
            }
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
            Copy-Item -LiteralPath $t.Src -Destination $dest -Force
        }
    }
    if ($Execute) {
        Write-Host "完成。還原前的版本留在：$safe" -ForegroundColor Green
        Write-Host "請在 training/進化紀錄.md 把 $Version 的狀態改成「已撤回」，再跑 Test-AgentTraining.ps1。"
    }
    exit 0
} catch {
    Write-Host "還原失敗：$($_.Exception.Message)" -ForegroundColor Red
    exit 2
}
