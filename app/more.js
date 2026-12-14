'use strict';
/* Safe zones, modes and their schedule, the summary, the security check and the guide for connecting a machine.
   Uses the helpers from app.js. Text that comes from outside (names, commands, check results) is only ever
   placed with textContent. */

const M = { period: 'night', summary: null, security: undefined, secBusy: false, guide: null, guideOpen: false,
            conn: { os: 'windows', host: '', user: '' }, test: null, testBusy: false, staticSig: '', modesSig: '' };
const WEEK = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];   // day 0 is Monday, as in modes.py

// ---------- a bar with zones, a marker for "now", dashed marks and ticks ----------
function gauge({ title, note, right, lo, hi, segs, now, marks, ticks, label }) {
  const pos = (v) => `${(Math.max(0, Math.min(1, (v - lo) / (hi - lo))) * 100).toFixed(2)}%`;
  const bar = h('div', { class: 'zb', role: 'img', 'aria-label': label });
  let from = lo;
  for (const s of segs) {
    const to = Math.max(from, Math.min(hi, s.to));
    if (to > from) bar.append(h('i', { class: s.cls, style: { flex: `${to - from} 0 0` } }));
    from = to;
  }
  for (const m of marks || []) if (m.v != null) bar.append(h('b', { class: 'zb-mark', style: { left: pos(m.v) }, title: m.label }));
  if (now && now.v != null) bar.append(h('b', { class: 'zb-now', style: { left: pos(now.v) } }, h('span', { text: now.label })));
  const tk = h('div', { class: 'zb-ticks', 'aria-hidden': 'true' }, (ticks || []).filter((t) => t.v != null).map((t) =>
    h('span', { class: t.align || '', style: { left: pos(t.v) }, text: t.label })));
  return h('div', { class: 'gauge' }, h('div', { class: 'gauge-head' }, h('span', {}, h('b', { text: title }), note ? `, ${note}` : ''), h('span', { text: right || '' })), bar, tk);
}

// ---------- safe zones ----------
const FROM_WORDS = { 'card and table': 'read from the card, and the same on NVIDIA\'s page', card: 'read from the card itself', table: 'from NVIDIA\'s page for this card',
                     assumed: 'assumed: this card is not in the table yet' };
