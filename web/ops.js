(() => {
  const { api, esc, lib, run, toast, mmss, screen, SLOT } = LT, $ = (id) => document.getElementById(id);
  let cat = null, win = null, plV = null, plPart = 'lunch', plPlayer = null, jobTimer = null;
  const VIEWS = ['studio', 'venues', 'channels', 'intake', 'playlists', 'library', 'guide', 'setup'];

  async function nav() {
    const [name, arg] = (location.hash.slice(1) || 'studio').split('/'), view = VIEWS.includes(name) ? name : 'studio';
    VIEWS.forEach((x) => { $('v-' + x).hidden = x !== view; const a = document.querySelector(`.tabs a[href="#${x}"]`); view === x ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); });
    document.querySelectorAll('main video').forEach((v) => v.pause()); if (win) { win.destroy(); win = null; } clearTimeout(jobTimer); window.scrollTo(0, 0);
    try { cat = await api('/api/catalog'); await { studio: () => {}, venues: () => venues(arg), channels: () => ChannelsView.show(), intake: () => IntakeView.show(arg), playlists: () => playlists(arg), library, guide: () => GuideView.show(), setup }[view](); } catch (e) { toast(e.message, true); }
  }

  function venues(id) {
    const vs = cat.venues; if (!id && vs.length) id = vs[0].id; if (id === 'new') id = null;
    $('vPick').innerHTML = vs.map((v) => `<a class="chip" href="#venues/${v.id}" ${v.id === id ? 'aria-checked="true"' : ''}>${esc(v.name)}${v.sample ? ' (sample)' : ''}</a>`).join('') + `<a class="chip add" href="#venues/new" ${id ? '' : 'aria-checked="true"'}>Add a venue</a>`;
    const own = $('vShare'); own.hidden = !id;
    if (id) { const u = new URL('./embed.html?venue=' + id, location.href).href.split('#')[0]; own.querySelector('code').textContent = `<iframe src="${u}" width="100%" height="900" style="border:0"></iframe>`; own.querySelector('a').href = u; own.querySelector('button').onclick = () => navigator.clipboard.writeText(own.querySelector('code').textContent).then(() => toast('Copied. Paste it into any page.'), () => toast('Select the code and copy it by hand.', true)); }
    win = VenueWindow($('vWin'), { id, onChange: (v) => { if (!id) { id = v.id; history.replaceState(null, '', '#venues/' + v.id); $('vPick').insertAdjacentHTML('afterbegin', `<a class="chip" href="#venues/${v.id}" aria-checked="true">${esc(v.profile.name)}</a>`); $('vPick').querySelector('.add').removeAttribute('aria-checked'); } } });
  }

  async function playlists(id) {
    const vs = cat.venues.filter((v) => v.status === 'live'); $('plNone').hidden = !!vs.length; $('plBody').hidden = !vs.length; if (!vs.length) return;
    id = vs.some((v) => v.id === id) ? id : vs[0].id; $('plPick').innerHTML = vs.map((v) => `<a class="chip" href="#playlists/${v.id}" ${v.id === id ? 'aria-checked="true"' : ''}>${esc(v.name)}${v.sample ? ' (sample)' : ''}</a>`).join('');
    plV = await api('/api/venues/' + id); plPlayer = screen($('plScreen'), id); drawRecipe(); await loadMan(); drawReport(await api(`/api/venues/${id}/report`));
  }
  async function loadMan() {
    const m = await api(`/api/venues/${plV.id}/manifest?daypart=${plPart}&minutes=60`); plPlayer.set(m); const s = m.share_seconds || {};
    const n = (k) => m.items.filter((i) => i.slot_type === k).length;
    $('plStats').innerHTML = [['content', 'Shows'], ['venue_promo', 'Venue promos'], ['network_ad', 'Sponsor ads']].map(([k, l]) => `<div class="gen ${k}"><b>${n(k)}</b><span>${l} · ${Math.round((s[k] || 0) / (m.seconds || 1) * 100)}%</span></div>`).join('');
    $('plChecks').innerHTML = m.problems.length ? m.problems.map((p) => `<p class="note bad">${esc(p)}</p>`).join('') : `<span class="check ok">Only this venue's promos</span><span class="check ok">No expired clips</span><span class="check ok">Inserts only where allowed</span><span class="check ok">${m.lane === 'pbs_clean' ? 'PBS lane has no inserts' : 'PBS lane kept separate'}</span>`;
    $('plNotes').textContent = m.notes.join(' ');
    const q = `?daypart=${plPart}`; $('plFeeds').innerHTML = `<a href="${LT.API}/feeds/venue/${plV.id}.xml${q}" target="_blank" rel="noopener">Player feed (MRSS)</a><a href="${LT.API}/api/venues/${plV.id}/manifest${q}&minutes=60" target="_blank" rel="noopener">Manifest (JSON)</a><a href="${LT.API}/library/venues/${plV.id}/agentready_profile.json" target="_blank" rel="noopener">Venue profile</a><a href="${LT.API}/library/venues/${plV.id}/llms.txt" target="_blank" rel="noopener">llms.txt</a>`;
  }
  async function patch(recipe) { try { plV = await api('/api/venues/' + plV.id, { method: 'PATCH', json: { recipe } }); drawRecipe(); await loadMan(); } catch (e) { toast(e.message, true); } }
  function drawRecipe() {
    const r = plV.recipe, mix = r.dayparts[plPart].channels, tot = Object.values(mix).reduce((a, b) => a + b, 0), st = plV.channels;
    $('plParts').innerHTML = [['morning', '6 to 11 am'], ['lunch', '11 am to 4 pm'], ['evening', '4 pm to midnight']].map(([d, h]) => `<button role="tab" aria-selected="${d === plPart}" data-d="${d}">${d[0].toUpperCase() + d.slice(1)} <small>${h}</small></button>`).join('');
    $('plParts').querySelectorAll('button').forEach((b) => b.onclick = async () => { plPart = b.dataset.d; drawRecipe(); await loadMan(); });
    $('plMix').innerHTML = Object.values(st).filter((c) => !c.category || c.clips || mix[c.id]).map((c) => `<label class="mix"><span>${esc(c.name)}<small>${c.category ? esc(c.category) + ' · ' : ''}${c.clips} clip${c.clips === 1 ? '' : 's'}</small></span><input type="range" min="0" max="100" step="5" value="${mix[c.id] || 0}" data-c="${c.id}" aria-label="${esc(c.name)} share"><output>${mix[c.id] ? Math.round(mix[c.id] / tot * 100) + '%' : 'Off'}</output></label>`).join('');
    $('plMix').querySelectorAll('input').forEach((i) => i.onchange = () => { const c = {}; $('plMix').querySelectorAll('input').forEach((x) => { if (+x.value) c[x.dataset.c] = +x.value; }); if (!Object.keys(c).length) { toast('Keep at least one channel on.', true); return drawRecipe(); } patch({ dayparts: { ...r.dayparts, [plPart]: { channels: c } } }); });
    $('plEvery').value = r.promo_every_minutes; $('plClips').value = r.promo_every_clips; $('plAds').checked = r.network_ads; $('plLane').value = r.lane; $('plWhy').textContent = plV.why ? 'Programmer: ' + plV.why : '';
  }
  function drawReport(r) {
    const tab = (d, title, note) => d.plays + d.scans ? `<h4>${title}</h4><p class="small muted">${note}</p><div class="tbl"><table><thead><tr><th>Clip</th><th>Slot</th><th>Plays</th><th>Scans</th></tr></thead><tbody>${d.rows.slice(0, 8).map((x) => `<tr><td>${esc(x.title)}</td><td>${SLOT[x.slot_type]}</td><td>${x.play}</td><td>${x.scan}</td></tr>`).join('')}</tbody></table></div>` : '';
    $('plReport').innerHTML = tab(r.real, `Recorded: ${r.real.plays} plays, ${r.real.scans} scans`, 'Logged by the preview player on this page.') + tab(r.simulated, `Simulated day: ${r.simulated.plays} plays, ${r.simulated.scans} scans`, 'Made-up demo data for one screen, 6 am to midnight. Scans assume 8% of promo plays. Not real results.') || '<p class="muted small">Press play on the screen, or run a simulated day.</p>';
  }

  async function library() {
    const d = await api('/api/library'), ch = Object.values(d.channels);
    $('lbCh').innerHTML = ch.map((c) => `<div class="chan"><div><b>${esc(c.name)}</b><span class="small muted">${mmss(c.seconds)} of 60:00 approved</span></div><div class="meter"><i style="width:${Math.min(100, c.seconds / 36)}%"></i></div><button class="btn ghost sm" data-live="${c.id}" data-on="${c.live ? 0 : 1}" ${c.ready ? '' : 'disabled'}>${c.live ? 'Take off air' : c.ready ? 'Go live' : `Needs ${Math.ceil(c.needs_seconds / 60)} min`}</button></div>`).join('');
    $('lbCh').querySelectorAll('[data-live]').forEach((b) => b.onclick = () => run(b, async () => { await api(`/api/channels/${b.dataset.live}/live?on=${b.dataset.on === '1'}`, { method: 'POST' }); library(); }));
    $('dpCh').innerHTML = ch.map((c) => `<option value="${c.id}" ${c.id === 'partner' ? 'selected' : ''}>${esc(c.name)}</option>`).join('');
    $('mvTrack').innerHTML = d.tracks.length ? d.tracks.map((t) => `<option value="${t.id}">${esc(t.title)} · ${esc(t.artist)} · ${mmss(t.seconds)}</option>`).join('') : '<option value="">Add a song first</option>'; $('mvGo').disabled = !d.tracks.length;
    $('mvCh').innerHTML = '<option value="">Best available shots</option>' + Object.entries(cat.channels).map(([k, c]) => `<option value="${k}">${esc(c.name)}</option>`).join('');
    $('mvVenue').innerHTML = '<option value="">All venues</option>' + cat.venues.map((v) => `<option value="${v.id}">Only ${esc(v.name)}</option>`).join('');
    $('composeNote').textContent = d.music_ready ? 'Composing is connected.' : 'Composing inside the studio is off until a music plan that covers TV is confirmed.';
    drawJobs(d.jobs);
    const vn = Object.fromEntries(cat.venues.map((v) => [v.id, v.name]));
    $('lbAssets').innerHTML = d.assets.filter((a) => a.status !== 'stopped').map((a) => `<article class="asset"><video controls playsinline preload="none" poster="${lib(a.thumb_key)}" src="${lib(a.media_key)}"></video><div class="b"><b>${esc(a.title)}</b><span class="small muted">${a.venue_id ? 'Only ' + esc(vn[a.venue_id] || 'one venue') : esc(d.channels[a.channel] ? d.channels[a.channel].name : 'Sponsor ad')} · ${mmss(a.duration)} · ${(a.bytes / 1e6).toFixed(0)} MB</span><span class="small muted">Rights: ${esc(a.rights_holder)}${a.allow_interleave ? '' : a.slot_type === 'content' ? ' · no inserts' : ''}</span>
      <div class="actions">${a.status === 'approved' ? '<span class="check ok">Approved</span>' : `<button class="btn ok sm" data-ap="${a.guid}">Approve</button>`}<button class="link" data-st="${a.guid}">Remove</button></div></div></article>`).join('') || '<p class="muted">Nothing here yet.</p>';
    $('lbAssets').querySelectorAll('[data-ap],[data-st]').forEach((b) => b.onclick = () => run(b, async () => { await api(`/api/assets/${b.dataset.ap || b.dataset.st}/${b.dataset.ap ? 'approve' : 'stop'}`, { method: 'POST' }); toast(b.dataset.ap ? 'Approved. Every matching venue playlist has it now.' : 'Removed from every playlist.'); library(); }));
  }
  function drawJobs(js) {
    $('lbJobs').innerHTML = js.map((j) => `<div class="job ${j.status === 'running' ? 'live' : ''}"><b>${esc(j.title)}</b><ol>${j.steps.map((s, i) => `<li class="${j.status === 'running' && i === j.steps.length - 1 ? 'now' : ''}">${esc(s.text)}</li>`).join('')}</ol>${j.error ? `<p class="note bad">${esc(j.error)}</p>` : ''}</div>`).join('');
    if (js.some((j) => j.status === 'running')) { clearTimeout(jobTimer); jobTimer = setTimeout(async () => { if ($('v-library').hidden) return; const d = await api('/api/library').catch(() => null); if (d) { drawJobs(d.jobs); if (!d.jobs.some((j) => j.status === 'running')) library(); } }, 2000); }
  }

  async function setup() {
    const r = await api('/api/readiness'), row = (x) => `<div class="eng"><span class="lamp ${x.ready ? 'on' : ''}"></span><div><b>${esc(x.name)}</b><span class="small muted">${esc(x.does)} · ${esc(x.cost)}</span></div><span class="small">${x.ready ? 'Ready' : esc(x.fix)}</span></div>`;
    $('stEngines').innerHTML = cat.engines.map((e) => `<button class="mode" aria-pressed="${(LT.engine() || cat.profiles.media) === e.id}" data-e="${e.id}" ${e.missing.length ? 'disabled' : ''}><b>${esc(e.name)}</b><span class="small muted">${{ preview: 'Works now. Hosted models, up to 2 motion clips a video. Uses your Perplexity credits.', macmini: 'Pictures, motion and voices run on your own Macs at no per-clip fee.', cloud: 'The lowest-cost vendor for each channel, billed to your vendor accounts.', mock: 'Free placeholders for testing.' }[e.id]}</span><span class="small ${e.missing.length ? 'warn' : 'okc'}">${e.missing.length ? `${e.missing.length} thing${e.missing.length > 1 ? 's' : ''} to connect` : 'Ready'}</span></button>`).join('');
    $('stEngines').querySelectorAll('button').forEach((b) => b.onclick = () => { LT.engine(b.dataset.e); toast('New videos will use ' + b.querySelector('b').textContent); setup(); });
    $('stLocal').innerHTML = r.local.map(row).join('') + `<p class="small muted">Connected Macs: ${r.workers.length ? r.workers.map(esc).join(', ') : 'none'}</p>`;
    $('stCloud').innerHTML = r.cloud.map(row).join(''); $('stDel').innerHTML = r.delivery.map(row).join('');
    $('stSend').disabled = r.delivery.some((x) => !x.ready);
    const ts = r.target_spec, pbs = r.pbs_neta_spec;
    $('stSpecs').innerHTML = [
      ts ? `<div class="eng"><span class="lamp on"></span><div><b>Loop TV commercial master</b><span class="small muted">${ts.width}×${ts.height} · ${ts.fps} fps progressive · H.264 ${ts.video_bitrate} · AAC ${ts.audio_bitrate} / ${ts.audio_sample_rate / 1000} kHz · ${ts.loudness_lufs} LUFS · ${ts.max_seconds}s cap</span></div><span class="small">Confirm once with Dalibor &amp; Marko</span></div>` : '',
      pbs ? `<div class="eng"><span class="lamp on"></span><div><b>PBS / NETA broadcast master</b><span class="small muted">${pbs.width}×${pbs.height} · ${pbs.fps} interlaced TFF MXF · ${pbs.audio_codec} · ${pbs.loudness_lkfs} LKFS · up to ${pbs.full_episode_max_seconds / 60} min (26:46 exempt)</span></div><span class="small">Separate source master</span></div>` : '',
      ...(r.retired_platforms || []).map((x) => `<div class="eng"><span class="lamp"></span><div><b>${esc(x.name)}</b><span class="small muted">${esc(x.note)}</span></div><span class="small">Retired</span></div>`)
    ].join('');
    const chs = Object.values(r.channels || {}), st = r.scan_tracking || {}, vp = r.venue_protection || {};
    $('stLaunch').innerHTML =
      `<div class="eng"><span class="lamp ${st.enabled ? 'on' : ''}"></span><div><b>QR scan tracking</b><span class="small muted">${esc(st.note || '')}</span></div><span class="small">${st.enabled ? 'Active' : 'Set PUBLIC_BASE_URL'}</span></div>` +
      `<div class="eng"><span class="lamp ${vp.protected_venues ? 'on' : ''}"></span><div><b>Venue edit protection</b><span class="small muted">${vp.protected_venues || 0} of ${vp.total_venues || 0} venues protected with a passcode</span></div><span class="small">Available</span></div>` +
      `<div style="margin-top:10px">${chs.map((c) => `<div class="chan" style="margin-top:6px"><div><b>${esc(c.name)}</b><span class="small muted">${mmss(c.seconds)} / 60:00</span></div><div class="meter"><i style="width:${Math.min(100, c.seconds / 36)}%"></i></div><span class="small muted">${c.ready ? 'Ready' : `Needs ${Math.ceil(c.needs_seconds / 60)}m`}</span></div>`).join('')}</div>`;
  }

  document.addEventListener('DOMContentLoaded', () => {
    const opSel = $('opSelect'); if (opSel) { opSel.value = LT.operator(); opSel.onchange = () => { LT.operator(opSel.value); toast('Operating as ' + opSel.value); }; }
    window.addEventListener('hashchange', nav); nav();
    $('plEvery').onchange = (e) => patch({ promo_every_minutes: +e.target.value }); $('plClips').onchange = (e) => patch({ promo_every_clips: +e.target.value });
    $('plAds').onchange = (e) => patch({ network_ads: e.target.checked }); $('plLane').onchange = (e) => patch({ lane: e.target.value });
    $('plSim').onclick = (e) => run(e.target, async () => drawReport(await api(`/api/venues/${plV.id}/simulate`, { method: 'POST' })), 'Simulating');
    const syncLane = () => { const pbs = $('dpLane').value === 'pbs_clean'; $('dpPbsNote').hidden = !pbs; $('dpFullEpRow').hidden = !pbs; $('dpInterleave').disabled = pbs; if (pbs) $('dpInterleave').checked = false; else $('dpFullEp').checked = false; };
    $('dpLane').onchange = syncLane; syncLane();
    $('dpForm').onsubmit = (e) => { e.preventDefault(); run(e.submitter, async () => { const f = new FormData(e.target); for (const k of ['interleave', 'full_episode', 'rights']) f.set(k, f.has(k)); if (!f.get('file').size) f.delete('file'); if (!f.get('artwork').size) f.delete('artwork'); await api('/api/ingest/partner', { body: f }); e.target.reset(); syncLane(); toast('Received. Converting once for every screen.'); library(); }, 'Sending'); };
    $('dpUrl').oninput = (e) => { $('dpHls').hidden = !/\.m3u8/i.test(e.target.value); };
    $('trForm').onsubmit = (e) => { e.preventDefault(); run(e.submitter, async () => { await api('/api/tracks', { body: new FormData(e.target) }); e.target.reset(); toast('Song saved.'); library(); }, 'Saving'); };
    $('mvGo').onclick = (e) => run(e.target, async () => { await api('/api/music-video', { json: { track_id: $('mvTrack').value, channel: $('mvCh').value || null, venue_id: $('mvVenue').value || null, qr: $('mvQr').value.trim() || null } }); toast('Cutting pictures to the beat.'); library(); });
    const pub = (dry) => async () => { const d = await api('/api/publish?dry_run=' + dry, { method: 'POST' }); $('stPlan').innerHTML = `<p>${d.dry_run ? `<b>Rehearsal only, nothing sent.</b> ${d.files.length} file${d.files.length === 1 ? '' : 's'} would go out.` : `<b>Sent ${d.uploaded.length} files.</b>`} ${d.channels_live.length ? '' : 'No shared channel is live yet; each needs one hour of approved clips. Venue playlists go out with the first live channel; their promos are ready now.'}</p>${d.files.length ? `<pre>${d.files.map((f) => esc(f.key)).join('\n')}</pre>` : ''}`; };
    $('stDry').onclick = (e) => run(e.target, pub(true)); $('stSend').onclick = (e) => run(e.target, pub(false));
  });
})();
