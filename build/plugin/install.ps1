<#
.SYNOPSIS
    DownloadKit 浏览器插件便携安装/更新脚本（Edge / Chrome）。
.DESCRIPTION
    1. 复制 extension/ 到 %LOCALAPPDATA%\DownloadKit\extension（跳过私钥文件）
    2. 复制 native-host\dist\bridge_host.exe 到 %LOCALAPPDATA%\DownloadKit\native-host\dist\
    3. 生成 native messaging host 清单并写入 HKCU（Chrome + Edge，无需管理员）
    4. 尽量自动定位桌面版 DownloadKit 并把路径写入 launcher.json（供插件自动拉起服务）
用法:
    双击 install.bat
    或: powershell -ExecutionPolicy Bypass -File install.ps1 [-DesktopExe <path>] [-InstallRoot <dir>] [-SkipRegistry] [-OpenEdge]
#>
[CmdletBinding()]
param(
    [string]$InstallRoot = "",
    [string]$DesktopExe = "",
    [switch]$SkipRegistry,
    [switch]$OpenEdge
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ExtId = "mnggeflphfhnlfjaolkjegmnokcbgeij"
$PkgRoot = $PSScriptRoot
$ExtSrc = Join-Path $PkgRoot "extension"
$HostSrc = Join-Path $PkgRoot "native-host\dist\bridge_host.exe"
$ManifestSrc = Join-Path $ExtSrc "manifest.json"

function Fail([string]$msg) {
    Write-Host "[失败] $msg" -ForegroundColor Red
    exit 1
}

function Write-Utf8NoBom([string]$path, [string]$text) {
    $dir = Split-Path -Parent $path
    if ($dir -and -not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($path, $text, $enc)
}

function Find-DesktopTarget {
    param([string]$PackageRoot, [string]$ExplicitExe)

    if ($ExplicitExe) {
        if (-not (Test-Path -LiteralPath $ExplicitExe -PathType Leaf)) {
            Fail "指定的 -DesktopExe 不存在: $ExplicitExe"
        }
        return @{ Kind = "desktop_exe"; Path = (Resolve-Path -LiteralPath $ExplicitExe).Path }
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    # 1. 桌面安装版默认位置（Inno Setup 默认 {localappdata}\Programs\downloadkit）
    if ($env:LOCALAPPDATA) {
        $candidates.Add((Join-Path $env:LOCALAPPDATA "Programs\downloadkit\downloadkit.exe"))
        $candidates.Add((Join-Path $env:LOCALAPPDATA "Programs\DownloadKit\downloadkit.exe"))
        $candidates.Add((Join-Path $env:LOCALAPPDATA "DownloadKit\downloadkit.exe"))
    }
    # 2. 同包上层目录里的便携版（常见：两个 zip 解压到同一目录）
    $parent = Split-Path -Parent $PackageRoot
    if ($parent -and (Test-Path -LiteralPath $parent -PathType Container)) {
        foreach ($d in @(Get-ChildItem -LiteralPath $parent -Directory -Filter "DownloadKit_v*" -ErrorAction SilentlyContinue)) {
            foreach ($f in @(Get-ChildItem -LiteralPath $d.FullName -File -Filter "downloadkit*.exe" -ErrorAction SilentlyContinue)) {
                $candidates.Add($f.FullName)
            }
        }
        foreach ($f in @(Get-ChildItem -LiteralPath $parent -File -Filter "downloadkit*.exe" -ErrorAction SilentlyContinue)) {
            $candidates.Add($f.FullName)
        }
    }
    foreach ($p in $candidates) {
        if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) {
            return @{ Kind = "desktop_exe"; Path = (Resolve-Path -LiteralPath $p).Path }
        }
    }

    # 3. 源码仓库根（run.py + .venv\Scripts\pythonw.exe）：从包目录向上找 5 层
    $dir = $PackageRoot
    for ($i = 0; $i -lt 6; $i++) {
        if ((Test-Path -LiteralPath (Join-Path $dir "run.py") -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $dir ".venv\Scripts\pythonw.exe") -PathType Leaf)) {
            return @{ Kind = "root"; Path = $dir }
        }
        $next = Split-Path -Parent $dir
        if (-not $next -or $next -eq $dir) { break }
        $dir = $next
    }
    return $null
}

if (-not $InstallRoot) {
    if (-not $env:LOCALAPPDATA) { Fail "未找到 LOCALAPPDATA，请用 -InstallRoot 指定安装目录" }
    $InstallRoot = Join-Path $env:LOCALAPPDATA "DownloadKit"
}
$InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)