function renderZones(d) {
  const card = d.card, z = card.zones, r = reading(d), box = $('zones');
  if (!box.firstChild) box.append(h('div', { id: 'zones-live' }), h('div', { id: 'zones-static' }));
  $('zones-card').textContent = card.known ? (card.board || card.name || '') : '';
  const live = [];
  if (!card.known) live.push(h('p', { class: 'empty', text: 'The card has not been read yet. Its limits are read from the card itself the first time the PC is awake; until then careful figures are used.' }));
  const v = r ? card.verdict : null;
  live.push(h('div', { class: 'verdict' }, shape(v ? v.level : 'off'), h('span', { text: v ? v.text : d.pc.state === 'awake' ? 'Waiting for the first reading.' : 'The PC is asleep. Zones are shown for when it works.' })));
  const hi = z.shutdown || z.max + 5, tlo = 50;
  const left = r ? (card.tlimit != null ? card.tlimit : z.max - r.temp) : null;
  live.push(gauge({
    title: 'Temperature', note: 'the zones for this card', lo: tlo, hi,
    right: left == null ? '' : left > 0 ? `${Math.round(left)} °C below the card's limit` : 'at the card\'s limit',
    segs: [{ to: z.warm, cls: 'z-normal' }, { to: z.hot, cls: 'z-warm' }, { to: z.limit, cls: 'z-hot' }, { to: z.max, cls: 'z-limit' }, { to: hi, cls: 'z-over' }],
    now: r && { v: r.temp, label: `${Math.round(r.temp)} °C` },
    marks: card.guard.on ? [{ v: card.guard.temp, label: `Heat guard at ${card.guard.temp} °C` }] : [],
    ticks: [{ v: tlo, label: `${tlo} °C or less`, align: 'l' }, { v: z.warm, label: z.warm }, { v: z.hot, label: z.hot }, { v: z.limit, label: z.limit }, { v: z.max, label: z.max }, { v: hi, label: `${hi} °C`, align: 'r' }],
    label: `Temperature zones: normal below ${z.warm} °C, warm from ${z.warm}, hot from ${z.hot}, limit from ${z.limit}; the card slows itself down at ${z.max} °C.${r ? ` Now ${Math.round(r.temp)} °C.` : ''}`,
  }));
  live.push(h('div', { class: 'zone-key' }, status('good', `Normal, below ${z.warm} °C`), status('warning', `Warm, from ${z.warm}`), status('serious', `Hot, from ${z.hot}`),
    status('critical', `Limit, from ${z.limit}: the card slows itself down at ${z.max}`),
    card.guard.on ? h('span', { class: 'status' }, h('i', { style: { width: '0', height: '12px', borderLeft: '2px dashed var(--ink-2)' } }), `Heat guard, ${card.guard.temp} °C`) : null));
  const limit = powerLimit(d), pmax = card.power_max || Math.max(card.tgp || 0, limit * 1.1);
  live.push(gauge({
    title: 'Power', note: `this card may draw up to ${Math.round(pmax)} W`, lo: 0, hi: pmax,
    right: r ? `${Math.round(r.watts)} W now${card.events && card.events.sw_power_cap ? ', held by the limit' : ''}` : '',
    segs: [{ to: r ? r.watts : 0, cls: 'z-fill' }, { to: pmax, cls: 'z-plain' }],
    marks: limit < pmax ? [{ v: limit, label: `Limit ${Math.round(limit)} W` }] : [],
    ticks: [{ v: 0, label: '0', align: 'l' }, limit < pmax * 0.88 ? { v: limit, label: `your limit, ${Math.round(limit)} W` } : { v: null }, { v: pmax, label: `${Math.round(pmax)} W`, align: 'r' }],
    label: `Power: ${r ? `${Math.round(r.watts)} W now, ` : ''}limit ${Math.round(limit)} W, card maximum ${Math.round(pmax)} W.`,
  }));
  const total = d.pc.gpu_mem_total || card.vram_mb;
  if (total) live.push(gauge({
    title: 'Memory', note: 'when it is full, work spills into the PC\'s normal memory and gets slow', lo: 0, hi: total,
    right: r ? `${(r.mem / 1000).toFixed(1)} of ${(total / 1000).toFixed(1)} GB` : '',
    segs: [{ to: r ? r.mem : 0, cls: r && r.mem / total >= 0.97 ? 'z-warm' : 'z-fill' }, { to: total, cls: 'z-plain' }],
    marks: [{ v: total * 0.97, label: 'Full' }],
    ticks: [{ v: 0, label: '0', align: 'l' }, { v: total, label: `full from ${(total * 0.97 / 1000).toFixed(1)} GB`, align: 'r' }],
    label: `GPU memory${r ? `: ${(r.mem / 1000).toFixed(1)} of ${(total / 1000).toFixed(1)} GB in use` : ''}.`,
  }));
  $('zones-live').replaceChildren(...live);

  // the part that only changes when the card or a setting changes (so the slider is not rebuilt under your finger)
  const sig = JSON.stringify([card.name, card.board, z, card.guard, d.settings, card.counters, d.fit, card.power_set, card.temp_max_from, d.cap_watts, d.cap_config, d.pc.state === 'awake', card.power_min, card.power_max]);
  const stat = $('zones-static');
  if (sig === M.staticSig || stat.contains(document.activeElement)) return;
  M.staticSig = sig;
  const fact = (k, val) => (val == null || val === '' ? null : h('div', {}, h('span', { text: k }), h('b', { text: val })));
  const c = card.counters || {};
  const secs = (x) => (x == null ? null : x < 1 ? 'never' : dur(x));
  const facts = h('div', { class: 'facts' },
    fact('Highest safe temperature', `${z.max} °C`),
    fact('Slows down hard at', z.slowdown && `${z.slowdown} °C`),
    fact('Switches itself off at', z.shutdown && `${z.shutdown} °C`),
    fact('Power limit set', card.power_set && `${Math.round(card.power_set)} W`),
    fact('Limit can be set from', card.power_min && card.power_max && `${Math.round(card.power_min)} to ${Math.round(card.power_max)} W`),
    fact('Design power', card.tgp && `${card.tgp} W`),
    fact('Power supply advised', card.psu && `${card.psu} W`),
    fact('Power plug', card.connector && `${card.connector}${card.connector_watts ? `, up to ${card.connector_watts} W` : ''}`),
    fact('Slowed itself for heat', secs(Math.max(c.sw_thermal_slowdown || 0, c.hw_thermal_slowdown || 0) || (c.sw_thermal_slowdown == null ? null : 0))),
    fact('Braked for power trouble', secs(c.hw_power_brake_slowdown)),
    fact('Held by your power limit', c.sw_power_cap == null ? null : c.sw_power_cap < 1 ? 'never' : `${dur(c.sw_power_cap)}, as intended`));
  const power = powerControl(d);
  const g = card.guard;
  const slider = h('input', { type: 'range', min: g.min, max: g.max, step: 1, value: g.temp, 'aria-label': 'Heat guard temperature', disabled: !g.on });
  const shown = h('b', { text: `${g.temp} °C` });
  slider.addEventListener('input', () => { shown.textContent = `${slider.value} °C`; });
  slider.addEventListener('change', () => { M.staticSig = ''; act({ action: 'setting', name: 'heat_guard_temp', value: Number(slider.value) }, 'Saving'); });
  const guardOn = h('input', { type: 'checkbox', checked: g.on, onchange: (e) => { M.staticSig = ''; act({ action: 'setting', name: 'heat_guard', value: e.target.checked }, 'Saving'); } });
  const notifyOn = h('input', { type: 'checkbox', checked: !!d.settings.notify_alerts, onchange: (e) => { M.staticSig = ''; act({ action: 'setting', name: 'notify_alerts', value: e.target.checked }, 'Saving'); } });
  const guard = h('div', { class: 'guard' },
    h('label', { class: 'switch-row' }, guardOn, h('span', {}, h('strong', { text: 'Heat guard: pause projects when the GPU gets hot' }),
      h('span', { class: 'hint', text: `Pauses at ${g.temp} °C on two looks in a row, and lets them carry on at ${g.resume} °C. The card's own protection only starts at ${z.max} °C; this steps in earlier. A game at the PC cannot be paused from here, so for that you get a warning.` }))),
    h('div', { class: 'slider' }, h('span', { text: `${g.min} °C` }), slider, shown),
    g.temp !== g.default ? h('button', { class: 'quiet', style: { marginLeft: '24px' }, text: `Back to ${g.default} °C, where the hot zone starts`, onclick: () => { M.staticSig = ''; act({ action: 'setting', name: 'heat_guard_temp', value: null }, 'Saving'); } }) : null,
    h('label', { class: 'switch-row', style: { marginTop: '12px' } }, notifyOn, h('span', {}, h('strong', { text: 'Tell me when something needs attention' }),
      h('span', { class: 'hint', text: 'A notification on this Mac when the GPU is hot, when the card slows itself down, or when a drive on the PC is nearly full.' }))));
  const fits = Object.entries(d.models || {}).sort((a, b) => b[1] - a[1]);
  const FIT = { fits: ['good', 'fits'], tight: ['warning', 'fits, with little room'], too_big: ['serious', 'too big: part runs in normal memory, much slower'] };
  const fitBox = fits.length ? h('details', { class: 'more' }, h('summary', { text: 'Which AI models fit in this card\'s memory' }),
    h('div', { class: 'fitlist' }, fits.map(([name, gb]) => h('div', {}, h('span', { text: `${name}, ${gb} GB` }), d.fit[name] ? status(FIT[d.fit[name]][0], FIT[d.fit[name]][1]) : h('span', { text: 'not known' })))),
    h('p', { class: 'src', text: 'A rough guide: the size of the model, plus about 2 GB to work in, next to what the screen uses.' })) : null;
  const link = (url, text) => h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', text });
  const srcBox = h('details', { class: 'more' }, h('summary', { text: 'Where these figures come from' }),
    h('p', { class: 'src' }, `The highest safe temperature is ${FROM_WORDS[card.temp_max_from] || 'not known'}. The maker gives only that one figure. `
      + 'The zones below it are this tool\'s own careful bands: warm 15 °C below, hot 7 °C below, limit 3 °C below. Short power peaks above the limit are normal; the limit holds the average.'),
    h('p', { class: 'src' }, card.source ? link(card.source, 'NVIDIA\'s page for this card') : 'This card is not in the table. ', card.source && card.board_source ? ', ' : '', card.board_source ? link(card.board_source, 'the maker\'s page for this board') : '',
      card.checked ? `. Table checked on ${card.checked}.` : ''),
    (card.guidance || []).slice(0, 2).map((x) => h('p', { class: 'src' }, `${x.text} `, link(x.source, 'Source'))));
  stat.replaceChildren(...[facts, power, guard, fitBox, srcBox].filter(Boolean));
}

