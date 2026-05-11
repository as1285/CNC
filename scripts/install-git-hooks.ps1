# Set Git hooks dir to repo .githooks (post-commit runs git push after each commit).
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root
if (-not (Test-Path ".git")) {
    Write-Error "No .git here; run from repo root."
    exit 1
}
git config core.hooksPath .githooks
Write-Host "Set: git config core.hooksPath .githooks"
Write-Host "Each successful git commit will run git push."
Write-Host "Disable: git config --unset core.hooksPath"
