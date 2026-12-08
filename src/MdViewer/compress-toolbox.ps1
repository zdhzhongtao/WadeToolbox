#Requires -Version 7.0
<#
.SYNOPSIS
    把 Assets/toolbox.html 压成 Assets/toolbox.html.gz（exe 内嵌用）。

.DESCRIPTION
    Web 工具箱仍保留 toolbox.html 作为可编辑源文件；构建只嵌 gzip 版，
    exe 里因此从 3.6MB 降到约 1.0MB。改完 web 产物后跑一次本脚本。
#>
$ErrorActionPreference = 'Stop'
$src = Join-Path $PSScriptRoot 'Assets\toolbox.html'
$dst = "$src.gz"
if (-not (Test-Path $src)) { throw "找不到 $src" }

$in = [IO.File]::OpenRead($src)
try {
    $out = [IO.File]::Create($dst)
    try {
        $gz = New-Object IO.Compression.GZipStream($out, [IO.Compression.CompressionLevel]::Optimal)
        try { $in.CopyTo($gz) } finally { $gz.Dispose() }
    } finally { $out.Dispose() }
} finally { $in.Dispose() }

$before = [math]::Round((Get-Item $src).Length / 1MB, 2)
$after = [math]::Round((Get-Item $dst).Length / 1MB, 2)
Write-Host "toolbox.html $before MB -> toolbox.html.gz $after MB" -ForegroundColor Green
