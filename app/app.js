'use strict';
/* 5090 Control: the page's logic. Everything shown comes from /api/* on this Mac.
   Names of programs and models are outside text: they are only ever placed with textContent. */

const TOKEN = document.querySelector('meta[name="hub-token"]').content;
const NS = 'http://www.w3.org/2000/svg';
const UNNAMED = 'Before names were kept';
const $ = (id) => document.getElementById(id);
const SCENE = new URLSearchParams(location.search).get('scene') || '';   // only used by the demo (control_app.py --demo)
const api = (path) => (SCENE ? `${path}${path.includes('?') ? '&' : '?'}scene=${encodeURIComponent(SCENE)}` : path);
const S = { st: null, live: [], range: '6h', hist: null, usage: null, timeline: [], timelineAt: -1, logFilter: 'all',
            pending: '', tables: { history: false, usage: false }, offline: false, cross: null };

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  setAttrs(el, attrs);
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k.nodeType ? k : document.createTextNode(String(k)));
  return el;
}
function sv(tag, attrs, ...kids) {
  const el = document.createElementNS(NS, tag);
  setAttrs(el, attrs);
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k.nodeType ? k : document.createTextNode(String(k)));
  return el;
}
function setAttrs(el, attrs) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'text') el.textContent = v;
    else if (k === 'style') Object.assign(el.style, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
}

