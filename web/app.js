(() => {
  const API = LT.API;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const media = (u) => (u ? API + u : '');
  let catalog = null, channel = null, currentId = null, pollTimer = null, lastEventCount = -1, lastShotsSig = '';

  const IDEAS = [
    ['loopytown', 'Chef Inko the octopus tries to cook eight dishes at once during the lunch rush'],
    ['airtime', 'Rook lands a double backflip off a desert canyon gap at sunrise'],
    ['skyloop', 'FPV drone dive down a frozen waterfall into a glowing ice cave'],
    ['brainfreeze', 'Three questions about the deep ocean that nobody gets right'],
    ['synthstage', 'Nova Vale performs a neon synth-pop hook on a rain-soaked rooftop'],
  ];

  async function api(path, opts = {}) {
    const res = await fetch(API + path, { headers: { 'Content-Type': 'application/json' }, ...opts });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
    return data;
  }

  function renderChips() {
    const chips = [['', 'Auto', 'Showrunner picks']].concat(Object.entries(catalog.channels).map(([k, v]) => [k, v.name, v.format]));
    $('chips').innerHTML = chips.map(([k, n, f]) => `<button type="button" class="chip" role="radio" aria-checked="${(channel || '') === k}" data-ch="${k}" title="${esc(f)}">${esc(n)}</button>`).join('');
    $('chips').querySelectorAll('.chip').forEach((b) => b.onclick = () => { channel = b.dataset.ch || null; renderChips(); });
    $('ideas').innerHTML = '<span class="small muted" style="align-self:center">Try:</span>' + IDEAS.map(([c, t], i) => `<button type="button" class="idea" data-i="${i}">${esc(t)}</button>`).join('');
    $('ideas').querySelectorAll('.idea').forEach((b) => b.onclick = () => { const [c, t] = IDEAS[+b.dataset.i]; $('prompt').value = t; channel = c; renderChips(); $('prompt').focus(); });
  }

  function setStatus(busy, queue) {
    const pill = $('statusPill');
    pill.className = 'status-pill ' + (busy ? 'live' : 'idle');
    $('statusText').textContent = busy ? `On air: rendering${queue ? `, ${queue} queued` : ''}` : 'Crew standing by';
  }

  async function refreshList() {
    try {
      const d = await api('/api/runs');
      setStatus(d.busy, d.queue.length);
      $('queueInfo').textContent = d.queue.length ? `${d.queue.length} in queue, one render at a time` : '';
      if (!d.runs.length) { $('recent').innerHTML = '<p class="muted small">No runs yet.</p>'; return d; }
      $('recent').innerHTML = d.runs.map((r) => `<button class="rcard" data-id="${r.id}">
        <div class="img" style="background-image:url('${media(r.thumbnail)}')"></div>
        <div class="b"><div class="t">${esc(r.title || r.prompt)}</div>
        <div class="s">${esc(chName(r.channel))} · ${esc(statusLabel(r.status))}${r.source === 'autopilot' ? ' · Autopilot' : ''}</div></div></button>`).join('');
      $('recent').querySelectorAll('.rcard').forEach((b) => b.onclick = () => openRun(b.dataset.id, true));
      return d;
    } catch (e) { $('statusText').textContent = 'Backend offline'; return null; }
  }

  const chName = (k) => (catalog && catalog.channels[k] ? catalog.channels[k].name : 'Auto');
  const statusLabel = (s) => ({ queued: 'Queued', running: 'Rendering', awaiting_approval: 'Ready for approval', approved: 'Approved', failed: 'Stopped' }[s] || s);

  function openRun(id, scroll) {
    currentId = id; lastEventCount = -1; lastShotsSig = '';
    $('board').hidden = false;
    $('player').innerHTML = '<div class="placeholder">The cut appears here when the Editor finishes.</div>';
    if (scroll) $('board').scrollIntoView({ behavior: 'smooth', block: 'start' });
    poll();
  }

  async function poll() {
    clearTimeout(pollTimer);
    if (!currentId) return;
    try {
      const r = await api('/api/runs/' + currentId);
      renderRun(r);
      if (['queued', 'running'].includes(r.status) || (r.status === 'approved' && !r.asset_guid)) pollTimer = setTimeout(poll, 1500);
      else refreshList();
    } catch (e) { pollTimer = setTimeout(poll, 3000); }
  }

  function renderRun(r) {
    const b = r.brief || {};
    $('runChannel').textContent = (b.channel_id ? chName(b.channel_id) : 'Showrunner choosing channel') + (r.source === 'autopilot' ? ' · Autopilot' : '') + (r.venue_id ? ' · Made for one venue' : '') + ' · ' + statusLabel(r.status) + (r.queue_position ? ` (#${r.queue_position} in queue)` : '');
    $('runTitle').textContent = b.title || (r.status === 'queued' ? 'Queued' : 'Working');
    $('runPrompt').textContent = '“' + r.prompt + '”' + (b.logline ? ' — ' + b.logline : '');
    const g = r.generations || {};
    $('gens').innerHTML = [['llm_calls', 'Agent turns'], ['images', 'Images'], ['video_clips', 'Motion clips'], ['voice_lines', 'Voice lines']]
      .map(([k, l]) => `<div class="gen"><b>${g[k] || 0}${k === 'video_clips' ? '<small class="muted" style="font-size:12px"> / 2</small>' : ''}</b><span>${l}</span></div>`).join('');
    $('stepper').innerHTML = catalog.stages.map((s) => {
      const st = r.stages[s];
      const lab = { pending: 'Waiting', active: 'Working', done: 'Done', failed: 'Stopped' }[st];
      return `<li class="step ${st}"><b>${esc(catalog.stage_labels[s])}</b><span>${lab}</span></li>`;
    }).join('');

    // feed
    if (r.events.length !== lastEventCount) {
      lastEventCount = r.events.length;
      $('feed').innerHTML = r.events.slice().reverse().map((e) => {
        const detail = e.detail == null ? '' : (typeof e.detail === 'string' ? e.detail : JSON.stringify(e.detail, null, 2));
        const showDetail = detail && e.kind !== 'asset';
        return `<li class="ev ${e.kind}"><div class="who">${esc(catalog.stage_labels[e.agent] || e.agent)}<time>${esc(e.t.slice(11, 19))} UTC</time></div>
          <div class="what">${esc(e.title)}</div>${showDetail ? `<details ${e.kind === 'prompt' ? 'open' : ''}><summary>${e.kind === 'prompt' ? 'Prompt sent to model' : 'Agent output'}</summary><pre>${esc(detail)}</pre></details>` : ''}</li>`;
      }).join('');
    }

    // shots
    const shots = r.shots || [];
    const sig = JSON.stringify(shots.map((s) => [s.id, s.kind, s.still, s.clip, s.card, s.image_prompt && s.image_prompt.length]));
    if (sig !== lastShotsSig) {
      lastShotsSig = sig;
      $('shotMeta').textContent = shots.length ? `${shots.length} shots · ${shots.filter((s) => s.kind === 'hero_motion').length} motion` : '';
      $('shots').innerHTML = shots.length ? shots.map((s) => {
        const img = s.card || s.still;
        const badge = s.kind === 'hero_motion' ? '<span class="badge hero">Motion</span>' : s.kind === 'card' ? '<span class="badge">Card</span>' : '<span class="badge">Still push</span>';
        const prompt = s.kind === 'card' ? s.background_prompt : s.image_prompt;
        return `<div class="shot"><div class="thumb ${img ? '' : 'loading'}" style="${img ? `background-image:url('${media(img)}')` : ''}">${badge}<span class="secs">${s.dur || s.seconds}s</span></div>
          <div class="meta"><div class="cap">${esc(s.caption || s.card_text || s.id)}</div><div class="desc" title="${esc(s.description || '')}">${esc(s.description || '')}</div></div>
          ${prompt ? `<details><summary>Image prompt</summary><p>${esc(prompt)}</p></details>` : ''}
          ${s.kind === 'hero_motion' && s.motion_prompt ? `<details><summary>Motion prompt</summary><p>${esc(s.motion_prompt)}</p></details>` : ''}
          ${s.vo_line ? `<details><summary>Voice line${s.speaker ? ': ' + esc(s.speaker) : ''}${s.voice ? ' (' + esc(s.voice) + ' voice)' : ''}</summary><p>${esc(s.vo_line)}</p></details>` : ''}</div>`;
      }).join('') : '<p class="muted small">The Director has not finished the shot list yet.</p>';
    }

    // player
    if (r.final && r.final.url) {
      const src = media(r.final.url);
      const v = $('player').querySelector('video');
      if (!v || v.dataset.src !== src) {
        $('player').innerHTML = `<video controls playsinline preload="metadata" poster="${media(r.thumbnail)}" data-src="${src}" src="${src}"></video>`;
      }
      $('finalMeta').textContent = `${r.final.seconds.toFixed(1)}s · ${r.final.resolution} · music: ${r.final.music || 'placeholder bed'}`;
    } else {
      $('finalMeta').textContent = '';
      if (r.status === 'failed') $('player').innerHTML = `<div class="placeholder">Run stopped: ${esc(r.error)}</div>`;
    }

    // cost
    const p = r.producer;
    if (p) {
      const pe = p.production_estimate;
      $('cost').innerHTML = pe.lines.map((l) => `<div class="cost-row"><span>${esc(l.item)}</span><span>$${l.usd.toFixed(2)}</span></div>`).join('') +
        `<div class="cost-total"><div><b>$${pe.cloud_usd.toFixed(2)}</b><span>All-cloud production</span></div><div><b>$${pe.macmini_usd.toFixed(2)}</b><span>Mac mini local mode</span></div></div>
         <p class="cost-note">${esc(p.note)} ${p.downgraded_to_still.length ? 'Shots ' + esc(p.downgraded_to_still.join(', ')) + ' moved to still push-ins to stay under the cap. ' : ''}This preview runs ${p.preview_plan.images} images, ${p.preview_plan.video_clips} motion clips and ${p.preview_plan.voice_lines} voice lines on hosted models. Production math assumes every non-card shot is real motion on ${esc(catalog.video_models[catalog.channels[r.brief.channel_id].production_video_model].label)}, with the channel's retake ratio. Mac mini mode runs video, images and voice locally; lip-sync and music stay paid.</p>`;
    }

    // QA
    const qa = r.qa;
    $('qaPanel').hidden = !qa;
    if (qa) {
      $('qaScore').textContent = `${qa.score}/100`;
      $('qaScore').className = 'score ' + (qa.pass ? 'pass' : 'fail');
      const m = qa.mechanical || {};
      $('qa').innerHTML = `<p class="qa-sum">${esc(qa.summary)}${qa.round === 2 ? ' <span class="muted small">(after one agentic retake round)</span>' : ''}</p>` +
        (qa.issues || []).map((i) => `<div class="issue ${i.severity}"><b>${esc(i.shot_id)} · ${esc(i.severity)}</b> ${esc(i.issue)}${i.fix ? ` <span class="muted">Fix: ${esc(i.fix)}</span>` : ''}</div>`).join('') +
        `<div class="checks">${[['duration_ok', `Length ${m.duration_seconds}s`], ['clip_cap_respected', `Motion clips ${m.motion_clips}/2`], ['captions_on_every_shot', 'Captions on every shot'], ['ai_label_burned_in', 'AI label burned in']]
          .map(([k, l]) => `<span class="check ${m[k] ? 'ok' : ''}">${esc(l)}</span>`).join('')}</div>`;
    }

    // publish
    const pub = r.publish;
    $('pubPanel').hidden = !pub;
    if (pub) {
      const lr = pub.loop_rundown || {};
      $('pub').innerHTML = `<div class="pub-grid"><div>${r.thumbnail ? `<img src="${media(r.thumbnail)}" alt="Thumbnail for ${esc(pub.youtube_title)}">` : ''}</div>
        <div><h4>${esc(pub.youtube_title)}</h4><p>${esc(pub.youtube_description)}</p>
        <div class="tags">${(pub.tags || []).map((t) => `<span>${esc(t)}</span>`).join('')}</div>
        <p><b style="color:var(--text)">Loop rundown:</b> ${esc(lr.daypart)} daypart · ${esc((lr.venue_types || []).join(', '))} · ad break after ${esc(lr.ad_break_after_seconds)}s</p>
        <p><b style="color:var(--text)">Local ad fit:</b> ${esc(pub.smb_ad_fit)}</p>
        <p><b style="color:var(--text)">AI disclosure:</b> ${pub.ai_disclosure ? 'Yes, labeled on screen and in the description' : 'Not required (animation)'}</p>
        <details><summary class="small muted">Loop MRSS item</summary><pre style="white-space:pre-wrap;font-size:11px;color:var(--muted)">${esc(pub.mrss_item)}</pre></details>
        <div class="pub-actions">${r.approved ? `<span class="check ok">${r.asset_guid ? 'In the library' + (r.venue_id ? ' for one venue' : ' and ready for venue playlists') : 'Approved. Converting for screens.'}</span>` :
          `<button class="btn ok" id="approveBtn">Approve for screens</button><span class="small muted">Approving converts it once and adds it to the library. Nothing leaves this server.</span>`}
          ${r.final ? `<a class="small" href="${media(r.final.url)}" download target="_blank" rel="noopener">Download MP4</a>` : ''}</div></div></div>`;
      const ab = $('approveBtn');
      if (ab) ab.onclick = async () => { ab.disabled = true; try { await api(`/api/runs/${r.id}/approve`, { method: 'POST' }); poll(); refreshList(); } catch (e) { LT.toast(e.message, true); ab.disabled = false; } };
    }
  }

  function renderSlate(s) {
    const el = $('slate'); el.hidden = false;
    el.innerHTML = `<h3>Tonight's slate</h3><p class="small muted">Written by the Programming Director agent. ${s.status === 'queued' ? 'Each prompt is queued and runs on its own.' : 'Planned only; press Make it on any line to render it.'}</p>` +
      s.items.map((it, i) => `<div class="slate-item"><span class="tag">${esc(chName(it.channel_id))}</span><div><div class="p">${esc(it.prompt)}</div><div class="why">${esc(it.why)}</div></div>
      ${it.run_id ? `<button class="btn ghost" data-run="${it.run_id}">Watch</button>` : `<button class="btn ghost" data-i="${i}">Make it</button>`}</div>`).join('');
    el.querySelectorAll('[data-run]').forEach((b) => b.onclick = () => openRun(b.dataset.run, true));
    el.querySelectorAll('[data-i]').forEach((b) => b.onclick = async () => {
      const it = s.items[+b.dataset.i]; b.disabled = true;
      try { const r = await api('/api/runs', { method: 'POST', body: JSON.stringify({ prompt: it.prompt, channel: it.channel_id, engine: LT.engine() || null }) }); it.run_id = r.id; renderSlate(s); openRun(r.id, true); refreshList(); }
      catch (e) { LT.toast(e.message, true); b.disabled = false; }
    });
  }

  $('promptForm').onsubmit = async (e) => {
    e.preventDefault();
    const prompt = $('prompt').value.trim(); if (!prompt) return;
    const btn = $('makeBtn'); btn.disabled = true; btn.textContent = 'Sending to the crew';
    try { const r = await api('/api/runs', { method: 'POST', body: JSON.stringify({ prompt, channel, engine: LT.engine() || null, track_id: $('songPick').value || null }) }); openRun(r.id, true); refreshList(); }
    catch (err) { LT.toast(err.message, true); }
    finally { btn.disabled = false; btn.textContent = 'Make it'; }
  };
  $('prompt').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('promptForm').requestSubmit(); } });

  $('autoBtn').onclick = async () => {
    const btn = $('autoBtn'); btn.disabled = true; btn.textContent = 'Programming Director is writing prompts';
    try {
      const s = await api('/api/autopilot', { method: 'POST', body: JSON.stringify({ count: +$('autoCount').value, run: $('autoRun').checked, engine: LT.engine() || null }) });
      renderSlate(s);
      const first = s.items.find((i) => i.run_id); if (first) openRun(first.run_id, false);
      refreshList();
    } catch (err) { LT.toast(err.message, true); }
    finally { btn.disabled = false; btn.textContent = "Autopilot: plan tonight's slate"; }
  };

  (async function init() {
    try { catalog = await api('/api/catalog'); } catch (e) { $('statusText').textContent = 'Backend offline'; return; }
    renderChips();
    $('songPick').innerHTML += catalog.tracks.map((t) => `<option value="${t.id}">${esc(t.title)}</option>`).join('');
    const d = await refreshList();
    if (d && d.runs.length) {
      const active = d.runs.find((r) => ['running', 'queued'].includes(r.status)) || d.runs[0];
      openRun(active.id, false);
    }
    setInterval(refreshList, 6000);
  })();
})();
