# Virtual camera test build of Veyra @VERSION@ (unofficial): put the test program in
# place of the official one, put the official one back, or start Veyra with the
# official frame picking for comparison. Runs in Windows PowerShell 5.1.
# Filled in when the patch is packaged: the official program's SHA-256 and the test program's.
param(
    [ValidateSet('install', 'restore', 'compare')][string]$Action = 'install',
    [string]$Root = '',
    [switch]$Unattended
)
$ErrorActionPreference = 'Stop'
$officialShas = @(@('@OFFICIAL_SHA@') | Where-Object { $_ -match '^[0-9a-f]{64}$' })
$testSha = '@TEST_SHA@'
$build = '@BUILD@'
$version = '@VERSION@'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path   # <patch>\files
$patch = Split-Path -Parent $here
$backupName = "vcam-test-backup-$version"
# The version record of this release: X.Y.Z, or X.Y.Z-<12 hex> as an older updater names it.
$versionPattern = '^' + [regex]::Escape($version) + '(-[0-9a-f]{12})?$'

function Say([string]$text) { Write-Host $text }
function Done([int]$code) {
    if (-not $Unattended) { [void](Read-Host '按回车关闭 / Press Enter to close') }
    exit $code
}
function Test-Root([string]$dir) {
    if (-not $dir) { return $false }
    foreach ($name in 'Veyra.exe', 'portable-package.txt', 'current-version.txt') {
        if (-not (Test-Path -LiteralPath (Join-Path $dir $name) -PathType Leaf)) { return $false }
    }
    return $true
}
function Find-Root {
    if ($Root) {
        if (Test-Root $Root) { return (Resolve-Path -LiteralPath $Root).Path }
        return $null
    }
    $dir = $patch
    for ($i = 0; $i -lt 4 -and $dir; $i++) {
        if (Test-Root $dir) { return $dir }
        $dir = Split-Path -Parent $dir
    }
    foreach ($process in @(Get-Process -Name 'veyra_qml_ui', 'Veyra' -ErrorAction SilentlyContinue)) {
        $path = $null
        try { $path = $process.Path } catch { }
        if (-not $path) { continue }
        $dir = Split-Path -Parent $path
        for ($i = 0; $i -lt 3 -and $dir; $i++) {
            if (Test-Root $dir) { return $dir }
            $dir = Split-Path -Parent $dir
        }
    }
    return $null
}
# The folder Veyra.exe starts the program from (activeVersionDirectory in
# include/veyra/base/PortableLayout.h): app\ for a plain X.Y.Z record with
# app\package-manifest.json, else versions\<current> when it holds the program, else app\.
function Get-AppDir([string]$rootDir) {
    $current = ([IO.File]::ReadAllText((Join-Path $rootDir 'current-version.txt')) -split "`n")[0].Trim()
    $stable = Join-Path $rootDir 'app'
    $ready = Test-Path -LiteralPath (Join-Path $stable 'veyra_qml_ui.exe') -PathType Leaf
    if ($ready -and $current -and -not $current.Contains('-') -and
        (Test-Path -LiteralPath (Join-Path $stable 'package-manifest.json') -PathType Leaf)) {
        return @{ Dir = $stable; Version = $current }
    }
    if ($current) {
        $versioned = Join-Path (Join-Path $rootDir 'versions') $current
        if (Test-Path -LiteralPath (Join-Path $versioned 'veyra_qml_ui.exe') -PathType Leaf) {
            return @{ Dir = $versioned; Version = $current }
        }
    }
    if ($ready) { return @{ Dir = $stable; Version = $current } }
    return $null
}
function Test-SamePath([string]$a, [string]$b) {
    if (-not $a -or -not $b) { return $false }
    return [string]::Equals([IO.Path]::GetFullPath($a).TrimEnd('\'), [IO.Path]::GetFullPath($b).TrimEnd('\'),
        [StringComparison]::OrdinalIgnoreCase)
}
# .NET rather than Get-FileHash: Windows PowerShell started from PowerShell 7 inherits its
# module path and cannot load the Get-FileHash it would autoload.
function Get-Sha([string]$file) {
    $stream = [IO.File]::OpenRead($file)
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($hasher.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
    finally { $hasher.Dispose(); $stream.Dispose() }
}
function Wait-Closed([string]$rootDir) {
    while ($true) {
        $running = @(Get-Process -Name 'veyra_qml_ui', 'Veyra', 'veyra_update_worker' -ErrorAction SilentlyContinue | Where-Object {
                $path = $null
                try { $path = $_.Path } catch { }
                $path -and $path.StartsWith($rootDir, [StringComparison]::OrdinalIgnoreCase)
            })
        if ($running.Count -eq 0) { return $true }
        if ($Unattended) { Say 'Veyra is running.'; return $false }
        [void](Read-Host 'Veyra 还开着：请先关闭 Veyra，再按回车继续')
    }
}

Say "Veyra $version 虚拟摄像头测试版（非官方） $build"
$rootDir = Find-Root
if (-not $rootDir) {
    Say '没找到 Veyra。请把这个文件夹整个放进 Veyra 的文件夹（和 Veyra.exe 在一起），再运行一次。'
    Done 2
}
$flavor = [IO.File]::ReadAllText((Join-Path $rootDir 'portable-package.txt'))
if ($flavor -notmatch 'NVIDIA') {
    Say "这个测试版是按 NVIDIA 版 Veyra $version 做的，$rootDir 不是 NVIDIA 版，没有改动。"
    Done 2
}
$app = Get-AppDir $rootDir
if (-not $app) {
    Say "在 $rootDir 里没找到 Veyra 的主程序（veyra_qml_ui.exe），没有改动。"
    Done 2
}
$exe = Join-Path $app.Dir 'veyra_qml_ui.exe'
$backup = Join-Path $rootDir $backupName
$record = Join-Path $backup 'app-folder.txt'
Say "Veyra 文件夹：$rootDir"

switch ($Action) {
    'install' {
        if ($app.Version -notmatch $versionPattern) {
            Say "这个测试版只能用在 Veyra $version 上，你的是 $($app.Version)。请先把 Veyra 升级到官方 $version（设置 → 关于 → 检查更新），没有改动。"
            Done 2
        }
        if (Test-Path -LiteralPath (Join-Path $rootDir 'vcam-test-backup') -PathType Container) {
            Say '提示：vcam-test-backup 文件夹是以前 2.2.2 / 2.2.3 测试版的备份，和这个测试版无关，这里不动它。'
        }
        if (-not (Wait-Closed $rootDir)) { Done 3 }
        $sha = Get-Sha $exe
        if ($sha -eq $testSha) { Say '已经是这个测试版了，不用再换。'; Done 0 }
        # Another test build of this release already in place: its backup holds the official program.
        $earlier = $false
        $savedExe = Join-Path $backup 'veyra_qml_ui.exe'
        if ((Test-Path -LiteralPath $savedExe -PathType Leaf) -and (Test-Path -LiteralPath $record -PathType Leaf)) {
            $earlier = (Test-SamePath ([IO.File]::ReadAllText($record).Trim()) $app.Dir) -and ($officialShas -contains (Get-Sha $savedExe))
        }
        if (($officialShas -notcontains $sha) -and -not $earlier) {
            Say "你的 veyra_qml_ui.exe 和官方 $version NVIDIA 版的不一样（可能已经换过别的版本），为安全起见没有替换。"
            Done 2
        }
        New-Item -ItemType Directory -Force -Path $backup | Out-Null
        if ($officialShas -contains $sha) {
            [IO.File]::WriteAllText($record, $app.Dir)
            [IO.File]::WriteAllText((Join-Path $backup 'original-sha256.txt'), $sha)
        }
        foreach ($file in @(Get-ChildItem -LiteralPath $here -File | Where-Object { $_.Name -ne 'vcam-test.ps1' })) {
            $target = Join-Path $app.Dir $file.Name
            $saved = Join-Path $backup $file.Name
            $marker = $saved + '.added'
            if (Test-Path -LiteralPath $target -PathType Leaf) {
                # Keep the official file (saved by the first install); a file a test build added is not one.
                if (-not (Test-Path -LiteralPath $saved) -and -not (Test-Path -LiteralPath $marker)) {
                    Copy-Item -LiteralPath $target -Destination $saved
                }
            } elseif (-not (Test-Path -LiteralPath $saved)) {
                [IO.File]::WriteAllText($marker, '')
            }
            Copy-Item -LiteralPath $file.FullName -Destination $target -Force
        }
        if ((Get-Sha $exe) -ne $testSha) { Say '复制后核对不一致，请运行「还原官方版」。'; Done 2 }
        Say "已换成测试版。照常从 Veyra.exe 启动就行。原来的文件备份在 $backupName 文件夹里。"
        Done 0
    }
    'restore' {
        if (-not (Test-Path -LiteralPath $backup -PathType Container)) { Say "没有备份（$backupName），用的就是官方版，不用还原。"; Done 0 }
        if (-not (Wait-Closed $rootDir)) { Done 3 }
        $dir = $app.Dir
        if (Test-Path -LiteralPath $record) { $dir = [IO.File]::ReadAllText($record).Trim() }
        # The official files go back only where this release still is: the folder Veyra.exe
        # starts for it, or a versions\<version>-<hash> folder that still holds the program.
        # After an update, or after Veyra.exe went back to the previous version because the
        # program did not start, app\ holds another version: nothing is copied there.
        $parentName = ''
        if (Split-Path -Parent $dir) { $parentName = Split-Path -Leaf (Split-Path -Parent $dir) }
        $current = (Test-SamePath $dir $app.Dir) -and ($app.Version -match $versionPattern)
        $kept = ((Split-Path -Leaf $dir) -match $versionPattern) -and ($parentName -eq 'versions') -and
                (Test-Path -LiteralPath (Join-Path $dir 'veyra_qml_ui.exe') -PathType Leaf)
        if (-not ($current -or $kept)) {
            Remove-Item -LiteralPath $backup -Recurse -Force
            Say "Veyra 已经换过版本（更新了，或者自动退回了上一个版本），现在用的不是这个测试版，不用还原。备份已删除。"
            Done 0
        }
        foreach ($file in @(Get-ChildItem -LiteralPath $backup -File)) {
            if ($file.Name -eq 'app-folder.txt' -or $file.Name -eq 'original-sha256.txt') { continue }
            if ($file.Name.EndsWith('.added')) {
                $added = Join-Path $dir $file.Name.Substring(0, $file.Name.Length - 6)
                if (Test-Path -LiteralPath $added) { Remove-Item -LiteralPath $added -Force }
                continue
            }
            Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $dir $file.Name) -Force
        }
        $expected = $officialShas
        $original = Join-Path $backup 'original-sha256.txt'
        if (Test-Path -LiteralPath $original) { $expected = @([IO.File]::ReadAllText($original).Trim()) }
        if ($expected -notcontains (Get-Sha (Join-Path $dir 'veyra_qml_ui.exe'))) {
            Say "还原后的主程序和官方 $version 不一致，备份文件夹先留着。"
            Done 2
        }
        Remove-Item -LiteralPath $backup -Recurse -Force
        Say "已还原成官方 $version。"
        Done 0
    }
    'compare' {
        if ((Get-Sha $exe) -ne $testSha) { Say '现在用的不是这个测试版，先运行「替换为测试版」。'; Done 2 }
        if (-not (Wait-Closed $rootDir)) { Done 3 }
        $env:VEYRA_VIRTUALCAM_PICK = 'present'
        Start-Process -FilePath (Join-Path $rootDir 'Veyra.exe') -WorkingDirectory $rootDir
        Say "已用官方 $version 的挑帧方式启动 Veyra（没有显示锁定时按交给摄像头的时刻挑帧），用来对照。下次直接从 Veyra.exe 启动就是测试版的方式。"
        Done 0
    }
}