// ---------- the power limit ----------
// A slider over the card's own range (the card refuses anything outside it), and a question before any change.
function powerControl(d) {
  const card = d.card, lo = card.power_min, hi = card.power_max;
  if (!lo || !hi || hi <= lo) return null;   // the card has not told its range yet
  const now = Math.round(card.power_set || d.cap_watts || card.power_default || hi);
  const usual = d.cap_config, awake = d.pc.state === 'awake';
  const ask = (watts) => {
    const target = watts == null ? (usual || card.power_default || hi) : watts, up = target > now;
    dialog(`Change the power limit to ${target} W?`, [
      h('p', { text: `It is ${now} W now. ${up ? 'More power gives a little more speed, and more heat and fan noise.' : 'Less power means cooler and quieter, and a little slower.'} The heat guard keeps watching the temperature either way.` }),
      h('p', { class: 'hint', text: `The card itself allows ${lo} to ${hi} W and nothing outside that can be set. You can change it back here at any time.` })],
      `Change to ${target} W`, () => { M.staticSig = ''; act({ action: 'power_limit', watts }, 'Changing the power limit'); });
  };
  const slider = h('input', { type: 'range', min: lo, max: hi, step: 5, value: now, 'aria-label': 'Power limit in watts', disabled: !awake });
  const shown = h('b', { text: `${now} W` });
  const go = h('button', { type: 'button', class: 'btn primary', hidden: true, onclick: () => ask(Number(slider.value)) });
  slider.addEventListener('input', () => {
    const v = Number(slider.value);
    shown.textContent = `${v} W`;
    go.hidden = v === now;
    go.textContent = `Change to ${v} W`;
  });
  const back = usual && Math.abs(now - usual) > 2
    ? h('button', { type: 'button', class: 'quiet', disabled: !awake, text: `Back to ${usual} W, the limit in your settings`, onclick: () => ask(null) })
    : !usual && d.cap_watts && card.power_default
      ? h('button', { type: 'button', class: 'quiet', disabled: !awake, text: `Back to the card's own ${Math.round(card.power_default)} W, and keep no limit`, onclick: () => ask(null) })
      : null;
  const kept = d.cap_watts ? `This app keeps it at ${d.cap_watts} W, also after a restart or a driver update.` : `No limit is kept now: the card runs at its own ${now} W.`;
  return h('div', { class: 'guard power-set' },
    h('strong', { text: 'Power limit' }),
    h('p', { class: 'hint', text: `${kept} Less power keeps the card cooler and quieter and costs only a little speed. This card can be set from ${lo} to ${hi} W${card.tgp ? `; it was designed for ${card.tgp} W` : ''}.${awake ? '' : ' Wake the PC to change it.'}` }),
    h('div', { class: 'slider' }, h('span', { text: `${lo} W` }), slider, shown),
    h('div', { class: 'power-actions' }, ...[go, back].filter(Boolean)));
}

