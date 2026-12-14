# The whole PC side in one command. Run in PowerShell **as Administrator**, in this folder:
#
#   .\setup.ps1 -MacIP 192.168.1.20 -PublicKey "ssh-ed25519 AAAA... gpu-machine"
#
# The control app on the Mac ("Connect a GPU machine") prints this line with the right values filled in,
# and checks the result afterwards. It runs the three numbered scripts in this folder, in order:
#   1-enable-ssh.ps1      SSH server that trusts only the Mac's key, only from the Mac's address
#   2-setup-ollama.ps1    the AI service (Ollama), reachable only from the Mac
#   3-power-and-wake.ps1  wake-on-LAN, sleep when idle, and (only if you give -CapWatts) a GPU power limit
# Read them first if you like: they are short. Nothing is downloaded except Windows' own SSH server and Ollama.
param(
  [Parameter(Mandatory)] [string] $MacIP,
  [Parameter(Mandatory)] [string] $PublicKey,
  [int] $CapWatts = 0,          # 0 = leave the card's power limit alone
  [int] $SleepMinutes = 30,
  [string[]] $Models = @(),     # AI models to download now, e.g. -Models qwen3.8:27b (they are large; you can do it later)
  [switch] $SkipOllama
)
$ErrorActionPreference = 'Stop'
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Open PowerShell as Administrator and run this again.' }
if ($MacIP -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { throw 'MacIP must be the Mac''s address on your network, like 192.168.1.20' }
if ($PublicKey -notmatch '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-\S+) [A-Za-z0-9+/=]+( \S+)?$') { throw 'PublicKey must be the Mac''s public key (one line, in quotes)' }
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "`n===== SSH for the Mac only =====" -ForegroundColor Cyan
& "$here\1-enable-ssh.ps1" -MacIP $MacIP -PublicKey $PublicKey
if (-not $SkipOllama) {
  Write-Host "`n===== The AI service, for the Mac only =====" -ForegroundColor Cyan
  & "$here\2-setup-ollama.ps1" -MacIP $MacIP -Models $Models
}
Write-Host "`n===== Wake, sleep and power =====" -ForegroundColor Cyan
& "$here\3-power-and-wake.ps1" -CapWatts $CapWatts -SleepMinutes $SleepMinutes

Write-Host "`nDone. Go back to the control app on the Mac and press 'Test the connection'." -ForegroundColor Green
Write-Host "User name for the Mac: $env:USERNAME"
