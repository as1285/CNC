# Cursor afterFileEdit：有变更则自动 commit 并 push（需已配置 origin）。
# 禁用：环境变量 CURSOR_AUTO_GIT_SYNC=0，或从 .cursor/hooks.json 移除此钩子。
$ErrorActionPreference = "Stop"

if ($env:CURSOR_AUTO_GIT_SYNC -eq "0") {
    exit 0
}

try {
    [void][Console]::In.ReadToEnd()
} catch {
    # 钩子未挂 stdin 时忽略
}

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot ".." "..")
Set-Location $repoRoot

if (-not (Test-Path ".git")) {
    exit 0
}

# 避免无远程时反复报错
$remotes = git remote 2>$null
if (-not $remotes) {
    exit 0
}

git add -A
$porcelain = git status --porcelain 2>$null
if (-not $porcelain) {
    exit 0
}

$msg = "chore: auto-sync $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
git commit -m $msg 2>$null
if ($LASTEXITCODE -ne 0) {
    # 可能无可提交内容或 pre-commit 拒绝
    exit 0
}

git push
exit 0