// ---------- words and numbers ----------
const pad = (n) => String(n).padStart(2, '0');
const clock = (ts) => { const d = new Date(ts * 1000); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const dayShort = (d) => `${DAYS[d.getDay()]} ${d.getDate()}`;
function dayLong(ts) {
  const d = new Date(ts * 1000), now = new Date();
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
  return days === 0 ? 'Today' : days === 1 ? 'Yesterday' : `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}
const when = (ts) => (dayLong(ts) === 'Today' ? clock(ts) : `${dayLong(ts)} ${clock(ts)}`);
function dur(secs) {
  secs = Math.max(0, Math.round(secs));
  if (secs < 60) return `${secs} s`;
  if (secs < 3600) return `${Math.round(secs / 60)} min`;
  const mins = Math.round(secs / 60), hh = Math.floor(mins / 60), mm = mins % 60;
  return hh >= 48 ? `${Math.round(secs / 86400)} days` : `${hh} h ${mm} min`;
}
const hoursText = (x) => (x < 0.05 ? (x > 0 ? 'under 3 min' : '0') : x < 1 ? `${Math.round(x * 60)} min` : `${x.toFixed(1)} h`);
const list = (a) => (a.length <= 1 ? a.join('') : `${a.slice(0, -1).join(', ')} and ${a[a.length - 1]}`);
const cap1 = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const uniq = (a) => [...new Set(a)];
const groupOf = (name) => (name && (name.startsWith('At the PC: ') || name.startsWith('AI used ')) ? 'At the PC' : name);
const colorOf = (name, colors) => { const s = colors && colors[groupOf(name)]; return s ? `var(--s${s})` : 'var(--mute)'; };

function shape(kind) {
  const fill = { good: 'var(--good)', warning: 'var(--warning)', serious: 'var(--serious)', critical: 'var(--critical)', off: 'var(--mute)' }[kind];
  const g = sv('svg', { viewBox: '0 0 10 10', 'aria-hidden': 'true' });
  if (kind === 'warning') g.append(sv('polygon', { points: '5,0.6 9.8,9.4 0.2,9.4', fill }));
  else if (kind === 'serious') g.append(sv('polygon', { points: '5,0 10,5 5,10 0,5', fill }));
  else if (kind === 'critical') g.append(sv('rect', { x: 0.5, y: 0.5, width: 9, height: 9, rx: 1.5, fill }));
  else g.append(sv('circle', { cx: 5, cy: 5, r: 4.5, fill }));
  return g;
}
const status = (kind, text) => h('span', { class: 'status' }, shape(kind), text);

// ---------- tooltip, toasts, dialogs ----------
function showTip(x, y, nodes) {
  const tip = $('tip');
  tip.replaceChildren(...nodes);
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(window.innerWidth - r.width - 8, x + 14))}px`;
  tip.style.top = `${Math.max(8, Math.min(window.innerHeight - r.height - 8, y + 14))}px`;
}
const hideTip = () => { $('tip').hidden = true; };
const tipRow = (color, value, label) => h('div', { class: 'r' }, h('i', { style: { background: color || 'transparent' } }), h('b', { text: value }), h('span', { text: label }));

function toast(text, bad) {
  const t = h('div', { class: bad ? 'toast bad' : 'toast', text });
  $('toasts').append(t);
  setTimeout(() => t.remove(), bad ? 7000 : 3500);
}

function dialog(title, body, okText, onOk) {
  const dlg = $('dlg');
  const ok = h('button', { class: 'btn primary', text: okText, value: 'ok' });
  const form = h('form', { method: 'dialog' }, h('h3', { text: title }), ...body,
    h('div', { class: 'actions' }, h('button', { class: 'btn', text: 'Cancel', value: 'cancel' }), ok));
  dlg.replaceChildren(form);
  dlg.onclose = () => { if (dlg.returnValue === 'ok') onOk(form); };
  dlg.returnValue = '';
  dlg.showModal();
}

// ---------- commands ----------
const DONE = { stop: 'AI tasks stopped', resume: 'AI tasks resumed', reserve: 'The GPU is reserved', wake: 'The PC is awake',
               sleep: 'The PC is going to sleep', shutdown: 'The PC is shutting down', setting: 'Saved', forget: 'Removed from the list',
               restart: 'The PC is restarting', modes_save: 'Saved' };
async function act(body, busy) {
  S.pending = busy || 'Working';
  renderControls(true);
  try {
    const r = await fetch('/api/do', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Hub-Token': TOKEN }, body: JSON.stringify(body) });
    const d = await r.json();
    if (d.error === 'reload') { location.reload(); return; }
    if (d.ok) toast(S.st && S.st.demo ? d.message : DONE[body.action] || cap1(d.message || 'Done'));
    else toast(cap1(d.message || d.error || 'It did not work.'), true);
  } catch (e) {
    toast('The control app is not answering.', true);
  }
  S.pending = '';
  pollNow();
}
// The same, for buttons that show their own result (the security check, testing a connection).
async function post(body) {
  try {
    const r = await fetch('/api/do', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Hub-Token': TOKEN }, body: JSON.stringify(body) });
    const d = await r.json();
    if (d.error === 'reload') { location.reload(); return null; }
    return d;
  } catch (e) {
    return { ok: false, message: 'The control app is not answering.' };
  }
}

function reserveDialog() {
  const choice = (v, label, checked) => h('label', {}, h('input', { type: 'radio', name: 'when', value: v, checked }), label);
  dialog('Reserve the GPU', [
    h('p', { text: 'Projects wait and the AI models leave the GPU, so a game or a video tool gets all of it. Live questions still work. Projects carry on by themselves when the time is up.' }),
    h('div', { class: 'choices' }, choice('1h', '1 hour'), choice('2h', '2 hours', true), choice('3h', '3 hours'), choice('4h', '4 hours'), choice('8h', '8 hours')),
    h('label', {}, 'What for (you can leave this empty)', h('input', { type: 'text', name: 'why', maxlength: 60, placeholder: 'video export' })),
  ], 'Reserve the GPU', (form) => act({ action: 'reserve', when: form.elements.when.value, why: form.elements.why.value }, 'Reserving'));
}
function restartDialog() {
  dialog('Restart the PC?', [h('p', { text: 'Everything on the PC closes and it starts again, which takes a minute or two. Work that was running is lost; projects try again by themselves.' })],
    'Restart', () => act({ action: 'restart' }, 'Restarting'));
}
function shutdownDialog() {
  dialog('Shut down the PC?', [h('p', { text: 'Everything on the PC closes. Programs that need the GPU try to wake it again; if it does not start by itself, use its power button.' })],
    'Shut down', () => act({ action: 'shutdown' }, 'Shutting down'));
}

// ---------- headline and buttons ----------
function headline(d) {
  const pc = d.pc, hold = d.hold, hub = d.hub;
  const working = uniq((hub.working || []).map((w) => w.client));
  const waiting = uniq((hub.waiting || []).map((w) => w.client));
  const apps = Object.entries(pc.direct || {}).filter(([, v]) => !v.ai).map(([k]) => k);
  const models = pc.loaded && pc.loaded.length ? `Model in memory: ${list(pc.loaded)}.` : '';
  if (hold) {
    const mode = d.modes && d.modes.active && d.modes.modes.find((m) => m.id === d.modes.active);
    if (mode) return [`${mode.name} ${hold.until ? `until ${when(hold.until)}` : 'is on'}`, `Projects wait and the GPU is free for you. Live questions still work.${d.cap_watts ? ` The power limit stays at ${d.cap_watts} W.` : ''}`];
    if (hold.kind === 'heat') return ['The heat guard has paused projects', `${cap1(hold.why || 'the GPU got hot')}. Projects carry on by themselves when it has cooled to ${d.card.guard.resume} °C. To let them carry on now, press Resume AI tasks.`];
    if (hold.kind === 'auto') return ['Projects are waiting for the PC', `${cap1(hold.why || 'a program at the PC is using the GPU')}. Projects carry on by themselves when it stops. To let them carry on now, press Resume AI tasks.`];
    const until = hold.until ? `until ${when(hold.until)}` : 'until you press Resume';
    if (hold.kind === 'reserve') return [`The GPU is reserved ${until}`, `${hold.why ? `For: ${hold.why}. ` : ''}Projects wait, live questions still work.`];
    return [`AI tasks are stopped ${until}`, hold.until ? 'Projects carry on by themselves at that time.' : `Stopped ${dur(d.now - hold.since)} ago. Projects do nothing until you press Resume AI tasks.`];
  }
  if (pc.state === 'waking') return ['The PC is waking up', 'This takes about a minute.'];
  if (pc.state !== 'awake') {
    const since = pc.since ? ` since ${when(pc.since)}` : '';
    return [pc.state === 'off' ? 'The PC is switched off' : pc.certain === false ? 'The PC is asleep or switched off' : 'The PC is asleep',
      `Quiet${since}. It wakes by itself when a program needs the GPU.`];
  }
  if (working.length) return [`Working for ${list(working)}`, [models, waiting.length ? `Waiting: ${list(waiting)}.` : ''].filter(Boolean).join(' ')];
  if (apps.length) return [`${list(apps)} ${apps.length > 1 ? 'are' : 'is'} using the GPU at the PC`, 'Noted from the PC itself. Projects are not paused for it.'];
  const now = reading(d);
  if (now && (now.util || 0) > 25) return ['The GPU is busy', 'Nothing is being sent through the Mac right now.'];
  return ['Awake, nothing is using the GPU', `${models} If the Mac woke the PC, it goes back to sleep after a few minutes without work.`.trim()];
}

let controlsSig = '';
function renderControls(force) {
  const d = S.st;
  if (!d) return;
  const box = $('controls');
  const sig = JSON.stringify([d.pc.state, d.hold && d.hold.kind, S.pending, d.webui, d.modes && d.modes.modes]);
  if (!force && (sig === controlsSig || box.querySelector('details[open]'))) return;
  controlsSig = sig;
  const busy = !!S.pending;
  const kids = [];
  const menu = (label, items, cls) => h('details', { class: 'menu' }, h('summary', { class: `btn ${cls || ''}`, role: 'button', text: label }), h('div', { class: 'menu-items' }, items));
  const item = (label, fn) => h('button', { type: 'button', text: label, onclick: (e) => { e.target.closest('details').open = false; fn(); } });
  if (busy) kids.push(h('button', { class: 'btn primary', disabled: true, text: `${S.pending}…` }));
  else if (d.hold) kids.push(h('button', { class: 'btn primary', text: 'Resume AI tasks', onclick: () => act({ action: 'resume' }, 'Resuming') }));
  else {
    kids.push(menu('Stop AI tasks', [
      item('For 1 hour', () => act({ action: 'stop', when: '1h' }, 'Stopping')),
      item('For 3 hours', () => act({ action: 'stop', when: '3h' }, 'Stopping')),
      item('Until 7 in the morning', () => act({ action: 'stop', when: '07:00' }, 'Stopping')),
      item('Until I press Resume', () => act({ action: 'stop' }, 'Stopping')),
      h('div', { class: 'note', text: 'Stops what is running now and keeps projects off the GPU.' }),
    ]));
    kids.push(menu('Modes', [
      ...((d.modes && d.modes.modes) || []).map((m) => item(`${m.icon} ${m.name}, ${m.hours} h`, () => act({ action: 'mode', id: m.id }, 'Starting'))),
      item('Reserve for another time', reserveDialog),
      h('div', { class: 'note', text: 'Projects wait and the AI models leave the GPU, so a game or your own work gets all of it. The power limit is not changed.' }),
    ]));
  }
  if (d.pc.state === 'awake') kids.push(h('button', { class: 'btn', disabled: busy, text: 'Put to sleep', onclick: () => act({ action: 'sleep' }, 'Going to sleep') }));
  else kids.push(h('button', { class: 'btn', disabled: busy || d.pc.state === 'waking', text: d.pc.state === 'waking' ? 'Waking' : 'Wake up', onclick: () => act({ action: 'wake' }, 'Waking') }));
  kids.push(menu('More', [
    item(`Open ${d.webui.name}`, () => window.open(`http://localhost:${d.webui.port}`, '_blank', 'noopener')),
    item('Free the GPU\'s memory', () => act({ action: 'unload' }, 'Unloading')),
    item('Restart the PC', restartDialog),
    item('Shut down the PC', shutdownDialog),
    h('div', { class: 'note', text: 'Freeing the memory takes the AI models off the GPU. They load again when the next question comes.' }),
  ]));
  kids.push(h('button', { class: 'btn', text: 'Settings', onclick: () => settingsDialog() }));
  box.replaceChildren(...kids);
}

// ---------- the instrument strip ----------
const TILES = [
  { key: 'temp', i: 1, label: 'Temperature', unit: '°C', dom: (d) => [30, d.card.zones.max + 2] },
  { key: 'watts', i: 2, label: 'Power', unit: 'W', dom: (d) => [0, powerLimit(d) * 1.15], meter: true },
  { key: 'util', i: 3, label: 'Busy', unit: '%', dom: () => [0, 100] },
  { key: 'mem', i: 4, label: 'Memory in use', unit: 'GB', dom: (d) => [0, d.pc.gpu_mem_total || 32607], meter: true },
  { key: 'fan', i: 5, label: 'Fan', unit: '%', dom: () => [0, 100] },
];
const powerLimit = (d) => d.pc.power_limit || d.cap_watts || d.card.power_default || d.card.tgp || 450;
function buildTiles() {
  $('tiles').replaceChildren(...TILES.map((t) => {
    t.value = h('span', { text: '–' });
    t.note = h('div', { class: 'note' });
    t.bar = t.meter ? h('i') : null;
    t.meterEl = t.meter ? h('div', { class: 'meter' }, t.bar) : null;
    t.line = sv('path', { class: 'dataline', 'vector-effect': 'non-scaling-stroke' });
    t.wash = sv('path', { class: 'datawash' });
    return h('div', { class: 'tile' }, h('div', { class: 'label', text: t.label }),
      h('div', { class: 'value' }, t.value, h('small', { text: t.unit })), t.note, t.meterEl,
      sv('svg', { class: 'spark', viewBox: '0 0 100 34', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, t.wash, t.line));
  }));
}
function reading(d) {
  if (d.pc.state !== 'awake') return null;
  const last = S.live[S.live.length - 1];
  if (last && d.now - last[0] < 12) return { temp: last[1], watts: last[2], util: last[3], mem: last[4], fan: last[5], live: true, at: last[0] };
  if (d.pc.gpu_temp == null) return null;
  return { temp: d.pc.gpu_temp, watts: d.pc.gpu_watts, util: d.pc.gpu_util, mem: d.pc.gpu_mem_used, fan: d.pc.gpu_fan, live: false, at: d.pc.updated };
}
function renderTiles(d) {
  const r = reading(d);
  $('tiles').classList.toggle('asleep', !r);
  const limit = powerLimit(d), total = d.pc.gpu_mem_total || d.card.vram_mb || 32607;
  const zone = r ? zoneOf(r.temp, d.card.zones) : null;
  for (const t of TILES) {
    const v = r ? r[t.key] : null;
    t.value.textContent = v == null ? '–' : t.key === 'mem' ? (v / 1000).toFixed(1) : Math.round(v);
    let note = '';
    if (!r) note = d.pc.state === 'awake' ? 'no reading yet' : 'PC is asleep';
    else if (t.key === 'temp') note = zone === 'limit' ? status('critical', 'At its limit') : zone === 'hot' ? status('serious', 'Hot') : zone === 'warm' ? status('warning', 'Warm, fine for hard work') : status('good', 'Normal');
    else if (t.key === 'watts') note = `of ${Math.round(limit)} W limit`;
    else if (t.key === 'util') note = v > 20 ? 'working' : 'idle';
    else if (t.key === 'mem') note = `of ${(total / 1000).toFixed(1)} GB`;
    else if (t.key === 'fan') note = v == null ? '' : v === 0 ? 'stopped, the GPU is cool' : 'spinning';
    t.note.replaceChildren(note);
    if (t.meter) {
      const ratio = v == null ? 0 : v / (t.key === 'watts' ? limit : total);
      t.bar.style.width = `${Math.min(100, ratio * 100).toFixed(1)}%`;
      t.meterEl.className = `meter${t.key === 'watts' && d.cap_watts && limit > d.cap_watts + 2 ? ' warn' : t.key === 'mem' && ratio > 0.97 ? ' warn' : ''}`;
    }
    // the last five minutes
    const [lo, hi] = t.dom(d), t0 = d.now - 300;
    let path = '', first = null, lastX = 0, prev = null;
    for (const s of S.live) {
      if (s[0] < t0 || s[t.i] == null) continue;
      const x = ((s[0] - t0) / 300) * 100, y = 32 - Math.max(0, Math.min(1, (s[t.i] - lo) / (hi - lo))) * 30;
      const gap = prev != null && s[0] - prev > 8;
      path += `${path && !gap ? 'L' : 'M'}${x.toFixed(2)},${y.toFixed(2)}`;
      if (first == null) first = x;
      lastX = x; prev = s[0];
    }
    t.line.setAttribute('d', path);
    t.wash.setAttribute('d', path && !path.slice(1).includes('M') ? `${path}L${lastX.toFixed(2)},34L${first.toFixed(2)},34Z` : '');
  }
}

// ---------- who is using it ----------
function renderUsing(d) {
  const pc = d.pc, hub = d.hub, out = [];
  const row = (color, name, meta, fig) => h('div', { class: 'row' }, h('i', { class: 'sw', style: { background: color } }),
    h('div', {}, h('div', { class: 'name', text: name }), meta ? h('div', { class: 'meta', text: meta }) : null), h('div', { class: 'fig', text: fig || '' }));
  out.push(h('p', { class: 'group-title', text: 'Through the Mac' }));
  const rows = [];
  for (const w of hub.working || []) rows.push(row(colorOf(w.client, d.colors), w.client, w.model, `working for ${dur(w.secs)}`));
  for (const w of hub.waiting || []) rows.push(row(colorOf(w.client, d.colors), w.client, `Waiting: ${w.why}`, `for ${dur(w.secs)}`));
  if (rows.length) out.push(h('div', { class: 'rows' }, rows));
  else out.push(h('p', { class: 'empty', text: hub.stale ? 'The controller is not answering.' : 'Nothing is being sent to the GPU right now.' }));
  if (hub.queued) out.push(h('p', { class: 'hint', text: `${hub.queued} more ${hub.queued === 1 ? 'request is' : 'requests are'} in line behind these.` }));

  out.push(h('p', { class: 'group-title', text: 'At the PC itself' }));
  const direct = Object.entries(pc.direct || {});
  if (pc.state !== 'awake') out.push(h('p', { class: 'empty', text: 'The PC is asleep.' }));
  else if (direct.length) out.push(h('div', { class: 'rows' }, direct.map(([name, v]) => row(colorOf('At the PC: x', d.colors), name,
    v.gone ? 'Finished. Projects carry on in a moment.' : v.ai ? 'Uses the AI on the PC directly, not through the Mac'
      : `${Math.round(v.util || 0)}% busy, ${((v.vram || 0) / 1000).toFixed(1)} GB of GPU memory`, `since ${clock(v.since)}`))));
  else out.push(h('p', { class: 'empty', text: 'No game, video tool or other program is using the GPU at the PC.' }));

  const procs = (pc.procs || []).filter((p) => p.vram >= 100);
  if (pc.state === 'awake' && procs.length) {
    const total = pc.gpu_mem_total || 32607;
    out.push(h('p', { class: 'group-title', text: `In the GPU's memory, checked ${dur(d.now - (pc.updated || d.now))} ago` }));
    out.push(h('div', { class: 'memlist' }, procs.map((p) => h('div', { class: 'memrow' },
      h('div', { text: p.kind === 'ai' ? `AI models${pc.loaded && pc.loaded.length ? `: ${list(pc.loaded)}` : ''}` : p.name }),
      h('div', { class: 'bar' }, h('i', { style: { width: `${Math.min(100, (p.vram / total) * 100).toFixed(1)}%` } })),
      h('div', { class: 'fig', text: `${(p.vram / 1000).toFixed(1)} GB` })))));
  }
  $('using').replaceChildren(...out);
}

// ---------- the order ----------
const RANKS = [['live', 'Live: answered first'], ['1', 'Priority 1'], ['2', 'Priority 2'], ['3', 'Priority 3'], ['4', 'Priority 4'],
               ['normal', 'Normal: takes turns'], ['last', 'Last: only when free'], ['off', 'Off: not allowed']];
const rankValue = (r) => (r === 0 ? 'live' : r >= 99 ? 'off' : r === 5 ? 'normal' : r > 5 ? 'last' : String(r));
function renderOrder(d) {
  const box = $('order');
  if (box.contains(document.activeElement) && document.activeElement.tagName === 'SELECT') return;
  box.replaceChildren(...d.programs.map((p) => {
    const select = h('select', { 'aria-label': `Place in the order for ${p.name}`, onchange: (e) => act({ action: 'priority', name: p.name, rank: e.target.value }, 'Saving') },
      RANKS.map(([v, label]) => h('option', { value: v, selected: v === rankValue(p.rank), text: label })));
    const used = p.today_requests ? `Today: ${dur(p.today_secs)} of GPU time, ${p.today_requests.toLocaleString('en')} ${p.today_requests === 1 ? 'request' : 'requests'}` : p.last_used ? `Last used ${when(p.last_used)}` : 'Not used yet';
    return h('div', { class: 'order-row' }, h('i', { class: 'sw', style: { background: colorOf(p.name, d.colors) } }),
      h('div', {}, h('div', { class: 'name' }, p.name, p.new ? h('span', { class: 'badge', text: 'New, choose its place' }) : null),
        h('div', { class: 'hint', text: [p.what || (p.seen_as ? `Runs ${p.seen_as}` : ''), used].filter(Boolean).join('. ') })), select);
  }));
  const sw = $('auto-yield');
  if (document.activeElement !== sw) sw.checked = !!d.settings.auto_yield;
}

// ---------- GPU time by program (stacked columns, one per day) ----------
function usagePrograms(u) {
  const slot = (p) => (p.name === UNNAMED ? 98 : u.colors[p.name] || 99);
  return u.programs.filter((p) => p.hours.some((x) => x > 0)).sort((a, b) => slot(a) - slot(b));
}
function renderUsage() {
  const u = S.usage, box = $('usage');
  if (!u) return;
  const progs = usagePrograms(u), n = u.days.length;
  if (!progs.length) { box.replaceChildren(h('p', { class: 'empty', text: 'No AI work in the last 14 days.' })); return; }
  const dates = u.days.map((s) => new Date(`${s}T12:00:00`));
  const totals = u.days.map((_, i) => progs.reduce((a, p) => a + p.hours[i], 0));
  if (S.tables.usage) {
    const t = h('table', { class: 'data' }, h('thead', {}, h('tr', {}, h('th', { text: 'Day' }), progs.map((p) => h('th', { text: p.name })), h('th', { text: 'Total' }))),
      h('tbody', {}, u.days.map((_, i) => h('tr', {}, h('td', { text: `${dayShort(dates[i])} ${MONTHS[dates[i].getMonth()]}` }),
        progs.map((p) => h('td', { text: hoursText(p.hours[i]) })), h('td', { text: hoursText(totals[i]) }))).reverse()));
    box.replaceChildren(h('div', { class: 'table-scroll' }, t));
    return;
  }
  const W = Math.max(320, box.clientWidth), H = 210, ml = 38, mr = 8, mt = 16, mb = 24, pw = W - ml - mr, ph = H - mt - mb;
  const max = [2, 4, 8, 12, 16, 24].find((m) => m >= Math.max(...totals)) || 24;
  const svg = sv('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': 'Hours of GPU time per day, by program. The same numbers are in the table view.' });
  for (let k = 0; k <= 4; k++) {
    const y = mt + ph - (k / 4) * ph;
    svg.append(sv('line', { class: k ? 'gridline' : 'axisline', x1: ml, x2: W - mr, y1: y, y2: y }), sv('text', { x: ml - 6, y: y + 4, 'text-anchor': 'end', text: `${(max * k) / 4} h` }));
  }
  const slotW = pw / n, bw = Math.min(24, slotW * 0.62), every = slotW < 44 ? 2 : 1;
  u.days.forEach((_, i) => {
    const cx = ml + slotW * (i + 0.5);
    let y = mt + ph;
    const parts = progs.filter((p) => p.hours[i] > 0);
    parts.forEach((p, k) => {
      const full = (p.hours[i] / max) * ph, hgt = Math.max(1, full - (k < parts.length - 1 ? 2 : 0)), top = y - full, x = cx - bw / 2;
      const r = k === parts.length - 1 ? Math.min(4, hgt) : 0;   // only the data end of the column is rounded
      svg.append(sv('path', { fill: colorOf(p.name, u.colors), d: `M${x},${top + hgt}V${top + r}Q${x},${top} ${x + r},${top}H${x + bw - r}Q${x + bw},${top} ${x + bw},${top + r}V${top + hgt}Z` }));
      y -= full;
    });
    if (i === n - 1 && totals[i] > 0) svg.append(sv('text', { x: cx, y: y - 5, 'text-anchor': 'middle', style: { fill: 'var(--ink)', fontWeight: 600 }, text: hoursText(totals[i]) }));
    if ((n - 1 - i) % every === 0) svg.append(sv('text', { x: cx, y: H - 6, 'text-anchor': 'middle', text: i === n - 1 ? 'Today' : dayShort(dates[i]) }));
    const label = `${dayShort(dates[i])} ${MONTHS[dates[i].getMonth()]}: ${parts.length ? parts.map((p) => `${p.name} ${hoursText(p.hours[i])}`).join(', ') : 'no AI work'}`;
    const tip = (e) => {
      const r = e.target.getBoundingClientRect();
      showTip(e.clientX || r.right, e.clientY || r.top, [h('div', { class: 't', text: `${dayShort(dates[i])} ${MONTHS[dates[i].getMonth()]}` }),
        ...(parts.length ? parts.slice().reverse().map((p) => tipRow(colorOf(p.name, u.colors), hoursText(p.hours[i]), `${p.name}, ${p.requests[i].toLocaleString('en')} ${p.requests[i] === 1 ? 'request' : 'requests'}`)) : [h('div', { text: 'No AI work' })])]);
    };
    svg.append(sv('rect', { class: 'col-hit', x: ml + slotW * i, y: mt, width: slotW, height: ph, tabindex: 0, role: 'img', 'aria-label': label, onpointermove: tip, onfocus: tip, onpointerleave: hideTip, onblur: hideTip }));
  });
  box.replaceChildren(svg, h('div', { class: 'legend' }, progs.map((p) => h('span', {}, h('i', { style: { background: colorOf(p.name, u.colors) } }), p.name))));
}

// ---------- GPU history: three small charts on one time axis, and who used it ----------
const RANGE_LABELS = [['1h', '1 hour'], ['6h', '6 hours'], ['24h', '24 hours'], ['7d', '7 days'], ['30d', '30 days']];
const TICK = { '1h': 600, '6h': 3600, '24h': 3 * 3600, '7d': 86400, '30d': 5 * 86400 };
function renderHistory() {
  const d = S.hist, box = $('history');
  if (!d || !S.st) return;
  const n = d.temp.length, cap = Math.round(powerLimit(S.st)), card = S.st.card, z = card.zones;
  const tAt = (i) => d.start + (i + 0.5) * d.step;
  const stamp = (ts) => (d.step >= 1800 ? `${dayShort(new Date(ts * 1000))}, ${clock(ts)}` : clock(ts));
  const whoAt = (i) => d.who.find((w) => i >= w[0] && i < w[1]);
  const holdAt = (ts) => d.holds.find((x) => ts >= x[0] && ts <= x[1]);
  const holdName = (k) => (k === 'reserve' ? 'Reserved' : k === 'auto' ? 'Projects stepped aside' : k === 'heat' ? 'Heat guard' : 'AI tasks stopped');
  if (S.tables.history) {
    const rows = [];
    for (let i = n - 1; i >= 0; i--) {
      const w = whoAt(i);
      if (d.temp[i] == null && !w) continue;
      rows.push(h('tr', {}, h('td', { text: stamp(tAt(i)) }), h('td', { text: d.temp[i] == null ? '' : `${d.temp[i]} °C` }), h('td', { text: d.watts[i] == null ? '' : `${d.watts[i]} W` }),
        h('td', { text: d.util[i] == null ? '' : `${d.util[i]}%` }), h('td', { text: d.mem[i] == null ? '' : `${d.mem[i]} GB` }), h('td', { text: w ? w[2] : '' })));
    }
    box.replaceChildren(h('div', { class: 'table-scroll' }, h('table', { class: 'data' },
      h('thead', {}, h('tr', {}, ['Time', 'Temperature', 'Power', 'Busy', 'Memory', 'Used by'].map((t) => h('th', { text: t })))), h('tbody', {}, rows))));
    return;
  }
  const W = Math.max(320, box.clientWidth), ml = 40, mr = 10, pw = W - ml - mr, H = 92, mt = 8;
  const X = (i) => ml + ((i + 0.5) / n) * pw;
  const charts = [
    { key: 'temp', title: 'Temperature', note: 'highest in each step', unit: ' °C', dom: [30, Math.max(90, z.max)], ticks: [30, 50, 70, 90],
      ref: card.guard.on ? [card.guard.temp, `Heat guard, ${card.guard.temp} °C`] : [z.hot, `Hot from ${z.hot} °C`] },
    { key: 'watts', title: 'Power', note: 'average', unit: ' W', dom: [0, Math.max(480, cap + 60)], ticks: [0, 150, 300, 450], ref: [cap, `Limit, ${cap} W`] },
    { key: 'util', title: 'Busy', note: 'average', unit: '%', dom: [0, 100], ticks: [0, 50, 100] },
  ];
  const wrap = h('div', { class: 'history-wrap', tabindex: 0, role: 'group', 'aria-label': 'GPU history charts. Use the left and right arrow keys to read values; the same numbers are in the table view.' });
  for (const c of charts) {
    const [lo, hi] = c.dom, Y = (v) => mt + (H - mt) * (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo));
    const svg = sv('svg', { class: 'chart', viewBox: `0 0 ${W} ${H + 4}`, height: H + 4, 'aria-hidden': 'true' });
    for (const t of c.ticks) svg.append(sv('line', { class: t === lo ? 'axisline' : 'gridline', x1: ml, x2: W - mr, y1: Y(t), y2: Y(t) }), sv('text', { x: ml - 6, y: Y(t) + 4, 'text-anchor': 'end', text: t }));
    const vals = d[c.key];
    let i = 0;
    while (i < n) {                                     // one stroke per unbroken stretch: the line stops where the PC slept
      if (vals[i] == null) { i++; continue; }
      let j = i, path = '';
      while (j < n && vals[j] != null) { path += `${j === i ? 'M' : 'L'}${X(j).toFixed(1)},${Y(vals[j]).toFixed(1)}`; j++; }
      if (j - i === 1) svg.append(sv('circle', { cx: X(i), cy: Y(vals[i]), r: 2, fill: 'var(--s1)' }));
      else svg.append(sv('path', { class: 'datawash', d: `${path}L${X(j - 1).toFixed(1)},${H}L${X(i).toFixed(1)},${H}Z` }), sv('path', { class: 'dataline', d: path }));
      i = j;
    }
    if (c.ref) svg.append(sv('line', { class: 'refline', x1: ml, x2: W - mr, y1: Y(c.ref[0]), y2: Y(c.ref[0]) }), sv('text', { x: W - mr, y: Y(c.ref[0]) - 5, 'text-anchor': 'end', text: c.ref[1] }));
    c.cross = sv('line', { class: 'cross', y1: mt, y2: H, visibility: 'hidden' });
    c.dot = sv('circle', { class: 'dot', r: 4.5, visibility: 'hidden' });
    c.Y = Y;
    svg.append(c.cross, c.dot);
    const last = [...vals].reverse().find((v) => v != null);
    wrap.append(h('div', { class: 'chart-title' }, h('span', {}, h('b', { text: c.title }), `, ${c.note}`), h('span', { text: last == null ? '' : `latest ${last}${c.unit}` })), svg);
  }
  // who used it, and when it was stopped or reserved
  const SH = 44, strip = sv('svg', { class: 'chart', viewBox: `0 0 ${W} ${SH}`, height: SH, 'aria-hidden': 'true' });
  const BX = (b) => ml + (b / n) * pw;
  strip.append(sv('rect', { x: ml, y: 2, width: pw, height: 10, rx: 5, fill: 'var(--surface-2)' }));
  for (const w of d.who) {
    const x = BX(w[0]) + 1, width = Math.max(1.5, BX(w[1]) - BX(w[0]) - 2);
    strip.append(sv('rect', { x, y: 2, width, height: 10, rx: Math.min(5, width / 2), fill: colorOf(w[2], d.colors) }));
  }
  for (const x of d.holds) {
    const x0 = ml + ((x[0] - d.start) / (d.end - d.start)) * pw, x1 = ml + ((x[1] - d.start) / (d.end - d.start)) * pw;
    strip.append(sv('rect', { x: x0, y: 16, width: Math.max(2, x1 - x0), height: 4, rx: 2, fill: 'var(--ink-2)' }));
  }
  const tick = TICK[d.range], day0 = new Date(d.start * 1000);
  day0.setHours(0, 0, 0, 0);
  for (let t = day0 / 1000; t <= d.end; t += tick) {
    if (t < d.start) continue;
    const x = ml + ((t - d.start) / (d.end - d.start)) * pw;
    if (x > W - mr - 14) continue;
    strip.append(sv('line', { class: 'axisline', x1: x, x2: x, y1: 24, y2: 28 }), sv('text', { x, y: 40, 'text-anchor': 'middle', text: tick >= 86400 ? dayShort(new Date(t * 1000)) : clock(t) }));
  }
  const stripCross = sv('line', { class: 'cross', y1: 0, y2: 22, visibility: 'hidden' });
  strip.append(stripCross);
  wrap.append(h('div', { class: 'chart-title' }, h('span', {}, h('b', { text: 'Used by' }), ', the program that used the GPU most in each step')), strip);

  const point = (i, cx, cy) => {
    i = Math.max(0, Math.min(n - 1, i));
    S.cross = i;
    for (const c of charts) {
      const v = d[c.key][i];
      setAttrs(c.cross, { x1: X(i), x2: X(i), visibility: 'visible' });
      setAttrs(c.dot, { cx: X(i), cy: v == null ? 0 : c.Y(v), visibility: v == null ? 'hidden' : 'visible' });
    }
    setAttrs(stripCross, { x1: X(i), x2: X(i), visibility: 'visible' });
    const w = whoAt(i), hold = holdAt(tAt(i));
    const rows = [h('div', { class: 't', text: stamp(tAt(i)) })];
    if (d.temp[i] == null) rows.push(h('div', { text: w ? 'No readings were kept yet' : 'No readings: the PC was asleep or off' }));
    else rows.push(tipRow('var(--s1)', `${d.temp[i]} °C`, 'temperature'), tipRow('var(--s1)', `${d.watts[i]} W`, 'power'), tipRow('var(--s1)', `${d.util[i]}%`, 'busy'), tipRow(null, `${d.mem[i]} GB`, 'memory in use'));
    if (w) rows.push(tipRow(colorOf(w[2], d.colors), w[2], 'used the GPU'));
    if (hold) rows.push(tipRow('var(--ink-2)', holdName(hold[2]), hold[3] || ''));
    const r = wrap.getBoundingClientRect();
    showTip(cx == null ? r.left + X(i) : cx, cy == null ? r.top + 20 : cy, rows);
  };
  const clear = () => { S.cross = null; hideTip(); for (const c of charts) { c.cross.setAttribute('visibility', 'hidden'); c.dot.setAttribute('visibility', 'hidden'); } stripCross.setAttribute('visibility', 'hidden'); };
  wrap.addEventListener('pointermove', (e) => { const r = wrap.getBoundingClientRect(); point(Math.floor(((e.clientX - r.left - ml) / pw) * n), e.clientX, e.clientY); });
  wrap.addEventListener('pointerleave', clear);
  wrap.addEventListener('blur', clear);
  wrap.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    point((S.cross == null ? n - 1 : S.cross) + (e.key === 'ArrowLeft' ? -1 : 1));
  });

  const names = uniq(d.who.map((w) => groupOf(w[2])));
  const legend = h('div', { class: 'legend' }, names.map((nm) => h('span', {}, h('i', { style: { background: colorOf(nm, d.colors) } }), nm)),
    d.holds.length ? h('span', {}, h('i', { class: 'line', style: { background: 'var(--ink-2)' } }), 'Stopped or reserved') : null);
  const from = S.st.history_from;
  const note = !from ? 'Temperature, power and load are recorded from now on.' : from > d.start + d.step ? `Temperature, power and load are kept from ${when(from)}. Who used the GPU goes back further.` : '';
  box.replaceChildren(...[wrap, legend, note ? h('p', { class: 'hint', style: { marginTop: '10px' }, text: note }) : null].filter(Boolean));
}

