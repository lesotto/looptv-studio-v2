/* The venue window. Used in the studio and on its own in embed.html. */
window.VenueWindow = function (root, { id, onChange } = {}) {
  const { api, esc, lib, run, screen, engine, toast, mmss } = LT;
  let v = null, timer = null, player = null, sig = '', dead = false;
  const hour = new Date().getHours(); let part = hour < 11 ? 'morning' : hour < 16 ? 'lunch' : 'evening';
  const eng = () => (engine() ? { engine: engine() } : {});
  const list = (x) => (x || []).map((s) => typeof s === 'string' ? s : [s.name, s.detail, s.when].filter(Boolean).join(', '));

  function start() {
    root.innerHTML = `<div class="vw"><h2>Set up your screens</h2><p class="muted">Tell us who you are. The agent reads your website and asks only what it could not find.</p>
      <form class="vw-form"><label>Venue name<input name="name" required maxlength="80" autocomplete="organization" placeholder="Copper Rail Taproom"></label>
      <label><span>Website <span class="muted">(optional)</span></span><input name="website" inputmode="url" autocomplete="url" placeholder="yourvenue.com"></label>
      <button class="btn primary">Start</button></form></div>`;
    root.querySelector('form').onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target);
      run(e.submitter || root.querySelector('button'), async () => { v = await api('/api/venues', { json: { name: f.get('name'), website: f.get('website') } }); id = v.id; onChange && onChange(v); draw(true); }, f.get('website') ? 'Reading your website' : 'One moment'); };
  }

  const facts = (p) => { const r = [['Type', p.type], ['Where', p.city], ['Mood', p.vibe], ['Hours', p.hours], ['Specials', list(p.specials).join(' · ')], ['Events', list(p.events).join(' · ')], ['Known for', list(p.highlights).join(', ')], ['Scan goes to', p.qr_target], ['Sponsor ads', p.sponsor_ads === true ? 'Yes' : p.sponsor_ads === false ? 'No' : null]].filter((x) => x[1]);
    return r.length ? `<dl class="facts">${r.map(([k, x]) => `<div><dt>${k}</dt><dd>${esc(x)}</dd></div>`).join('')}</dl>` : ''; };

  function asking() {
    const site = v.site && v.site.error ? `<p class="note">${esc(v.site.error)}</p>` : v.found && v.found.length && v.asked <= 1 ? `<div class="found"><b>Found on your website</b><ul>${v.found.map((f) => `<li>${esc(f)}</li>`).join('')}</ul></div>` : '';
    if (v.status === 'asking' && v.question) {
      root.innerHTML = `<div class="vw"><div class="kicker">${esc(v.profile.name)} · question ${v.asked}</div>${site}<h2 class="q">${esc(v.question.text)}</h2>
        <div class="opts">${v.question.options.map((o) => `<button class="opt">${esc(o)}</button>`).join('')}</div>
        <form class="ask-row"><input name="t" maxlength="600" aria-label="Your answer" placeholder="Or type your answer"><button class="btn primary">Next</button></form>
        <button class="link" data-skip>Skip the questions and build</button></div>`;
      const send = (btn, text) => run(btn, async () => { v = await api(`/api/venues/${id}/answer`, { json: { text } }); draw(true); }, 'Got it');
      const inp = root.querySelector('input'), picked = new Set();
      root.querySelectorAll('.opt').forEach((b) => b.onclick = () => { picked.has(b.textContent) ? picked.delete(b.textContent) : picked.add(b.textContent); b.setAttribute('aria-pressed', picked.has(b.textContent)); });
      root.querySelector('form').onsubmit = (e) => { e.preventDefault(); const t = [...picked, inp.value.trim()].filter(Boolean).join('. '); if (!t) return inp.focus(); send(root.querySelector('form button'), t); };
      root.querySelector('[data-skip]').onclick = (e) => run(e.target, async () => { v = await api(`/api/venues/${id}/skip`, { method: 'POST' }); draw(true); });
    } else {
      root.innerHTML = `<div class="vw"><div class="kicker">${esc(v.profile.name)}</div><h2>Ready to build</h2><p class="muted">Three 30-second promos with scan codes, plus a playlist for morning, lunch and evening. Nothing plays until you approve it.</p>${v.job && v.job.error ? `<p class="note bad">${esc(v.job.error)}</p>` : ''}${facts(v.profile)}
        <div class="actions"><button class="btn primary" data-build>Build my screens</button><label class="btn ghost file">Add your own photos<input type="file" accept="image/*" multiple hidden></label><span class="muted small">${v.photos.length ? `${v.photos.length} photo${v.photos.length > 1 ? 's' : ''} added` : 'Your photos replace AI pictures'}</span></div></div>`;
      root.querySelector('[data-build]').onclick = (e) => run(e.target, async () => { v = await api(`/api/venues/${id}/build`, { json: eng() }); draw(true); }, 'Starting');
      photos();
    }
  }
  function photos() { const f = root.querySelector('input[type=file]'); if (f) f.onchange = async () => { for (const x of f.files) { const d = new FormData(); d.append('file', x); try { v = await api(`/api/venues/${id}/photo`, { body: d }); } catch (e) { toast(e.message, true); } } toast('Photos saved. New promos will use them.'); draw(true); }; }

  const jobBox = () => { const j = v.job; if (!j) return ''; const last = j.status === 'running';
    const rows = j.steps.map((s, i) => `<li class="${last && i === j.steps.length - 1 ? 'now' : ''}"><b>${esc(s.agent)}</b> ${esc(s.text)}${s.detail ? `<details><summary>See what was written</summary><pre>${esc(s.detail)}</pre></details>` : ''}</li>`).join('');
    if (last) return `<div class="job live"><b>${esc(j.title)}</b><ol>${rows || '<li class="now">Reading your request</li>'}</ol></div>`;
    return `<details class="job"><summary>${j.status === 'failed' ? `Stopped: ${esc(j.error)}` : `Agent activity (${j.steps.length} steps, ${j.seconds || 0} s)`}</summary><ol>${rows}</ol>${j.math && j.images ? `<p class="small muted">Demo math: ${j.images} pictures x $0.009 = $${j.math.usd_images.toFixed(3)} on the production image list price, or $0 on a Mac mini.</p>` : ''}</details>`; };

  function card(a) {
    const live = a.status === 'approved', p = a.promo;
    return `<article class="promo"><video controls playsinline preload="none" poster="${lib(a.thumb_key)}" src="${lib(a.media_key)}"></video><div class="b"><b>${esc(a.title)}</b>
      <span class="muted small">${mmss(a.duration)} · ${p ? (a.dayparts.length ? a.dayparts.join(' and ') : 'all day') : 'your show'}${a.expires ? ` · ends ${esc(a.expires)}` : ''}</span>
      <div class="actions">${live ? '<span class="check ok">On your screens</span>' : `<button class="btn ok sm" data-ok="${a.guid}">Approve</button>`}<button class="link" data-stop="${a.guid}">${live ? 'Take down' : 'Discard'}</button></div></div></article>`;
  }
  function show(r) { const done = r.status === 'awaiting_approval';
    return `<article class="promo">${done && r.final ? `<video controls playsinline preload="none" poster="${LT.API + r.thumbnail}" src="${LT.API + r.final.url}"></video>` : '<div class="wait"></div>'}<div class="b"><b>${esc(r.title || r.prompt)}</b><span class="muted small">${done ? 'Your show, ready to watch' : r.status === 'failed' ? 'Stopped: ' + esc(r.error) : r.status === 'approved' ? 'Adding to your screens' : 'The studio crew is working: ' + esc(r.current_stage || 'queued').replace('_', ' ')}</span>${done ? `<div class="actions"><button class="btn ok sm" data-run="${r.id}">Approve</button></div>` : ''}</div></article>`; }

  function live() {
    const busy = v.job && v.job.status === 'running', drafts = v.assets.filter((a) => a.status !== 'approved');
    root.innerHTML = `<div class="vw wide"><div class="vw-head"><div><div class="kicker">${v.sample ? 'Sample venue' : 'Your screens'}</div><h2>${esc(v.profile.name)}</h2></div>
        <div class="seg" role="tablist">${['morning', 'lunch', 'evening'].map((d) => `<button role="tab" aria-selected="${d === part}" data-d="${d}">${d[0].toUpperCase() + d.slice(1)}</button>`).join('')}</div></div>
      <div class="vw-grid"><div><div id="vwScreen"></div><p class="small muted" id="vwNote"></p></div>
      <div><form class="make"><label for="vwAsk">What do you want on your screens?</label><textarea id="vwAsk" rows="3" maxlength="600" placeholder="Two dollar tacos this Friday from 4 to 7" ${busy ? 'disabled' : ''}></textarea>
        <div class="ideas">${['Make a promo for our next event', 'More stunts in the evening', 'A funny cartoon about our bartender', 'Show my promos every 10 minutes'].map((x) => `<button type="button" class="idea">${x}</button>`).join('')}</div>
        <div class="actions"><button class="btn primary" ${busy ? 'disabled' : ''}>Make it</button><label class="btn ghost file">Add photos<input type="file" accept="image/*" multiple hidden></label>${v.profile.website ? '<button type="button" class="btn ghost" data-rescan>Check my website</button>' : ''}</div></form>
        <div id="vwChat">${v.chat.filter((c) => c.who === 'agent').slice(-1).filter((c) => !c.text.trim().endsWith('?')).map((c) => `<p class="say">${esc(c.text)}</p>`).join('')}</div>${jobBox()}</div></div>
      <div class="row-h"><h3>Your content</h3>${drafts.length > 1 ? `<button class="btn ok sm" data-all>Approve all ${drafts.length}</button>` : ''}</div>
      <div class="promos">${v.shows.map(show).join('') + v.assets.map(card).join('') || '<p class="muted">Your promos appear here as they finish.</p>'}</div>
      <details class="more"><summary>What the agent knows about ${esc(v.profile.name)}</summary>${facts(v.profile)}<p class="small muted">To change anything, just type it in the box, for example "we now close at 11".</p></details></div>`;
    player = screen(root.querySelector('#vwScreen'), id); loadPart();
    const ta = root.querySelector('#vwAsk');
    root.querySelectorAll('.idea').forEach((b) => b.onclick = () => { ta.value = b.textContent; ta.focus(); });
    ta.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); root.querySelector('.make').requestSubmit(); } };
    root.querySelector('.make').onsubmit = (e) => { e.preventDefault(); const text = ta.value.trim(); if (!text) return ta.focus(); run(root.querySelector('.make .primary'), async () => { v = await api(`/api/venues/${id}/ask`, { json: { text, ...eng() } }); draw(true); }, 'On it'); };
    root.querySelectorAll('[data-d]').forEach((b) => b.onclick = () => { part = b.dataset.d; root.querySelectorAll('[data-d]').forEach((x) => x.setAttribute('aria-selected', x === b)); loadPart(); });
    const act = (b, path, msg) => run(b, async () => { await api(path, { method: 'POST' }); toast(msg); await refresh(true); });
    root.querySelectorAll('[data-ok]').forEach((b) => b.onclick = () => act(b, `/api/assets/${b.dataset.ok}/approve`, 'Approved. It is now in your playlist.'));
    root.querySelectorAll('[data-stop]').forEach((b) => b.onclick = () => act(b, `/api/assets/${b.dataset.stop}/stop`, 'Removed from your screens.'));
    root.querySelectorAll('[data-run]').forEach((b) => b.onclick = () => act(b, `/api/runs/${b.dataset.run}/approve`, 'Approved. Converting it for your screens.'));
    const all = root.querySelector('[data-all]'); if (all) all.onclick = () => run(all, async () => { for (const a of drafts) await api(`/api/assets/${a.guid}/approve`, { method: 'POST' }); toast('All approved and in your playlist.'); await refresh(true); });
    const rs = root.querySelector('[data-rescan]'); if (rs) rs.onclick = () => run(rs, async () => { v = await api(`/api/venues/${id}/rescan`, { method: 'POST' }); draw(true); });
    const lk = root.querySelector('[data-lock]');
    if (lk) lk.onclick = () => {
      if (v.edit_protected && !venueToken(id)) {
        const c = prompt('Enter this venue passcode to enable editing in this browser:');
        if (!c) return;
        venueToken(id, c.trim()); toast('Passcode saved for this session.'); draw(true); return;
      }
      const next = prompt(v.edit_protected ? 'Enter a new passcode (min 4 chars), or leave blank to remove edit lock:' : 'Set an edit passcode (min 4 chars) to protect this venue:');
      if (next === null) return;
      run(lk, async () => {
        v = await api(`/api/venues/${id}/lock`, { json: { passcode: next.trim() || null, current_passcode: venueToken(id) || null } });
        venueToken(id, next.trim() ? next.trim() : null);
        toast(v.edit_protected ? 'Venue edit passcode updated.' : 'Venue edit lock removed.'); draw(true);
      });
    };
    photos();
  }
  async function loadPart() { try { const m = await api(`/api/venues/${id}/manifest?daypart=${part}`); player.set(m); const s = m.share_seconds || {}, t = m.seconds || 1;
    root.querySelector('#vwNote').textContent = m.items.length ? `Next 30 minutes: ${Math.round((s.content || 0) / t * 100)}% shows, ${Math.round((s.venue_promo || 0) / t * 100)}% your promos, ${Math.round((s.network_ad || 0) / t * 100)}% sponsor ads. ${m.notes.join(' ')}` : m.notes.join(' '); } catch (e) { toast(e.message, true); } }

  const mark = () => JSON.stringify([v.status, v.question, v.job && [v.job.status, v.job.steps.length], v.assets.map((a) => [a.guid, a.status]), v.shows.map((s) => [s.id, s.status, s.current_stage]), v.recipe]);
  function draw(force) {
    const s = mark(), typing = root.querySelector('#vwAsk'), keep = typing && typing.value; clearTimeout(timer);
    if (force || s !== sig) {
      const vid = root.querySelector('.tv video'), playing = vid && !vid.paused; sig = s;
      if (v.status === 'live' && playing && !force) { /* do not interrupt playback; refresh after */ sig = ''; }
      else if (v.status === 'live') { live(); if (!force && keep) root.querySelector('#vwAsk').value = keep; }
      else if (v.status === 'building') root.innerHTML = `<div class="vw"><div class="kicker">${esc(v.profile.name)}</div><h2>Building your screens</h2>${jobBox()}</div>`;
      else asking();
    }
    const working = (v.job && v.job.status === 'running') || v.shows.some((x) => !['awaiting_approval', 'failed'].includes(x.status));
    if (working && !dead) timer = setTimeout(() => refresh(), 2500);
  }
  async function refresh(force) { try { v = await api('/api/venues/' + id); if (!dead) draw(force); onChange && onChange(v); } catch (e) { if (!dead) timer = setTimeout(refresh, 4000); } }
  if (id) { root.innerHTML = '<p class="muted">Opening</p>'; refresh(true); } else start();
  return { destroy() { dead = true; clearTimeout(timer); player && player.stop(); root.innerHTML = ''; } };
};
