#Requires -Version 7.0
<#
.SYNOPSIS
    选择要编译的桌面软件，一键编译并复制到桌面。

.DESCRIPTION
    不带参数运行时会弹出选择窗口：勾选软件 → 点「编译到桌面」。
    也可以双击仓库根目录的「编译到桌面.cmd」启动。

      MdViewer      走官方安装包流程（先跑单测 + UI 测试，再用 Inno Setup 打包），
                    桌面得到 MdViewer-Setup-<版本>.exe。
      其余工具      发布自带 .NET 运行时的单文件 exe，
                    桌面得到 <程序名>-<版本>.exe，可直接双击运行。

.PARAMETER Tool
    直接指定要编译的工具，跳过选择窗口。可逗号分隔多个：
    -Tool MdViewer,TableDiff 或 -Tool all。
    可选值：MdViewer、MoneyCalc、SheetSplitter、TableDiff、WorkEnc、WorkspaceLauncher、DocForge、DuckLens、AiCliConsoleTray、EdgeIconFusion、NetPeek、all。

.PARAMETER SkipTests
    跳过编译前的单元测试（默认会先跑所选工具的全部测试）。

.EXAMPLE
    .\build-to-desktop.ps1
    .\build-to-desktop.ps1 -Tool MoneyCalc
    .\build-to-desktop.ps1 -Tool MdViewer,TableDiff -SkipTests
#>
[CmdletBinding()]
param(
    [string[]]$Tool,
    [switch]$SkipTests
)

$ErrorActionPreference = 'Stop'

$script:root = $PSScriptRoot

$toolDefs = @(
    [pscustomobject]@{
        Key     = 'MdViewer'
        Title   = 'Markdown 阅读器'
        Kind    = 'installer'
        Project = Join-Path $script:root 'desktop\MdViewer\MdViewer.csproj'
        ExeName = 'MdViewer.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\MdViewer\MdViewer.Tests\MdViewer.Tests.csproj'),
            (Join-Path $script:root 'desktop\MdViewer\MdViewer.UiTests\MdViewer.UiTests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'MoneyCalc'
        Title   = '财务小算盘'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\MoneyCalc\MoneyCalc.csproj'
        ExeName = 'MoneyCalc.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\MoneyCalc\MoneyCalc.Tests\MoneyCalc.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'SheetSplitter'
        Title   = '表格拆合器'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\SheetSplitter\SheetSplitter.csproj'
        ExeName = 'SheetSplitter.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\SheetSplitter\SheetSplitter.Tests\SheetSplitter.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'TableDiff'
        Title   = '表格比对器'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\TableDiff\TableDiff.csproj'
        ExeName = 'TableDiff.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\TableDiff\TableDiff.Tests\TableDiff.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'WorkEnc'
        Title   = '上班鼓励器'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\WorkEnc\WorkEncourager.csproj'
        ExeName = 'WorkEncourager.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\WorkEnc\WorkEnc.Tests\WorkEnc.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'WorkspaceLauncher'
        Title   = '项目工作区启动台'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\WorkspaceLauncher\WorkspaceLauncher.csproj'
        ExeName = 'WorkspaceLauncher.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\WorkspaceLauncher\WorkspaceLauncher.Tests\WorkspaceLauncher.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'DocForge'
        Title   = '技术交付文档工厂'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\DocForge\DocForge.csproj'
        ExeName = 'DocForge.exe'
        ExtraExes = @(
            [pscustomobject]@{
                Project = Join-Path $script:root 'desktop\DocForge\DocForge.Cli\DocForge.Cli.csproj'
                ExeName = 'DocForge.Cli.exe'
            }
        )
        Tests   = @(
            (Join-Path $script:root 'desktop\DocForge\DocForge.Tests\DocForge.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'DuckLens'
        Title   = '本地大数据表 SQL 快查器'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\DuckLens\DuckLens.csproj'
        ExeName = 'DuckLens.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\DuckLens\DuckLens.Tests\DuckLens.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'EdgeIconFusion'
        Title   = 'Edge 图标融合'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\EdgeIconFusion\EdgeIconFusion.csproj'
        ExeName = 'EdgeIconFusion.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\EdgeIconFusion\EdgeIconFusion.Tests\EdgeIconFusion.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'AiCliConsoleTray'
        Title   = 'AI CLI 快切面板'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\AiCliConsoleTray\AiCliConsoleTray.csproj'
        ExeName = 'AiCliConsoleTray.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\AiCliConsoleTray\AiCliConsoleTray.Tests\AiCliConsoleTray.Tests.csproj')
        )
    },
    [pscustomobject]@{
        Key     = 'NetPeek'
        Title   = '.NET 反编译与差异工作台'
        Kind    = 'single'
        Project = Join-Path $script:root 'desktop\NetPeek\src\NetPeek.App\NetPeek.App.csproj'
        ExeName = 'NetPeek.exe'
        Tests   = @(
            (Join-Path $script:root 'desktop\NetPeek\tests\NetPeek.Tests\NetPeek.Tests.csproj')
        )
    }
)

