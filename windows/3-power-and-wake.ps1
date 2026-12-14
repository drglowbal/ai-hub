# Step 3 on the Windows GPU PC. Run in PowerShell **as Administrator**.
# Wake-on-LAN, sleep after idle, and a GPU power cap that re-applies at every boot and wake.
#
#   .\3-power-and-wake.ps1                  (leaves the card's power limit alone)
#   .\3-power-and-wake.ps1 -CapWatts 420    (also keeps the card at 420 W, for less heat and noise)
#
# Also needed in the BIOS (ASUS names; others are similar):
#   Advanced > APM Configuration: ErP Ready = Disabled, Power On By PCI-E = Enabled
param(
  [int] $CapWatts = 0,
  [int] $SleepMinutes = 30
)
$ErrorActionPreference = 'Continue'

Write-Host "1. Wake-on-LAN on the wired network adapter"
$nic = Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.MediaType -eq '802.3' } | Select-Object -First 1
Set-NetAdapterPowerManagement -Name $nic.Name -WakeOnMagicPacket Enabled -ErrorAction SilentlyContinue
Get-NetAdapterAdvancedProperty -Name $nic.Name | Where-Object DisplayName -match 'Magic Packet|Shutdown Wake|WOL' |
  ForEach-Object { Set-NetAdapterAdvancedProperty -Name $nic.Name -DisplayName $_.DisplayName -DisplayValue 'Enabled' -ErrorAction SilentlyContinue }
powercfg /deviceenablewake "$($nic.InterfaceDescription)"

Write-Host "2. Power: Fast Startup and hibernate off, sleep after $SleepMinutes idle minutes"
powercfg /h off
powercfg /change standby-timeout-ac $SleepMinutes
powercfg /change monitor-timeout-ac 10

if ($CapWatts -gt 0) {
Write-Host "3. GPU power cap $CapWatts W at every startup and every wake"
$cap = New-ScheduledTaskAction -Execute 'C:\Windows\System32\nvidia-smi.exe' -Argument "-pl $CapWatts"
$boot = New-ScheduledTaskTrigger -AtStartup
$cls = Get-CimClass -ClassName MSFT_TaskEventTrigger -Namespace Root/Microsoft/Windows/TaskScheduler
$wake = $cls | New-CimInstance -ClientOnly
$wake.Enabled = $true
$wake.Subscription = '<QueryList><Query Id="0" Path="System"><Select Path="System">*[System[Provider[@Name=''Microsoft-Windows-Power-Troubleshooter''] and EventID=1]]</Select></Query></QueryList>'
Register-ScheduledTask -TaskName "GPU Power Cap" -Action $cap -Trigger @($boot, $wake) -User SYSTEM -RunLevel Highest -Force | Out-Null
& nvidia-smi -pl $CapWatts
} else { Write-Host "3. GPU power limit: left as it is (no -CapWatts given)" }

Write-Host "`nNetwork adapter for config.json: $($nic.Name)  MAC $($nic.MacAddress)"