// ---------- modes and schedule ----------
function daysText(days) {
  const d = [...days].sort((a, b) => a - b);
  if (d.length === 7) return 'Every day';
  for (let s = 0; s < 7; s++) {                       // an unbroken run, also one that goes over the weekend (Sun to Thu)
    const run = d.map((_, i) => (s + i) % 7);
    if (d.length > 2 && run.every((x) => d.includes(x)) && !d.includes((s + 6) % 7)) return `${WEEK[s]} to ${WEEK[(s + d.length - 1) % 7]}`;
  }
  return list(d.map((x) => WEEK[x]));
}
function renderModes(d) {
  const md = d.modes, box = $('modes');
  if (!md) return;
  const sig = JSON.stringify([md, d.hold, S.pending]);
  if (sig === M.modesSig) return;
  M.modesSig = sig;
  const held = d.hold;
  const buttons = md.modes.map((m) => {
    const on = md.active === m.id;
    return h('button', { type: 'button', class: 'mode-btn', 'aria-pressed': String(on), disabled: !!S.pending || (held && !on),
      onclick: () => (on ? act({ action: 'resume' }, 'Ending') : act({ action: 'mode', id: m.id }, 'Starting')) },
      h('span', { class: 'ico', 'aria-hidden': 'true', text: m.icon }), h('b', { text: m.name }),
      h('span', { text: on ? `On${held.until ? ` until ${when(held.until)}` : ''}. Press to end.` : `${m.hours} h, press to start` }));
  });
  const rows = md.schedule.map((w, i) => {
    const m = md.modes.find((x) => x.id === w.mode);
    return h('label', { class: 'sched-row' }, h('input', { type: 'checkbox', checked: w.on, onchange: (e) => {
      const schedule = md.schedule.map((x, k) => (k === i ? { ...x, on: e.target.checked } : x));
      act({ action: 'modes_save', modes: md.modes, schedule }, 'Saving');
    } }), h('div', {}, h('b', { text: `${m ? `${m.icon} ${m.name}` : w.mode}` }), h('span', { text: `${daysText(w.days)}, ${w.from} to ${w.to}${w.on ? '' : '. Switched off.'}` })));
  });
  box.replaceChildren(
    h('div', { class: 'mode-grid' }, buttons),
    h('p', { class: 'hint', style: { marginTop: '10px' }, text: `In a mode, projects wait and the AI models leave the GPU, so a game or your own work gets all of it, and the PC goes quiet. Live questions still work.${d.cap_watts ? ` The power limit stays at ${d.cap_watts} W in every mode.` : ''}` }),
    h('p', { class: 'group-title', text: 'By the clock' }),
    rows.length ? h('div', { class: 'sched' }, rows) : h('p', { class: 'empty', text: 'No times are set. Press Change to add one.' }),
    h('p', { class: 'hint', style: { marginTop: '8px' }, text: md.next
      ? `Next: ${md.next.icon} ${md.next.name}, ${when(md.next.at)}. A stop or a reservation that is already running is never cut short by the schedule.`
      : (rows.length ? 'Nothing starts by itself until you tick a line.' : '') }));
}
function modesDialog() {
  const md = S.st && S.st.modes;
  if (!md) return;
  const work = JSON.parse(JSON.stringify({ modes: md.modes, schedule: md.schedule }));
  const dlg = $('dlg');
  const draw = () => {
    const modeRows = work.modes.map((m, i) => h('div', { class: 'ed-row ed-mode' },
      h('select', { 'aria-label': 'Picture', onchange: (e) => { m.icon = e.target.value; } }, md.icons.map((x) => h('option', { value: x, selected: x === m.icon, text: x }))),
      h('input', { type: 'text', value: m.name, maxlength: 24, 'aria-label': 'Name of the mode', placeholder: 'Name', oninput: (e) => { m.name = e.target.value; } }),
      h('select', { 'aria-label': 'How long when started by hand', onchange: (e) => { m.hours = Number(e.target.value); } }, [1, 2, 3, 4, 6, 8, 12].map((x) => h('option', { value: x, selected: x === Math.round(m.hours), text: `${x} h` }))),
      h('button', { type: 'button', class: 'quiet', text: 'Remove', disabled: work.modes.length < 2, onclick: () => { work.schedule = work.schedule.filter((w) => w.mode !== m.id); work.modes.splice(i, 1); draw(); } })));
    const timeRows = work.schedule.map((w, i) => h('div', { class: 'ed-row ed-time' },
      h('select', { 'aria-label': 'Mode', onchange: (e) => { w.mode = e.target.value; } }, work.modes.map((m) => h('option', { value: m.id, selected: m.id === w.mode, text: `${m.icon} ${m.name || 'New mode'}` }))),
      h('input', { type: 'time', value: w.from, 'aria-label': 'From', onchange: (e) => { w.from = e.target.value; } }),
      h('input', { type: 'time', value: w.to, 'aria-label': 'To', onchange: (e) => { w.to = e.target.value; } }),
      h('button', { type: 'button', class: 'quiet', text: 'Remove', onclick: () => { work.schedule.splice(i, 1); draw(); } }),
      h('div', { class: 'ed-days' }, WEEK.map((name, k) => h('label', {}, h('input', { type: 'checkbox', checked: w.days.includes(k), onchange: (e) => { w.days = e.target.checked ? [...w.days, k] : w.days.filter((x) => x !== k); } }), name)),
        h('label', { class: 'on' }, h('input', { type: 'checkbox', checked: w.on, onchange: (e) => { w.on = e.target.checked; } }), 'Switched on'))));
    const form = h('form', { method: 'dialog' }, h('h3', { text: 'Modes and schedule' }),
      h('p', { text: 'Give a mode any name you like. Every mode does the same thing: projects wait, the GPU is free and quiet, live questions still work.' }),
      h('h4', { text: 'Modes' }), modeRows,
      work.modes.length < 6 ? h('button', { type: 'button', class: 'quiet', text: 'Add a mode', onclick: () => {
        work.modes.push({ id: `m${Date.now().toString(36)}`, name: '', icon: md.icons[work.modes.length % md.icons.length], hours: 2 }); draw();
      } }) : null,
      h('h4', { text: 'By the clock' }), timeRows.length ? timeRows : h('p', { text: 'No times yet.' }),
      work.schedule.length < 12 ? h('button', { type: 'button', class: 'quiet', text: 'Add a time', onclick: () => {
        work.schedule.push({ mode: work.modes[0].id, on: true, from: '22:00', to: '07:00', days: [0, 1, 2, 3, 4, 5, 6] }); draw();
      } }) : null,
      h('div', { class: 'actions' }, h('button', { class: 'btn', text: 'Cancel', value: 'cancel' }), h('button', { class: 'btn primary', text: 'Save', value: 'ok' })));
    dlg.replaceChildren(form);
  };
  draw();
  dlg.className = 'wide';
  dlg.onclose = () => { dlg.className = ''; if (dlg.returnValue === 'ok') { M.modesSig = ''; act({ action: 'modes_save', modes: work.modes, schedule: work.schedule }, 'Saving'); } };
  dlg.returnValue = '';
  dlg.showModal();
}

