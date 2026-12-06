'use strict';
/* ═════════════ Order-Flow Desk · front-end (no external libraries) ═════════════ */
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
const IST = new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false});
const fmtT = ms => IST.format(new Date(ms));
const sgn = v => (v >= 0 ? '+' : '');
function fmtInr(v) {
  const a = Math.abs(v), s = v < 0 ? '-' : '';
  if (a >= 1e7) return s + '₹' + (a / 1e7).toFixed(2) + ' Cr';
  if (a >= 1e5) return s + '₹' + (a / 1e5).toFixed(1) + ' L';
  if (a >= 1e3) return s + '₹' + (a / 1e3).toFixed(1) + ' K';
  return s + '₹' + a.toFixed(0);
}
function fmtQ(v) {
  const a = Math.abs(v), s = v < 0 ? '-' : '';
  if (a >= 1e7) return s + (a / 1e7).toFixed(2) + ' Cr';
  if (a >= 1e5) return s + (a / 1e5).toFixed(2) + ' L';
  if (a >= 1e4) return s + (a / 1e3).toFixed(1) + ' K';
  return s + Math.round(a).toLocaleString('en-IN');
}
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const store = {
  get(k, d) { try { const v = localStorage.getItem('ofd_' + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('ofd_' + k, JSON.stringify(v)); } catch (e) {} }
};

/* ───────────── state ───────────── */
const S = {
  fields: [], symbols: [], bySym: {}, rows: {}, tr: {}, sel: null, win: store.get('win', 900), profMin: 15,
  tab: store.get('tab', 'buy'), kind: 'ALL', q: '', watch: new Set(store.get('watch', [])),
  sound: store.get('sound', true), alerts: [], status: {}, order: [],
  layers: {heat: store.get('heat', true), bub: store.get('bub', true), cvd: store.get('cvd', true)},
  minBub: store.get('minBub', 500000), gain: store.get('gain', 100), bsize: store.get('bsize', 100), yz: 1,
  tapeMin: store.get('tapeMin', 1000000), mouse: null, dirty: true, sortKey: null, sortDir: -1
};
let D = null;           // data of the selected symbol
let ws = null;

/* ───────────── websocket ───────────── */
function connectWS() {
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  ws.onopen = () => { if (S.sel) sendSelect(); };
  ws.onmessage = e => handle(JSON.parse(e.data));
  ws.onclose = ev => { if (ev.code === 4401 || ev.code === 1006 && !S.status.mode) { fetch('/api/status').then(r => { if (r.status === 401) location.href = '/login'; }).catch(() => {}); }
   setStatusText('Dashboard server disconnected - retrying…', 'bad'); setTimeout(connectWS, 2000); };
}
setInterval(() => send({cmd: 'ping'}), 25000);           // keeps proxies / free hosts from idling the socket
const send = o => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); };
function sendSelect() { if (S.sel) send({cmd: 'select', sym: S.sel, win: S.win, prof: S.profMin}); }

function handle(m) {
  switch (m.t) {
    case 'hello': S.fields = m.fields; onStatus(m.s); break;
    case 'status': onStatus(m.s); break;
    case 'scan': onScan(m); break;
    case 'hist': onHist(m); break;
    case 'upd': onUpd(m); break;
    case 'alert': onAlert(m.a, true); break;
    case 'reset': D = null; S.rows = {}; S.dirty = true; renderAll(); setTimeout(sendSelect, 600); break;
  }
}

/* ───────────── status / connect ───────────── */
function setStatusText(t, cls) { $('#stText').textContent = t; $('#dot').className = 'dot ' + (cls || ''); }
function onStatus(s) {
  S.status = s;
  $('#btnOut').style.display = s.auth ? '' : 'none';
  const cls = s.mode === 'demo' ? 'demo' : s.state === 'connected' ? 'ok' : (s.state === 'connecting' || s.state === 'reconnecting') ? 'warn' : 'bad';
  const label = s.mode === 'demo' ? 'DEMO data' : s.mode === 'live' ? 'LIVE · Upstox' : 'Not connected';
  setStatusText(label + (s.state && s.mode === 'live' && s.state !== 'connected' ? ' · ' + s.state : ''), cls);
  $('#stText').title = s.msg || '';
  if (s.universe_error) $('#chartMsg').textContent = s.universe_error;
  if ($('#mConn').classList.contains('show')) renderConn();
  else if (s.mode === 'none' && s.universe && !S.autoConn) { S.autoConn = true; renderConn(); $('#mConn').classList.add('show'); }
}
function renderConn() {
  const s = S.status, b = $('#connBody');
  const hasApp = s.has_app;
  b.innerHTML = `
    <p class="help">Status: <b class="${s.state === 'connected' ? 'up' : 'amb'}">${esc(s.mode)} · ${esc(s.state)}</b><br>${esc(s.msg || '')}</p>
    <div class="row">
      <button class="primary" id="cLogin" ${hasApp ? '' : 'disabled'}>Login with Upstox</button>
      <button id="cDemo">▶ Start DEMO data</button>
      <button id="cStop" class="danger">■ Stop feed</button>
    </div>
    ${hasApp ? '' : '<p class="help amb">Add <code>UPSTOX_API_KEY</code> and <code>UPSTOX_API_SECRET</code> to <code>.env</code> to enable one-click login.</p>'}
    <p class="help" style="margin-top:10px">Redirect URL to register in your Upstox app: <code>${esc(s.redirect_uri || '')}</code></p>
    <hr style="border:none;border-top:1px solid var(--line);margin:14px 0">
    <p class="help"><b>Or paste an access token</b> (Upstox developer dashboard → your app → Generate token). Valid for the trading day.</p>
    <textarea id="cTok" rows="3" style="width:100%;margin:8px 0;font-family:var(--mono);font-size:11px" placeholder="eyJ0eXAiOiJKV1Qi..."></textarea>
    <div class="row"><button class="primary" id="cUse">Use token &amp; go LIVE</button><span id="cMsg" class="help"></span></div>`;
  $('#cLogin').onclick = () => { location.href = '/auth/login'; };
  $('#cDemo').onclick = async () => { await fetch('/api/feed', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode: 'demo'})}); $('#mConn').classList.remove('show'); };
  $('#cStop').onclick = async () => { await fetch('/api/feed', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode: 'none'})}); };
  $('#cUse').onclick = async () => {
    const r = await fetch('/api/token', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({token: $('#cTok').value})});
    const j = await r.json(); $('#cMsg').textContent = j.ok ? 'Token saved - connecting…' : (j.error || 'failed');
    if (j.ok) setTimeout(() => $('#mConn').classList.remove('show'), 800);
  };
}

