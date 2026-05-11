# 将 Git 钩子目录设为仓库内 .githooks（commit 后自动 push）
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root
if (-not (Test-Path ".git")) {
    Write-Error "未找到 .git，请在仓库根目录运行。"
    exit 1
}
git config core.hooksPath .githooks
Write-Host "已设置: git config core.hooksPath .githooks"
Write-Host "此后每次 git commit 成功后会自动执行 git push。"
Write-Host "若需关闭: git config --unset core.hooksPath"