// ---------- the log ----------
const LOG_FILTERS = [['all', 'Everything'], ['ai', 'AI work'], ['pc', 'At the PC'], ['power', 'On, off, sleep'], ['controls', 'Stops, modes, priorities'], ['alerts', 'Warnings']];
function logKind([, icon, text]) {
  if (['🌡', '🛡', '💾'].some((x) => icon.startsWith(x))) return 'alerts';
  if (text.startsWith('At the PC') || text.startsWith('AI used at the PC') || text.startsWith('AI used without')) return 'pc';
  if (icon.startsWith('🤖') || icon.startsWith('📚')) return 'ai';
  if (['☀', '🌙', '⏻', '🔄', '⚠'].some((x) => icon.startsWith(x))) return 'power';
  return 'controls';
}
function renderLog() {
  const lines = S.timeline.filter((l) => S.logFilter === 'all' || logKind(l) === S.logFilter).slice(-300).reverse();
  const out = [];
  let day = '';
  for (const l of lines) {
    const dl = dayLong(l[0]);
    if (dl !== day) { day = dl; out.push(h('div', { class: 'day', text: dl })); }
    out.push(h('div', { class: 'line' }, h('time', { text: clock(l[0]) }), h('span', { text: l[1], 'aria-hidden': 'true' }), h('span', { text: l[2] })));
  }
  $('log').replaceChildren(...(out.length ? out : [h('p', { class: 'empty', text: 'Nothing of this kind yet.' })]));
}