/* ───────────── symbols / combo box ───────────── */
async function loadSymbols() {
  const r = await fetch('/api/symbols'); S.symbols = await r.json();
  S.symbols.forEach(s => S.bySym[s.sym] = s);
  buildScanner(); buildMap();
  const h = decodeURIComponent(location.hash.replace('#', ''));
  const first = S.bySym[h] ? h : (S.bySym['NIFTY'] ? 'NIFTY' : (S.symbols[0] || {}).sym);
  if (first) selectSym(first);
}
let comboHl = -1, comboItems = [];
function renderCombo() {
  const q = $('#symInput').value.trim().toUpperCase(), box = $('#comboList');
  const exact = S.bySym[q] && q === S.sel;
  const list = S.symbols.filter(s => exact || !q || s.sym.includes(q) || s.name.toUpperCase().includes(q));
  comboItems = list; comboHl = list.length ? 0 : -1;
  let html = '', last = '';
  list.forEach((s, i) => {
    const g = s.kind === 'INDEX' ? 'Indices (futures)' : 'F&O stocks';
    if (g !== last) { html += `<div class="grp">${g}</div>`; last = g; }
    const row = S.rows[s.sym];
    const sc = row ? `<span class="${row.score >= 0 ? 'up' : 'dn'} mono">${sgn(row.score)}${row.score.toFixed(0)}</span>` : '';
    html += `<div class="it" data-i="${i}"><span><b>${s.sym}</b> <small>${esc(s.name)}</small></span>${sc}</div>`;
  });
  box.innerHTML = html || '<div class="grp">No match</div>';
  box.style.display = 'block'; hlCombo();
}
function hlCombo() { $$('#comboList .it').forEach(e => e.classList.toggle('hl', +e.dataset.i === comboHl)); const e = $('#comboList .it.hl'); if (e) e.scrollIntoView({block: 'nearest'}); }
function closeCombo() { $('#comboList').style.display = 'none'; $('#symInput').value = S.sel || ''; }
$('#symInput').addEventListener('focus', e => { e.target.select(); renderCombo(); });
$('#symInput').addEventListener('input', renderCombo);
$('#symInput').addEventListener('keydown', e => {
  if (e.key === 'ArrowDown') { comboHl = Math.min(comboItems.length - 1, comboHl + 1); hlCombo(); e.preventDefault(); }
  else if (e.key === 'ArrowUp') { comboHl = Math.max(0, comboHl - 1); hlCombo(); e.preventDefault(); }
  else if (e.key === 'Enter') { if (comboItems[comboHl]) { selectSym(comboItems[comboHl].sym); $('#comboList').style.display = 'none'; e.target.blur(); } }
  else if (e.key === 'Escape') { closeCombo(); e.target.blur(); }
});
$('#comboBtn').onclick = () => { $('#symInput').value = ''; $('#symInput').focus(); };
$('#comboList').addEventListener('mousedown', e => { const it = e.target.closest('.it'); if (it) { selectSym(comboItems[+it.dataset.i].sym); $('#comboList').style.display = 'none'; } });
document.addEventListener('mousedown', e => { if (!e.target.closest('.combo')) { if ($('#comboList').style.display === 'block') closeCombo(); } });

function selectSym(sym) {
  if (!S.bySym[sym]) return;
  S.sel = sym; D = null; S.yz = 1; location.hash = sym;
  $('#symInput').value = sym; $('#cTitle').textContent = sym; $('#cSub').textContent = S.bySym[sym].name;
  $('#chartMsg').textContent = 'Loading ' + sym + '…'; $('#chartMsg').style.display = 'flex';
  $('#tape').innerHTML = ''; $$('#scanBody tr').forEach(t => t.classList.toggle('sel', t.dataset.sym === sym));
  renderAlerts(); updQuote(); S.dirty = true; sendSelect();
}
window.addEventListener('hashchange', () => { const h = decodeURIComponent(location.hash.replace('#', '')); if (h !== S.sel && S.bySym[h]) selectSym(h); });

