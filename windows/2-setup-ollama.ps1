# Step 2 on the Windows GPU PC. Run in PowerShell **as Administrator**.
# Installs Ollama as a background service that starts at boot (no sign-in needed),
# reachable ONLY from the Mac, and downloads the models.
#
#   .\2-setup-ollama.ps1 -MacIP 192.168.1.20
param(
  [Parameter(Mandatory)] [string] $MacIP,
  [string[]] $Models = @()   # e.g. -Models qwen3.8:27b,bge-m3 ; they are large, and you can pull them later
)
$ErrorActionPreference = 'Stop'

Write-Host "1. Installing Ollama"
if (-not (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe")) {
  winget install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements
}
# The tray app would fight the service for port 11434: stop it and remove its auto-start.
Get-ChildItem "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup" -Filter 'Ollama*' -ErrorAction SilentlyContinue | Remove-Item -Force
Get-Process 'ollama app', 'ollama' -ErrorAction SilentlyContinue | Stop-Process -Force
New-Item -ItemType Directory -Force C:\ollama\models | Out-Null
Copy-Item "$env:LOCALAPPDATA\Programs\Ollama" 'C:\ollama\bin' -Recurse -Force

Write-Host "2. Settings: listen on the network, models in C:\ollama\models, unload after 10 idle minutes"
[Environment]::SetEnvironmentVariable('OLLAMA_HOST', '0.0.0.0:11434', 'Machine')
[Environment]::SetEnvironmentVariable('OLLAMA_MODELS', 'C:\ollama\models', 'Machine')
[Environment]::SetEnvironmentVariable('OLLAMA_KEEP_ALIVE', '10m', 'Machine')

Write-Host "3. Background service (scheduled task as SYSTEM, at startup)"
$a = New-ScheduledTaskAction -Execute 'C:\ollama\bin\ollama.exe' -Argument 'serve'
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1) `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'Ollama Server' -Action $a -Trigger (New-ScheduledTaskTrigger -AtStartup) `
  -Settings $s -User SYSTEM -RunLevel Highest -Force | Out-Null
Start-ScheduledTask 'Ollama Server'

Write-Host "4. Firewall: Ollama only from the Mac"
Remove-NetFirewallRule -Name 'Ollama-In-Mac' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'Ollama-In-Mac' -DisplayName 'Ollama (Mac only)' -Direction Inbound `
  -Protocol TCP -LocalPort 11434 -RemoteAddress $MacIP -Action Allow -Profile Any | Out-Null

Write-Host "5. Downloading models (this can take a while)"
Start-Sleep 5
foreach ($m in $Models) { & C:\ollama\bin\ollama.exe pull $m }
& C:\ollama\bin\ollama.exe list
