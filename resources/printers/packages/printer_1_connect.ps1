# NetOps Studio 一键直连配置包 — 打印机-22
# 请以管理员身份运行 PowerShell；脚本自动创建 TCP/IP 端口、安装驱动并设为默认打印机
$ErrorActionPreference = 'Stop'
$portName = 'IP_192_0_2_10'
$printerName = '打印机-22'
$driverName = 'HP Universal'
Invoke-WebRequest -Uri "http://testserver/api/v1/printers/drivers/1/download" -OutFile "$env:TEMP\hp.zip"
Expand-Archive -Path "$env:TEMP\hp.zip" -DestinationPath "$env:TEMP\printer-driver-1" -Force
Add-PrinterDriver -Name "HP Universal" -InfPath "$env:TEMP\printer-driver-1\driver.inf" -ErrorAction SilentlyContinue

if (-not (Get-PrinterPort -Name $portName -ErrorAction SilentlyContinue)) {
    Add-PrinterPort -Name $portName -PrinterHostAddress '192.0.2.10'
}
if (-not (Get-PrinterDriver -Name $driverName -ErrorAction SilentlyContinue)) {
    Add-PrinterDriver -Name $driverName
}
if (-not (Get-Printer -Name $printerName -ErrorAction SilentlyContinue)) {
    Add-Printer -Name $printerName -DriverName $driverName -PortName $portName
}
RUNDLL32.EXE PRINTUI.DLL,PrintUIEntry /y /n "$printerName"
Write-Host "已配置并设为默认打印机：$printerName"
