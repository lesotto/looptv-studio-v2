/* Channels & partner feeds tab */
window.ChannelsView = (() => {
  const { api, esc, run, toast } = LT, $ = (id) => document.getElementById(id);
  let data = null, cat = '', wired = false;
  const PATH = { mrss: ['Direct MRSS', 'a'], vimeo_showcase: ['Vimeo Showcase', 'b'], loop_epg: ['Loop EPG', ''], studio: ['Studio AI', 's'], manual: ['Manual upload', ''] };
  const CATS = ['Music', 'Action & Adventure', 'Travel & Places', 'Nature & Wildlife', 'Lifestyle & Culture', 'News', 'Kids & Family', 'Featured', 'Studio AI', 'Partner'];
  const DAYPARTS = [['morning', 'Morning'], ['lunch', 'Lunch'], ['evening', 'Evening'], ['', 'All day']];

  async function load() { data = await api('/api/channels'); drawMetrics(); drawSources(); drawCats(); drawList(); }

  function drawMetrics() {
    const s = data.summary;
    $('chMetrics').innerHTML = [
      [s.live_epg, 'Live on loop.tv'], [s.studio_ai, 'Studio AI'], [`${s.mrss} MRSS · ${s.vimeo_legacy} Vimeo`, 'Intake paths'], [`${s.mrss_connected}`, 'Feed URLs saved'],
      [s.enabled_for_playlists, 'Loop channels in playlists'], [data.epg.updated_label.replace(' MT', ''), 'loop.tv snapshot (MT)'],
    ].map(([n, l]) => `<div class="ch-metric"><b>${esc(n)}</b><span>${esc(l)}</span></div>`).join('');
    $('chFoot').textContent = `Channel list from the loop.tv program guide snapshot "${data.epg.title}", updated ${data.epg.updated_label}. ${data.poll_note}`;
  }
  function drawSources() {
    $('chRedesign').textContent = data.redesign_note;
    $('chSources').innerHTML = data.partner_sources.map((p) => `<div class="src"><div class="nm"><b>${esc(p.name)}</b></div><div><span class="pill ${p.path === 'mrss' ? 'a' : 'b'}">${p.path === 'mrss' ? 'Path A · MRSS' : 'Path B · Vimeo legacy'}</span></div><p>${esc(p.feeds)}. ${esc(p.note)}</p></div>`).join('');
  }
  function drawCats() {
    const present = CATS.filter((c) => data.summary.by_category[c]);
    $('chCats').innerHTML = [['', 'All'], ...present.map((c) => [c, c])].map(([k, l]) => `<button type="button" class="chip" role="radio" aria-checked="${cat === k}" data-c="${esc(k)}">${esc(l)}${k && data.summary.by_category[k] ? `<small>${data.summary.by_category[k]}</small>` : ''}</button>`).join('');
    $('chCats').querySelectorAll('button').forEach((b) => b.onclick = () => { cat = b.dataset.c; drawCats(); drawList(); });
    $('chAddCat').innerHTML = CATS.filter((c) => c !== 'Studio AI').map((c) => `<option ${c === 'Partner' ? 'selected' : ''}>${esc(c)}</option>`).join('');
  }
  function visible() {
    const q = $('chQ').value.trim().toLowerCase(), path = $('chPath').value;
    return data.channels.filter((c) => (!cat || c.category === cat) && (!path || c.intake_path === path) &&
      (!q || [c.name, c.description, c.provider, c.category, ...(c.aliases || [])].join(' ').toLowerCase().includes(q)));
  }
  function feedState(c) {
    if (c.intake_path === 'studio') return '<span class="pill s">Made in Studio</span>';
    if (c.feed_url) return `<span class="pill ok">Feed URL saved</span>${c.last_check ? `<span>${esc(c.last_check.ok ? `Last check: ${c.last_check.items} items` : 'Last check failed')}</span>` : ''}`;
    return '<button class="link" data-edit>No feed URL · add</button>';
  }
  function row(c) {
    const [pl, pc] = PATH[c.intake_path] || [c.intake_path, ''];
    const alias = (c.aliases || []).length ? ` <span class="small muted">also shown as ${esc(c.aliases.join(', '))}</span>` : '';
    return `<article class="ch-row" data-id="${esc(c.id)}">
      <div><div class="nm"><b>${esc(c.name)}</b>${alias}<span class="pill">${esc(c.category)}</span>${(c.vibes || []).slice(0, 2).map((v) => `<span class="pill">${esc(v)}</span>`).join('')}</div>${c.description ? `<div class="desc">${esc(c.description)}</div>` : ''}${c.provider && c.provider !== 'LoopTV Studio' ? `<div class="desc">Provider: ${esc(c.provider)}</div>` : ''}</div>
      <div class="meta"><span class="pill ${pc}">${esc(pl)}</span><span class="pill ${c.lane === 'pbs_clean' ? 's' : ''}">${c.lane === 'pbs_clean' ? 'PBS clean' : 'Commercial'}</span>${c.status === 'paused' ? '<span class="pill b">Paused</span>' : ''}${feedState(c)}</div>
      <div class="acts">${c.source_origin !== 'studio_ai' ? `<label><input type="checkbox" data-inp ${c.in_playlists ? 'checked' : ''} ${c.status === 'paused' ? 'disabled' : ''}> In playlists</label>` : '<span class="pill s">In playlists</span>'}
        ${c.feed_url ? '<button class="btn ghost sm" data-sync>Check feed</button>' : ''}<a class="btn ghost sm" href="/drop/${esc(c.id)}" target="_blank" rel="noopener">${c.drop_locked ? '🔒 ' : ''}Drop Page</a><button class="btn ghost sm" data-wf>Workflow &amp; upload</button><button class="btn ghost sm" data-add>Add to playlist</button><button class="btn ghost sm" data-edit>Edit</button></div>
    </article>`;
  }
  function drawList() {
    const rows = visible();
    $('chList').innerHTML = rows.map(row).join('') || '<p class="muted">No channels match these filters.</p>';
    $('chList').querySelectorAll('.ch-row').forEach(bind);
  }
  const find = (id) => data.channels.find((c) => c.id === id);
  function bind(el) {
    const c = find(el.dataset.id);
    el.querySelectorAll('[data-edit]').forEach((b) => b.onclick = () => edit(el, c));
    const inp = el.querySelector('[data-inp]');
    if (inp) inp.onchange = () => run(inp, async () => { await api('/api/channels/' + c.id, { method: 'PATCH', json: { in_playlists: inp.checked } }); toast(inp.checked ? `${c.name} can now be used in venue playlists.` : `${c.name} is hidden from playlist choices.`); await load(); });
    const sy = el.querySelector('[data-sync]');
    if (sy) sy.onclick = () => run(sy, async () => { const r = await api(`/api/channels/${c.id}/sync`, { method: 'POST' }); toast(r.message, !r.ok); await load(); }, 'Checking');
    el.querySelector('[data-add]').onclick = () => addPicker(el, c);
    el.querySelector('[data-wf]').onclick = () => wfDrawer(el, c);
  }
  function opts(list, sel) { return list.map(([v, l]) => `<option value="${esc(v)}" ${v === sel ? 'selected' : ''}>${esc(l)}</option>`).join(''); }
  function edit(el, c) {
    if (el.querySelector('.ch-edit')) { el.querySelector('.ch-edit').remove(); return; }
    el.querySelectorAll('.ch-edit,.ch-pick').forEach((x) => x.remove());
    const studio = c.source_origin === 'studio_ai';
    el.insertAdjacentHTML('beforeend', `<div class="ch-edit">
      <label class="wide">Feed URL (MRSS)<input data-f="feed_url" inputmode="url" placeholder="https://" value="${esc(c.feed_url || '')}" ${studio ? 'disabled' : ''}></label>
      <label>Partner or provider<input data-f="provider" maxlength="80" value="${esc(c.provider || '')}"></label>
      <label>How content arrives<select data-f="intake_path" ${studio ? 'disabled' : ''}>${opts(Object.entries(PATH).filter(([k]) => studio || k !== 'studio').map(([k, v]) => [k, v[0]]), c.intake_path)}</select></label>
      <label>Feed check every (minutes)<input data-f="poll_interval_minutes" type="number" min="5" max="1440" value="${c.poll_interval_minutes ?? ''}"></label>
      <label>Lane<select data-f="lane">${opts([['commercial', 'Commercial'], ['pbs_clean', 'PBS clean']], c.lane)}</select></label>
      <label>Status<select data-f="status">${opts([['live_epg', 'Live on loop.tv'], ['active', 'Active'], ['paused', 'Paused']], c.status)}</select></label>
      <label>Category<select data-f="category">${opts(CATS.map((x) => [x, x]), c.category)}</select></label>
      <label class="ck"><input type="checkbox" data-f="allow_interleave" ${c.allow_interleave ? 'checked' : ''} ${c.lane === 'pbs_clean' ? 'disabled' : ''}> Venue promos may play around this channel</label>
      <label class="ck"><input type="checkbox" data-f="epg_enabled" ${c.epg_enabled ? 'checked' : ''}> Shown on loop.tv</label>
      ${studio ? '' : `<label class="ck"><input type="checkbox" data-f="in_playlists" ${c.in_playlists ? 'checked' : ''}> Available in venue playlists</label>`}
      <label class="wide">Notes<input data-f="notes" maxlength="600" value="${esc(c.notes || '')}"></label>
      <p class="small muted wide" data-pbs ${c.lane === 'pbs_clean' ? '' : 'hidden'}>PBS clean channels never carry ads, venue promos or venue QR codes.</p>
      <div class="actions"><button class="btn primary sm" data-save>Save</button><button class="btn ghost sm" data-cancel>Cancel</button></div></div>`);
    const box = el.querySelector('.ch-edit'), f = (k) => box.querySelector(`[data-f="${k}"]`);
    f('lane').onchange = () => { const p = f('lane').value === 'pbs_clean'; f('allow_interleave').disabled = p; if (p) f('allow_interleave').checked = false; box.querySelector('[data-pbs]').hidden = !p; };
    box.querySelector('[data-cancel]').onclick = () => box.remove();
    box.querySelector('[data-save]').onclick = (e) => run(e.target, async () => {
      const body = { provider: f('provider').value, poll_interval_minutes: f('poll_interval_minutes').value, lane: f('lane').value, status: f('status').value, category: f('category').value,
        allow_interleave: f('allow_interleave').checked, epg_enabled: f('epg_enabled').checked, notes: f('notes').value };
      if (!studio) { body.feed_url = f('feed_url').value.trim(); body.intake_path = f('intake_path').value; body.in_playlists = f('in_playlists').checked; }
      await api('/api/channels/' + c.id, { method: 'PATCH', json: body }); toast(`${c.name} saved.`); await load();
    }, 'Saving');
  }
  async function wfDrawer(el, c) {
    if (el.querySelector('.ch-wf')) { el.querySelector('.ch-wf').remove(); return; }
    el.querySelectorAll('.ch-edit,.ch-pick,.ch-wf').forEach((x) => x.remove());
    try {
      const d = await api('/api/workflows/channel/' + c.id);
      const st = d.stepper.map((s) => `<span class="pill ${s.status === 'complete' ? 'ok' : s.status === 'ready' ? 'a' : s.status === 'failed' ? 'b' : ''}">${esc(s.label)}</span>`).join(' ');
      el.insertAdjacentHTML('beforeend', `<div class="ch-edit ch-wf">
        <div class="wide"><div class="nm"><b>${esc(d.workflow.label)}</b><span class="pill ${d.r2.configured ? 'ok' : 'b'}">${d.r2.configured ? 'R2 live' : 'Staged locally'}</span></div>
        <div class="meta" style="margin:8px 0">${st}</div>
        <ol class="wf-steps small muted">${d.workflow.steps.map((x) => `<li>${esc(x)}</li>`).join('')}</ol>
        <p class="small muted">R2 media key: <code>${esc(d.canonical_paths.r2_media_uri)}</code> · MRSS feed: <code>${esc(d.canonical_paths.r2_feed_uri)}</code></p></div>
        <div class="actions"><a class="btn primary sm" href="#intake/${esc(c.id)}">Open Intake &amp; XML for ${esc(c.name)} →</a><a class="btn ghost sm" href="${LT.API}${d.mrss_export_path}" target="_blank" rel="noopener">Export MRSS XML</a><button type="button" class="btn ghost sm" data-copy>Copy delivery spec</button><button type="button" class="btn ghost sm" data-cancel>Close</button></div></div>`);
      const box = el.querySelector('.ch-wf');
      box.querySelector('[data-cancel]').onclick = () => box.remove();
      box.querySelector('[data-copy]').onclick = () => navigator.clipboard.writeText(d.handoff_spec).then(() => toast('Partner delivery spec copied.'), () => toast('Could not copy.', true));
    } catch (e) { toast(e.message, true); }
  }
  function addPicker(el, c) {
    if (el.querySelector('.ch-pick')) { el.querySelector('.ch-pick').remove(); return; }
    el.querySelectorAll('.ch-edit,.ch-pick').forEach((x) => x.remove());
    const vs = data.venues || [];
    if (!vs.length) { toast('Add a venue first, then place channels in its playlist.'); return; }
    el.insertAdjacentHTML('beforeend', `<div class="ch-edit ch-pick">
      <label>Venue<select data-p="venue">${vs.map((v) => `<option value="${esc(v.id)}">${esc(v.name)}${v.lane === 'pbs_clean' ? ' · PBS clean' : ''}</option>`).join('')}</select></label>
      <label>Part of day<select data-p="daypart">${opts(DAYPARTS, '')}</select></label>
      <label>Share (0 removes)<input data-p="weight" type="number" min="0" max="100" step="5" value="20"></label>
      <div class="actions"><button class="btn primary sm" data-go>Add to playlist</button><button class="btn ghost sm" data-cancel>Cancel</button><a class="small" href="#playlists">Open Playlists →</a></div></div>`);
    const box = el.querySelector('.ch-pick'), p = (k) => box.querySelector(`[data-p="${k}"]`);
    box.querySelector('[data-cancel]').onclick = () => box.remove();
    box.querySelector('[data-go]').onclick = (e) => run(e.target, async () => {
      const w = +p('weight').value;
      await api(`/api/channels/${c.id}/add-to-playlist`, { json: { venue_id: p('venue').value, daypart: p('daypart').value || null, weight: w } });
      const vn = vs.find((v) => v.id === p('venue').value);
      toast(w ? `${c.name} added to ${vn ? vn.name : 'the venue'} playlist.` : `${c.name} removed from ${vn ? vn.name : 'the venue'} playlist.`); await load();
    }, 'Saving');
  }
  function wire() {
    if (wired) return; wired = true;
    $('chQ').oninput = drawList; $('chPath').onchange = drawList;
    $('chAddBtn').onclick = () => { $('chAdd').hidden = !$('chAdd').hidden; if (!$('chAdd').hidden) $('chAdd').querySelector('input').focus(); };
    $('chAddCancel').onclick = () => { $('chAdd').hidden = true; };
    $('chAdd').onsubmit = (e) => { e.preventDefault(); run(e.submitter, async () => { const b = Object.fromEntries(new FormData(e.target)); await api('/api/channels', { json: b }); e.target.reset(); $('chAdd').hidden = true; toast('Channel added.'); await load(); }, 'Saving'); };
    $('chEpg').onclick = (e) => run(e.target, async () => { const r = await api('/api/channels/sync-epg-preview', { method: 'POST' }); $('chEpgNote').hidden = false; $('chEpgNote').textContent = r.message; }, 'Checking');
  }
  return { async show() { wire(); try { await load(); } catch (e) { toast(e.message, true); } } };
})();