// ---------- health ----------
function renderHealth(d) {
  const pc = d.pc, items = [];
  const item = (kind, title, text) => h('div', { class: 'item' }, shape(kind), h('div', {}, h('b', { text: title }), h('span', { text })));
  const limitOk = pc.power_limit == null || Math.abs(pc.power_limit - d.cap_watts) <= 2, z = d.card.zones;
  if (d.cap_watts) items.push(item(limitOk ? 'good' : 'warning', `Power limit ${d.cap_watts} W`, pc.power_limit == null ? 'Checked when the PC is awake.' : limitOk ? 'In place.' : `The PC reports ${pc.power_limit} W. The Mac puts it back within a minute.`));
  else items.push(item('off', 'No power limit kept', pc.power_limit == null ? 'You can choose one under Safe zones when the PC is awake.' : `The card runs at its own ${Math.round(pc.power_limit)} W. Choose a lower limit under Safe zones if you want less heat and noise.`));
  const temps = Object.entries(d.temps).sort(), week = temps.slice(-7).map(([, v]) => v);
  const today = d.temps[new Date().toLocaleDateString('en-CA')];
  if (week.length) { const top = Math.max(...week); items.push(item(top >= z.limit ? 'critical' : top >= z.hot ? 'serious' : top >= z.warm ? 'warning' : 'good', `Hottest in 7 days: ${top} °C`, `${today ? `Hottest today: ${today} °C.` : 'No reading yet today.'} This card's limit is ${z.max} °C.`)); }
  items.push(item(d.services.controller ? 'good' : 'critical', 'Priority controller', d.services.controller ? 'Running. All AI work passes through it.' : 'Not running. It restarts by itself; programs cannot reach the GPU until it does.'));
  items.push(item(d.services.monitor ? 'good' : 'critical', 'PC monitor', d.services.monitor ? `Running. Last look at the PC: ${pc.updated ? `${dur(d.now - pc.updated)} ago` : 'not yet'}.` : 'Not running. Readings on this page are old.'));
  items.push(item(d.services.webui ? 'good' : 'warning', d.webui.name, d.services.webui ? 'Running.' : 'Not running.'));
  const disks = pc.disks && pc.disks.length ? pc.disks : pc.disk_free_gb != null ? [{ d: 'C:', free: pc.disk_free_gb }] : [];
  if (disks.length) {
    const low = disks.filter((x) => x.free < (x.size ? Math.max(15, x.size * 0.03) : 40));
    items.push(item(low.length ? 'warning' : 'good', low.length ? `PC drive ${list(low.map((x) => x.d))} is nearly full` : `PC drives have room`,
      `${disks.map((x) => `${x.d} ${x.free} GB free${x.size ? ` of ${x.size}` : ''}`).join(', ')}.${pc.driver ? ` Graphics driver ${pc.driver}.` : ''}`));
  }
  const models = Object.entries(d.models).sort((a, b) => b[1] - a[1]);
  if (models.length) items.push(item('off', `${models.length} AI models on the PC`, models.map(([nm, gb]) => `${nm} (${gb} GB)`).join(', ')));
  $('health').replaceChildren(...items);
}