/* ───────────── scanner ───────────── */
function buildScanner() {
  const tb = $('#scanBody'); tb.innerHTML = '';
  S.symbols.forEach(s => {
    const tr = document.createElement('tr'); tr.dataset.sym = s.sym;
    tr.innerHTML = `<td class="star">☆</td><td><b>${s.sym}</b><span class="al-chip"></span></td><td>—</td><td>—</td><td>—</td><td>—</td><td></td>`;
    tr.style.display = 'none';
    S.tr[s.sym] = tr; tb.appendChild(tr);
  });
}
$('#scanBody').addEventListener('click', e => {
  const tr = e.target.closest('tr'); if (!tr) return;
  if (e.target.classList.contains('star')) { toggleWatch(tr.dataset.sym); return; }
  selectSym(tr.dataset.sym);
});
function toggleWatch(sym) {
  S.watch.has(sym) ? S.watch.delete(sym) : S.watch.add(sym);
  store.set('watch', [...S.watch]); renderScanner(); renderAlerts();
}
function scoreBar(v) {
  const w = Math.min(50, Math.abs(v) / 2), col = v >= 0 ? 'var(--green)' : 'var(--red)';
  const left = v >= 0 ? 50 : 50 - w;
  return `<span class="sbar"><i style="left:${left}%;width:${w}%;background:${col};opacity:.75"></i><b>${sgn(v)}${v.toFixed(0)}</b></span>`;
}
function onScan(m) {
  const f = m.f, idx = {}; f.forEach((n, i) => idx[n] = i);
  m.r.forEach(r => { const o = {}; f.forEach((n, i) => o[n] = r[i]); S.rows[o.sym] = o; });
  S.scanTs = m.ts; renderScanner(); renderTop(); renderBreadth(); updQuote();
  if ($('#mMap').classList.contains('show')) renderMap();
}
function renderScanner() {
  const q = $('#scanSearch').value.trim().toUpperCase(), now = Date.now();
  let list = S.symbols.filter(s => S.rows[s.sym]);
  list = list.filter(s => (S.kind === 'ALL' || (S.kind === 'WATCH' ? S.watch.has(s.sym) : s.kind === S.kind)) &&
    (!q || s.sym.includes(q) || s.name.toUpperCase().includes(q)));
  const R = s => S.rows[s.sym];
  let cmp;
  if (S.sortKey) cmp = (a, b) => S.sortDir * (R(a)[S.sortKey] - R(b)[S.sortKey]);
  else if (S.tab === 'buy') cmp = (a, b) => R(b).score - R(a).score;
  else if (S.tab === 'sell') cmp = (a, b) => R(a).score - R(b).score;
  else if (S.tab === 'act') cmp = (a, b) => R(b).a5 - R(a).a5;
  else if (S.tab === 'alert') cmp = (a, b) => (R(b).lat || 0) - (R(a).lat || 0);
  else cmp = (a, b) => a.sym < b.sym ? -1 : 1;
  list.sort(cmp);
  const shown = new Set(list.map(s => s.sym));
  const frag = document.createDocumentFragment();
  list.forEach(s => {
    const tr = S.tr[s.sym], r = R(s), c = tr.cells;
    tr.style.display = '';
    c[0].textContent = S.watch.has(s.sym) ? '★' : '☆'; c[0].className = 'star' + (S.watch.has(s.sym) ? ' on' : '');
    c[2].textContent = r.ltp.toFixed(2);
    c[3].textContent = sgn(r.chg) + r.chg.toFixed(2) + '%'; c[3].className = r.chg >= 0 ? 'up' : 'dn';
    c[4].textContent = fmtInr(r.d5v); c[4].className = r.d5v >= 0 ? 'up' : 'dn';
    c[5].textContent = r.bp5 + '%'; c[5].className = r.bp5 >= 55 ? 'up' : r.bp5 <= 45 ? 'dn' : '';
    c[6].innerHTML = scoreBar(r.score);
    c[1].title = `${s.name}\nBig prints (15 min): ${r.bigB} buy / ${r.bigS} sell`;
    const chip = tr.querySelector('.al-chip');
    chip.innerHTML = (r.la && now - r.lat < 300000) ? `<span class="chip ${r.las === 'BULL' ? 'bull' : r.las === 'BEAR' ? 'bear' : 'info'}">${r.la}</span>` : '';
    frag.appendChild(tr);
  });
  S.symbols.forEach(s => { if (!shown.has(s.sym)) S.tr[s.sym].style.display = 'none'; });
  $('#scanBody').appendChild(frag);        // re-appending moves rows into the new order
  $$('#scanBody tr').forEach(t => t.classList.toggle('sel', t.dataset.sym === S.sel));
}
function renderTop() {
  const all = Object.values(S.rows).filter(r => r.a5 > 0);
  const mk = (arr, col) => arr.map(r => `<div class="li" data-sym="${r.sym}"><b style="min-width:76px">${r.sym}</b><span class="b"><i style="width:${Math.min(100, Math.abs(r.score))}%;background:${col}"></i></span><span class="mono ${r.score >= 0 ? 'up' : 'dn'}" style="min-width:34px;text-align:right">${sgn(r.score)}${r.score.toFixed(0)}</span></div>`).join('');
  all.sort((a, b) => b.score - a.score);
  $('#topB').innerHTML = mk(all.slice(0, 5), 'var(--green)');
  $('#topS').innerHTML = mk(all.slice(-5).reverse(), 'var(--red)');
}
$('.top5').addEventListener('click', e => { const li = e.target.closest('.li'); if (li) selectSym(li.dataset.sym); });
function renderBreadth() {
  const v = Object.values(S.rows); let u = 0, d = 0;
  v.forEach(r => { if (r.score > 15) u++; else if (r.score < -15) d++; });
  $('#brUp').textContent = u; $('#brDn').textContent = d;
  const t = Math.max(1, u + d); $('#brG').style.width = (u / t * 100) + '%'; $('#brR').style.width = (d / t * 100) + '%';
}
$('#scanSearch').addEventListener('input', renderScanner);
$$('#scanTabs button[data-tab]').forEach(b => b.onclick = () => {
  S.tab = b.dataset.tab; S.sortKey = null; store.set('tab', S.tab);
  $$('#scanTabs button[data-tab]').forEach(x => x.classList.toggle('on', x === b)); renderScanner();
});
$$('#scanTabs button.k').forEach(b => b.onclick = () => {
  S.kind = b.dataset.kind; $$('#scanTabs button.k').forEach(x => x.classList.toggle('on', x === b)); renderScanner();
});
$$('table.scan th[data-s]').forEach(th => th.onclick = () => {
  if (S.sortKey === th.dataset.s) S.sortDir *= -1; else { S.sortKey = th.dataset.s; S.sortDir = -1; }
  $$('#scanTabs button[data-tab]').forEach(x => x.classList.remove('on')); renderScanner();
});
$$('#scanTabs button[data-tab]').forEach(x => x.classList.toggle('on', x.dataset.tab === S.tab));

/* ───────────── quote strip ───────────── */
function updQuote() {
  const r = S.rows[S.sel]; if (!S.sel) return;
  $('#qSym').textContent = S.sel;
  if (!r) { $('#qPx').textContent = ''; $('#qChg').textContent = ''; $('#qScore').textContent = ''; return; }
  $('#qPx').textContent = r.ltp.toFixed(2);
  const c = $('#qChg'); c.textContent = sgn(r.chg) + r.chg.toFixed(2) + '%'; c.className = 'mono ' + (r.chg >= 0 ? 'up' : 'dn');
  const p = $('#qScore'); p.textContent = 'FLOW ' + sgn(r.score) + r.score.toFixed(0);
  p.className = 'pill ' + (r.score >= 20 ? 'g' : r.score <= -20 ? 'r' : 'a');
}

/* ───────────── market map ───────────── */
function buildMap() { $('#mapGrid').innerHTML = ''; }
function renderMap() {
  const rows = Object.values(S.rows).sort((a, b) => b.score - a.score);
  $('#mapGrid').innerHTML = rows.map(r => {
    const a = Math.min(1, Math.abs(r.score) / 60), col = r.score >= 0 ? `0,210,122` : `255,77,94`;
    return `<div class="tl" data-sym="${r.sym}" style="background:rgba(${col},${(0.12 + a * 0.7).toFixed(2)})"><b>${r.sym}</b><span>${sgn(r.score)}${r.score.toFixed(0)} · ${fmtInr(r.d5v)}</span></div>`;
  }).join('');
}
$('#mapGrid').addEventListener('click', e => { const t = e.target.closest('.tl'); if (t) { selectSym(t.dataset.sym); $('#mMap').classList.remove('show'); } });
$('#btnMap').onclick = () => { renderMap(); $('#mMap').classList.add('show'); };
$('#mapX').onclick = () => $('#mMap').classList.remove('show');

