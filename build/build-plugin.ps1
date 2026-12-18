<#
.SYNOPSIS
    打包 DownloadKit 浏览器插件便携包（extension + native-host + 安装脚本）。
.DESCRIPTION
    产物（写入 dist\，不清理、不影响桌面版产物）：
      dist\DownloadKit_Plugin_v<ver>\              解压目录
      dist\DownloadKit_Plugin_v<ver>_portable.zip  分发包（zip 内顶层目录带版本号）
    版本来源：extension\manifest.json（插件版本独立于桌面版 pyproject.toml）。
    安全：打包时排除 extension\key.pem 与 extension\key_pub.*，并在打包后自检。
.NOTES
    前置：native-host\dist\bridge_host.exe 已存在（修改 native-host\bridge_host.py 后先运行
          native-host\build_host.bat 重新构建）。
#>

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# Force UTF-8 output (avoid mojibake on Chinese Windows)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Read-Utf8([string]$path) {
    return [System.IO.File]::ReadAllText($path, $Utf8NoBom)
}

function Write-Utf8([string]$path, [string]$text) {
    [System.IO.File]::WriteAllText($path, $text, $Utf8NoBom)
}

# === 1. 版本与扩展 ID（单一来源 extension\manifest.json）===
$ExtRoot = Join-Path $Root "extension"
$ManifestPath = Join-Path $ExtRoot "manifest.json"
if (-not (Test-Path -LiteralPath $ManifestPath)) { throw "找不到 $ManifestPath" }
$Manifest = (Read-Utf8 $ManifestPath) | ConvertFrom-Json
$Version = [string]$Manifest.version
if (-not $Version) { throw "无法从 extension\manifest.json 读取 version" }
if ($Manifest.manifest_version -ne 3) { throw "extension\manifest.json manifest_version 必须是 3" }

$ExpectedExtId = "mnggeflphfhnlfjaolkjegmnokcbgeij"
if (-not $Manifest.key) { throw "extension\manifest.json 缺少固定 key（扩展 ID 会漂移）" }
$keyBytes = [Convert]::FromBase64String([string]$Manifest.key)
$sha = [Security.Cryptography.SHA256]::Create()
try { $hash = $sha.ComputeHash($keyBytes) } finally { $sha.Dispose() }
$hex = -join ($hash | ForEach-Object { $_.ToString("x2") })
$derivedId = -join ($hex.Substring(0, 32).ToCharArray() | ForEach-Object {
    [char]([int][char]"a" + [Convert]::ToInt32([string]$_, 16))
})
if ($derivedId -ne $ExpectedExtId) {
    throw "扩展 ID 不一致：manifest.key 派生 $derivedId，期望 $ExpectedExtId"
}

$HostExe = Join-Path $Root "native-host\dist\bridge_host.exe"
if (-not (Test-Path -LiteralPath $HostExe -PathType Leaf)) {
    throw "缺少 native-host\dist\bridge_host.exe；请先运行 native-host\build_host.bat 重新构建"
}

$DirName = "DownloadKit_Plugin_v$Version"
$PortableDirRel = Join-Path "dist" $DirName
$PortableDir = Join-Path $Root $PortableDirRel
$ZipPathRel = Join-Path "dist" "${DirName}_portable.zip"
$ZipPath = Join-Path $Root $ZipPathRel

Write-Host "=== DownloadKit 浏览器插件打包 v$Version ===" -ForegroundColor Cyan
Write-Host "插件版本来源: extension\manifest.json (扩展 ID: $derivedId)" -ForegroundColor Gray
Write-Host "输出: dist\$DirName  /  dist\${DirName}_portable.zip" -ForegroundColor Gray

# === 2. 仅重建插件目录/zip，未删除 dist 下桌面版产物 ===
if (Test-Path -LiteralPath $PortableDir) { Remove-Item -LiteralPath $PortableDir -Recurse -Force }
if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
New-Item -ItemType Directory -Force -Path $PortableDir | Out-Null