// ---------- drawing everything ----------
function render() {
  const d = S.st;
  if (!d) return;
  const [head, sub] = headline(d);
  if ($('headline').textContent !== head) $('headline').textContent = head;
  if ($('subline').textContent !== sub) $('subline').textContent = sub;
  document.title = `5090: ${head}`;
  const r = reading(d), pc = d.pc;
  const dot = h('i', { class: `dot ${d.hold ? 'held' : pc.state === 'awake' ? 'awake' : pc.state === 'waking' ? 'waking' : ''}` });
  const place = pc.state === 'awake' ? `PC awake${pc.since ? ` since ${when(pc.since)}` : ''}` : pc.state === 'waking' ? 'PC waking' : 'PC not awake';
  $('where').replaceChildren(dot, `${place}${r ? (r.live ? ', readings live' : `, readings from ${dur(d.now - r.at)} ago`) : ''}`);
  renderControls();
  renderCard(d);
  renderTiles(d);
  renderZones(d);
  renderModes(d);
  renderDemoBar(d);
  renderUsing(d);
  renderOrder(d);
  renderHealth(d);
  $('foot').textContent = 'This page is only open to this Mac. Changes made here are written to the log.';
}
function renderOffline() {
  $('headline').textContent = 'The control app has lost its connection';
  $('subline').textContent = 'Its service on this Mac is not answering. It restarts by itself; this page reconnects when it is back.';
}