/* ───────────── alerts ───────────── */
let audioCtx = null;
let gesture = false;
['pointerdown', 'keydown'].forEach(ev => document.addEventListener(ev, () => { gesture = true; }, {once: true}));
function beep(side, sev) {
  if (!S.sound || !gesture) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const o = audioCtx.createOscillator(), g = audioCtx.createGain(), t = audioCtx.currentTime;
    const f = side === 'BULL' ? [660, 880] : side === 'BEAR' ? [520, 390] : [600, 600];
    o.type = 'sine'; o.frequency.setValueAtTime(f[0], t); o.frequency.setValueAtTime(f[1], t + 0.12);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.12 + 0.05 * sev, t + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.28 + 0.1 * sev);
    o.connect(g); g.connect(audioCtx.destination); o.start(t); o.stop(t + 0.4 + 0.1 * sev);
  } catch (e) {}
}
function toast(a) {
  const d = document.createElement('div'); d.className = 'toast ' + a.side;
  d.innerHTML = `<b>${a.sym} · ${esc(a.title)}</b><span>${esc(a.msg)}</span>`;
  d.onclick = () => { selectSym(a.sym); d.remove(); };
  $('#toasts').prepend(d); setTimeout(() => d.remove(), 7000);
  while ($('#toasts').children.length > 3) $('#toasts').lastChild.remove();
}
function onAlert(a, live) {
  S.alerts.unshift(a); if (S.alerts.length > 500) S.alerts.pop();
  if (live) {
    const watched = S.watch.has(a.sym), mode = $('#alPop').value;
    const pop = mode === 'off' ? false : mode === 'sev2' ? a.sev >= 2 : (a.sev >= 3 || watched);
    if (pop) { toast(a); beep(a.side, a.sev); }
    if (S.notify && a.sev >= 2 && document.hidden) { try { new Notification(`${a.sym}: ${a.title}`, {body: a.msg}); } catch (e) {} }
  }
  renderAlerts();
}
function renderAlerts() {
  const side = $('#alSide').value, sev = +$('#alSev').value, mine = $('#alThis').checked, wo = $('#alWatch').checked;
  const list = S.alerts.filter(a => (!side || a.side === side) && a.sev >= sev && (!mine || a.sym === S.sel) && (!wo || S.watch.has(a.sym))).slice(0, 120);
  $('#alCount').textContent = S.alerts.length;
  $('#alList').innerHTML = list.map(a => `<div class="al ${a.side}" data-sym="${a.sym}"><span class="t">${fmtT(a.ts)}</span><span class="sy">${a.sym}</span><span class="m"><b>${esc(a.title)}</b><span>${esc(a.msg)}</span></span><span class="sv">${'●'.repeat(a.sev)}</span></div>`).join('') || '<div class="help" style="padding:14px">No alerts yet. They appear here (and as pop-ups + sound) when a rule triggers.</div>';
}
$('#alList').addEventListener('click', e => { const a = e.target.closest('.al'); if (a) selectSym(a.dataset.sym); });
['alSide', 'alSev', 'alThis', 'alWatch'].forEach(id => $('#' + id).addEventListener('change', renderAlerts));
$('#alPop').value = store.get('pop', 'high'); $('#alPop').onchange = e => store.set('pop', e.target.value);
async function loadAlerts() {
  try { const r = await fetch('/api/alerts?limit=200'); const a = await r.json(); S.alerts = a.reverse(); renderAlerts(); } catch (e) {}
}
$('#btnSound').onclick = () => {
  S.sound = !S.sound; store.set('sound', S.sound); $('#btnSound').textContent = S.sound ? '🔊' : '🔇';
  if (S.sound) { beep('BULL', 1); if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission().then(p => { S.notify = p === 'granted'; }); else S.notify = ('Notification' in window) && Notification.permission === 'granted'; }
};
$('#btnSound').textContent = S.sound ? '🔊' : '🔇';
S.notify = ('Notification' in window) && Notification.permission === 'granted';

/* rules modal */
$('#btnRules').onclick = async () => {
  const r = await fetch('/api/rules'); const rules = await r.json(); const b = $('#rulesBody'); b.innerHTML = '';
  Object.entries(rules).forEach(([id, ru]) => {
    const d = document.createElement('div'); d.className = 'rule'; d.dataset.id = id;
    d.innerHTML = `<div class="h"><label class="sw"><input type="checkbox" class="en" ${ru.enabled ? 'checked' : ''}><span></span></label><b>${esc(ru.name)}</b><span class="dim" style="margin-left:auto;font-size:11px">cool-down <input class="cd" type="number" min="0" value="${ru.cooldown}" style="width:70px"> s</span></div><p>${esc(ru.desc)}</p><div class="ps">${Object.entries(ru.params).map(([k, p]) => `<label>${esc(p.label)}<input type="number" data-k="${k}" step="${p.step}" value="${p.v}"></label>`).join('')}</div>`;
    b.appendChild(d);
  });
  $('#mRules').classList.add('show');
};
$('#rulesX').onclick = () => $('#mRules').classList.remove('show');
$('#rulesSave').onclick = async () => {
  const out = {};
  $$('#rulesBody .rule').forEach(d => {
    const p = {}; d.querySelectorAll('input[data-k]').forEach(i => p[i.dataset.k] = parseFloat(i.value));
    out[d.dataset.id] = {enabled: d.querySelector('.en').checked, cooldown: parseInt(d.querySelector('.cd').value || '0'), params: p};
  });
  await fetch('/api/rules', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({rules: out})});
  $('#mRules').classList.remove('show');
};
$('#tgTest').onclick = async () => { const r = await fetch('/api/telegram/test', {method: 'POST'}); const j = await r.json(); alert('Telegram: ' + j.result); };
$('#btnOut').onclick = async () => { await fetch('/logout', {method: 'POST'}); location.href = '/login'; };
$('#btnConn').onclick = () => { renderConn(); $('#mConn').classList.add('show'); };
$('#connX').onclick = () => $('#mConn').classList.remove('show');
$$('.modal').forEach(m => m.addEventListener('mousedown', e => { if (e.target === m) m.classList.remove('show'); }));

