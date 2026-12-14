#!/bin/sh
# One-time setup on a Linux machine with an NVIDIA card (Ubuntu or Debian). Run it on that machine:
#
#   sudo sh linux/setup-gpu-box.sh ADDRESS_OF_THE_MAC "ssh-ed25519 AAAA... its-public-key"
#   e.g.  sudo sh linux/setup-gpu-box.sh 192.168.1.20 "ssh-ed25519 AAAA... mac-hub"
#
# It lets ONLY that Mac in: installs the SSH server if needed, trusts the Mac's key (from the Mac's
# address only), turns password sign-in off, and sets the firewall (ufw) so that only the Mac reaches
# SSH (22) and the AI service (11434). The control app on the Mac prints this command with the right
# values filled in, and checks the result afterwards.
#
# EXPERIMENTAL: written from the Windows scripts that are in daily use; not yet tried on many machines.
# Read it before you run it. Undo: remove the line from ~/.ssh/authorized_keys, delete
# /etc/ssh/sshd_config.d/10-keys-only.conf, and `ufw delete` the two rules.
set -eu

MAC_IP="${1:-}"
PUBKEY="${2:-}"
[ "$(id -u)" -eq 0 ] || { echo "Run this with sudo."; exit 1; }
echo "$MAC_IP" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' || { echo "First argument: the Mac's address, like 192.168.1.20"; exit 1; }
echo "$PUBKEY" | grep -Eq '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-[a-z0-9-]+) [A-Za-z0-9+/=]+( [A-Za-z0-9@._+-]+)?$' || { echo "Second argument: the Mac's public key, in quotes"; exit 1; }
WHO="${SUDO_USER:-}"
[ -n "$WHO" ] && [ "$WHO" != root ] || { echo "Run it with sudo from your own user (not as root itself): the Mac will sign in as that user."; exit 1; }
HOME_DIR=$(getent passwd "$WHO" | cut -d: -f6)

echo "1. SSH server"
command -v sshd >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq openssh-server; }

echo "2. Trusting only the Mac's key, only from the Mac's address"
install -d -m 700 -o "$WHO" -g "$WHO" "$HOME_DIR/.ssh"
AUTH="$HOME_DIR/.ssh/authorized_keys"
touch "$AUTH"
grep -qF "$PUBKEY" "$AUTH" || printf 'from="%s" %s\n' "$MAC_IP" "$PUBKEY" >> "$AUTH"
chown "$WHO:$WHO" "$AUTH"; chmod 600 "$AUTH"

echo "3. Turning off password sign-in"
install -d /etc/ssh/sshd_config.d
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' > /etc/ssh/sshd_config.d/10-keys-only.conf
sshd -t
systemctl restart ssh 2>/dev/null || systemctl restart sshd

echo "4. Firewall: SSH and the AI service only from the Mac"
command -v ufw >/dev/null 2>&1 || apt-get install -y -qq ufw
ufw allow from "$MAC_IP" to any port 22 proto tcp
ufw allow from "$MAC_IP" to any port 11434 proto tcp
ufw default deny incoming
ufw --force enable
ufw status

echo
echo "Done. For the Mac:"
echo "  user name: $WHO"
ip -o -4 addr show scope global | awk '{print "  address: " $4 "  (" $2 ")"}'
ip -o link show | awk '/link\/ether/ {print "  network card: " $2 " " $(NF-2)}'
command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | sed 's/^/  graphics card: /' \
  || echo "  NOTE: nvidia-smi was not found. Install the NVIDIA driver before using the card."
echo "The AI service (Ollama) is installed separately: https://ollama.com/download/linux"
echo "Then let it listen on the network (the firewall above keeps everyone but the Mac out):"
echo "  sudo systemctl edit ollama   ->   [Service]  Environment=OLLAMA_HOST=0.0.0.0:11434"
