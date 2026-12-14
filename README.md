# ai-hub: a small always-on Mac that runs your GPU PC for local AI

Your best graphics card sits in a PC that is asleep, or busy with a game, most of the day. ai-hub lets a
low-power Mac be its front door: it wakes the PC when someone needs it, decides who goes first, watches the
card against its maker's own limits, and lets it sleep again. Nothing is open to the internet, and only that
one Mac may talk to the PC.

![The control app: a drawn graphics card that turns and glows with the temperature, live readings, who is using the GPU and who goes first](docs/app-overview.jpg)

Built on a Mac mini M1 and an RTX 5090 PC, in daily use. It works with any Mac and any Windows PC with an
NVIDIA card that can wake from the network. The tool carries NVIDIA's published limits for 30 RTX 30, 40 and
50 series desktop cards, and reads the rest from the card itself.

## Why this exists

Running local models on a home PC has four problems that are not about models at all.

1. **The PC is asleep when you need it, or on when you do not.** Leaving a 500 W machine on all day to answer
   a few questions is waste. ai-hub wakes it for a request (first answer in about 30 seconds) and lets it
   sleep after the last one.
2. **Everything wants the GPU at once.** A chat, a coding assistant and a batch job each swap their own model
   in, and all three crawl. ai-hub gives every program a name and a place in line: live questions first, then
   your projects in the order you choose, and equals take turns.
3. **Nobody tells you whether the card is fine.** "72 °C" means nothing without the limit next to it. ai-hub
   shows each reading against the card's safe zones, with the source of every figure, and pauses batch work
   by itself before the card has to slow itself down.
4. **An AI service on your network is an open door if you are not careful.** Ollama has no password. ai-hub
   sets the PC up so that only one Mac reaches it, by key, and has a built-in check that proves it.

It is also small on purpose. The Mac side is plain Python with no packages to install, two small Swift apps,
and a web page with no framework and nothing loaded from the internet. You can read all of it in an evening.

## Try it in one minute, without a GPU

```bash
git clone https://github.com/drglowbal/ai-hub && cd ai-hub
python3 control_app.py --demo
```

Open `http://127.0.0.1:5091`. Everything on the page is made up, the buttons change nothing, and the strip at
the top switches between scenes: working, hot, the heat guard stepping in, gaming, asleep.

## What you get

**See**
- **Live readings every 2 seconds**: temperature, power, load, memory, fan, with history from 1 hour to 30 days.
- **A drawn 3D card** that you can turn. Its fans spin at the real fan speed and its light follows the
  temperature zone. It is drawn in the page itself: no picture, no logo, no download.
- **Who is using the GPU**, through the Mac and at the PC itself (a game, an image tool, a script), and who is
  waiting.
- **A plain-English log and a summary** of last night, today, yesterday or the week: how long the GPU worked,
  for whom, how hot it got, how much energy it used.

**Protect**
- **Safe zones.** Normal, warm, hot and limit, worked out from the card's maximum temperature. The maximum
  comes from the card itself and from NVIDIA's product page; when both agree the app says so. See
  [docs/SAFE-ZONES.md](docs/SAFE-ZONES.md).
- **Heat guard.** When the card is hot on two looks in a row, batch projects pause and the models leave the
  GPU. They carry on by themselves once it has cooled down. You choose the temperature, inside a range that
  suits the card.
- **Power limit.** A slider over the card's own range (the card refuses anything outside it), with a question
  before any change. The limit you choose is kept: the Mac puts it back within a minute after a restart or a
  driver update.
- **Warnings** on the Mac when the card is hot, slows itself down, or a drive on the PC is nearly full.

**Share**
- **Who goes first.** Live questions, then ranked projects, then the rest in turns. A new program is noticed
  and you are asked where it belongs. See [docs/PRIORITY.md](docs/PRIORITY.md).
- **Modes.** One press keeps projects off the GPU for a while: Gaming mode, Quiet mode, or modes you name
  yourself. A schedule can start them by the clock (work hours, nights, Friday film night).