// ---------- summary ----------
const PERIODS = [['night', 'Last night'], ['today', 'Today'], ['yesterday', 'Yesterday'], ['7d', '7 days']];
async function loadSummary() {
  $('summary').classList.add('loading');
  try { M.summary = await fetchJSON(api(`/api/summary?period=${M.period}`)); renderSummary(); } catch (e) { /* keeps the last one */ }
  $('summary').classList.remove('loading');
}
function renderSummary() {
  const s = M.summary, box = $('summary');
  if (!s) return;
  const fig = (label, value, small) => h('div', {}, h('span', { text: label }), h('b', {}, value, small ? h('small', { text: ` ${small}` }) : null));
  const out = [h('p', { class: 'hint', text: `${when(s.start)} to ${when(s.end)}` }), h('p', { class: 'sum-text', text: s.text })];
  if (s.awake_secs) {
    out.push(h('div', { class: 'sum-figs' }, fig('PC awake', dur(s.awake_secs)), fig('GPU working', dur(s.busy_secs)),
      fig('Hottest', s.temp_max ? `${Math.round(s.temp_max[0])} °C` : '–', s.temp_max ? `at ${when(s.temp_max[1])}` : ''),
      fig('Energy, GPU only', `${s.energy_kwh} kWh`, s.watts_busy ? `about ${s.watts_busy} W while working` : '')));
    const z = s.zone_secs, total = z.normal + z.warm + z.hot + z.limit;
    const segs = [['normal', 'z-normal', 'good', 'Normal'], ['warm', 'z-warm', 'warning', 'Warm'], ['hot', 'z-hot', 'serious', 'Hot'], ['limit', 'z-limit', 'critical', 'At the limit']];
    let acc = 0;
    out.push(gauge({ title: 'Time in each temperature zone', lo: 0, hi: total, segs: segs.map(([k, cls]) => { acc += z[k]; return { to: acc, cls }; }),
      label: `Time in each zone: ${segs.map(([k, , , name]) => `${name} ${dur(z[k])}`).join(', ')}.` }));
    out.push(h('div', { class: 'zone-key' }, segs.filter(([k]) => z[k] > 0 || k === 'normal').map(([k, , kind, name]) => status(kind, `${name}: ${dur(z[k])}`))));
  }
  const progs = s.programs.length ? h('div', { class: 'rows' }, s.programs.map((p) => h('div', { class: 'row' }, h('i', { class: 'sw', style: { background: colorOf(p.name, s.colors || (S.st && S.st.colors)) } }),
    h('div', { class: 'name', text: p.name }), h('div', { class: 'fig', text: dur(p.secs) })))) : h('p', { class: 'empty', text: 'No AI work in this time.' });
  const ev = s.events.slice(-8).reverse();
  const lines = ev.length ? h('div', {}, ev.map((l) => h('div', { class: 'log' }, h('div', { class: 'line' }, h('time', { text: clock(l[0]) }), h('span', { text: l[1], 'aria-hidden': 'true' }), h('span', { text: l[2] })))),
    s.events.length > ev.length ? h('p', { class: 'hint', text: `And ${s.events.length - ev.length} more lines, under What happened.` }) : null) : h('p', { class: 'empty', text: 'Nothing was noted.' });
  out.push(h('div', { class: 'sum-cols' }, h('div', {}, h('p', { class: 'group-title', text: 'Who used the GPU' }), progs), h('div', {}, h('p', { class: 'group-title', text: 'What happened, latest first' }), lines)));
  box.replaceChildren(...out);
}

