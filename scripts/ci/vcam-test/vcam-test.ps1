# Virtual camera test build of Veyra @VERSION@ (unofficial): put the test program in
# place of the official one, put the official one back, or start Veyra with the
# previous frame picking for comparison. Runs in Windows PowerShell 5.1.
# Filled in when the patch is packaged: the official program's SHA-256 (portable package
# and installer) and the test program's.
param(
    [ValidateSet('install', 'restore', 'compare')][string]$Action = 'install',
    [string]$Root = '',
    [switch]$Unattended
)
$ErrorActionPreference = 'Stop'
$officialShas = @(@('@OFFICIAL_SHA@', '@OFFICIAL_SETUP_SHA@') | Where-Object { $_ -match '^[0-9a-f]{64}$' })
$testSha = '@TEST_SHA@'
$build = '@BUILD@'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path   # <patch>\files
$patch = Split-Path -Parent $here
$backupName = 'vcam-test-backup'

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
    $installed = Join-Path $env:LOCALAPPDATA 'Programs\Veyra'
    if (Test-Root $installed) { return $installed }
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
# The folder the launcher starts the program from (include/veyra/base/PortableLayout.h):
# versions\<current> when it holds the program, else app\.
function Get-AppDir([string]$rootDir) {
    $state = [IO.File]::ReadAllText((Join-Path $rootDir 'current-version.txt'))
    $current = ($state -split "`n")[0].Trim()
    if ($current) {
        $versioned = Join-Path (Join-Path $rootDir 'versions') $current
        if (Test-Path -LiteralPath (Join-Path $versioned 'veyra_qml_ui.exe') -PathType Leaf) {
            return @{ Dir = $versioned; Version = $current }
        }
    }
    $stable = Join-Path $rootDir 'app'
    if (Test-Path -LiteralPath (Join-Path $stable 'veyra_qml_ui.exe') -PathType Leaf) {
        return @{ Dir = $stable; Version = $current }
    }
    return $null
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
        $running = @(Get-Process -Name 'veyra_qml_ui', 'Veyra' -ErrorAction SilentlyContinue | Where-Object {
                $path = $null
                try { $path = $_.Path } catch { }
                $path -and $path.StartsWith($rootDir, [StringComparison]::OrdinalIgnoreCase)
            })
        if ($running.Count -eq 0) { return $true }
        if ($Unattended) { Say 'Veyra is running.'; return $false }
        [void](Read-Host 'Veyra 还开着：请先关闭 Veyra，再按回车继续')
    }
}

Say "Veyra @VERSION@ 虚拟摄像头测试版（非官方） $build"
$rootDir = Find-Root
if (-not $rootDir) {
    Say '没找到 Veyra。请把这个文件夹整个放进 Veyra 的文件夹（和 Veyra.exe 在一起），再运行一次。'
    Done 2
}
$flavor = [IO.File]::ReadAllText((Join-Path $rootDir 'portable-package.txt'))
if ($flavor -notmatch 'NVIDIA') {
    Say "这个测试版是按 NVIDIA 版 Veyra @VERSION@ 做的，$rootDir 不是 NVIDIA 版，没有改动。"
    Done 2
}
$app = Get-AppDir $rootDir
if (-not $app) {
    Say "在 $rootDir 里没找到 Veyra 的主程序（veyra_qml_ui.exe），没有改动。"
    Done 2
}
$exe = Join-Path $app.Dir 'veyra_qml_ui.exe'
$backup = Join-Path $rootDir $backupName
Say "Veyra 文件夹：$rootDir"

switch ($Action) {
    'install' {
        if (-not $app.Version.StartsWith('@VERSION@')) {
            Say "这个测试版只能用在 Veyra @VERSION@ 上，你的是 $($app.Version)，没有改动。"
            Done 2
        }
        if (-not (Wait-Closed $rootDir)) { Done 3 }
        $sha = Get-Sha $exe
        if ($sha -eq $testSha) { Say '已经是这个测试版了，不用再换。'; Done 0 }
        if ($officialShas -notcontains $sha) {
            Say '你的 veyra_qml_ui.exe 和官方 @VERSION@ NVIDIA 版的不一样（可能已经换过别的版本），为安全起见没有替换。'
            Done 2
        }
        New-Item -ItemType Directory -Force -Path $backup | Out-Null
        Set-Content -LiteralPath (Join-Path $backup 'app-folder.txt') -Value $app.Dir -Encoding UTF8
        Set-Content -LiteralPath (Join-Path $backup 'original-sha256.txt') -Value $sha -Encoding UTF8
        foreach ($file in @(Get-ChildItem -LiteralPath $here -File | Where-Object { $_.Name -ne 'vcam-test.ps1' })) {
            $target = Join-Path $app.Dir $file.Name
            $saved = Join-Path $backup $file.Name
            if (Test-Path -LiteralPath $target -PathType Leaf) {
                if (-not (Test-Path -LiteralPath $saved)) { Copy-Item -LiteralPath $target -Destination $saved }
            } else {
                Set-Content -LiteralPath (Join-Path $backup ($file.Name + '.added')) -Value '' -Encoding UTF8
            }
            Copy-Item -LiteralPath $file.FullName -Destination $target -Force
        }
        if ((Get-Sha $exe) -ne $testSha) { Say '复制后核对不一致，请运行「还原官方版」。'; Done 2 }
        Say '已换成测试版。照常从 Veyra.exe 启动就行。原来的文件备份在 vcam-test-backup 文件夹里。'
        Done 0
    }
    'restore' {
        if (-not (Test-Path -LiteralPath $backup -PathType Container)) { Say '没有备份（vcam-test-backup），用的就是官方版，不用还原。'; Done 0 }
        if (-not (Wait-Closed $rootDir)) { Done 3 }
        $dir = $app.Dir
        $record = Join-Path $backup 'app-folder.txt'
        if (Test-Path -LiteralPath $record) { $dir = (Get-Content -LiteralPath $record -Raw).Trim() }
        if (-not (Test-Path -LiteralPath (Join-Path $dir 'veyra_qml_ui.exe') -PathType Leaf)) {
            Remove-Item -LiteralPath $backup -Recurse -Force
            Say 'Veyra 已经更新过，测试版不在用了，不用还原。备份已删除。'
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
        if (Test-Path -LiteralPath $original) { $expected = @((Get-Content -LiteralPath $original -Raw).Trim()) }
        if ($expected -notcontains (Get-Sha (Join-Path $dir 'veyra_qml_ui.exe'))) {
            Say '还原后的主程序和官方 @VERSION@ 不一致，备份文件夹先留着。'
            Done 2
        }
        Remove-Item -LiteralPath $backup -Recurse -Force
        Say '已还原成官方 @VERSION@。'
        Done 0
    }
    'compare' {
        if ((Get-Sha $exe) -ne $testSha) { Say '现在用的不是这个测试版，先运行「替换为测试版」。'; Done 2 }
        if (-not (Wait-Closed $rootDir)) { Done 3 }
        $env:VEYRA_VIRTUALCAM_PICK = 'due'
        Start-Process -FilePath (Join-Path $rootDir 'Veyra.exe') -WorkingDirectory $rootDir
        Say '已用不加缓冲的方式（按本该显示的时刻挑帧，上一个测试版的做法）启动 Veyra，用来对照。下次直接从 Veyra.exe 启动就是加了缓冲的新方式。'
        Done 0
    }
}
