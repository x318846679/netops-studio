<#
.SYNOPSIS
  NetOps Studio 一键验证：后端全量测试 + 前端类型检查/单测/生产构建。
.EXAMPLE
  powershell -File scripts/verify.ps1
#>
param(
  [switch]$SkipBackend,
  [switch]$SkipFrontend
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'

function Invoke-Step {
  param(
    [string]$Name,
    [string]$Dir,
    [string]$Exe,
    [string[]]$Arguments
  )
  Write-Host "`n== $Name ==" -ForegroundColor Cyan
  Push-Location $Dir
  try {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
      throw "$Name 失败（退出码 $LASTEXITCODE）"
    }
  }
  finally {
    Pop-Location
  }
}

if (-not $SkipBackend) {
  $python = Join-Path $backend '.venv\Scripts\python.exe'
  if (-not (Test-Path $python)) {
    throw "未找到后端虚拟环境： $python`n请先执行： python -m venv backend/.venv 并安装 backend/requirements.txt"
  }
  Invoke-Step '后端全量 pytest' $backend $python @('-m', 'pytest', '-q', '--tb=short', '-p', 'no:logging')
}

if (-not $SkipFrontend) {
  $nodeModules = Join-Path $frontend 'node_modules'
  if (-not (Test-Path $nodeModules)) {
    throw "未找到前端依赖： $nodeModules`n请先执行： cd frontend; npm ci"
  }
  Invoke-Step '前端 TypeScript 类型检查' $frontend 'npx' @('tsc', '-b', '--pretty', 'false')
  Invoke-Step '前端单元测试' $frontend 'npm' @('test')
  $env:GOMAXPROCS = '2'
  $env:NODE_OPTIONS = '--max-old-space-size=2048'
  Invoke-Step '前端生产构建' $frontend 'npm' @('run', 'build')
}

Write-Host "`n全部验证通过。" -ForegroundColor Green
