# Run from repo root: .\build_exe_fast.ps1
# 快速增量打包：不 pip、不删 build 缓存；import 和依赖没变时复用上次的扫描结果，只重新编译并替换 EXE。
# 首次或依赖/spec 大改后请先跑 .\build_exe.ps1 做全量干净构建。
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$sw = [System.Diagnostics.Stopwatch]::StartNew()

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
$env:_BUILD_ROOT = $PSScriptRoot
py -3 -c "import pathlib, shutil, os; r = pathlib.Path(os.environ['_BUILD_ROOT']); s = r / '\u5206\u53d1\u8bf4\u660e.txt'; d = pathlib.Path(os.environ['_BUILD_ROOT']) / 'dist' / 'CNC4TestTool' / '\u5206\u53d1\u8bf4\u660e.txt'; shutil.copy2(s, d) if s.is_file() else None"
Remove-Item env:_BUILD_ROOT -ErrorAction SilentlyContinue

$sw.Stop()
$exePath = Join-Path $outDir "CNC4TestTool.exe"
Write-Host ""
Write-Host ("Done in {0:N1}s. EXE: {1}" -f $sw.Elapsed.TotalSeconds, (Resolve-Path $exePath).Path)
Write-Host "Ship the whole CNC4TestTool folder including the _internal directory."