// ---------- copying a command ----------
function codeBlock(text) {
  const btn = h('button', { type: 'button', class: 'quiet', text: 'Copy', onclick: async () => {
    try { await navigator.clipboard.writeText(text); } catch (e) {
      const sel = window.getSelection(), range = document.createRange();
      range.selectNodeContents(pre); sel.removeAllRanges(); sel.addRange(range);
      try { document.execCommand('copy'); } catch (e2) { /* the text stays selected for a manual copy */ }
    }
    btn.textContent = 'Copied';
    setTimeout(() => { btn.textContent = 'Copy'; }, 1800);
  } });
  const pre = h('pre', { text });
  return h('div', { class: 'code' }, pre, btn);
}
function checkList(items) {
  const LEVEL = { good: 'good', warning: 'warning', critical: 'critical', note: 'off' };
  return h('div', { class: 'checks' }, items.map((it) => h('div', { class: 'check' }, shape(LEVEL[it.level] || 'off'), h('div', {}, h('b', { text: it.title }), h('span', { text: it.text }),
    it.fix ? h('details', { class: 'fix' }, h('summary', { text: `How to close it: ${it.fix.title}` }), h('span', { text: `${it.fix.where}:` }), codeBlock(it.fix.script)) : null))));
}

// ---------- security check ----------
async function runSecurity() {
  if (M.secBusy) return;
  M.secBusy = true;
  renderSecurity();
  const d = await post({ action: 'security_check' });
  M.secBusy = false;
  if (d && d.result) M.security = d.result;
  else if (d) toast(cap1(d.message || 'The check did not work.'), true);
  renderSecurity();
}
function renderSecurity() {
  const s = M.security, box = $('security'), btn = $('security-run');
  btn.disabled = M.secBusy;
  btn.textContent = M.secBusy ? 'Checking…' : s ? 'Check again' : 'Check now';
  if (M.secBusy && !s) { box.replaceChildren(h('p', { class: 'empty', text: 'Looking at both machines. This takes a few seconds.' })); return; }
  if (!s) { box.replaceChildren(h('p', { class: 'empty', text: s === undefined ? '' : 'Not checked yet.' })); return; }
  const bad = s.items.filter((i) => i.level === 'warning' || i.level === 'critical').length;
  const head = h('div', { class: 'verdict', style: { marginTop: '12px' } }, shape(s.level === 'good' ? 'good' : s.level), h('span', { text: bad ? `${bad} ${bad === 1 ? 'thing is' : 'things are'} open wider than needed` : 'Nothing is open wider than it needs to be' }));
  const mac = s.items.filter((i) => i.where === 'mac'), pc = s.items.filter((i) => i.where !== 'mac');
  box.replaceChildren(head, h('p', { class: 'hint', text: `Checked ${when(s.at)}.` }),
    h('p', { class: 'group-title', text: 'This Mac' }), checkList(mac), h('p', { class: 'group-title', text: 'The GPU machine' }), checkList(pc));
}

