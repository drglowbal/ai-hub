# Sharing the GPU: the priority controller

Several programs want the GPU at once: a chat app, questions from Claude or Codex, long batch jobs. The GPU holds one large model at a time and a switch costs 20-40 seconds, so without a referee they slow each other down. The proxy on the Mac (`ollama_wake_proxy.py`, port 11435) is that referee; the rules are in `hub.py`.

## The order

| Rank | Meaning |
|---|---|
| live (0) | Someone is waiting for the answer: the chat app, questions handed over by Claude or Codex |
| 1 to 4 | Projects with priority, 1 first |
| normal (5) | Projects that share the GPU in turns. A program seen for the first time starts here |
| last (9) | Runs only when nothing else wants the GPU |
| off (99) | Refused for now |

- A lower rank waits while a higher rank is working, and for 2 minutes after a live answer, so a conversation is not interrupted between messages.
- A request already on the GPU is never cancelled; the next one in line is the more important one.
- Programs of the same rank that need different models take turns (10 minutes each while the other waits), so the models are not swapped on every request.
- Only one project request per model is sent to the PC at a time; the rest queue on the Mac. A live question therefore waits for one request, not for a whole queue.
- Nothing waits forever: a request that needs no model switch goes through after 4 minutes anyway, and after 30 minutes a program is told to come back later (HTTP 503 with the reason).

## Names

A program is recognised by the folder and command it runs from (`match` in `clients.json`). It can also name itself:

- header `X-Hub-Client: My project`, or
- address `http://127.0.0.1:11435/as/My%20project/` in place of `http://127.0.0.1:11435/`.

A program nobody has listed is added to `clients.json` as new, with rank normal, and a notification is shown. Names are labels for sharing fairly, not a security boundary.

## Commands

```bash
python3 pc5090.py board                      # who is working, who waits, the order, the last 24 hours
python3 pc5090.py priority                   # show the order
python3 pc5090.py priority "My project" 1    # live, 1-4, normal, last, off
python3 pc5090.py priority "My project" normal --match /my-project --what "What it is"
python3 pc5090.py stop 1h                    # stop all AI work; projects resume by themselves after an hour
python3 pc5090.py stop                       # ... until `resume`; a daily reminder is shown after 12 hours
python3 pc5090.py reserve 2h "video render"  # keep projects off the GPU, let the current request finish, unload the models
python3 pc5090.py resume                     # end a stop or reservation now (`release` is the same)
```

During a stop or reservation, live questions still work; project requests get HTTP 503. Programs listed under `stop_hooks` / `resume_hooks` in `config.json` are paused and resumed properly.

## Programs at the PC itself

Work that never passes through the Mac cannot be queued by it: a game, ComfyUI, a video editor, a script on the PC that calls `localhost:11434`. The Mac notes it instead. On every look at the PC (every 30 seconds while the GPU is busy, every 60 otherwise) the monitor reads Windows' per-program GPU counters over SSH and the list of programs connected to the PC's own Ollama port.

- A program that works the GPU (25% or more on the 3D or compute engines, or 8% with 4 GB of GPU memory) on two looks in a row opens a session: it shows in the control app under "At the PC itself", and when it ends a line is written to the log ("At the PC: ComfyUI used the GPU for 12 min").
- While such a program is using the GPU, projects step aside by themselves: the request in progress finishes, the models are unloaded, `stop_hooks` run, live questions still work. When the program has finished (90 seconds without it), or has only been holding memory for 30 minutes, `resume_hooks` run and projects carry on. Pressing Resume during a session lets projects carry on beside it until the PC's GPU is free again.
- Windows itself, web browsers and video playback are never a reason to pause. Programs on the PC that use the PC's Ollama directly are named ("AI used at the PC by Python (gen)") but projects are not paused for them; they share Ollama's own queue.
- Switch: `"hub": {"yield_to_pc_use": false}` in `config.json`, or the switch in the control app. `reserve` remains the way to clear the GPU before you start.

Only program names leave the PC (for Python and Node, the script's name too): no window titles, no command lines.

## The control app

`control_app.py` serves one page to the Mac itself at `http://127.0.0.1:5090` (`app_port` in `config.json`); "5090 Control.app" is a window on that page. It reads the same state files as the menu and runs the same `pc5090.py` commands, so the app, the menu and the command line always agree. While the page is visible it also reads the GPU every 2 seconds over one SSH session, which ends by itself when the page is closed.

## For programs that want to cooperate

- `GET /hub/turn?model=NAME` returns `{"go": true}` or `{"go": false, "why": "...", "retry_in": 10}`. Ask before each batch item; while the answer is no, the program keeps its place in the order.
- `GET /hub/status` (JSON) and `GET /hub/board` (plain text) show who is working and waiting.
- HTTP 503 means "not now": wait `Retry-After` seconds and try again.

## Settings

Optional, under `"hub"` in `config.json`; the defaults are in `hub.py` (`SETTINGS`). For example `{"hub": {"live_hold_secs": 60, "project_slots": 2}}`. Raise `project_slots` only if the PC's Ollama serves requests in parallel (`OLLAMA_NUM_PARALLEL`).

## Tests

`python3 tests/test_hub.py` runs the rules against a pretend PC; it never contacts the real one.