- **Projects step aside by themselves** when a game or a video tool starts using the GPU at the PC.
- **Paid AI hands bulk work to your GPU.** An MCP server gives Claude Code, the Claude desktop app and Codex
  tools to run prompts and read whole documents on the local models, so large or private files never go to a
  paid model. See [docs/ROUTING.md](docs/ROUTING.md).
- **Open WebUI** for phones and laptops at home, through a proxy that does not wake the PC for nothing.

**Stay safe**
- **One command sets up the PC**: SSH that trusts only the Mac's key from the Mac's address, the AI service
  reachable only from the Mac, wake from the network, sleep when idle.
- **A security check** you can run at any time. It reads the firewall on both machines, who may reach which
  port, whether passwords are refused, and shows the exact fix for anything that is open. It changes nothing.
- **A guided way to connect a machine**: the app makes the key, prints the one command for the other machine
  with your values filled in, tests the result, and only then saves it.
- **A privacy check before you publish your own copy.** See below.

![Safe zones: the temperature against the card's zones, power against the card's range, the facts with their sources, the power limit and the heat guard](docs/app-safe-zones.jpg)

## Requirements

- **Mac:** macOS 13 or later, Python 3 (the system `/usr/bin/python3` is enough), Xcode Command Line Tools
  for the two small apps. Optional: [uv](https://github.com/astral-sh/uv) for Open WebUI.
- **PC:** Windows 11, an NVIDIA card, wired Ethernet, S3 sleep (`powercfg /a`), Wake-on-LAN in the BIOS.
- Both on the same home network, with fixed addresses (reserve them in the router).

## Setup

**1. On the Mac**

```bash
cp config.example.json config.json
./install.sh
```

Open **5090 Control** (or `http://127.0.0.1:5090`) and go to **Connect a GPU machine**. Type the PC's address
and your Windows user name. If the Mac has no key yet, press **Create the key**. The app then shows one
command with your values filled in.

**2. On the PC**

Copy this folder's `windows` folder to the PC, open PowerShell **as Administrator** in it, and paste the
command the app showed. It looks like this:

```powershell
.\setup.ps1 -MacIP 192.168.1.20 -PublicKey "ssh-ed25519 AAAA... gpu-machine"
```

The scripts are short; read them first if you like. Then in the BIOS: **ErP = Disabled** and
**Power On By PCI-E (Wake-on-LAN) = Enabled**.

**3. Back in the app**

Press **Test the connection**. When every check passes, press **Use this machine**, then run `./install.sh`
once more so every part uses it. The old settings are kept in a backup file next to `config.json`.

The installer prints how to add the MCP server to Claude Code and Codex.

<details>
<summary>The same by hand</summary>

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/gpu_machine -C gpu-machine
cat ~/.ssh/gpu_machine.pub
```

Run `setup.ps1` on the PC with that key, add a `Host` entry for the PC to `~/.ssh/config`
(`HostName`, `User`, `IdentityFile ~/.ssh/gpu_machine`, `IdentitiesOnly yes`), fill in `pc_ip`, `pc_mac` and
`ssh_host` in `config.json`, and run `./install.sh`.
</details>

## Before you publish your own copy

Your settings hold your addresses, your programs' names and your folders. They live in files that git
ignores (`config.json`, `clients.json`, `state/`, `logs/`), but a name can still slip into code or a document.

```bash
python3 tools/check_public.py --history     # every file git would publish, and every old commit
python3 tools/check_public.py --install-hook   # run it by itself before each commit and push
```

It looks for what is personal on your machine (the values in your settings, your user name, your computer's
name, your addresses, the hosts in your SSH settings), for words you list in `private_words.txt`, and for
keys, tokens, real network addresses, e-mail addresses and home folder paths. It only reads.

## Command line

```
python3 pc5090.py status | wake | sleep | restart | shutdown
python3 pc5090.py board                     # who is using the GPU, who is waiting, the order
python3 pc5090.py stop [1h | 90m | 07:00]   # stop AI work; with a time it resumes by itself
python3 pc5090.py reserve 2h "why"          # keep projects off the GPU for a while
python3 pc5090.py mode [gaming [2h]]        # start a mode; without a name, list modes and schedule
python3 pc5090.py resume                    # end a stop, a reservation or a mode now
python3 pc5090.py priority "My project" 1   # live, 1-4, normal, last, off
python3 pc5090.py power [450 | reset]       # the card's power range, or change the limit that is kept
python3 pc5090.py unload                    # take the models out of the GPU's memory
python3 pc5090.py ask "prompt" [--model NAME] [--think]
python3 pc5090.py file ~/Documents/report.pdf "List every fee mentioned"
```

Other programs use the GPU through the proxy on the Mac, which speaks both the Ollama and the
OpenAI-compatible protocol: `http://127.0.0.1:11435` and `http://127.0.0.1:11435/v1` (any API key). The proxy
puts them in line. A long batch job can list its own pause and resume commands in `config.json`
(`stop_hooks`, `resume_hooks`), and a stop, a mode or the heat guard then pauses it properly instead of
letting its requests fail.

## Files

| File | What it does |
|---|---|
| `pc5090.py` | Core and command line: wake, sleep, Ollama calls, stops and modes, the power limit |
| `ollama_wake_proxy.py`, `hub.py` | The proxy on 127.0.0.1:11435 and the rules for who goes first |
| `pcmonitor.py`, `eventlog.py` | Background monitor: readings, what uses the GPU at the PC, heat guard, schedule, the log |
| `gpudata.py`, `gpu_data.json` | Safe zones, and the table of cards with the source of every figure |
| `modes.py` | Modes and their schedule |
| `security.py` | The security check and the guided connection |
| `control_app.py`, `app/` | The control app's local service (127.0.0.1:5090) and its page |
| `demo.py` | Made-up data for `--demo` |
| `controlapp/`, `menubar/` | The Swift window and the Swift menu bar app, with their build scripts |
| `mcp_pc5090.py` | MCP server for Claude Code, Claude desktop and Codex |
| `windows/`, `linux/` | Setup scripts for the GPU machine |
| `tools/check_public.py` | The privacy check |
| `tests/test_hub.py` | About 200 checks against a pretend PC and a pretend card: `python3 tests/test_hub.py` |
| `install.sh`, `uninstall.sh` | The background services on the Mac |

Private and git-ignored: `config.json`, `clients.json`, `private_words.txt`, `state/`, `logs/`,
`open-webui-data/`.

## What it does not do

- **One GPU machine at a time.** You can connect another machine and switch to it, but the app controls one.
- **Linux is a first step.** A Linux machine can be connected and checked, and `linux/setup-gpu-box.sh` sets
  it up, but that script has not been tried on many machines, and wake, sleep and the readings are written
  for Windows.
- **No external GPU on the Mac itself.** Apple Silicon Macs do not support Thunderbolt graphics enclosures.
  "Another GPU" here means another computer on your network with an NVIDIA card in it.
- **The zones are this tool's own bands.** NVIDIA publishes one figure per card, the maximum temperature. The
  steps below it are a careful choice, explained in [docs/SAFE-ZONES.md](docs/SAFE-ZONES.md), not a maker's
  promise. A partner card can differ from NVIDIA's reference design, which is why the card's own report
  comes first.
- **No access from outside your home.** See [docs/SECURITY.md](docs/SECURITY.md) for why, and what to put in
  front if you add it.
- Local models cannot browse the web by themselves.

## How "asleep" and "off" are told apart

- When the Mac wakes the PC and nothing keeps it busy, Windows puts it back to sleep after about 2 minutes.
  The proxy holds it awake while requests run and for 5 minutes after the last one. If someone used the PC in
  person, Windows' normal idle timer applies (30 minutes with the setup script).
- From the network a sleeping PC and a switched-off one look the same. The app shows **Asleep** or **Off**
  when the Mac sent that command, and **Asleep (or off)** otherwise. The log fills in the real reason (idle,
  power button, shutdown, power loss) from the PC's own event log the next time it wakes.

## Tested on

macOS 27 on a Mac mini M1 (8 GB), Windows 11 (build 26200), an RTX 5090 (GIGABYTE AORUS MASTER), an Intel
I226-V network card and an ASUS X870 board.

## Credits and license

Made by DrGlowbal and written with Claude Code. MIT license: see [LICENSE](LICENSE). Not connected to NVIDIA
or any card maker; product names belong to their owners.
