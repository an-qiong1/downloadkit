<#
.SYNOPSIS
    downloadkit one-click build script (portable build)
.DESCRIPTION
    1. Resolve build tool — MUST be the project .venv (see note below)
    2. PyInstaller -> onefile standalone EXE
    3. Output: dist/downloadkit_v<version>.exe (portable, double-click to run)
       Version read from pyproject.toml; zip/portable dir also carry it.
.NOTES
    Portable mode: no installer, no admin rights needed, no UAC.
    Just copy dist/downloadkit_v<version>.exe anywhere and double-click to launch.

    ENVIRONMENT NOTE:
    PyInstaller analyses the environment it is INSTALLED IN, not the one
    on PATH. Building with a system-wide pyinstaller would silently miss
    fastapi/playwright/webview and make collect_all('playwright') in
    downloadkit.spec blow up with "No module named playwright".
    So this script pins everything to <root>\.venv.

    To build the optional Inno Setup installer (not built by default),
    run build-installer.ps1 after this script.
    Only one edition is built: the full, ready-to-use build with ffmpeg/ffprobe
    bundled. No lite variant — everything is on by default out of the box.
#>
param()

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# Force UTF-8 output (avoid mojibake on Chinese Windows)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

# === Version: 单一来源 pyproject.toml，产物名带版本号防与目录重名 ===
# 产物：dist/downloadkit_v<版本>.exe 与 dist/DownloadKit_v<版本>_portable.zip
$VenvPython0 = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython0)) { Write-Error "Project .venv not found: $VenvPython0"; exit 1 }
$Version = (& $VenvPython0 -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])").Trim()
if (-not $Version) { Write-Error "Cannot read version from pyproject.toml"; exit 1 }
$ExeName = "downloadkit_v$Version.exe"
$ZipName = "DownloadKit_v${Version}_portable.zip"
$PortableDirName = "DownloadKit_v$Version"

Write-Host "=== downloadkit Build Script (portable, full) v$Version ===" -ForegroundColor Cyan
Write-Host "Project dir: $Root" -ForegroundColor Gray
Write-Host "Outputs: $ExeName / $ZipName" -ForegroundColor Gray

# === 1. Resolve build tool (pinned to the project .venv) ===
Write-Host ""
Write-Host "[1/4] Checking build tools..." -ForegroundColor Yellow

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Error "Project .venv not found: $VenvPython`nCreate it first: python -m venv .venv"
    exit 1
}
$PyInstallerExe = Join-Path $Root ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstallerExe)) {
    Write-Host "  Installing PyInstaller into .venv..." -ForegroundColor Yellow
    & $VenvPython -m pip install --disable-pip-version-check pyinstaller
    if ($LASTEXITCODE -ne 0) { Write-Error "PyInstaller install failed"; exit 1 }
}

# Fail fast: PyInstaller collects from ITS OWN environment, not from PATH.
# If an app dependency is missing in .venv the build would burn several
# minutes and then die inside collect_all('playwright'). Probe up front.
# NOTE: kept as a .py file on purpose — PowerShell truncates multi-line
# arguments containing quotes when passing them to `python -c`.
$EnvProbe = Join-Path $Root "build\check-build-env.py"
& $VenvPython $EnvProbe
if ($LASTEXITCODE -ne 0) { Write-Error "Build environment incomplete (.venv is missing app deps)"; exit 1 }
Write-Host "  PyInstaller OK" -ForegroundColor Green

# === 2. Clean old build (only outputs we are about to rebuild; keep plugin packages) ===
Write-Host ""
Write-Host "[2/4] Cleaning old build..." -ForegroundColor Yellow
# PyInstaller outputs to dist/ and build/downloadkit/ (intermediate cache).
# DO NOT delete the whole build/ or dist/ folder —— build/ holds spec/iss/scripts，
# dist/ 还放着浏览器插件分发包等无关产物；只清理本次会重建的桌面版文件。
foreach ($p in @("dist\downloadkit.exe", (Join-Path "dist" $ExeName),
                 (Join-Path "dist" $PortableDirName), (Join-Path "dist" $ZipName))) {
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force }
}
Remove-Item -Recurse -Force "build\downloadkit" -ErrorAction SilentlyContinue
if (-not (Test-Path -LiteralPath (Join-Path $Root "native-host\dist\bridge_host.exe"))) {
    Write-Host "  [warn] native-host\dist\bridge_host.exe missing: 打包后「一键准备插件」将提示缺少内置 Host；先运行 native-host\build_host.bat" -ForegroundColor Yellow
}
Write-Host "  Cleaned" -ForegroundColor Green