/* ═════════════ selected-symbol data ═════════════ */
function onHist(m) {
  if (m.sym !== S.sel) return;
  D = {sym: m.sym, info: m.info, win: m.window, bars: m.bars, snaps: m.snaps, trades: m.trades, prof: m.prof, stat: m.stat, depth: m.depth, seq: m.seq, bigmin: m.bigmin};
  $('#cSub').textContent = `${m.info.name} · ${m.info.source === 'EQ' ? 'cash market' : 'futures ' + (m.info.fut_symbol || '')} · lot ${m.info.lot} · tick ${m.info.tick}`;
  S.dirty = true; renderTape(); renderDOM(); renderStats(); drawProfile();
  $('#chartMsg').style.display = D.bars.length ? 'none' : 'flex';
  if (!D.bars.length) $('#chartMsg').textContent = 'Waiting for ticks on ' + m.sym + '… (market closed? try DEMO mode)';
}
function onUpd(m) {
  if (!D || m.sym !== D.sym) return;
  if (m.bar) {
    const l = D.bars[D.bars.length - 1];
    if (l && l[0] === m.bar[0]) D.bars[D.bars.length - 1] = m.bar; else D.bars.push(m.bar);
  }
  if (m.snap) D.snaps.push(m.snap);
  if (m.trades.length) { D.trades.push(...m.trades); }
  D.depth = m.depth; D.stat = m.stat; D.seq = m.seq;
  if (m.prof) D.prof = m.prof;
  const cut = (D.bars.length ? D.bars[D.bars.length - 1][0] : 0) - D.win - 90;
  while (D.bars.length && D.bars[0][0] < cut) D.bars.shift();
  while (D.snaps.length && D.snaps[0][0] < cut) D.snaps.shift();
  while (D.trades.length && D.trades[0][1] < cut * 1000) D.trades.shift();
  $('#chartMsg').style.display = 'none';
  S.dirty = true; renderDOM(); renderStats(); if (m.trades.length) renderTape(); if (m.prof) drawProfile();
}

/* tape */
function renderTape() {
  if (!D) return;
  const min = S.tapeMin, out = [];
  for (let i = D.trades.length - 1; i >= 0 && out.length < 70; i--) {
    const t = D.trades[i], v = t[2] * t[3];
    if (v >= min || t[5]) out.push(`<div class="r ${t[4] > 0 ? 'b' : 's'} ${t[5] ? 'big' : ''}"><span>${fmtT(t[1])}</span><span>${t[4] > 0 ? '▲' : '▼'}</span><span>${t[2].toFixed(2)}</span><span>${t[3].toLocaleString('en-IN')} sh${D.info.lot > 1 ? ' · ' + (t[3] / D.info.lot).toFixed(1) + ' lots' : ''}</span><span style="text-align:right">${fmtInr(v)}</span></div>`);
  }
  $('#tape').innerHTML = out.join('') || '<div class="help" style="padding:14px">No prints above the size filter yet.</div>';
}

/* DOM ladder */
function renderDOM() {
  if (!D) return;
  const b = D.depth.b || [], a = D.depth.a || [];
  const qs = [...a, ...b].map(x => x[1]), mx = Math.max(1, ...qs), avg = qs.reduce((s, x) => s + x, 0) / (qs.length || 1);
  let h = '';
  for (let i = a.length - 1; i >= 0; i--) {
    const [p, q] = a[i], wall = qs.length > 3 && q >= 3 * avg;
    h += `<tr class="ask${wall ? ' wall' : ''}"><td class="q l"></td><td class="px">${p.toFixed(2)}</td><td class="q r"><i style="width:${q / mx * 100}%"></i><span>${q.toLocaleString('en-IN')}${wall ? ' ★' : ''}</span></td></tr>`;
  }
  const sp = (a.length && b.length) ? (a[0][0] - b[0][0]) : 0;
  h += `<tr class="mid"><td colspan="3">${D.stat.ltp.toFixed(2)} <span class="dim" style="font-weight:400">· spread ${sp.toFixed(2)}</span></td></tr>`;
  for (let i = 0; i < b.length; i++) {
    const [p, q] = b[i], wall = qs.length > 3 && q >= 3 * avg;
    h += `<tr class="bid${wall ? ' wall' : ''}"><td class="q l"><i style="width:${q / mx * 100}%"></i><span>${wall ? '★ ' : ''}${q.toLocaleString('en-IN')}</span></td><td class="px">${p.toFixed(2)}</td><td class="q r"></td></tr>`;
  }
  $('#dom').innerHTML = h;
  $('#domInfo').textContent = ` ${b.length} levels`;
}

/* volume-at-price */
function drawProfile() {
  const c = $('#prof'), dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
  c.width = W * dpr; c.height = H * dpr; const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  if (!D || !D.prof || !D.prof.length) { g.fillStyle = '#566274'; g.font = '12px system-ui'; g.fillText('No trades yet', 10, 20); return; }
  const P = D.prof, lo = P[0][0], hi = P[P.length - 1][0], tick = D.info.tick || 0.05;
  const nb = Math.min(28, Math.max(1, Math.round((hi - lo) / tick) + 1)), step = (hi - lo) / nb || tick;
  const bk = Array.from({length: nb}, () => [0, 0]);
  P.forEach(([p, bq, sq]) => { const i = Math.min(nb - 1, Math.floor((p - lo) / step)); bk[i][0] += bq; bk[i][1] += sq; });
  const mx = Math.max(...bk.map(x => x[0] + x[1])), poc = bk.findIndex(x => x[0] + x[1] === mx), rh = (H - 4) / nb, L = 52;
  bk.forEach((x, i) => {
    const y = H - 2 - (i + 1) * rh, w1 = x[0] / mx * (W - L - 6), w2 = x[1] / mx * (W - L - 6);
    g.fillStyle = 'rgba(0,210,122,.75)'; g.fillRect(L, y + 1, w1, rh - 1.5);
    g.fillStyle = 'rgba(255,77,94,.75)'; g.fillRect(L + w1, y + 1, w2, rh - 1.5);
    if (i === poc) { g.strokeStyle = '#ffb020'; g.lineWidth = 1.2; g.strokeRect(L - .5, y + .5, w1 + w2 + 1, rh - 1); }
    if (i % Math.ceil(nb / 7) === 0 || i === poc) { g.fillStyle = i === poc ? '#ffb020' : '#7f8da0'; g.font = '10px ui-monospace,Consolas,monospace'; g.fillText((lo + (i + .5) * step).toFixed(2), 2, y + rh / 2 + 3); }
  });
  const px = D.stat.ltp; if (px >= lo && px <= hi + step) {
    const y = H - 2 - ((px - lo) / step) * rh; g.strokeStyle = '#22d3ee'; g.setLineDash([4, 3]); g.beginPath(); g.moveTo(L, y); g.lineTo(W, y); g.stroke(); g.setLineDash([]);
  }
}
$('#profWin').onchange = e => { S.profMin = +e.target.value; sendSelect(); };