function Get-ToolVersion {
    param($Def)
    $match = Select-String -Path $Def.Project -Pattern '<Version>([^<]+)</Version>'
    if ($match) { return $match.Matches[0].Groups[1].Value }
    return '0.0.0'
}

function Get-DesktopPath {
    $desktop = [Environment]::GetFolderPath('Desktop')
    if (-not $desktop -or -not (Test-Path $desktop)) { throw '找不到桌面目录。' }
    return $desktop
}

# ───────────────────────── 选择界面 ─────────────────────────

function New-ToolPickerForm {
    param([bool]$DefaultRunTests = $true)

    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    try {
        [void][System.Windows.Forms.Application]::SetHighDpiMode([System.Windows.Forms.HighDpiMode]::SystemAware)
    }
    catch { }
    [System.Windows.Forms.Application]::EnableVisualStyles()

    $fontUi    = New-Object System.Drawing.Font('Microsoft YaHei UI', 10.5)
    $fontTitle = New-Object System.Drawing.Font('Microsoft YaHei UI', 12, [System.Drawing.FontStyle]::Bold)
    $fontSmall = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)
    $fontBtn   = New-Object System.Drawing.Font('Microsoft YaHei UI', 10.5, [System.Drawing.FontStyle]::Bold)

    $form = New-Object System.Windows.Forms.Form
    $form.Text = '编译到桌面'
    $form.StartPosition = 'CenterScreen'
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.TopMost = $true
    $form.ShowInTaskbar = $true
    $form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::Dpi
    $form.ClientSize = New-Object System.Drawing.Size(440, 580)
    $form.BackColor = [System.Drawing.Color]::FromArgb(248, 250, 252)
    $form.Font = $fontUi

    $title = New-Object System.Windows.Forms.Label
    $title.Text = '选择要编译到桌面的软件'
    $title.Font = $fontTitle
    $title.ForeColor = [System.Drawing.Color]::FromArgb(30, 41, 59)
    $title.Location = New-Object System.Drawing.Point(20, 18)
    $title.AutoSize = $true
    $form.Controls.Add($title)

    $panel = New-Object System.Windows.Forms.Panel
    $panel.Location = New-Object System.Drawing.Point(20, 56)
    $panel.Size = New-Object System.Drawing.Size(400, 372)
    $panel.BackColor = [System.Drawing.Color]::White
    $panel.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
    $panel.AutoScroll = $true
    $form.Controls.Add($panel)

    $boxes = @()
    $y = 12
    foreach ($def in $toolDefs) {
        $ver = Get-ToolVersion $def
        $suffix = if ($def.Kind -eq 'installer') { '（安装包）' } else { '' }
        $cb = New-Object System.Windows.Forms.CheckBox
        $cb.Text = '{0} · {1} v{2}{3}' -f $def.Key, $def.Title, $ver, $suffix
        $cb.AutoSize = $true
        $cb.Location = New-Object System.Drawing.Point(14, $y)
        $cb.ForeColor = [System.Drawing.Color]::FromArgb(30, 41, 59)
        $cb.BackColor = [System.Drawing.Color]::White
        $cb.Tag = $def
        $panel.Controls.Add($cb)
        $boxes += $cb
        $y += 36
    }

    $runTestsBox = New-Object System.Windows.Forms.CheckBox
    $runTestsBox.Text = '编译前先跑单元测试'
    $runTestsBox.AutoSize = $true
    $runTestsBox.Location = New-Object System.Drawing.Point(22, 444)
    $runTestsBox.ForeColor = [System.Drawing.Color]::FromArgb(30, 41, 59)
    $runTestsBox.Checked = $DefaultRunTests
    $form.Controls.Add($runTestsBox)

    $hint = New-Object System.Windows.Forms.Label
    $hint.Text = 'MdViewer 产出安装包；其余产出单文件 exe，编译完成后都会复制到桌面。'
    $hint.Font = $fontSmall
    $hint.ForeColor = [System.Drawing.Color]::FromArgb(100, 116, 139)
    $hint.Location = New-Object System.Drawing.Point(22, 478)
    $hint.AutoSize = $true
    $form.Controls.Add($hint)

    $okBtn = New-Object System.Windows.Forms.Button
    $okBtn.Text = '编译到桌面'
    $okBtn.Font = $fontBtn
    $okBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $okBtn.FlatAppearance.BorderSize = 0
    $okBtn.FlatAppearance.MouseOverBackColor = [System.Drawing.Color]::FromArgb(29, 78, 216)
    $okBtn.BackColor = [System.Drawing.Color]::FromArgb(37, 99, 235)
    $okBtn.ForeColor = [System.Drawing.Color]::White
    $okBtn.Cursor = [System.Windows.Forms.Cursors]::Hand
    $okBtn.Location = New-Object System.Drawing.Point(192, 520)
    $okBtn.Size = New-Object System.Drawing.Size(128, 38)
    $okBtn.Add_Click({
        $f = $this.FindForm()
        $checked = @($f.Tag['ToolBoxes'] | Where-Object { $_.Checked })
        if ($checked.Count -eq 0) {
            [void][System.Windows.Forms.MessageBox]::Show(
                $f, '请先勾选至少一个软件。', '编译到桌面',
                [System.Windows.Forms.MessageBoxButtons]::OK,
                [System.Windows.Forms.MessageBoxIcon]::Information)
            return
        }
        $f.DialogResult = [System.Windows.Forms.DialogResult]::OK
    })
    $form.Controls.Add($okBtn)

    $cancelBtn = New-Object System.Windows.Forms.Button
    $cancelBtn.Text = '取消'
    $cancelBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $cancelBtn.FlatAppearance.BorderSize = 0
    $cancelBtn.FlatAppearance.MouseOverBackColor = [System.Drawing.Color]::FromArgb(203, 213, 225)
    $cancelBtn.BackColor = [System.Drawing.Color]::FromArgb(226, 232, 240)
    $cancelBtn.ForeColor = [System.Drawing.Color]::FromArgb(30, 41, 59)
    $cancelBtn.Cursor = [System.Windows.Forms.Cursors]::Hand
    $cancelBtn.Location = New-Object System.Drawing.Point(328, 520)
    $cancelBtn.Size = New-Object System.Drawing.Size(92, 38)
    $cancelBtn.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $form.Controls.Add($cancelBtn)

    $form.AcceptButton = $okBtn
    $form.CancelButton = $cancelBtn
    $form.Tag = @{ ToolBoxes = $boxes; RunTestsBox = $runTestsBox }

    return $form
}

