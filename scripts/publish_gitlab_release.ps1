# Publish packaged app as a GitLab Release asset (zip of dist\CNC4TestTool).
# Usage (repo root):
#   $env:GITLAB_TOKEN = "<private token with api scope>"
#   .\scripts\publish_gitlab_release.ps1
#   .\scripts\publish_gitlab_release.ps1 -Version 1.1.0 -SkipBuild
#
# Flow: optional build → zip → generic package upload → create/update Release + asset link.
param(
    [string]$Version = "",
    [string]$BaseUrl = "http://192.168.1.10",
    [string]$ProjectPath = "dong.tang/cnc4_test_tool",
    [string]$Token = $env:GITLAB_TOKEN,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not $Token -or -not $Token.Trim()) {
    $cfgPath = Join-Path (Get-Location) "config.json"
    if (Test-Path -LiteralPath $cfgPath) {
        try {
            $cfgTok = (Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json).update.gitlab_token
            if ($cfgTok -and [string]$cfgTok.Trim()) { $Token = [string]$cfgTok.Trim() }
        } catch {}
    }
}

if (-not $Token -or -not $Token.Trim()) {
    throw "Set GITLAB_TOKEN (Private-Token with api scope) or config.json -> update.gitlab_token before publishing."
}
$Token = $Token.Trim()

if (-not $Version) {
    $Version = py -3 -c "from config.config import APP_VERSION; print(APP_VERSION)"
    if (-not $Version) { throw "Cannot read APP_VERSION" }
}
$Version = $Version.Trim().TrimStart("v", "V")
$Tag = "v$Version"
Write-Host "Publishing Release $Tag for $ProjectPath"

if (-not $SkipBuild) {
    Write-Host "Building EXE..."
    & .\build_exe.ps1
}

$outDir = Join-Path "dist" "CNC4TestTool"
$exePath = Join-Path $outDir "CNC4TestTool.exe"
if (-not (Test-Path $exePath)) {
    throw "Missing $exePath — run build first or omit -SkipBuild"
}

$zipName = "CNC4TestTool-$Version.zip"
$zipPath = Join-Path "dist" $zipName
if (Test-Path $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
Write-Host "Zipping $outDir -> $zipPath"
Compress-Archive -Path (Join-Path $outDir "*") -DestinationPath $zipPath -Force

$encoded = [uri]::EscapeDataString($ProjectPath)
$api = "$BaseUrl/api/v4/projects/$encoded"
$headers = @{ "PRIVATE-TOKEN" = $Token }

# Generic package (stable download URL for Release link)
$pkgUrl = "$api/packages/generic/CNC4TestTool/$Version/$zipName"
Write-Host "Uploading package: $pkgUrl"
Invoke-RestMethod -Method Put -Uri $pkgUrl -Headers $headers -InFile $zipPath -ContentType "application/octet-stream" | Out-Null

# Ensure tag exists (lightweight)
try {
    Invoke-RestMethod -Method Get -Uri "$api/repository/tags/$Tag" -Headers $headers | Out-Null
} catch {
    Write-Host "Creating tag $Tag on default branch HEAD"
    $body = @{ tag_name = $Tag; ref = "master"; message = "Release $Tag" } | ConvertTo-Json
    try {
        Invoke-RestMethod -Method Post -Uri "$api/repository/tags" -Headers ($headers + @{ "Content-Type" = "application/json" }) -Body $body | Out-Null
    } catch {
        # some instances use main
        $body = @{ tag_name = $Tag; ref = "main"; message = "Release $Tag" } | ConvertTo-Json
        Invoke-RestMethod -Method Post -Uri "$api/repository/tags" -Headers ($headers + @{ "Content-Type" = "application/json" }) -Body $body | Out-Null
    }
}

$downloadUrl = "$BaseUrl/api/v4/projects/$encoded/packages/generic/CNC4TestTool/$Version/$zipName"
$releaseBody = @{
    name        = "CNC4TestTool $Version"
    tag_name    = $Tag
    description = "自动更新包（整夹 zip）。客户端对照 tag 版本下载并替换。"
    assets      = @{
        links = @(
            @{
                name           = $zipName
                url            = $downloadUrl
                link_type      = "package"
                filepath       = "/$zipName"
            }
        )
    }
} | ConvertTo-Json -Depth 6

Write-Host "Creating/updating Release $Tag"
try {
    Invoke-RestMethod -Method Post -Uri "$api/releases" -Headers ($headers + @{ "Content-Type" = "application/json" }) -Body $releaseBody | Out-Null
} catch {
    Write-Host "Release may already exist; ensuring asset link..."
    $linkBody = @{
        name      = $zipName
        url       = $downloadUrl
        link_type = "package"
    } | ConvertTo-Json
    try {
        Invoke-RestMethod -Method Post -Uri "$api/releases/$Tag/assets/links" -Headers ($headers + @{ "Content-Type" = "application/json" }) -Body $linkBody | Out-Null
    } catch {
        Write-Warning $_.Exception.Message
    }
}

Write-Host ""
Write-Host "Done."
Write-Host "  Tag:     $Tag"
Write-Host "  Package: $downloadUrl"
Write-Host "  Zip:     $((Resolve-Path $zipPath).Path)"
Write-Host "Clients with APP_VERSION < $Version will be prompted on next launch."
