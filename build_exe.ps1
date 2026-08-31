# Run from repo root: .\build_exe.ps1
# Output: dist\CNC4TestTool\CNC4TestTool.exe (windowed, no console)
#
# Default: bump APP_VERSION patch -> build -> publish to GitLab Release (if token set).
#   .\build_exe.ps1              # bump + build + publish (needs GITLAB_TOKEN or config.json token)
#   .\build_exe.ps1 -NoPublish   # bump + build only
#   .\build_exe.ps1 -NoBump      # build only, keep current APP_VERSION
param(
    [switch]$NoBump,
    [switch]$NoPublish
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Get-GitLabPublishToken {
    if ($env:GITLAB_TOKEN -and $env:GITLAB_TOKEN.Trim()) {
        return $env:GITLAB_TOKEN.Trim()
    }
    $cfgPath = Join-Path $PSScriptRoot "config.json"
    if (-not (Test-Path -LiteralPath $cfgPath)) { return $null }
    try {
        $cfg = Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $tok = $cfg.update.gitlab_token
        if ($tok -and [string]$tok.Trim()) { return [string]$tok.Trim() }
    } catch {}
    return $null
}

if (-not $NoBump) {
    Write-Host "Bumping APP_VERSION (patch)..."
    $newVer = py -3 scripts/bump_app_version.py
    if ($LASTEXITCODE -ne 0) { throw "bump_app_version failed" }
    Write-Host "APP_VERSION -> $newVer"
}

# Prefer Windows Python Launcher (python.exe may be the Store alias stub).
py -3 -m pip install -r requirements.txt -q
py -3 -m pip install "pyinstaller>=6.0" -q

# Clean previous outputs so a failed Analysis cannot leave a stale EXE
foreach ($path in @("build", "dist\CNC4TestTool")) {
    if (Test-Path $path) {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}
New-Item -ItemType Directory -Force -Path "build\CNC4TestTool" | Out-Null

# Already cleaned build/; avoid --clean recreating a race on workpath
py -3 -m PyInstaller --noconfirm CNC4TestTool.spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

$outDir = Join-Path "dist" "CNC4TestTool"
if (-not (Test-Path (Join-Path $outDir "CNC4TestTool.exe"))) {
    throw "Build finished but CNC4TestTool.exe was not created under dist\CNC4TestTool"
}

if (Test-Path "config.json") {
    Copy-Item -Force "config.json" (Join-Path $outDir "config.json")
}
# UTF-8 filename: avoid Test-Path/Copy-Item encoding issues in some shells
$env:_BUILD_ROOT = $PSScriptRoot
py -3 -c "import pathlib, shutil, os; r = pathlib.Path(os.environ['_BUILD_ROOT']); s = r / '\u5206\u53d1\u8bf4\u660e.txt'; d = pathlib.Path(os.environ['_BUILD_ROOT']) / 'dist' / 'CNC4TestTool' / '\u5206\u53d1\u8bf4\u660e.txt'; shutil.copy2(s, d) if s.is_file() else None"
Remove-Item env:_BUILD_ROOT -ErrorAction SilentlyContinue

$exePath = Join-Path $outDir "CNC4TestTool.exe"
Write-Host ""
Write-Host "Done. EXE:" (Resolve-Path $exePath).Path
Write-Host "Ship the whole CNC4TestTool folder including the _internal directory."

if (-not $NoPublish) {
    $token = Get-GitLabPublishToken
    if (-not $token) {
        Write-Host ""
        Write-Host "Skip GitLab publish: set GITLAB_TOKEN or config.json -> update.gitlab_token"
        Write-Host "  `$env:GITLAB_TOKEN = '<Private-Token>'; .\build_exe.ps1"
    } else {
        Write-Host ""
        Write-Host "Publishing to GitLab Release..."
        $env:GITLAB_TOKEN = $token
        & (Join-Path $PSScriptRoot "scripts\publish_gitlab_release.ps1") -SkipBuild
        if ($LASTEXITCODE -ne 0) { throw "publish_gitlab_release failed" }
    }
}
