#Requires -Version 7.0
<#
.SYNOPSIS
    一键构建 MdViewer Windows 安装包（Inno Setup），可选立即静默重新安装并关联 .md / .epub。

.EXAMPLE
    .\build-setup.ps1              # 编译安装包并自动复制到桌面（默认流程，供双击重装验收）
    .\build-setup.ps1 -Install     # 编译安装包 → 复制到桌面 → 静默覆盖安装并关联 .md / .epub
    .\build-setup.ps1 -Portable    # 编译自带 .NET 运行时的独立安装包（分发给他人用）
#>
[CmdletBinding()]
param(
    [switch]$Portable,
    [switch]$Install,
    [switch]$Launch,
    [switch]$NoDesktopCopy
)

$ErrorActionPreference = 'Stop'

$installerDir = $PSScriptRoot
$mdViewerDir  = Split-Path -Parent $installerDir
$repoRoot     = Split-Path -Parent (Split-Path -Parent $mdViewerDir)
$project      = Join-Path $mdViewerDir 'MdViewer.csproj'
$cliProject   = Join-Path $mdViewerDir 'MdViewer.Cli\MdViewer.Cli.csproj'
$issFile      = Join-Path $installerDir 'MdViewer.iss'
$distDir      = Join-Path $repoRoot 'dist'

if (-not (Test-Path $project)) { throw "找不到项目文件：$project" }
if (-not (Test-Path $issFile)) { throw "找不到 Inno Setup 脚本：$issFile" }
if (-not (Test-Path $distDir)) { New-Item -ItemType Directory -Path $distDir -Force | Out-Null }

# 查找 Inno Setup 6 (ISCC.exe)
$iscc = @(
    (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
    'C:\Program Files\Inno Setup 6\ISCC.exe'
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $iscc) {
    throw '未找到 Inno Setup 6（ISCC.exe），请先安装 Inno Setup 6。'
}

# 读取版本号
$version = '0.0.0'
$match = Select-String -Path $project -Pattern '<Version>([^<]+)</Version>'
if ($match) { $version = $match.Matches[0].Groups[1].Value }

$kind = if ($Portable) { 'portable' } else { 'local' }
Write-Host "`n== 构建 Markdown 阅读器 v$version 安装包 ($kind)" -ForegroundColor Cyan

$stage = Join-Path $env:TEMP ("mdviewer-setup-stage-" + (Get-Date -Format 'HHmmss') + "-$PID-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }

try {
    # 1. 发布 Release 产物（安装版直接落盘多文件 + ReadyToRun 预编译，省去单文件自解压与冷启动 JIT 耗时）
    $pubArgs = @(
        'publish', $project, '-c', 'Release', '-r', 'win-x64',
        '-p:PublishReadyToRun=true',
        '-p:PublishSingleFile=false',
        '-p:DebugType=none',
        '-p:SatelliteResourceLanguages=zh-Hans',
        '-p:AllowedReferenceRelatedFileExtensions=.pdb',
        '--nologo', '-v', 'q',
        '-o', $stage
    )
    if ($Portable) {
        $pubArgs += '--self-contained', 'true'
    }
    else {
        $pubArgs += '--self-contained', 'false'
    }

    Write-Host "  [1/3] dotnet publish ($kind)…" -ForegroundColor Gray
    $pubOut = & dotnet @pubArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        $pubOut | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
        throw "dotnet publish 失败（退出码 $LASTEXITCODE）"
    }

    if (Test-Path $cliProject) {
        $cliPubArgs = @(
            'publish', $cliProject, '-c', 'Release', '-r', 'win-x64',
            '-p:PublishReadyToRun=true',
            '-p:PublishSingleFile=false',
            '-p:DebugType=none',
            '--nologo', '-v', 'q',
            '-o', $stage
        )
        if ($Portable) { $cliPubArgs += '--self-contained', 'true' }
        else { $cliPubArgs += '--self-contained', 'false' }

        Write-Host "  [1b/3] dotnet publish MdViewer.Cli ($kind)…" -ForegroundColor Gray
        $cliOut = & dotnet @cliPubArgs 2>&1
        if ($LASTEXITCODE -ne 0) {
            $cliOut | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
            throw "dotnet publish MdViewer.Cli 失败（退出码 $LASTEXITCODE）"
        }
    }

    $notice = Join-Path $mdViewerDir 'THIRD-PARTY-NOTICES.md'
    if (Test-Path $notice) { Copy-Item $notice $stage -Force }
    $agentSkill = Join-Path $mdViewerDir 'AGENT-SKILL.md'
    if (Test-Path $agentSkill) { Copy-Item $agentSkill $stage -Force }

    # 2. 用 Inno Setup 编译安装程序
    Write-Host "  [2/3] ISCC 编译安装包…" -ForegroundColor Gray
    $isccOut = & $iscc "/DMyAppVersion=$version" "/DSourceDir=$stage" "/DOutputDirPath=$distDir" $issFile 2>&1
    if ($LASTEXITCODE -ne 0) {
        $isccOut | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
        throw "ISCC 编译失败（退出码 $LASTEXITCODE）"
    }

    $setupExe = Join-Path $distDir "MdViewer-Setup-$version.exe"
    if (-not (Test-Path $setupExe)) { throw "未找到生成的安装包：$setupExe" }
    $sizeMb = [math]::Round((Get-Item $setupExe).Length / 1MB, 1)
    Write-Host "  [OK] 安装包已生成：$setupExe ($sizeMb MB)" -ForegroundColor Green

    if (-not $NoDesktopCopy) {
        $desktopDir = [Environment]::GetFolderPath('Desktop')
        if ($desktopDir -and (Test-Path $desktopDir)) {
            $desktopSetup = Join-Path $desktopDir "MdViewer-Setup-$version.exe"
            Copy-Item $setupExe $desktopSetup -Force
            Write-Host "  [OK] 已复制到桌面：$desktopSetup" -ForegroundColor Green
        }
    }

    # 3. 可选：直接执行安装包静默重装并完成 .md / .epub 关联
    if ($Install) {
        Write-Host "  [3/3] 静默覆盖安装并关联 .md / .epub…" -ForegroundColor Gray
        Get-Process -Name 'MdViewer' -ErrorAction SilentlyContinue | ForEach-Object {
            $_.CloseMainWindow() | Out-Null
        }
        Start-Sleep -Milliseconds 600
        Get-Process -Name 'MdViewer' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 250

        $proc = Start-Process -FilePath $setupExe -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/CLOSEAPPLICATIONS','/NORESTART','/TASKS="desktopicon,associate"' -Wait -PassThru
        if ($proc.ExitCode -ne 0) {
            throw "安装程序退出码异常：$($proc.ExitCode)"
        }

        $installedExe = Join-Path $env:LOCALAPPDATA 'Programs\MdViewer\MdViewer.exe'
        Write-Host "  [OK] 已重新安装到：$installedExe（已关联 .md / .markdown / .mdown / .epub）" -ForegroundColor Green

        if ($Launch -and (Test-Path $installedExe)) {
            Start-Process -FilePath $installedExe
        }
    }
}
finally {
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Host "`n完成。`n" -ForegroundColor Cyan