function Show-ToolPicker {
    param([bool]$DefaultRunTests = $true)

    $form = New-ToolPickerForm -DefaultRunTests $DefaultRunTests
    try {
        $result = $form.ShowDialog()
        if ($result -ne [System.Windows.Forms.DialogResult]::OK) { return $null }
        $selected = @($form.Tag['ToolBoxes'] | Where-Object { $_.Checked } | ForEach-Object { $_.Tag })
        return [pscustomobject]@{
            Tools    = $selected
            RunTests = [bool]$form.Tag['RunTestsBox'].Checked
        }
    }
    finally {
        $form.Dispose()
    }
}

function Show-ToolPickerConsole {
    param([bool]$DefaultRunTests = $true)

    Write-Host ''
    Write-Host '选择要编译到桌面的软件：' -ForegroundColor Cyan
    for ($i = 0; $i -lt $toolDefs.Count; $i++) {
        $def = $toolDefs[$i]
        $ver = Get-ToolVersion $def
        Write-Host ('  [{0}] {1} · {2} v{3}' -f ($i + 1), $def.Key, $def.Title, $ver)
    }
    Write-Host '  [a] 全部' -ForegroundColor Gray
    $answer = Read-Host '输入编号（多个用逗号分隔）'
    if ([string]::IsNullOrWhiteSpace($answer)) { return $null }

    $selected = @()
    foreach ($piece in ($answer -split '[,，\s]+' | Where-Object { $_ })) {
        if ($piece -match '^(a|all)$') {
            return [pscustomobject]@{ Tools = @($toolDefs); RunTests = $DefaultRunTests }
        }
        $n = 0
        if (-not [int]::TryParse($piece, [ref]$n) -or $n -lt 1 -or $n -gt $toolDefs.Count) {
            Write-Host "  无效编号：$piece" -ForegroundColor Yellow
            return $null
        }
        $def = $toolDefs[$n - 1]
        if ($selected -notcontains $def) { $selected += $def }
    }
    if ($selected.Count -eq 0) { return $null }
    return [pscustomobject]@{ Tools = $selected; RunTests = $DefaultRunTests }
}

