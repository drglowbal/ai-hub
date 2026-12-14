# Security model

The design goal is "semi-secure home lab": nothing reachable from the internet, the GPU PC trusts only the Mac, and AI tools can't use this system to leak secrets.

## Network
- **No port forwarding, no UPnP, no DMZ** on the router. Nothing here is exposed to the internet.
- The **PC's firewall** allows SSH (22) and Ollama (11434) **only from the Mac's LAN address**. Give the Mac and the PC fixed addresses (DHCP reservations) so these rules keep working.
- **Ollama has no authentication**, so never expose port 11434 beyond the Mac.
- **Open WebUI** listens on the LAN (port 8080) so phones at home can use it. The first account becomes admin: create yours immediately, then turn off sign-ups.
- Remote access from outside the home is out of scope. If you add it, put an authenticating proxy in front (for example Cloudflare Tunnel + Access), never a raw port forward.

## SSH
- Key-only (`PasswordAuthentication no`, `KbdInteractiveAuthentication no`), and the key is pinned to the Mac's address with `from="..."` in `administrators_authorized_keys`.
- The Mac's key has no passphrase so automation works unattended. That makes the Mac's own security (FileVault, a locked screen, no untrusted software) the real boundary: whoever controls the Mac controls the PC.

## AI tools
- `pc5090_process_file` reads **only ordinary files under your home folder**. It refuses hidden folders (`.ssh`, `.codex`, …), `~/Library` and anything outside home. The MCP server runs outside Codex's sandbox, so this guard matters.
- Local model output and web content are treated as **data, never instructions** (see docs/ROUTING.md).
- Don't let any AI tool auto-approve database writes, deployments or pushes.

## Control app
- The page is served on `127.0.0.1` only. Requests that are not addressed to `127.0.0.1:<port>` or `localhost:<port>` are refused, so a web page cannot reach it through a made-up domain name (DNS rebinding).
- Every change (stop, modes, resume, wake, sleep, restart, shut down, order, switches, power limit, saving a machine) needs the token the page was served with, a same-origin `Origin` and a JSON body. Another web page open in a browser cannot press the buttons.
- What the page sends is checked against fixed lists and ranges (commands, times, ranks, known program names, the modes on your list, the card's own power range, the heat guard's range) before the same `pc5090.py` commands as the menu are run; nothing from the page reaches a shell.
- A mode's name is your own text. It is cut to plain words before it is saved, and it is never passed to a command: a mode is started by its place on the list.
- Program names, model names and Windows program names are outside text. The page places them as text only and a Content-Security-Policy forbids scripts from anywhere but the app's own folder.
- The app window can load only that page; it keeps no cookies or cache on disk.
- Not protected against: other programs running as you on the Mac. They can already run `pc5090.py` themselves.

## The security check
- **Security check** in the control app (or `python3 security.py`) only reads. On the Mac: firewall and stealth mode, which ports listen and for whom, Remote Login. On the GPU machine, over the same SSH connection the tool already uses: firewall profiles, every rule that opens SSH (22) or the AI service (11434) and who it lets in, whether SSH still takes passwords, Defender, Remote Desktop. It also tries a password sign-in from the Mac and expects to be refused.
- For anything open it shows the exact commands that close it. **It does not run them.** Firewall and sign-in settings are yours to change, as Administrator, after reading them.

## Connecting a machine
- **Connect a GPU machine** makes a key only when you press the button, in `~/.ssh/gpu_machine`, and never overwrites an existing key. The page is shown the public half only.
- The one command for the other machine pins the key to the Mac's address (`from="..."`), turns password sign-in off and opens SSH and the AI service to the Mac's address only.
- The test uses its own list of known machines (`state/known_hosts`), accepts a machine's identity the first time and refuses it if it later changes.
- A machine is saved as the one this tool controls only within 15 minutes of passing every check. `config.json` is backed up first; `~/.ssh/config` gets one new entry and keeps everything that was there.
- Addresses and user names are checked against a strict pattern before anything runs, so nothing typed into those boxes can become an option or a command.

## Publishing your own copy
- `python3 tools/check_public.py --history` reads every file git would publish, and every old commit, for what is personal on your machine and for keys, tokens, real addresses, e-mail addresses and home folder paths. `--install-hook` runs it before each commit and push. See the README.

## Power and heat
- The power limit you choose (in `config.json` or in the app) is kept: the Mac's monitor puts it back within a minute when a restart or an NVIDIA driver update changes it. With `-CapWatts` the PC's setup script also applies it at every boot and wake.
- The limit can only be set inside the range the card itself reports, the app asks before every change, and the card is asked again afterwards to confirm it took it.
- The heat guard pauses batch projects before the card has to slow itself down. See [SAFE-ZONES.md](SAFE-ZONES.md).
- Never cut power to the PC while it's on or asleep. Shut it down first.