/* statistics */
function renderStats() {
  if (!D) return; const s = D.stat, i = D.info, tile = (l, v, w) => `<div class="stat${w ? ' wide' : ''}"><small>${l}</small><b>${v}</b></div>`;
  const d = w => w[0] - w[1], dv = w => w[2] - w[3], ratio = w => (w[0] + w[1]) ? d(w) / (w[0] + w[1]) : 0;
  const cl = v => v >= 0 ? 'up' : 'dn';
  const meter = `<div class="stat wide"><small>Flow score (−100 sellers … +100 buyers)</small><b class="${cl(s.score)}" style="font-size:18px">${sgn(s.score)}${s.score.toFixed(0)}</b><div class="meter"><i style="left:${50 + clamp(s.score, -100, 100) / 2}%"></i></div></div>`;
  const vw = s.atp ? `${s.atp.toFixed(2)} <span class="${s.ltp >= s.atp ? 'up' : 'dn'}">(${sgn(s.ltp - s.atp)}${((s.ltp / s.atp - 1) * 100).toFixed(2)}%)</span>` : '—';
  const t = (l, w) => tile(l, `<span class="${cl(d(w))}">${sgn(d(w))}${fmtQ(d(w))}</span> <span class="dim">${fmtInr(dv(w))}</span><br><span class="dim">buy ${((w[0] / Math.max(1, w[0] + w[1])) * 100).toFixed(0)}% · ratio ${sgn(ratio(w))}${ratio(w).toFixed(2)}</span>`);
  $('#stats').innerHTML = meter + t('Net Δ · 60 s', s.w60) + t('Net Δ · 5 min', s.w5) + t('Net Δ · 15 min', s.w15) + t('Session Δ (since start)', s.ses) +
    tile('Book imbalance (5 lv)', `<span class="${cl(s.imb)}">${sgn(s.imb)}${s.imb.toFixed(2)}</span>`) +
    tile('Total buy / sell qty', `${fmtQ(s.tbq)} / ${fmtQ(s.tsq)}`) +
    tile('VWAP (ATP)', vw) + tile('Volume today', fmtQ(s.vtt)) +
    (s.oi ? tile('Open interest', fmtQ(s.oi)) : tile('Spread', s.spread.toFixed(2))) +
    tile('Last tick', fmtT(s.ts || Date.now()));
}

/* ═════════════ chart ═════════════ */
const cv = $('#chart'), cx = cv.getContext('2d');
let CW = 0, CH = 0, DPR = 1;
function resizeChart() { const b = $('#chartBox'); DPR = window.devicePixelRatio || 1; CW = b.clientWidth; CH = b.clientHeight; cv.width = CW * DPR; cv.height = CH * DPR; cx.setTransform(DPR, 0, 0, DPR, 0, 0); S.dirty = true; }
new ResizeObserver(() => { resizeChart(); drawProfile(); }).observe($('#chartBox'));
const LUT = (() => {
  const st = [[0, [10, 16, 34]], [.1, [14, 36, 84]], [.28, [20, 92, 168]], [.48, [24, 168, 164]], [.66, [84, 200, 84]], [.8, [236, 216, 60]], [.9, [255, 142, 30]], [1, [255, 48, 40]]];
  const out = [];
  for (let i = 0; i < 256; i++) {
    const v = i / 255; let k = 1; while (k < st.length - 1 && v > st[k][0]) k++;
    const a = st[k - 1], b = st[k], f = (v - a[0]) / (b[0] - a[0] || 1);
    out.push(`rgb(${(a[1][0] + (b[1][0] - a[1][0]) * f) | 0},${(a[1][1] + (b[1][1] - a[1][1]) * f) | 0},${(a[1][2] + (b[1][2] - a[1][2]) * f) | 0})`);
  }
  return out;
})();
function niceStep(range, target) { const raw = range / target, p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p; return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * p; }