// ---------- connecting a GPU machine ----------
let guideTimer = null;
async function loadGuide() {
  const c = M.conn;
  try { M.guide = await fetchJSON(api(`/api/guide?os=${c.os}&host=${encodeURIComponent(c.host)}&user=${encodeURIComponent(c.user)}`)); } catch (e) { return; }
  renderConnectSteps();
}
function renderConnect() {
  const box = $('connect');
  if (!M.guideOpen) {
    box.replaceChildren(
      h('p', { class: 'hint', text: 'Any Windows or Linux computer with an NVIDIA card, on your Wi-Fi or by cable. This Mac signs in with a key instead of a password, and the other machine is told to accept this Mac and nobody else. The app prepares everything; one command is run once on the other machine.' }),
      h('p', { style: { marginTop: '12px' } }, h('button', { class: 'btn', text: 'Start', onclick: () => { M.guideOpen = true; renderConnect(); loadGuide(); } })),
      h('p', { class: 'hint', style: { marginTop: '12px' }, text: 'Good to know: a graphics card in a Thunderbolt box cannot be used by a Mac with an Apple chip, so the card has to sit in a computer of its own. This app controls one GPU machine at a time.' }));
    return;
  }
  const c = M.conn;
  const set = (k) => (e) => { c[k] = e.target.value.trim(); M.test = null; clearTimeout(guideTimer); guideTimer = setTimeout(loadGuide, 350); };
  box.replaceChildren(
    h('div', { class: 'fields' },
      h('label', {}, 'It runs', h('select', { onchange: set('os') }, h('option', { value: 'windows', selected: c.os === 'windows', text: 'Windows' }), h('option', { value: 'linux', selected: c.os === 'linux', text: 'Linux (Ubuntu, Debian)' }))),
      h('label', {}, 'Its address on your network', h('input', { type: 'text', value: c.host, placeholder: '192.168.1.50', maxlength: 60, autocomplete: 'off', spellcheck: 'false', oninput: set('host') })),
      h('label', {}, 'Your user name on it', h('input', { type: 'text', value: c.user, placeholder: 'your-name', maxlength: 32, autocomplete: 'off', spellcheck: 'false', oninput: set('user') }))),
    h('div', { id: 'connect-steps' }));
  renderConnectSteps();
}
function renderConnectSteps() {
  const box = $('connect-steps'), g = M.guide, c = M.conn;
  if (!box || !g) return;
  const steps = [];
  const hasKey = g.keys && g.keys.length;
  steps.push(h('div', { class: 'step' }, h('div', {}, h('b', { text: hasKey ? 'This Mac has its key' : 'Give this Mac a key' }),
    h('p', { text: hasKey ? `It signs in with ${g.key_file}. The secret half never leaves this Mac; only the public half goes into the command below.` : 'A key is a pair of files. The secret half stays on this Mac; the public half is what the other machine learns to trust. No password is used.' }),
    hasKey ? null : h('p', {}, h('button', { class: 'btn', text: 'Create the key', onclick: async () => { const d = await post({ action: 'make_key' }); toast(cap1((d && d.message) || 'Done'), !(d && d.ok)); loadGuide(); } })))));
  steps.push(h('div', { class: 'step' }, h('div', {}, h('b', { text: 'Run one command on the other machine' }), h('p', { text: g.device_where }),
    g.device.map((x) => h('div', {}, codeBlock(x.script), h('p', { text: x.does }))),
    h('p', { text: `This Mac's address is ${g.mac_address}. If your router ever gives the Mac another address, run the command again with the new one.` }))));
  const t = M.test;
  steps.push(h('div', { class: 'step' }, h('div', {}, h('b', { text: 'Test the connection' }),
    h('p', { text: 'Checks from this Mac that the key is accepted, that passwords are refused, who the firewall lets in, and that the graphics card answers.' }),
    h('p', {}, h('button', { class: 'btn', disabled: M.testBusy || !c.host || !c.user, text: M.testBusy ? 'Testing…' : t ? 'Test again' : 'Test the connection', onclick: async () => {
      M.testBusy = true; renderConnectSteps();
      const d = await post({ action: 'test_connection', host: c.host, user: c.user, os: c.os });
      M.testBusy = false; M.test = (d && d.result) || { ok: false, items: [{ level: 'warning', title: 'The test did not run', text: (d && d.message) || '' }] };
      renderConnectSteps();
    } })),
    !c.host || !c.user ? h('p', { text: 'Fill in the address and the user name above first.' }) : null,
    t ? checkList(t.items) : null)));
  steps.push(h('div', { class: 'step' }, h('div', {}, h('b', { text: 'Use this machine' }),
    h('p', { text: c.os === 'linux' ? 'A Linux machine can be connected and checked from here. Waking it, putting it to sleep and the live readings are not ready for Linux yet.'
      : `Saves the machine as the one this app controls${g.current ? ` (now: ${g.current})` : ''}. The old settings are kept in a backup file next to config.json.` }),
    c.os === 'linux' ? null : h('p', {}, h('button', { class: 'btn', disabled: !(t && t.ok), text: 'Use this machine', onclick: () => dialog('Use this machine?',
      [h('p', { text: `This app will control ${c.host} from now on${g.current ? ` instead of ${g.current}` : ''}. Afterwards run ./install.sh once more in the tool's folder so every part picks it up.` })], 'Use it',
      async () => { const d = await post({ action: 'save_device', host: c.host, user: c.user, os: c.os }); toast(cap1((d && d.message) || 'Done'), !(d && d.ok)); }) })),
    c.os !== 'linux' && !(t && t.ok) ? h('p', { text: 'Ready when every line of the test is green.' }) : null)));
  box.replaceChildren(h('div', { class: 'steps' }, steps));
}

// ---------- the demo ----------
function renderDemoBar(d) {
  const bar = $('demo-bar');
  if (!d.demo) { bar.hidden = true; return; }
  if (!bar.hidden) return;
  bar.hidden = false;
  bar.replaceChildren('Demo with made-up data. Nothing here touches a real machine.',
    ...['working', 'hot', 'guard', 'gaming', 'quiet', 'idle', 'asleep'].map((x) => h('a', { href: `?scene=${x}`, 'aria-current': String(x === d.demo), text: x })));
}