if (-not (Test-Path -LiteralPath $ManifestSrc -PathType Leaf)) { Fail "缺少 extension\manifest.json: $ManifestSrc" }
if (-not (Test-Path -LiteralPath $HostSrc -PathType Leaf)) { Fail "缺少 native-host\dist\bridge_host.exe: $HostSrc" }

# 读取并校验包内 manifest
$manifestRaw = [System.IO.File]::ReadAllText($ManifestSrc, [System.Text.Encoding]::UTF8)
try { $manifest = $manifestRaw | ConvertFrom-Json } catch { Fail "manifest.json 解析失败: $($_.Exception.Message)" }
foreach ($field in @("manifest_version", "name", "version", "background", "action", "host_permissions")) {
    if ($null -eq $manifest.$field) { Fail "manifest.json 缺少字段: $field" }
}
if ($manifest.manifest_version -ne 3) { Fail "manifest_version 必须是 3，当前 $($manifest.manifest_version)" }
$version = [string]$manifest.version

$ExtDest = Join-Path $InstallRoot "extension"
$HostDestDir = Join-Path $InstallRoot "native-host\dist"
$HostDest = Join-Path $HostDestDir "bridge_host.exe"
$HostManifest = Join-Path $InstallRoot "native-host\com.downloadkit.bridge.json"
$LauncherPath = Join-Path $HostDestDir "launcher.json"

New-Item -ItemType Directory -Force -Path $ExtDest | Out-Null
New-Item -ItemType Directory -Force -Path $HostDestDir | Out-Null