function Resolve-SelectedTools {
    param([string[]]$Names)

    $selected = @()
    foreach ($raw in $Names) {
        foreach ($part in ($raw -split '[,，\s]+' | Where-Object { $_ })) {
            if ($part -ieq 'all' -or $part -eq '全部') {
                foreach ($def in $toolDefs) {
                    if ($selected -notcontains $def) { $selected += $def }
                }
                continue
            }
            $match = $toolDefs | Where-Object {
                $_.Key -ieq $part -or $_.ExeName -ieq $part -or $_.Title -eq $part
            } | Select-Object -First 1
            if (-not $match) {
                $valid = ($toolDefs | ForEach-Object { $_.Key }) -join '、'
                throw "未知工具：$part（可选：$valid、all）"
            }
            if ($selected -notcontains $match) { $selected += $match }
        }
    }
    return $selected
}

# ───────────────────────── 测试与编译 ─────────────────────────

function Invoke-ToolTests {
    param($Def)

    foreach ($testProj in $Def.Tests) {
        if (-not (Test-Path $testProj)) { throw "找不到测试项目：$testProj" }
        $name = [System.IO.Path]::GetFileNameWithoutExtension($testProj)
        Write-Host "  · 运行测试 $name …" -ForegroundColor Gray
        $log = & dotnet test $testProj --nologo 2>&1
        if ($LASTEXITCODE -ne 0) {
            $log | Select-Object -Last 30 | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
            throw "测试未通过：$name"
        }
        $summary = $log | Where-Object { "$_" -match '^(Passed|Failed)!' } | Select-Object -Last 1
        if ($summary) { Write-Host "    $summary" -ForegroundColor DarkGray }
    }
    Write-Host '  [OK] 测试全部通过' -ForegroundColor Green
}

function Invoke-InstallerBuild {
    param($Def)

    $setupScript = Join-Path $script:root 'desktop\MdViewer\installer\build-setup.ps1'
    if (-not (Test-Path $setupScript)) { throw "找不到打包脚本：$setupScript" }
    Write-Host '  · 构建安装包（Inno Setup）…' -ForegroundColor Gray
    & $setupScript
}