// ---------- settings: every switch in one place ----------
function settingsDialog() {
  const dlg = $('dlg');
  const go = (id) => { dlg.close('cancel'); const el = $(id); if (el) el.closest('section').scrollIntoView({ behavior: 'smooth', block: 'start' }); };
  const draw = () => {
    const d = S.st;
    if (!d) return;
    const g = d.card.guard, set = d.settings;
    const save = (name, value) => { M.staticSig = ''; act({ action: 'setting', name, value }, 'Saving').then(() => setTimeout(() => { if (dlg.open && dlg.dataset.kind === 'settings') draw(); }, 700)); };
    const sw = (name, on, title, hint) => h('label', { class: 'switch-row' },
      h('input', { type: 'checkbox', checked: on, onchange: (e) => save(name, e.target.checked) }),
      h('span', {}, h('strong', { text: title }), h('span', { class: 'hint', text: hint })));
    const slider = h('input', { type: 'range', min: g.min, max: g.max, step: 1, value: g.temp, 'aria-label': 'Heat guard temperature', disabled: !g.on });
    const shown = h('b', { text: `${g.temp} °C` });
    slider.addEventListener('input', () => { shown.textContent = `${slider.value} °C`; });
    slider.addEventListener('change', () => save('heat_guard_temp', Number(slider.value)));
    const row = (k, v, btn) => h('div', { class: 'set-row' }, h('span', { text: k }), h('b', { text: v }), btn || h('span'));
    const link = (text, fn) => h('button', { type: 'button', class: 'quiet', text, onclick: fn });
    const md = d.modes, onLines = md.schedule.filter((w) => w.on).length;
    dlg.replaceChildren(h('form', { method: 'dialog' },
      h('h3', { text: 'Settings' }),
      h('h4', { text: 'Protect the card' }),
      sw('heat_guard', g.on, 'Heat guard', `Pauses projects at ${g.temp} °C and lets them carry on at ${g.resume} °C.`),
      h('div', { class: 'slider' }, h('span', { text: `${g.min} °C` }), slider, shown),
      sw('notify_alerts', !!set.notify_alerts, 'Tell me when something needs attention', 'A notification on this Mac when the GPU is hot, slows itself down, or a drive on the PC is nearly full.'),
      h('div', { class: 'set-list' },
        row('Power limit', d.cap_watts ? `${d.cap_watts} W` : 'none kept', link('Change', () => go('zones')))),
      h('h4', { text: 'Sharing the GPU' }),
      sw('auto_yield', !!set.auto_yield, 'Step aside for games and video tools', 'When a program at the PC starts using the GPU, projects wait, and carry on by themselves when it stops.'),
      h('div', { class: 'set-list' },
        row('Modes', `${md.modes.map((m) => m.icon).join(' ')}  ${md.modes.length} made`, link('Change', () => { dlg.close('cancel'); setTimeout(modesDialog, 50); })),
        row('By the clock', onLines ? `${onLines} of ${md.schedule.length} switched on` : 'nothing starts by itself', link('Change', () => go('modes'))),
        row('Who goes first', `${d.programs.length} programs`, link('Show', () => go('order')))),
      h('h4', { text: 'This setup' }),
      h('div', { class: 'set-list' },
        row('GPU machine', `${d.machine.name} (${d.machine.os === 'linux' ? 'Linux' : 'Windows'})`, link('Connect another', () => go('connect'))),
        row('Graphics card', d.card.board || d.card.name || 'not read yet'),
        row('Security', M.security && M.security.at ? `checked ${when(M.security.at)}` : 'not checked yet', link('Check', () => { go('security'); runSecurity(); }))),
      h('p', { class: 'hint', style: { marginTop: '12px' }, text: 'The menu bar app, this app and the background parts are installed together by install.sh in the ai-hub folder, and removed together by uninstall.sh. Addresses and ports are in config.json.' }),
      h('div', { class: 'actions' }, h('button', { class: 'btn primary', text: 'Done', value: 'cancel' }))));
  };
  dlg.className = 'wide';
  dlg.dataset.kind = 'settings';
  dlg.onclose = () => { dlg.className = ''; dlg.dataset.kind = ''; if (location.hash === '#settings') history.replaceState(null, '', location.pathname + location.search); };
  draw();
  if (!dlg.open) dlg.showModal();
}
window.openSettings = settingsDialog;

function startMore() {
  window.addEventListener('hashchange', () => { if (location.hash === '#settings') settingsDialog(); });
  if (location.hash === '#settings') { const wait = setInterval(() => { if (S.st) { clearInterval(wait); settingsDialog(); } }, 200); }
  pressedGroup($('period'), PERIODS, () => M.period, (v) => { M.period = v; loadSummary(); });
  $('modes-edit').addEventListener('click', modesDialog);
  $('security-run').addEventListener('click', runSecurity);
  fetchJSON(api('/api/security')).then((s) => { M.security = s; renderSecurity(); }).catch(() => { M.security = null; renderSecurity(); });
  renderConnect();
  loadSummary();
  setInterval(() => { if (!document.hidden) loadSummary(); }, 300000);
}
start();