function drawChart() {
  cx.fillStyle = '#070b10'; cx.fillRect(0, 0, CW, CH);
  if (!D || !D.bars.length) return;
  const tick = D.info.tick || 0.05, padR = 66, padB = 20, padT = 6;
  const dH = S.layers.cvd ? 86 : 0, gap = S.layers.cvd ? 8 : 0;
  const plotR = CW - padR, plotW = plotR, plotT = padT, plotB = CH - padB - dH - gap, plotH = plotB - plotT;
  const lastBar = D.bars[D.bars.length - 1], tNow = lastBar[0] * 1000 + 1000, win = D.win * 1000;
  const tEnd = tNow + win * 0.04, tStart = tEnd - win, X = t => (t - tStart) / (tEnd - tStart) * plotW;
  let lo = Infinity, hi = -Infinity;
  for (const b of D.bars) { if (b[0] * 1000 < tStart) continue; if (b[3] < lo) lo = b[3]; if (b[2] > hi) hi = b[2]; }
  const dp = D.depth || {b: [], a: []};
  [dp.b[Math.min(2, dp.b.length - 1)], dp.a[Math.min(2, dp.a.length - 1)]].forEach(x => { if (x) { lo = Math.min(lo, x[0]); hi = Math.max(hi, x[0]); } });
  if (!isFinite(lo)) return;
  const mid = (lo + hi) / 2, rng = Math.max(hi - lo, tick * 12) * 1.22 * S.yz; lo = mid - rng / 2; hi = mid + rng / 2;
  const Y = p => plotT + (hi - p) / (hi - lo) * plotH;

  // heat-map of resting liquidity
  if (S.layers.heat && D.snaps.length) {
    const qs = [];
    for (const s of D.snaps) { if (s[0] * 1000 < tStart - 2000) continue; for (let i = 1; i < s[1].length; i += 2) qs.push(s[1][i]); for (let i = 1; i < s[2].length; i += 2) qs.push(s[2][i]); }
    qs.sort((a, b) => a - b);
    const mq = Math.max(1, (qs[Math.floor(qs.length * 0.97)] || 1)) * (100 / S.gain);
    for (let k = 0; k < D.snaps.length; k++) {
      const s = D.snaps[k], t0 = s[0] * 1000; if (t0 < tStart - 2000) continue;
      const t1 = k + 1 < D.snaps.length ? D.snaps[k + 1][0] * 1000 : t0 + 1000, x0 = X(t0), w = Math.max(1, X(t1) - x0 + .6);
      for (const arr of [s[1], s[2]]) for (let i = 0; i < arr.length; i += 2) {
        const p = arr[i]; if (p < lo - tick || p > hi + tick) continue;
        const v = Math.pow(Math.min(1, arr[i + 1] / mq), 0.6), y1 = Y(p + tick / 2), y2 = Y(p - tick / 2);
        cx.fillStyle = LUT[(v * 255) | 0]; cx.fillRect(x0, y1, w, Math.max(1.3, y2 - y1 - .3));
      }
    }
  }
  // grid + price axis
  cx.font = '11px ui-monospace,Consolas,monospace'; cx.textBaseline = 'middle';
  const ps = Math.max(tick, niceStep(hi - lo, 8));
  cx.strokeStyle = 'rgba(255,255,255,.07)'; cx.lineWidth = 1; cx.fillStyle = '#7f8da0'; cx.textAlign = 'left';
  for (let p = Math.ceil(lo / ps) * ps; p <= hi; p += ps) { const y = Math.round(Y(p)) + .5; cx.beginPath(); cx.moveTo(0, y); cx.lineTo(plotR, y); cx.stroke(); cx.fillText(p.toFixed(ps < 1 ? 2 : 1), plotR + 6, y); }
  // time axis
  const cand = [10, 15, 30, 60, 120, 300, 600, 900], ts = cand.find(c => c * 1000 >= win / 8) || 900;
  cx.textAlign = 'center'; cx.textBaseline = 'top';
  for (let t = Math.ceil(tStart / (ts * 1000)) * ts * 1000; t < tEnd; t += ts * 1000) {
    const x = Math.round(X(t)) + .5; cx.strokeStyle = 'rgba(255,255,255,.07)'; cx.beginPath(); cx.moveTo(x, plotT); cx.lineTo(x, CH - padB); cx.stroke();
    cx.fillStyle = '#7f8da0'; cx.fillText(fmtT(t).slice(0, ts < 60 ? 8 : 5), x, CH - padB + 4);
  }
  cx.textBaseline = 'middle';

  // price path
  cx.beginPath(); let first = true;
  for (const b of D.bars) { if (b[0] * 1000 < tStart) continue; const x = X(b[0] * 1000 + 500), y = Y(b[4]); first ? (cx.moveTo(x, y), first = false) : cx.lineTo(x, y); }
  cx.strokeStyle = 'rgba(235,242,250,.9)'; cx.lineWidth = 1.3; cx.stroke();

  // trade bubbles
  if (S.layers.bub) {
    const T = [], vals = [];
    for (const t of D.trades) { if (t[1] < tStart) continue; const v = t[2] * t[3]; if (v < S.minBub && !t[5]) continue; T.push([t, v]); vals.push(v); }
    vals.sort((a, b) => a - b); const ref = Math.max(vals[Math.floor(vals.length * 0.97)] || 1e6, 1e6);
    T.sort((a, b) => a[1] - b[1]);
    for (const [t, v] of T) {
      const r = (2.5 + 19 * Math.sqrt(Math.min(1, v / ref))) * S.bsize / 100, x = X(t[1]), y = Y(t[2]);
      if (x < -r || x > plotR + r || y < plotT - r || y > plotB + r) continue;
      cx.beginPath(); cx.arc(x, y, r, 0, 6.2832);
      cx.fillStyle = t[4] > 0 ? 'rgba(0,225,120,.50)' : 'rgba(255,70,90,.52)'; cx.fill();
      cx.lineWidth = t[5] ? 2 : 1; cx.strokeStyle = t[5] ? '#ffffff' : (t[4] > 0 ? 'rgba(130,255,190,.9)' : 'rgba(255,160,170,.9)'); cx.stroke();
      if (t[5] && r > 7) { cx.fillStyle = '#fff'; cx.textAlign = 'left'; cx.textBaseline = 'middle'; cx.font = 'bold 10.5px system-ui'; cx.fillText(fmtInr(v), x + r + 3, y); cx.font = '11px ui-monospace,Consolas,monospace'; }
    }
  }
  // last price tag + best bid/ask
  const last = lastBar[4], ly = Y(last), up = D.bars.length > 1 ? last >= D.bars[D.bars.length - 2][4] : true;
  cx.strokeStyle = 'rgba(34,211,238,.6)'; cx.setLineDash([3, 3]); cx.beginPath(); cx.moveTo(0, ly); cx.lineTo(plotR, ly); cx.stroke(); cx.setLineDash([]);
  cx.fillStyle = up ? '#0b8f57' : '#b32233'; cx.fillRect(plotR, ly - 9, padR, 18); cx.fillStyle = '#fff'; cx.textAlign = 'left'; cx.textBaseline = 'middle'; cx.fillText(last.toFixed(2), plotR + 6, ly);

  // delta / CVD panel
  if (S.layers.cvd) {
    const top = plotB + gap, h = dH, midY = top + h / 2;
    cx.fillStyle = '#0a1018'; cx.fillRect(0, top, plotR, h);
    const bsec = Math.max(1, Math.round(D.win / Math.max(30, plotW / 5))), bk = new Map();
    for (const b of D.bars) { if (b[0] * 1000 < tStart) continue; const k = Math.floor(b[0] / bsec) * bsec; let o = bk.get(k); if (!o) { o = {d: 0}; bk.set(k, o); } o.d += b[5] - b[6]; }
    let mx = 1; bk.forEach(o => mx = Math.max(mx, Math.abs(o.d)));
    const bw = Math.max(1, bsec * 1000 / (tEnd - tStart) * plotW - 1);
    bk.forEach((o, k) => { const hh = o.d / mx * (h / 2 - 5); cx.fillStyle = o.d >= 0 ? 'rgba(0,210,122,.85)' : 'rgba(255,77,94,.85)'; cx.fillRect(X(k * 1000), hh >= 0 ? midY - hh : midY, bw, Math.max(1, Math.abs(hh))); });
    cx.strokeStyle = 'rgba(255,255,255,.12)'; cx.beginPath(); cx.moveTo(0, midY + .5); cx.lineTo(plotR, midY + .5); cx.stroke();
    let cum = 0, cmin = 0, cmax = 0; const pts = [];
    for (const b of D.bars) { if (b[0] * 1000 < tStart) continue; cum += b[5] - b[6]; pts.push([X(b[0] * 1000 + 500), cum]); cmin = Math.min(cmin, cum); cmax = Math.max(cmax, cum); }
    const cr = Math.max(1, cmax - cmin);
    cx.beginPath(); pts.forEach((p, i) => { const y = top + 4 + (1 - (p[1] - cmin) / cr) * (h - 8); i ? cx.lineTo(p[0], y) : cx.moveTo(p[0], y); });
    cx.strokeStyle = '#22d3ee'; cx.lineWidth = 1.4; cx.stroke();
    cx.fillStyle = '#7f8da0'; cx.textAlign = 'left'; cx.textBaseline = 'top'; cx.font = '10.5px system-ui';
    cx.fillText(`Net delta per ${bsec}s (bars) · cumulative delta in window (line): ${sgn(cum)}${fmtQ(cum)}`, 6, top + 3);
    cx.textAlign = 'left'; cx.fillStyle = '#7f8da0'; cx.fillText(fmtQ(mx), plotR + 6, top + 4); cx.fillText('-' + fmtQ(mx), plotR + 6, top + h - 14);
    cx.font = '11px ui-monospace,Consolas,monospace';
  }
  // legend
  cx.textAlign = 'left'; cx.textBaseline = 'top'; cx.fillStyle = 'rgba(215,224,234,.85)'; cx.font = '11px system-ui';
  cx.fillText(`${D.sym} · ${D.win / 60} min · heat = resting orders (${D.depth.b.length} levels/side) · ● buy / ● sell aggressor · white ring = big print`, 8, plotT + 4);
  cx.font = '11px ui-monospace,Consolas,monospace';

  // crosshair + tooltip
  const m = S.mouse, tip = $('#tip');
  if (m && m.x < plotR && m.y > plotT && m.y < plotB) {
    cx.strokeStyle = 'rgba(255,255,255,.35)'; cx.setLineDash([2, 3]); cx.beginPath(); cx.moveTo(m.x, plotT); cx.lineTo(m.x, CH - padB); cx.moveTo(0, m.y); cx.lineTo(plotR, m.y); cx.stroke(); cx.setLineDash([]);
    const tm = tStart + m.x / plotW * (tEnd - tStart), pr = hi - (m.y - plotT) / plotH * (hi - lo), sec = Math.floor(tm / 1000);
    let sn = null; for (let i = D.snaps.length - 1; i >= 0; i--) if (D.snaps[i][0] <= sec) { sn = D.snaps[i]; break; }
    let book = '—'; if (sn) { for (const [nm, arr] of [['BID', sn[1]], ['ASK', sn[2]]]) for (let i = 0; i < arr.length; i += 2) if (Math.abs(arr[i] - pr) <= tick * .6) book = `${nm} ${arr[i + 1].toLocaleString('en-IN')} @ ${arr[i].toFixed(2)}`; }
    const bar = D.bars.find(b => b[0] === sec); const dl = bar ? `buy ${bar[5].toLocaleString('en-IN')} / sell ${bar[6].toLocaleString('en-IN')}` : '—';
    tip.textContent = `${fmtT(tm)}   ${pr.toFixed(2)}\nbook: ${book}\nthis second: ${dl}`;
    tip.style.display = 'block'; tip.style.left = Math.min(m.x + 14, CW - 250) + 'px'; tip.style.top = Math.max(4, m.y - 54) + 'px';
  } else tip.style.display = 'none';
}
function loop() { if (S.dirty) { S.dirty = false; try { drawChart(); } catch (e) { console.error(e); } } requestAnimationFrame(loop); }
cv.addEventListener('mousemove', e => { const r = cv.getBoundingClientRect(); S.mouse = {x: e.clientX - r.left, y: e.clientY - r.top}; S.dirty = true; });
cv.addEventListener('mouseleave', () => { S.mouse = null; S.dirty = true; });
cv.addEventListener('wheel', e => { e.preventDefault(); S.yz = clamp(S.yz * (e.deltaY > 0 ? 1.12 : 0.89), 0.25, 5); S.dirty = true; }, {passive: false});
cv.addEventListener('dblclick', () => { S.yz = 1; S.dirty = true; });