function Publish-SingleFile {
    param([string]$Project, [string]$ExeName)

    $version = (Select-String -Path $Project -Pattern '<Version>([^<]+)</Version>').Matches[0].Groups[1].Value
    $desktopDir = Get-DesktopPath
    $stage = Join-Path $env:TEMP ('wadetoolbox-pub-{0}-{1}' -f ([System.IO.Path]::GetFileNameWithoutExtension($ExeName)), (Get-Date -Format 'HHmmssfff'))
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }

    try {
        Write-Host "  · dotnet publish $ExeName（单文件、自带运行时，第一次会慢一些）…" -ForegroundColor Gray
        $pubArgs = @(
            'publish', $Project, '-c', 'Release', '-r', 'win-x64',
            '--self-contained', 'true',
            '-p:PublishSingleFile=true',
            '-p:IncludeNativeLibrariesForSelfExtract=true',
            '-p:DebugType=none',
            '-p:SatelliteResourceLanguages=zh-Hans',
            '-p:AllowedReferenceRelatedFileExtensions=.pdb',
            '--nologo', '-v', 'q',
            '-o', $stage
        )
        $log = & dotnet @pubArgs 2>&1
        if ($LASTEXITCODE -ne 0) {
            $log | Select-Object -Last 30 | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
            throw "dotnet publish 失败（退出码 $LASTEXITCODE）"
        }

        $exe = Join-Path $stage $ExeName
        if (-not (Test-Path $exe)) { throw "编译完成但没找到 $exe" }

        $baseName = [System.IO.Path]::GetFileNameWithoutExtension($ExeName)
        $target = Join-Path $desktopDir "$baseName-$version.exe"
        try {
            Copy-Item $exe $target -Force
        }
        catch {
            throw "复制到桌面失败（目标可能正在运行，请先关闭后重试）：$target"
        }
        $sizeMb = [math]::Round((Get-Item $target).Length / 1MB, 1)
        Write-Host "  [OK] 已复制到桌面：$target（$sizeMb MB）" -ForegroundColor Green
    }
    finally {
        if (Test-Path $stage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Invoke-SingleBuild {
    param($Def)

    Publish-SingleFile -Project $Def.Project -ExeName $Def.ExeName
    if ($Def.PSObject.Properties.Name -contains 'ExtraExes' -and $Def.ExtraExes) {
        foreach ($extra in $Def.ExtraExes) {
            Publish-SingleFile -Project $extra.Project -ExeName $extra.ExeName
        }
    }
}

# ───────────────────────── 主流程 ─────────────────────────

function Invoke-Main {
    param(
        [string[]]$ToolName,
        [bool]$SkipTestsFlag
    )

    if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
        throw '未找到 dotnet，请先安装 .NET 10 SDK。'
    }

    $desktopDir = Get-DesktopPath
    $runTests = -not $SkipTestsFlag
    $selected = @()

    if ($ToolName -and $ToolName.Count -gt 0) {
        $selected = @(Resolve-SelectedTools -Names $ToolName)
    }
    else {
        try {
            $picked = Show-ToolPicker -DefaultRunTests $runTests
        }
        catch {
            Write-Host "选择窗口不可用（$($_.Exception.Message)），改用命令行选择。" -ForegroundColor Yellow
            $picked = Show-ToolPickerConsole -DefaultRunTests $runTests
        }
        if (-not $picked) {
            Write-Host '已取消。' -ForegroundColor DarkGray
            return
        }
        $selected = @($picked.Tools)
        $runTests = [bool]$picked.RunTests
    }

    if ($selected.Count -eq 0) { return }

    Write-Host ''
    Write-Host '== 编译到桌面 ==' -ForegroundColor Cyan

    $done = @()
    $failed = @()

    foreach ($def in $selected) {
        $ver = Get-ToolVersion $def
        Write-Host ''
        Write-Host "▶ $($def.Key) · $($def.Title) v$ver" -ForegroundColor Cyan
        try {
            if ($runTests) { Invoke-ToolTests $def }
            if ($def.Kind -eq 'installer') { Invoke-InstallerBuild $def }
            else { Invoke-SingleBuild $def }
            $done += $def
        }
        catch {
            Write-Host "  [失败] $($_.Exception.Message)" -ForegroundColor Red
            $failed += $def
        }
    }

    Write-Host ''
    if ($done.Count -gt 0) {
        Write-Host "已编译到桌面（$desktopDir）：" -ForegroundColor Green
        foreach ($def in $done) {
            $ver = Get-ToolVersion $def
            if ($def.Kind -eq 'installer') {
                Write-Host "  · MdViewer-Setup-$ver.exe" -ForegroundColor Green
            }
            else {
                $baseName = [System.IO.Path]::GetFileNameWithoutExtension($def.ExeName)
                Write-Host "  · $baseName-$ver.exe" -ForegroundColor Green
                if ($def.PSObject.Properties.Name -contains 'ExtraExes' -and $def.ExtraExes) {
                    foreach ($extra in $def.ExtraExes) {
                        $extraBase = [System.IO.Path]::GetFileNameWithoutExtension($extra.ExeName)
                        Write-Host "  · $extraBase-$ver.exe" -ForegroundColor Green
                    }
                }
            }
        }
    }
    if ($failed.Count -gt 0) {
        Write-Host ("失败：" + (($failed | ForEach-Object { $_.Key }) -join '、')) -ForegroundColor Red
        exit 1
    }
    Write-Host ''
}

if ($MyInvocation.InvocationName -ne '.') {
    Invoke-Main -ToolName $Tool -SkipTestsFlag ([bool]$SkipTests)
}
