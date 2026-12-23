# 回廊 Colonnade 安装脚本（Windows PowerShell）
# 只做三件事：查 Python、创建一个 colon.cmd 包装、跑一次体检。不改系统配置。
$ErrorActionPreference = "Stop"
$Dir = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "== 回廊 Colonnade 安装 =="
$py = $null
foreach ($c in @("python", "python3", "py")) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if ($cmd) { $py = $c; break }
}
if (-not $py) {
    Write-Host "✗ 没找到 Python。请先安装 Python 3.8+：https://www.python.org/downloads/ （勾选 Add to PATH）"
    exit 1
}
& $py -c "import sys; raise SystemExit(0 if sys.version_info >= (3,8) else 1)"
if ($LASTEXITCODE -ne 0) { Write-Host "✗ Python 版本低于 3.8，请升级后重试"; exit 1 }
Write-Host ("✓ Python " + (& $py -V))

$bin = Join-Path $HOME ".local\bin"
New-Item -ItemType Directory -Force -Path $bin | Out-Null
$wrapper = Join-Path $bin "colon.cmd"
@"
@echo off
set PYTHONPATH=$Dir;%PYTHONPATH%
$py -m colonnade.cli %*
"@ | Set-Content -Encoding ASCII $wrapper
Write-Host "✓ 已创建命令：$wrapper"

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath -notlike "*$bin*") {
    [Environment]::SetEnvironmentVariable("Path", "$userPath;$bin", "User")
    Write-Host "！已把 $bin 加入用户 PATH，请重开终端生效"
}

Write-Host ""
Write-Host "== 体检 =="
$env:PYTHONPATH = $Dir
& $py -m colonnade.cli doctor

Write-Host ""
Write-Host "下一步："
Write-Host "  cd `"$Dir`""
Write-Host "  .\bin\colon.cmd init --project <房间key> --name `"<房间名>`" --agent <本机agent名>"
Write-Host "  打开 http://127.0.0.1:8787"