# 1) 复制扩展（逐文件覆盖；避免 Copy-Item -Recurse 在目标目录已存在时嵌套出 icons\icons）
foreach ($f in @(Get-ChildItem -LiteralPath $ExtSrc -Recurse -File -Force)) {
    $rel = $f.FullName.Substring($ExtSrc.Length).TrimStart("\")
    $segments = $rel -split '[\\/]'
    $hidden = $false
    foreach ($seg in $segments) {
        if ($seg.StartsWith(".")) { $hidden = $true; break }
    }
    if ($hidden) { continue }
    if ($f.Name -eq "key.pem" -or $f.Name -like "key_pub.*") { continue }
    $destFile = Join-Path $ExtDest $rel
    $destParent = Split-Path -Parent $destFile
    if (-not (Test-Path -LiteralPath $destParent)) {
        New-Item -ItemType Directory -Force -Path $destParent | Out-Null
    }
    Copy-Item -LiteralPath $f.FullName -Destination $destFile -Force
}
$installedManifestPath = Join-Path $ExtDest "manifest.json"
try {
    $installed = [System.IO.File]::ReadAllText($installedManifestPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
} catch { Fail "安装后 manifest.json 校验失败: $($_.Exception.Message)" }
if ([string]$installed.version -ne $version) { Fail "安装后版本不一致: $($installed.version) != $version" }

# 2) 复制 native host exe
Copy-Item -LiteralPath $HostSrc -Destination $HostDest -Force

# 3) 定位桌面版 / 源码根并写 launcher.json（自动拉起服务用）
$targetInfo = $null
$existingTarget = $null
if (Test-Path -LiteralPath $LauncherPath -PathType Leaf) {
    try {
        $old = [System.IO.File]::ReadAllText($LauncherPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($old.desktop_exe -and (Test-Path -LiteralPath ([string]$old.desktop_exe) -PathType Leaf)) {
            $existingTarget = @{ Kind = "desktop_exe"; Path = [string]$old.desktop_exe }
        } elseif ($old.root -and (Test-Path -LiteralPath (Join-Path ([string]$old.root) "run.py") -PathType Leaf)) {
            $existingTarget = @{ Kind = "root"; Path = [string]$old.root }
        }
    } catch { }
}
$foundTarget = Find-DesktopTarget -PackageRoot $PkgRoot -ExplicitExe $DesktopExe
if ($foundTarget) { $targetInfo = $foundTarget }
elseif ($existingTarget) { $targetInfo = $existingTarget }

if ($targetInfo) {
    if ($targetInfo.Kind -eq "desktop_exe") {
        $launcherObj = [ordered]@{ desktop_exe = $targetInfo.Path }
    } else {
        $launcherObj = [ordered]@{ root = $targetInfo.Path }
    }
    Write-Utf8NoBom -path $LauncherPath -text ($launcherObj | ConvertTo-Json)
}

# 4) 生成 native messaging host manifest（ConvertTo-Json 自动转义反斜杠）
$hostManifestObj = [ordered]@{
    name = "com.downloadkit.bridge"
    description = "DownloadKit background service launcher"
    path = [System.IO.Path]::GetFullPath($HostDest)
    type = "stdio"
    allowed_origins = @("chrome-extension://$ExtId/")
}
Write-Utf8NoBom -path $HostManifest -text ($hostManifestObj | ConvertTo-Json -Depth 4)

# 校验回读 JSON
$check = [System.IO.File]::ReadAllText($HostManifest, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
if ($check.name -ne "com.downloadkit.bridge" -or $check.path -ne $hostManifestObj.path -or
    -not (Test-Path -LiteralPath ([string]$check.path) -PathType Leaf)) {
    Fail "native host manifest 校验失败: $HostManifest"
}
if (@($check.allowed_origins) -notcontains "chrome-extension://$ExtId/") {
    Fail "native host manifest allowed_origins 校验失败: $HostManifest"
}

# 5) 写入 HKCU（Chrome + Edge，无需管理员）
$regPaths = @(
    "Software\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge",
    "Software\Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge"
)
if (-not $SkipRegistry) {
    foreach ($rp in $regPaths) {
        $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($rp)
        if ($null -eq $key) { Fail "无法写入注册表: HKCU\$rp" }
        try {
            $key.SetValue("", $HostManifest, [Microsoft.Win32.RegistryValueKind]::String)
        } finally {
            $key.Close()
        }
    }
    foreach ($rp in $regPaths) {
        $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($rp)
        $val = $null
        if ($key) {
            $val = [string]$key.GetValue("")
            $key.Close()
        }
        if ($val -ne $HostManifest) { Fail "注册表写入校验失败: HKCU\$rp -> $val" }
    }
}

if ($OpenEdge) {
    $edge = $null
    foreach ($p in @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
                     "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe")) {
        if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) { $edge = $p; break }
    }
    if ($edge) {
        Start-Process -FilePath $edge -ArgumentList "edge://extensions/"
    } else {
        Write-Host "[提示] 未找到 Edge，请手动打开 edge://extensions" -ForegroundColor Yellow
    }
}

Write-Host ""
Write-Host "[OK] DownloadKit 浏览器插件 v$version 已安装/更新" -ForegroundColor Green
Write-Host "  插件目录:    $ExtDest"
Write-Host "  Native host: $HostDest"
Write-Host "  Host 清单:   $HostManifest"
if ($SkipRegistry) {
    Write-Host "  注册表:      已跳过（-SkipRegistry）" -ForegroundColor Yellow
} else {
    Write-Host "  注册表:      HKCU Chrome + Edge NativeMessagingHosts 已更新" -ForegroundColor Green
}
if ($targetInfo) {
    $label = "源码根"
    if ($targetInfo.Kind -eq "desktop_exe") { $label = "桌面程序" }
    Write-Host "  自动拉起目标: [$label] $($targetInfo.Path)"
} else {
    Write-Host "  自动拉起目标: 未找到桌面版 downloadkit.exe" -ForegroundColor Yellow
    Write-Host "                插件仍可连接已手动启动的服务；如需自动拉起，可重新运行：" -ForegroundColor Yellow
    Write-Host "                powershell -ExecutionPolicy Bypass -File `"$PSScriptRoot\install.ps1`" -DesktopExe `"D:\path\downloadkit_v0.9.0.exe`"" -ForegroundColor Yellow
}
Write-Host ""
Write-Host "下一步（Edge/Chrome 需手动确认，本地 MV3 扩展不能静默安装）:" -ForegroundColor Cyan
Write-Host "  1. 打开 edge://extensions（Chrome: chrome://extensions）并开启「开发人员模式」"
Write-Host "  2. 首次安装：点「加载解压缩的扩展」，选择上面的插件目录："
Write-Host "     $ExtDest"
Write-Host "     已有旧版且路径相同时：直接在旧版卡片上点「重新加载」"
Write-Host "  3. 固定 DownloadKit 图标；服务未启动时插件会自动尝试拉起桌面版"
Write-Host ""
exit 0
