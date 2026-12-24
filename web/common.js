window.LT = (() => {
  const raw = window.__API_BASE__ || '';
  const API = raw.startsWith('__PORT') ? location.origin : raw.replace(/\/$/, '');
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const operator = (v) => {
    try {
      if (v !== undefined) { localStorage.setItem('lt_operator', v); return v; }
      return localStorage.getItem('lt_operator') || 'Les Ottolenghi';
    } catch { return 'Les Ottolenghi'; }
  };
  const venueToken = (vid, tok) => {
    const k = 'lt_vtok_' + vid;
    try {
      if (tok === null) { sessionStorage.removeItem(k); return ''; }
      if (tok !== undefined) { sessionStorage.setItem(k, tok); return tok; }
      return sessionStorage.getItem(k) || '';
    } catch { return ''; }
  };
  async function api(path, opts = {}) {
    const form = opts.body instanceof FormData;
    const headers = form ? {} : { 'Content-Type': 'application/json' };
    const m = /^\/api\/venues\/([^/?]+)/.exec(path);
    const vtok = opts.venueToken || (m ? venueToken(m[1]) : '');
    if (vtok) headers['X-Venue-Token'] = vtok;
    const op = operator();
    if (op) headers['X-Operator'] = op;
    if (opts.headers) Object.assign(headers, opts.headers);
    let res;
    try { res = await fetch(API + path, { ...opts, body: opts.json ? JSON.stringify(opts.json) : opts.body, method: opts.method || (opts.json || form ? 'POST' : 'GET'), headers }); }
    catch { throw new Error('The studio server did not answer. Try again in a moment.'); }
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof d.detail === 'string' ? d.detail : res.status === 413 ? 'That file is too large for this preview.' : `That did not work (${res.status}).`);
    return d;
  }
  let timer;
  function toast(msg, bad) {
    let t = document.getElementById('toast');
    if (!t) { t = document.createElement('div'); t.id = 'toast'; t.setAttribute('role', 'status'); document.body.append(t); }
    t.textContent = msg; t.className = 'show' + (bad ? ' bad' : ''); clearTimeout(timer); timer = setTimeout(() => { t.className = ''; }, bad ? 9000 : 4500);
  }
  const lib = (k) => API + '/library/' + k;
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
  const SLOT = { content: 'Show', venue_promo: 'Your promo', network_ad: 'Sponsor ad' };
  // engine choice is shared by every view
  let picked = ''; const engine = (e) => { if (e) picked = e; return picked; };
  async function run(btn, fn, busy) {
    const old = btn.innerHTML; btn.disabled = true; if (busy) btn.textContent = busy;
    try { return await fn(); } catch (e) { toast(e.message, true); } finally { if (btn.isConnected) { btn.disabled = false; btn.innerHTML = old; } }
  }

  /* Screen player: plays a manifest in order and reports each play */
  function screen(el, venueId, { compact } = {}) {
    let m = null, i = 0, on = false;
    el.innerHTML = `<div class="tv"><video playsinline muted preload="metadata"></video><button class="tv-play" aria-label="Play the screen"><svg width="26" height="26" viewBox="0 0 24 24" fill="currentColor"><path d="M7 4v16l13-8z"/></svg></button><div class="tv-tag"></div></div>
      <div class="tv-bar"><div class="tv-now"></div><div class="tv-btns"><button class="btn ghost sm" data-a="sound">Sound on</button><button class="btn ghost sm" data-a="insert">Next promo</button><button class="btn ghost sm" data-a="next">Next</button></div></div>
      <div class="strip" role="list" aria-label="Play order"></div>`;
    const v = el.querySelector('video'), q = (s) => el.querySelector(s);
    function load(play) {
      const it = m.items[i]; if (!it) return;
      v.poster = lib(it.thumb_key); v.src = lib(it.media_key); q('.tv-tag').textContent = SLOT[it.slot_type]; q('.tv-tag').className = 'tv-tag ' + it.slot_type;
      const nx = m.items[(i + 1) % m.items.length];
      q('.tv-now').innerHTML = `<b>${esc(it.title)}</b><span class="muted small">Next: ${esc(nx.title)}</span>`;
      el.querySelectorAll('.strip button').forEach((b, k) => b.setAttribute('aria-current', k === i));
      if (play) { on = true; q('.tv-play').hidden = true; v.play().catch(() => { on = false; q('.tv-play').hidden = false; }); api('/api/events', { json: { venue_id: venueId, asset: it.guid, slot_type: it.slot_type, daypart: m.daypart } }).catch(() => {}); }
    }
    const go = (n) => { i = (n + m.items.length) % m.items.length; load(on); };
    q('.tv-play').onclick = () => { if (m && m.items.length) load(true); };
    v.onclick = () => { if (on) { v.pause(); on = false; q('.tv-play').hidden = false; } };
    v.onended = () => go(i + 1);
    q('[data-a=next]').onclick = () => m && go(i + 1);
    q('[data-a=insert]').onclick = () => { if (!m) return; for (let k = 1; k <= m.items.length; k++) if (m.items[(i + k) % m.items.length].slot_type !== 'content') return go(i + k); toast('No promos are approved for this part of the day yet.'); };
    q('[data-a=sound]').onclick = (e) => { v.muted = !v.muted; e.target.textContent = v.muted ? 'Sound on' : 'Sound off'; };
    return {
      set(man) {
        m = man; i = 0; on = false; v.pause(); q('.tv-play').hidden = !m.items.length; q('.tv-bar').hidden = !m.items.length;
        q('.strip').innerHTML = m.items.map((x, k) => `<button role="listitem" class="${x.slot_type}" style="flex-grow:${x.duration}" data-k="${k}" title="${esc(SLOT[x.slot_type])}: ${esc(x.title)}" aria-label="${esc(SLOT[x.slot_type])}: ${esc(x.title)}"></button>`).join('');
        q('.strip').querySelectorAll('button').forEach((b) => b.onclick = () => { on = true; go(+b.dataset.k); });
        if (m.items.length) load(false); else { v.removeAttribute('src'); v.load(); q('.tv-tag').textContent = 'Nothing approved yet'; }
      }, stop() { v.pause(); }
    };
  }
  return { API, esc, api, toast, lib, mmss, SLOT, engine, run, screen, venueToken, operator };
})();
