'use strict';
/* The graphics card, drawn in 3D with plain boxes: no picture files and nobody's logo.
   It is a reading, not decoration: the fans turn as fast as the real fans, the light takes the colour of the
   temperature zone, and the little screen on its edge shows the temperature. Drag it, or use the arrow keys, to turn it. */

const CARD = { rx: -30, ry: -26, fans: [], built: false, reduced: window.matchMedia('(prefers-reduced-motion: reduce)') };

function fanSvg() {
  const g = sv('svg', { viewBox: '-50 -50 100 100', class: 'fan-blades', 'aria-hidden': 'true' });
  for (let i = 0; i < 9; i++) {
    g.append(sv('path', { d: 'M0,-9 C12,-22 30,-30 44,-18 C30,-20 18,-12 8,-2 Z', transform: `rotate(${i * 40})` }));
  }
  g.append(sv('circle', { r: 11, class: 'fan-hub' }), sv('circle', { r: 4.5, class: 'fan-cap' }));
  return g;
}

function buildCard() {
  const stage = $('card-stage');
  const face = (cls, ...kids) => h('div', { class: `face ${cls}` }, ...kids);
  const fans = [0, 1, 2].map((i) => {
    const blades = fanSvg();
    // the middle fan turns the other way, as on real cards
    const spin = blades.animate([{ transform: 'rotate(0deg)' }, { transform: `rotate(${i === 1 ? -360 : 360}deg)` }], { duration: 900, iterations: Infinity });
    spin.pause();
    CARD.fans.push(spin);
    return h('div', { class: 'fan' }, h('div', { class: 'fan-ring' }), blades);
  });
  CARD.screen = h('div', { class: 'edge-screen' }, h('b', { text: '–' }), h('span', { text: '' }));
  const fins = h('div', { class: 'fins' });
  CARD.box = h('div', { class: 'gpu' },
    face('front', h('div', { class: 'shroud' }, fans), h('div', { class: 'light' })),
    face('back', h('div', { class: 'plate' }, h('i'), h('i'), h('i'))),
    face('top', h('div', { class: 'light' }), CARD.screen, fins),
    face('bottom', h('div', { class: 'fingers' })),
    face('left', h('div', { class: 'ports' }, h('i'), h('i'), h('i'), h('i'))),
    face('right', h('div', { class: 'fins up' })));
  CARD.caption = h('figcaption', { class: 'card-caption' });
  CARD.scene = h('div', { class: 'scene', tabindex: 0, role: 'img' }, CARD.box);
  stage.replaceChildren(CARD.scene, CARD.caption);
  turnCard(0, 0);

  let drag = null;
  CARD.scene.addEventListener('pointerdown', (e) => { drag = [e.clientX, e.clientY]; CARD.scene.setPointerCapture(e.pointerId); CARD.scene.classList.add('dragging'); });
  CARD.scene.addEventListener('pointermove', (e) => {
    if (!drag) return;
    turnCard((e.clientX - drag[0]) * 0.5, (e.clientY - drag[1]) * -0.4);
    drag = [e.clientX, e.clientY];
  });
  const drop = () => { drag = null; CARD.scene.classList.remove('dragging'); };
  CARD.scene.addEventListener('pointerup', drop);
  CARD.scene.addEventListener('pointercancel', drop);
  CARD.scene.addEventListener('dblclick', () => { CARD.rx = -30; CARD.ry = -26; turnCard(0, 0); });
  CARD.scene.addEventListener('keydown', (e) => {
    const step = { ArrowLeft: [-12, 0], ArrowRight: [12, 0], ArrowUp: [0, 8], ArrowDown: [0, -8] }[e.key];
    if (!step) return;
    e.preventDefault();
    turnCard(step[0], step[1]);
  });
  CARD.built = true;
}

function turnCard(dy, dx) {
  CARD.ry += dy;
  CARD.rx = Math.max(-80, Math.min(80, CARD.rx + dx));
  CARD.box.style.transform = `rotateX(${CARD.rx.toFixed(1)}deg) rotateY(${CARD.ry.toFixed(1)}deg)`;
}

const ZONE_WORDS = { normal: 'normal zone', warm: 'warm zone', hot: 'hot zone', limit: 'at its limit' };
function renderCard(d) {
  if (!CARD.built) buildCard();
  const r = reading(d), card = d.card || {};
  const zone = r && card.zones ? zoneOf(r.temp, card.zones) : null;
  const protecting = card.verdict && card.verdict.level === 'critical' && zone !== 'limit';
  CARD.scene.dataset.zone = !r ? 'off' : protecting ? 'limit' : zone || 'normal';
  const fan = r && r.fan != null ? r.fan : 0;
  CARD.fans.forEach((spin) => {
    if (!fan || CARD.reduced.matches) { spin.pause(); return; }
    spin.playbackRate = Math.max(0.15, (fan / 100) * 2.4);
    if (spin.playState !== 'running') spin.play();
  });
  CARD.screen.firstChild.textContent = r ? `${Math.round(r.temp)}°` : '';
  CARD.screen.lastChild.textContent = r ? '' : d.pc.state === 'waking' ? 'waking' : 'asleep';
  const short = (card.name || '').replace(/^NVIDIA GeForce /, '') || 'Graphics card';
  const words = !r ? `${short}, ${d.pc.state === 'awake' ? 'no reading yet' : 'asleep'}`
    : `${short}: ${Math.round(r.temp)} °C, ${ZONE_WORDS[zone] || ''}. Fans ${fan ? `at ${Math.round(fan)}%` : 'stopped, the card is cool'}.`;
  if (CARD.caption.textContent !== words) {
    CARD.caption.textContent = words;
    CARD.scene.setAttribute('aria-label', `Drawing of the graphics card. ${words} Drag or use the arrow keys to turn it.`);
  }
}
const zoneOf = (t, z) => (t == null ? null : t >= z.limit ? 'limit' : t >= z.hot ? 'hot' : t >= z.warm ? 'warm' : 'normal');