# === 3. extension/：排除私钥/公钥导出文件（绝不进包）===
$ExtDest = Join-Path $PortableDir "extension"
New-Item -ItemType Directory -Force -Path $ExtDest | Out-Null
$copied = 0
foreach ($f in @(Get-ChildItem -LiteralPath $ExtRoot -Recurse -File -Force)) {
    $rel = $f.FullName.Substring($ExtRoot.Length).TrimStart("\")
    $segments = $rel -split '[\\/]'
    $hidden = $false
    foreach ($seg in $segments) {
        if ($seg.StartsWith(".")) { $hidden = $true; break }
    }
    if ($hidden) { continue }
    if ($f.Name -eq "key.pem" -or $f.Name -like "key_pub.*") { continue }
    $dest = Join-Path $ExtDest $rel
    $destParent = Split-Path -Parent $dest
    if (-not (Test-Path -LiteralPath $destParent)) {
        New-Item -ItemType Directory -Force -Path $destParent | Out-Null
    }
    Copy-Item -LiteralPath $f.FullName -Destination $dest -Force
    $copied++
}

# === 4. native-host + 安装脚本 + 说明 ===
$HostDest = Join-Path $PortableDir "native-host\dist"
New-Item -ItemType Directory -Force -Path $HostDest | Out-Null
Copy-Item -LiteralPath $HostExe -Destination (Join-Path $HostDest "bridge_host.exe") -Force

$TemplateDir = Join-Path $Root "build\plugin"
foreach ($name in @("install.bat", "install.ps1")) {
    $src = Join-Path $TemplateDir $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { throw "缺少安装模板: $src" }
    Copy-Item -LiteralPath $src -Destination (Join-Path $PortableDir $name) -Force
}
$readmeSrc = Join-Path $TemplateDir "安装说明.txt"
if (-not (Test-Path -LiteralPath $readmeSrc -PathType Leaf)) { throw "缺少安装说明模板: $readmeSrc" }
$readmeText = (Read-Utf8 $readmeSrc).Replace("{{VERSION}}", $Version)
Write-Utf8 (Join-Path $PortableDir "安装说明.txt") $readmeText

$Commit = ""
try { $Commit = (& git -C $Root rev-parse HEAD 2>$null | Out-String).Trim() } catch { $Commit = "" }
if (-not $Commit) { $Commit = "unknown" }
$hostHash = (Get-FileHash -LiteralPath (Join-Path $HostDest "bridge_host.exe") -Algorithm SHA256).Hash.ToLower()
$info = [ordered]@{
    plugin_version     = $Version
    extension_id       = $derivedId
    commit             = $Commit
    build_time         = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    bridge_host_sha256 = $hostHash
    note               = "由 build-plugin.ps1 生成；插件版本独立于桌面版 pyproject.toml"
}
Write-Utf8 (Join-Path $PortableDir "PLUGIN_INFO.json") ($info | ConvertTo-Json)

# === 5. 阶段目录自检 ===
$leaks = @(Get-ChildItem -LiteralPath $PortableDir -Recurse -File -Force | Where-Object {
    $_.Name -eq "key.pem" -or $_.Name -like "key_pub.*"
})
if ($leaks.Count -gt 0) {
    throw "打包目录出现私钥文件: $(($leaks | ForEach-Object { $_.FullName }) -join ', ')"
}
$requiredRel = @(
    "extension\manifest.json",
    "extension\background.js",
    "extension\content.js",
    "extension\popup.html",
    "extension\popup.js",
    "native-host\dist\bridge_host.exe",
    "install.bat",
    "install.ps1",
    "安装说明.txt",
    "PLUGIN_INFO.json"
)
foreach ($rel in $requiredRel) {
    if (-not (Test-Path -LiteralPath (Join-Path $PortableDir $rel) -PathType Leaf)) {
        throw "打包缺少文件: $rel"
    }
}
$installPs1 = Read-Utf8 (Join-Path $PortableDir "install.ps1")
if ($installPs1 -notmatch [regex]::Escape($ExpectedExtId)) {
    throw "install.ps1 缺少扩展 ID $ExpectedExtId"
}
if ($readmeText -match '\{\{VERSION\}\}') { throw "安装说明模板残留占位符" }
$installedReadme = Read-Utf8 (Join-Path $PortableDir "安装说明.txt")
if ($installedReadme -notmatch [regex]::Escape("v$Version")) {
    throw "安装说明未写入版本 v$Version"
}

# === 6. 打 zip 并校验条目 ===
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $PortableDir, $ZipPath,
    [System.IO.Compression.CompressionLevel]::Optimal, $true)

$prefix = "$DirName/"
$zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
    $names = @($zip.Entries | ForEach-Object { $_.FullName })
    # 不同 .NET 版本可能用 \ 或 / 作 zip 内部分隔符，校验前统一成 /
    $namesNorm = @($names | ForEach-Object { $_.Replace("\", "/") })
    foreach ($req in @(
        "${prefix}extension/manifest.json",
        "${prefix}extension/background.js",
        "${prefix}native-host/dist/bridge_host.exe",
        "${prefix}install.bat",
        "${prefix}install.ps1",
        "${prefix}安装说明.txt",
        "${prefix}PLUGIN_INFO.json"
    )) {
        if ($namesNorm -notcontains $req) { throw "zip 缺少条目: $req" }
    }
    $bad = @($namesNorm | Where-Object {
        $_ -match '(^|/)key\.pem$' -or $_ -match '(^|/)key_pub\.'
    })
    if ($bad.Count -gt 0) { throw "zip 出现私钥条目: $($bad -join ', ')" }

    $entry = $null
    foreach ($e in $zip.Entries) {
        if ($e.FullName.Replace("\", "/") -eq "${prefix}extension/manifest.json") { $entry = $e; break }
    }
    if ($null -eq $entry) { throw "zip 缺少 extension/manifest.json 条目" }
    $reader = New-Object System.IO.StreamReader($entry.Open(), $Utf8NoBom)
    try { $zipManifest = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    if ([string]$zipManifest.version -ne $Version) {
        throw "zip 内 manifest 版本不一致: $($zipManifest.version) != $Version"
    }
} finally {
    $zip.Dispose()
}

$zipSize = [math]::Round((Get-Item -LiteralPath $ZipPath).Length / 1MB, 2)
Write-Host ""
Write-Host "=== 插件打包完成 v$Version ===" -ForegroundColor Cyan
Write-Host "  插件目录: dist\$DirName (extension $copied 个文件 + native-host + 安装脚本)" -ForegroundColor Green
Write-Host "  便携压缩包: dist\${DirName}_portable.zip ($zipSize MB, $($names.Count) 条目)" -ForegroundColor Green
Write-Host "  自检: 私钥 0 / 扩展 ID $derivedId / zip 条目与版本一致" -ForegroundColor Green