/* chart controls */
$$('#winBtns button').forEach(b => { b.classList.toggle('on', +b.dataset.w === S.win); b.onclick = () => { S.win = +b.dataset.w; store.set('win', S.win); $$('#winBtns button').forEach(x => x.classList.toggle('on', x === b)); sendSelect(); }; });
[['tHeat', 'heat'], ['tBub', 'bub'], ['tCvd', 'cvd']].forEach(([id, k]) => { const b = $('#' + id); b.classList.toggle('on', S.layers[k]); b.onclick = () => { S.layers[k] = !S.layers[k]; store.set(k, S.layers[k]); b.classList.toggle('on', S.layers[k]); S.dirty = true; }; });
$('#minBub').value = String(S.minBub); $('#minBub').onchange = e => { S.minBub = +e.target.value; store.set('minBub', S.minBub); S.dirty = true; };
$('#gain').value = S.gain; $('#gain').oninput = e => { S.gain = +e.target.value; store.set('gain', S.gain); S.dirty = true; };
$('#bsize').value = S.bsize; $('#bsize').oninput = e => { S.bsize = +e.target.value; store.set('bsize', S.bsize); S.dirty = true; };
$('#tapeMin').value = String(S.tapeMin); $('#tapeMin').onchange = e => { S.tapeMin = +e.target.value; store.set('tapeMin', S.tapeMin); renderTape(); };
function renderAll() { renderScanner(); renderTop(); renderBreadth(); renderTape(); renderDOM(); drawProfile(); }

/* ═════════════ start ═════════════ */
resizeChart(); requestAnimationFrame(loop);
connectWS(); loadSymbols(); loadAlerts();