let timer = null;
async function poll() {
  clearTimeout(timer);
  try {
    const last = S.live.length ? S.live[S.live.length - 1][0] : 0;
    const r = await fetch(api(document.hidden ? '/api/state' : `/api/state?live=1&since=${last}`), { cache: 'no-store' });
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    if (d.live) { S.live.push(...d.live); while (S.live.length && S.live[0][0] < d.now - 900) S.live.shift(); }
    S.st = d;
    S.offline = false;
    render();
    if (d.timeline_at !== S.timelineAt) { S.timelineAt = d.timeline_at; fetchJSON(api('/api/timeline')).then((t) => { S.timeline = t; renderLog(); }); }
  } catch (e) {
    S.offline = true;
    renderOffline();
  }
  timer = setTimeout(poll, document.hidden ? 20000 : 2000);
}
const pollNow = () => { poll(); loadHistory(); };
const fetchJSON = (url) => fetch(url, { cache: 'no-store' }).then((r) => r.json());
async function loadHistory() {
  $('history').classList.add('loading');
  try { S.hist = await fetchJSON(api(`/api/history?range=${S.range}`)); if (S.cross == null) renderHistory(); } catch (e) { /* keeps the last drawing */ }
  $('history').classList.remove('loading');
}
async function loadUsage() { try { S.usage = await fetchJSON(api('/api/usage')); renderUsage(); } catch (e) { /* keeps the last drawing */ } }