# === 3. PyInstaller build ===
Write-Host ""
Write-Host "[3/4] PyInstaller (onefile)..." -ForegroundColor Yellow
& $PyInstallerExe build\pyinstaller\downloadkit.spec
if ($LASTEXITCODE -ne 0) { Write-Error "PyInstaller failed (exit $LASTEXITCODE)"; exit 1 }
if (-not (Test-Path "dist\downloadkit.exe")) { Write-Error "PyInstaller did not produce dist\downloadkit.exe"; exit 1 }
# spec 固定产出 downloadkit.exe；重命名为带版本号的名字，避免与解压目录 DownloadKit 重名
Move-Item -Force "dist\downloadkit.exe" (Join-Path "dist" $ExeName)
$exeSize = [math]::Round((Get-Item (Join-Path "dist" $ExeName)).Length / 1MB, 2)
Write-Host "  PyInstaller done (EXE: $ExeName, $exeSize MB)" -ForegroundColor Green

# === 3.5 构建溯源：写 BUILD_INFO.json（验收硬要求，禁止手工维护）===
# version 取自 pyproject.toml，commit 取构建时的 git HEAD，build_time 取当前时间。
# 三处落盘：仓库根（源码态/测试读取）、dist\（exe 同目录，冻结态读取）、
# 便携包目录（随 zip 一起分发）。UTF-8 无 BOM，避免 json.loads 报 BOM 错。
$Commit = ""
try {
    $Commit = (& git -C $Root rev-parse HEAD 2>$null | Out-String).Trim()
} catch { $Commit = "" }
if (-not $Commit) { $Commit = "unknown" }
$BuildTime = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
$BuildInfo = [ordered]@{
    version    = $Version
    commit     = $Commit
    build_time = $BuildTime
    edition    = "full"
    bundled_ffmpeg = $true
    note       = "由 build-release.ps1 在构建成功后自动写入；commit 取自 git HEAD，勿手工改"
}
$BuildInfoJson = $BuildInfo | ConvertTo-Json -Compress
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $Root "BUILD_INFO.json"), $BuildInfoJson, $utf8NoBom)
[System.IO.File]::WriteAllText((Join-Path "dist" "BUILD_INFO.json"), $BuildInfoJson, $utf8NoBom)
Write-Host "  BUILD_INFO: version=$Version commit=$($Commit.Substring(0, [Math]::Min(8, $Commit.Length))) build_time=$BuildTime" -ForegroundColor Green

# === 4. 打包便携压缩包（exe + ffmpeg + downloads + 说明） ===
Write-Host ""
Write-Host "[4/4] Packaging portable zip..." -ForegroundColor Yellow

$PortableDir = Join-Path "dist" $PortableDirName
if (Test-Path $PortableDir) { Remove-Item -Recurse -Force $PortableDir }
New-Item -ItemType Directory -Force -Path $PortableDir | Out-Null

# 1) exe 本体（已重命名为带版本号的名字）
Copy-Item (Join-Path "dist" $ExeName) $PortableDir -Force

# 1b) 构建溯源文件随包分发（冻结态从 exe 同目录读取）
Copy-Item (Join-Path $Root "BUILD_INFO.json") $PortableDir -Force

# 2) ffmpeg / ffprobe：始终随包（完整版开箱即用，无轻量版）
$BinDir = Join-Path $Root "build\bin"
$FfmpegSrc = Join-Path $BinDir "ffmpeg.exe"
$FfprobeSrc = Join-Path $BinDir "ffprobe.exe"
if (Test-Path $FfmpegSrc) {
    Copy-Item $FfmpegSrc $PortableDir -Force
    Write-Host "  ffmpeg: included" -ForegroundColor Green
} else {
    Write-Host "  ffmpeg: NOT found at $FfmpegSrc" -ForegroundColor Red
    Write-Host "    完整版必须内置 ffmpeg，否则 B 站合并/音乐转码会失败。" -ForegroundColor Yellow
    Write-Host "    去 https://www.gyan.dev/ffmpeg/builds/ 下 essentials 版，" -ForegroundColor Yellow
    Write-Host "    把 ffmpeg.exe + ffprobe.exe 放进 build\bin\ 再重新构建。" -ForegroundColor Yellow
}
if (Test-Path $FfprobeSrc) {
    Copy-Item $FfprobeSrc $PortableDir -Force
    Write-Host "  ffprobe: included" -ForegroundColor Green
} else {
    Write-Host "  ffprobe: NOT found at $FfprobeSrc" -ForegroundColor Red
    Write-Host "    完整版必须同时内置 ffprobe.exe，否则媒体探测/时长校验会失败。" -ForegroundColor Yellow
    Write-Host "    去 https://www.gyan.dev/ffmpeg/builds/ 下 essentials 版，" -ForegroundColor Yellow
    Write-Host "    把 ffmpeg.exe + ffprobe.exe 放进 build\bin\ 再重新构建。" -ForegroundColor Yellow
}

