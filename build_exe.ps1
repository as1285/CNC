# Run from repo root: .\build_exe.ps1
# Output: dist\CNC4TestTool\CNC4TestTool.exe (windowed, no console)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Prefer Windows Python Launcher (python.exe may be the Store alias stub).
py -3 -m pip install -r requirements.txt -q
py -3 -m pip install "pyinstaller>=6.0" -q

py -3 -m PyInstaller --noconfirm --clean CNC4TestTool.spec

$outDir = Join-Path "dist" "CNC4TestTool"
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
