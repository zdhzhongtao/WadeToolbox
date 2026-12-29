#Requires -Version 7.0
<#
.SYNOPSIS
    MdViewer 工程化质量门禁脚本：版本号一致性、禁跨工具依赖、第三方许可核对与文件规模统计。
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$failed = 0

Write-Host "== MdViewer 质量门禁检查 ==" -ForegroundColor Cyan

# 1. 三处版本号一致校验
$csprojVer = ([regex]::Match((Get-Content (Join-Path $root 'MdViewer.csproj') -Raw), '<Version>([^<]+)</Version>')).Groups[1].Value
$cliVer    = ([regex]::Match((Get-Content (Join-Path $root 'MdViewer.Cli\MdViewer.Cli.csproj') -Raw), '<Version>([^<]+)</Version>')).Groups[1].Value
$issVer    = ([regex]::Match((Get-Content (Join-Path $root 'installer\MdViewer.iss') -Raw), '#define MyAppVersion "([^"]+)"')).Groups[1].Value

if ($csprojVer -eq $cliVer -and $cliVer -eq $issVer -and $csprojVer) {
    Write-Host "  [OK] 版本号三处一致：$csprojVer" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] 版本号不一致：MdViewer=$csprojVer, Cli=$cliVer, Iss=$issVer" -ForegroundColor Red
    $failed++
}

# 2. 禁止跨工具 ProjectReference
$projFiles = Get-ChildItem -Path $root -Recurse -Filter '*.csproj'
foreach ($pf in $projFiles) {
    $xml = Get-Content $pf.FullName -Raw
    foreach ($m in [regex]::Matches($xml, 'ProjectReference\s+Include="([^"]+)"')) {
        $refPath = [System.IO.Path]::GetFullPath((Join-Path $pf.DirectoryName $m.Groups[1].Value))
        if (-not $refPath.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase)) {
            Write-Host "  [FAIL] 发现跨工具 ProjectReference：$($pf.Name) -> $($m.Groups[1].Value)" -ForegroundColor Red
            $failed++
        }
    }
}
if ($failed -eq 0) {
    Write-Host "  [OK] 未发现跨工具 ProjectReference" -ForegroundColor Green
}

# 3. 第三方许可核对
$noticePath = Join-Path $root 'THIRD-PARTY-NOTICES.md'
$notice = if (Test-Path $noticePath) { Get-Content $noticePath -Raw } else { '' }
$pkgMissing = @()
foreach ($pf in $projFiles) {
    $xml = Get-Content $pf.FullName -Raw
    foreach ($m in [regex]::Matches($xml, 'PackageReference\s+Include="([^"]+)"')) {
        $pkg = $m.Groups[1].Value
        if ($pkg -match '^(xunit|Microsoft\.NET\.Test\.Sdk|coverlet)') { continue }
        if ($notice.IndexOf($pkg, [System.StringComparison]::OrdinalIgnoreCase) -lt 0) {
            $pkgMissing += "$($pf.Name): $pkg"
        }
    }
}
if ($pkgMissing.Count -eq 0) {
    Write-Host "  [OK] THIRD-PARTY-NOTICES.md 已覆盖全部运行时 NuGet 依赖" -ForegroundColor Green
} else {
    Write-Host "  [WARN] THIRD-PARTY-NOTICES.md 缺少条目：$($pkgMissing -join ', ')" -ForegroundColor Yellow
}

# 4. 核心文件规模统计
$csFiles = Get-ChildItem -Path $root -Recurse -Filter '*.cs' | Where-Object { $_.FullName -notmatch '\\(bin|obj|MdViewer\.Tests|MdViewer\.UiTests)\\' }
$topFiles = $csFiles | ForEach-Object {
    [PSCustomObject]@{
        File  = $_.FullName.Substring($root.Length + 1)
        Lines = (Get-Content $_.FullName).Count
    }
} | Sort-Object Lines -Descending | Select-Object -First 8
Write-Host "  [INFO] 最大的 8 个源码文件：" -ForegroundColor Gray
$topFiles | ForEach-Object { Write-Host ("    {0,5} 行  {1}" -f $_.Lines, $_.File) -ForegroundColor DarkGray }

if ($failed -gt 0) {
    exit 1
}
Write-Host "`n质量门禁通过。" -ForegroundColor Green
