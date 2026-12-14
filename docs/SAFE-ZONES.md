# Safe zones: what the app means by normal, warm, hot and limit

A temperature alone says little. 72 °C is relaxed for one card and close to the edge for another. The app
therefore shows every reading against the limits of the card that is actually in the PC, and says where each
limit comes from.

## Where the limits come from

In this order, and the app shows which one it used:

1. **The card itself.** The NVIDIA driver reports how many degrees are left before the card's maximum
   operating temperature (`nvidia-smi --query-gpu=temperature.gpu,temperature.gpu.tlimit`). Temperature plus
   that margin is the maximum. Both numbers are rounded by the driver, so the app takes the middle value of
   several looks. The driver also reports how far past the maximum the card slows down hard and switches
   itself off, the range its power limit can be set in, and whether it is holding itself back right now.
2. **NVIDIA's product page** for the model: "Maximum GPU Temperature", the graphics card power and the
   advised power supply. These are in `gpu_data.json`, one line per card, each with its source address. They
   describe NVIDIA's reference design; a partner card can differ, which is why the card's own report comes
   first. When the card and the page agree within 1 °C the app says "card and table".
3. **A careful guess**, only when both are missing (a card that is not in the table, on a driver that does not
   report the margin): 85 °C, which is not higher than the lowest maximum in the table. The
   app says "assumed".

NVIDIA's own words on what the maximum means: its GPUs are designed to run reliably up to it; at that point
the driver slows the card to bring the temperature down, and if it keeps rising the system shuts down
([NVIDIA support, answer 2752](https://nvidia.custhelp.com/app/answers/detail/a_id/2752)). NVIDIA gives no
narrower recommended range ([answer 2343](https://nvidia.custhelp.com/app/answers/detail/a_id/2343)).

## The zones

NVIDIA publishes one number. The steps below it are **this tool's own bands**, chosen so that there is time to
act before the card has to protect itself:

| Zone | Starts at | What the app does |
|---|---|---|
| Normal | below maximum − 15 °C | Nothing. |
| Warm | maximum − 15 °C | Shows it. Usual under long heavy work. |
| Hot | maximum − 7 °C | The heat guard acts here unless you chose another temperature; a warning on the Mac. |
| Limit | maximum − 3 °C | Marked as critical. The card is about to slow itself down. |

For an RTX 5090 (maximum 90 °C) that is warm from 75, hot from 83, limit from 87; the card slows down hard at
92 °C and switches itself off at 95 °C (as reported by the card the tool was built on).

## The heat guard

- The background monitor looks at the temperature every 30 to 60 seconds while the PC is awake.
- Hot on **two looks in a row** (so for a minute or two, not for one spike): batch projects are paused, the request in progress may finish, and the
  models are taken out of the GPU's memory. Live questions still work.
- Projects carry on by themselves when the card is 12 °C below the guard temperature and at least two
  minutes have passed.
- You can set the guard temperature from maximum − 25 °C to maximum − 3 °C, or switch the guard off.
- It never replaces a stop or a reservation you made yourself.
- It cannot pause a game or another program running at the PC itself. For that you get a warning.

## Power

- The power bar runs to the card's own maximum power limit, with your limit marked.
- **The power limit** can be changed in the app, inside the range the card reports (for the RTX 5090 the tool
  was built on: 400 to 600 W). The app asks before every change, and the monitor puts the chosen limit back
  when a restart or a driver update changes it. A lower limit costs little speed and takes a lot of heat and
  noise away.
- "Held by your power limit" counts the time the card wanted more than the limit allowed. That is the limit
  doing its work, not a fault.
- "Braked for power trouble" and "Slowed itself for heat" should stay at "never". If they do not, look at
  the cooling and the power cable.
- The 16-pin power plug (12V-2x6, and the older 12VHPWR) is rated for 600 W
  ([Intel ATX 3.0 design guide](https://edc.intel.com/content/www/us/en/design/ipla/software-development-platforms/client/platforms/alder-lake-desktop/atx-version-3-0-multi-rail-desktop-platform-power-supply-design-guide/2.1a/pci-express-pcie-add-in-card-connectors-recommended/)).
  NVIDIA's advice after the melted RTX 4090 plugs: push the plug in firmly and evenly, all the way
  ([answer 5413](https://nvidia.custhelp.com/app/answers/detail/a_id/5413)). The tool cannot see the plug.

## Memory

"Full" starts at 97% of the card's memory. Past that, work spills into the PC's normal
memory and becomes many times slower. The app also says which of your installed models fit: the size of the
model file plus about 2 GB to work in, against the card's memory minus about 1.5 GB for the screen. It is a
rough guide.

## The table

Checked against NVIDIA's pages on 2026-12-14. Zones are in °C.

| Card | Memory | Design power | Maximum | Normal | Warm | Hot | Limit |
|---|---|---|---|---|---|---|---|
| RTX 5090 | 32 GB | 575 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 5090 D v2 | 24 GB | 575 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 5080 | 16 GB | 360 W | 88 °C | below 73 | 73 to 80 | 81 to 84 | from 85 |
| RTX 5070 Ti | 16 GB | 300 W | 88 °C | below 73 | 73 to 80 | 81 to 84 | from 85 |
| RTX 5070 | 12 GB | 250 W | 85 °C | below 70 | 70 to 77 | 78 to 81 | from 82 |
| RTX 5060 Ti | 16 GB | 180 W | 87 °C | below 72 | 72 to 79 | 80 to 83 | from 84 |
| RTX 5060 Ti | 8 GB | 180 W | 87 °C | below 72 | 72 to 79 | 80 to 83 | from 84 |
| RTX 5060 | 8 GB | 145 W | 89 °C | below 74 | 74 to 81 | 82 to 85 | from 86 |
| RTX 5050 | 8 GB | 130 W | 87 °C | below 72 | 72 to 79 | 80 to 83 | from 84 |
| RTX 4090 | 24 GB | 450 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4080 SUPER | 16 GB | 320 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4080 | 16 GB | 320 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4070 Ti SUPER | 16 GB | 285 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4070 Ti | 12 GB | 285 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4070 SUPER | 12 GB | 220 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4070 | 12 GB | 200 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4060 Ti | 16 GB | 165 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4060 Ti | 8 GB | 160 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 4060 | 8 GB | 115 W | 90 °C | below 75 | 75 to 82 | 83 to 86 | from 87 |
| RTX 3090 Ti | 24 GB | 450 W | 92 °C | below 77 | 77 to 84 | 85 to 88 | from 89 |
| RTX 3090 | 24 GB | 350 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3080 Ti | 12 GB | 350 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3080 | 12 GB | 350 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3080 | 10 GB | 320 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3070 Ti | 8 GB | 290 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3070 | 8 GB | 220 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3060 Ti | 8 GB | 200 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3060 | 12 GB | 170 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3050 | 8 GB | 130 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |
| RTX 3050 | 6 GB | 70 W | 93 °C | below 78 | 78 to 85 | 86 to 89 | from 90 |

A card that is missing here still works: the tool uses what the card reports. To add or correct a line, edit
`gpu_data.json` and give the source; `python3 tests/test_hub.py` checks that every line has one.

## What this is not

It is not a promise from NVIDIA or from the maker of your card, and it does not replace their manuals. It
cannot see the room, the dust, the fans' bearings or the power cable. It reads what the card reports and is
careful with it.
