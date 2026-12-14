# Step 1 on the Windows GPU PC. Run in PowerShell **as Administrator**.
# Lets ONLY the Mac (its LAN address) log in, with its SSH key. Password logins are turned off.
#
#   .\1-enable-ssh.ps1 -MacIP 192.168.1.20 -PublicKey "ssh-ed25519 AAAA... mac-hub"
#
# Create the key on the Mac first:  ssh-keygen -t ed25519 -N "" -f ~/.ssh/gpu_pc -C mac-hub
param(
  [Parameter(Mandatory)] [string] $MacIP,
  [Parameter(Mandatory)] [string] $PublicKey
)
$ErrorActionPreference = 'Stop'

Write-Host "1. Installing OpenSSH Server"
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0 | Out-Null
Set-Service sshd -StartupType Automatic
Start-Service sshd

Write-Host "2. Trusting only the Mac's key, only from the Mac's address"
$auth = 'C:\ProgramData\ssh\administrators_authorized_keys'
Set-Content -Path $auth -Value "from=`"$MacIP`" $PublicKey" -Encoding ascii
icacls $auth /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F" | Out-Null

Write-Host "3. Turning off password and keyboard-interactive logins"
$cfg = 'C:\ProgramData\ssh\sshd_config'
$c = (Get-Content $cfg) -replace '^#?\s*PasswordAuthentication\s+\w+', 'PasswordAuthentication no' |
  Where-Object { $_ -notmatch '^\s*#?\s*KbdInteractiveAuthentication' }
Set-Content $cfg (@('KbdInteractiveAuthentication no') + $c) -Encoding ascii

Write-Host "4. Firewall: SSH only from the Mac"
Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue |
  Set-NetFirewallRule -RemoteAddress $MacIP -Profile Any
if (-not (Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue)) {
  New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (Mac only)' -Direction Inbound `
    -Protocol TCP -LocalPort 22 -RemoteAddress $MacIP -Action Allow -Profile Any | Out-Null
}

Write-Host "5. PowerShell as the SSH shell"
New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell `
  -Value 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' -PropertyType String -Force | Out-Null
Restart-Service sshd

Write-Host "`nDone. Note these for config.json on the Mac:"
"  SSH user: $env:USERNAME"
Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | Format-Table Name, MacAddress, LinkSpeed -AutoSize | Out-String
Get-NetIPAddress -AddressFamily IPv4 | Where-Object PrefixOrigin -eq 'Dhcp' | Format-Table InterfaceAlias, IPAddress -AutoSize | Out-String
powercfg /a