# 3) 下载目录占位（首次运行会自动建 music/videos/... 子分类）
$DownloadsDir = Join-Path $PortableDir "downloads"
New-Item -ItemType Directory -Force -Path $DownloadsDir | Out-Null
# 空目录不会被 Compress-Archive 打进 zip，放个占位文件让 downloads/ 出现在解压结果里
Set-Content -Path (Join-Path $DownloadsDir "下载的文件会保存在这里.txt") `
    -Value "下载的视频 / 音乐 / 图片会保存在本目录（downloads\）下。" -Encoding UTF8

# 4) 使用说明 + 免责声明
$Readme = Join-Path $PortableDir "使用说明.txt"
$EditionNote = "完整版（已内置 ffmpeg/ffprobe，开箱即用，离线可用）"
@"
DownloadKit v$Version 使用说明
====================
1. 双击 $ExeName 启动，托盘出现图标并自动打开操作页面。
2. 粘贴链接即可下载（抖音 / B站 / 小红书 / YouTube / 网易云 / QQ音乐 等）。
3. 下载的文件保存在本文件夹的 downloads\ 下。
    4. 抖音 / B站 需要登录时，在设置里扫码或导入浏览器 Cookie。
5. 网易云/QQ音乐需登录（MDA）时：在首屏「平台登录 → 网易云」扫码。
   需要机器上已安装「音乐下载助手 MDA」；未装时网易云仅匿名可用。
6. 开了 VPN/代理不影响抖音/B站/小红书（国内平台直连）；YouTube 走系统代理。

免责声明：本工具仅供个人备份 / 离线观看自己有权访问的内容，
    禁止商用、禁止二次分发、去除水印后转载。平台可能封号，后果自负。

    本包为：$EditionNote
"@ | Set-Content -Path $Readme -Encoding UTF8

# 5) 打 zip（带版本号，解压目录也带版本，三者不重名）
$ZipPath = Join-Path "dist" $ZipName
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path "$PortableDir\*" -DestinationPath $ZipPath -CompressionLevel Optimal
$zipSize = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "  Portable zip: $ZipPath ($zipSize MB)" -ForegroundColor Green

# 6) 输出 SHA256 校验文件（自动更新 M2 下载校验用）
$HashExe = (Get-FileHash -LiteralPath (Join-Path "dist" $ExeName) -Algorithm SHA256).Hash.ToLower()
$HashZip = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLower()
$Utf8Hash = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path "dist" "$ExeName.sha256"), "$HashExe  $ExeName`n", $Utf8Hash)
[System.IO.File]::WriteAllText((Join-Path "dist" "$ZipName.sha256"), "$HashZip  $ZipName`n", $Utf8Hash)
[System.IO.File]::WriteAllText((Join-Path "dist" "SHA256SUMS.txt"), "$HashExe  $ExeName`n$HashZip  $ZipName`n", $Utf8Hash)
Write-Host "  SHA256: $ExeName.sha256 / SHA256SUMS.txt" -ForegroundColor Green

# === Done ===
Write-Host ""
Write-Host "=== Build Result v$Version ===" -ForegroundColor Cyan
Write-Host "  EXE:  dist\$ExeName ($exeSize MB)" -ForegroundColor Green
Write-Host "  ZIP:  $ZipPath ($zipSize MB)" -ForegroundColor Green
Write-Host "        (解压即用，下载内容落在解压目录的 downloads\ 下)" -ForegroundColor Gray
Write-Host ""
Write-Host "发给朋友：把 $ZipName 发过去，解压后双击 $ExeName 即可。" -ForegroundColor Cyan