function pressedGroup(box, items, current, onPick) {
  box.replaceChildren(...items.map(([v, label]) => h('button', { type: 'button', 'aria-pressed': String(v === current()), text: label, onclick: () => {
    onPick(v);
    for (const b of box.children) b.setAttribute('aria-pressed', String(b.textContent === label));
  } })));
}

function start() {
  buildTiles();
  pressedGroup($('range'), RANGE_LABELS, () => S.range, (v) => { S.range = v; S.cross = null; loadHistory(); });
  pressedGroup($('log-filter'), LOG_FILTERS, () => S.logFilter, (v) => { S.logFilter = v; renderLog(); });
  const tableToggle = (btn, key, draw) => btn.addEventListener('click', () => {
    S.tables[key] = !S.tables[key];
    btn.setAttribute('aria-pressed', String(S.tables[key]));
    btn.textContent = S.tables[key] ? 'Show as chart' : 'Show as table';
    draw();
  });
  tableToggle($('usage-table-btn'), 'usage', renderUsage);
  tableToggle($('history-table-btn'), 'history', renderHistory);
  $('auto-yield').addEventListener('change', (e) => act({ action: 'setting', name: 'auto_yield', value: e.target.checked }, 'Saving'));
  document.addEventListener('click', (e) => { for (const m of document.querySelectorAll('details.menu[open]')) if (!m.contains(e.target)) m.open = false; });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') for (const m of document.querySelectorAll('details.menu[open]')) m.open = false; });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) pollNow(); });
  let resizing = null;
  window.addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(() => { renderUsage(); renderHistory(); }, 150); });
  poll();
  loadHistory();
  loadUsage();
  setInterval(() => { if (!document.hidden) loadHistory(); }, 30000);
  setInterval(() => { if (!document.hidden) loadUsage(); }, 300000);
  startMore();
}
// start() is called at the end of more.js, when every part of the page's script is there.
