/* Intake, Per-Provider Upload-to-Cloud Workflows & XML/MRSS Document Loader */
window.IntakeView = (() => {
  const { api, esc, run, toast, operator } = LT, $ = (id) => document.getElementById(id);
  let wf = null, chData = null, mode = 'file', parsed = null, selectedCh = 'fintech', wired = false;
  const ST_LABEL = { complete: 'Complete', ready: 'Ready', staged_local: 'Staged locally', needs_keys: 'Needs R2 keys', needs_input: 'Needs input', failed: 'Failed' };
  const ST_CLS = { complete: 'ok', ready: 'a', staged_local: 'b', needs_keys: 'b', needs_input: '', failed: 'bad' };


  let appData = null, qFilter = 'pending_review', dzSearch = '', pmCh = null;

  async function loadApprovals() {
    appData = await api('/api/approvals?status=' + encodeURIComponent(qFilter));
    drawHubCards();
    drawApprovalQueue();
    drawDropZones();
  }

  function drawHubCards() {
    const s = appData.counts || {}, r2 = appData.r2 || wf?.r2 || {};
    $('opHubCards').innerHTML = [
      [s.pending_review, 'Waiting for Approval', s.pending_review > 0 ? 'warn-c' : 'ok-c'],
      [(s.locked_channels || 0) + ' / ' + (s.total_channels || 0), 'Drop Zones Locked', ''],
      [r2.configured ? 'Live (R2)' : 'Staged Local', 'Cloud Storage (R2)', r2.configured ? 'ok-c' : ''],
      [s.approved, 'Approved Items', 'ok-c'],
    ].map(([v, l, c]) => `<div class="panel big-stat ${c}"><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join('');
  }

  function drawApprovalQueue() {
    const items = appData.items || [];
    if (!items.length) {
      $('opApprovalQueue').innerHTML = '<p class="small muted">No submissions in this filter right now. When a partner uploads on their /drop/{channel} page, it appears right here.</p>';
      return;
    }
    $('opApprovalQueue').innerHTML = '<div class="tbl"><table><thead><tr><th>Channel</th><th>Title &amp; Source</th><th>Status</th><th>Cloud Path (R2)</th><th>Action</th></tr></thead><tbody>' +
      items.map((x) => {
        const st = x.review_status || 'pending_review';
        const pill = st === 'approved' ? '<span class="pill ok">Approved</span>' : st === 'needs_fix' ? '<span class="pill b">Needs Fix</span>' : '<span class="pill a">Waiting for Approval</span>';
        const src = (x.source_kind || 'upload').replaceAll('_', ' ');
        return `<tr>
          <td><b>${esc(x.channel_name || x.channel_id)}</b><div class="small muted">${esc(x.partner || '')}</div></td>
          <td><b>${esc(x.title)}</b><div class="small muted">${esc(src)} · ${esc(x.duration_sec ? x.duration_sec + 's' : 'video')}${x.review_note ? ' · Note: ' + esc(x.review_note) : ''}</div></td>
          <td>${pill}</td>
          <td class="small mono muted">${esc(x.r2_media_key || '')}</td>
          <td class="actions">
            ${st !== 'approved' ? `<button type="button" class="btn primary sm" data-approve="${esc(x.guid)}">Approve</button>` : ''}
            ${st !== 'needs_fix' ? `<button type="button" class="btn ghost sm" data-sendback="${esc(x.guid)}">Send Back</button>` : ''}
          </td>
        </tr>`;
      }).join('') + '</tbody></table></div>';

    $('opApprovalQueue').querySelectorAll('[data-approve]').forEach((b) => b.onclick = () => run(b, async () => {
      await api('/api/approvals/' + encodeURIComponent(b.dataset.approve) + '/approve', { method: 'POST', json: { note: '' } });
      toast('Approved! Added to Content Hub MRSS & ready for cloud delivery.');
      await loadApprovals();
      await loadChannelCard(selectedCh);
    }, 'Approving'));

    $('opApprovalQueue').querySelectorAll('[data-sendback]').forEach((b) => b.onclick = () => {
      const note = prompt('Tell the partner what needs fixing (shown on their /drop/ page):', 'Please check video length or rights and upload again.');
      if (note === null) return;
      run(b, async () => {
        await api('/api/approvals/' + encodeURIComponent(b.dataset.sendback) + '/send-back', { method: 'POST', json: { note } });
        toast('Sent back with your note for the partner.');
        await loadApprovals();
      }, 'Sending back');
    });
  }

  function drawDropZones() {
    const q = dzSearch.trim().toLowerCase();
    const list = (appData.drop_zones || []).filter((c) => !q || (c.name + ' ' + c.id + ' ' + c.category).toLowerCase().includes(q));
    $('opDropZones').innerHTML = '<div class="tbl"><table><thead><tr><th>Channel</th><th>Partner Lock</th><th>Pending</th><th>Approved</th><th>Actions</th></tr></thead><tbody>' +
      list.slice(0, 65).map((c) => `<tr>
        <td><b>${esc(c.name)}</b><div class="small muted">/drop/${esc(c.id)} · ${esc(c.category || '')}</div></td>
        <td>${c.locked ? '<span class="pill ok">Locked</span>' : '<span class="pill b">Unlocked</span>'}</td>
        <td>${c.pending ? `<span class="pill a">${c.pending} waiting</span>` : '<span class="small muted">0</span>'}</td>
        <td class="small muted">${c.approved || 0}</td>
        <td class="actions">
          <a class="btn ghost sm" href="/drop/${esc(c.id)}" target="_blank" rel="noopener">Open Drop Page</a>
          <button type="button" class="btn ghost sm" data-cp="${esc(c.id)}">Copy Link</button>
          <button type="button" class="btn ghost sm" data-lock="${esc(c.id)}" data-nm="${esc(c.name)}">Set / Reset Login</button>
          <button type="button" class="btn ghost sm" data-opup="${esc(c.id)}">Upload as Operator</button>
        </td>
      </tr>`).join('') + '</tbody></table></div>';

    $('opDropZones').querySelectorAll('[data-cp]').forEach((b) => b.onclick = async () => {
      const url = location.origin + '/drop/' + b.dataset.cp;
      try { await navigator.clipboard.writeText(url); toast('Copied ' + url); } catch { toast(url); }
    });
    $('opDropZones').querySelectorAll('[data-lock]').forEach((b) => b.onclick = () => openPassModal(b.dataset.lock, b.dataset.nm));
    $('opDropZones').querySelectorAll('[data-opup]').forEach((b) => b.onclick = async () => {
      selectedCh = b.dataset.opup;
      $('inChPick').value = selectedCh; $('xmlCh').value = selectedCh; $('upCh').value = selectedCh;
      await loadChannelCard(selectedCh);
      $('upForm').scrollIntoView({ behavior: 'smooth' });
      toast('Ready to upload as operator for ' + selectedCh);
    });
  }

  function openPassModal(cid, name) {
    pmCh = cid;
    $('pmTitle').textContent = 'Partner Login · ' + name;
    $('pmSub').textContent = 'Link: ' + location.origin + '/drop/' + cid + ' — Passcodes are hashed (scrypt) and never stored in plain text.';
    $('pmInput').value = '';
    $('pmOnce').hidden = true;
    $('passModal').hidden = false;
  }

  async function load(preselect) {
    if (preselect) selectedCh = preselect;
    [wf, chData] = await Promise.all([api('/api/workflows'), api('/api/channels')]);
    if (!chData.channels.some((c) => c.id === selectedCh)) selectedCh = chData.channels[0]?.id || 'fintech';
    fillSelects();
    drawTop();
    await loadChannelCard(selectedCh);
    drawQueueAndAudit();
    await loadApprovals();
  }

  function fillSelects() {
    const opts = chData.channels.map((c) => `<option value="${esc(c.id)}" ${c.id === selectedCh ? 'selected' : ''}>${esc(c.name)} · ${esc(c.category)}${c.lane === 'pbs_clean' ? ' · PBS clean' : ''}</option>`).join('');
    $('inChPick').innerHTML = opts;
    $('xmlCh').innerHTML = opts;
    $('upCh').innerHTML = opts;
  }

  function drawTop() {
    const r2 = wf.r2;
    $('inR2Banner').innerHTML = `<span class="pill ${r2.configured ? 'ok' : 'b'}">${r2.configured ? 'Cloudflare R2 live' : 'Staged locally · R2 keys not set'}</span><span class="small muted">${esc(r2.note)}</span>`;
    $('inRoles').innerHTML = wf.operator_roles.map((r) => `<div class="src"><b>${esc(r.name)}</b><span class="pill s">${esc(r.focus)}</span><p>${esc(r.steps)}</p></div>`).join('');
  }

  async function loadChannelCard(cid) {
    selectedCh = cid;
    $('inChPick').value = cid; $('xmlCh').value = cid; $('upCh').value = cid;
    const d = await api('/api/workflows/channel/' + cid);
    const c = d.channel, p = d.canonical_paths;
    $('inWfHead').innerHTML = `<div><div class="nm"><b>${esc(c.name)}</b><span class="pill a">${esc(d.workflow.label)}</span><span class="pill ${c.lane === 'pbs_clean' ? 's' : ''}">${c.lane === 'pbs_clean' ? 'PBS clean' : 'Commercial'}</span></div><p class="small muted" style="margin:4px 0 0">R2 target: <code>${esc(p.r2_media_uri)}</code> · Feed: <code>${esc(p.r2_feed_uri)}</code></p></div>
      <div class="actions"><a class="btn ghost sm" href="${LT.API}${d.mrss_export_path}" target="_blank" rel="noopener">Export MRSS XML</a><button type="button" class="btn ghost sm" id="inCopySpec">Copy delivery spec</button></div>`;
    $('inStepper').innerHTML = d.stepper.map((s) => `<div class="wf-step ${ST_CLS[s.status] || ''}"><b>${esc(s.label)}</b><span class="pill ${ST_CLS[s.status] || ''}">${esc(ST_LABEL[s.status] || s.status)}</span></div>`).join('');
    $('inSteps').innerHTML = d.workflow.steps.map((s) => `<li>${esc(s)}</li>`).join('');
    $('inCopySpec').onclick = () => navigator.clipboard.writeText(d.handoff_spec).then(() => toast('Partner delivery spec copied.'), () => toast('Select and copy from the spec box.', true));
    // Sync upload form PBS rules
    const isPbs = c.lane === 'pbs_clean';
    $('upLane').value = c.lane || 'commercial';
    syncUpLane();
    $('upPartner').placeholder = c.provider || 'Partner or studio name';
  }

  function syncUpLane() {
    const pbs = $('upLane').value === 'pbs_clean';
    $('upInterleave').disabled = pbs;
    if (pbs) $('upInterleave').checked = false;
    $('upFullEpRow').hidden = !pbs;
    if (!pbs) $('upFullEp').checked = false;
  }

  function drawQueueAndAudit() {
    const items = wf.recent_items || [];
    $('inQueue').innerHTML = items.length ? `<div class="tbl"><table><thead><tr><th>Title</th><th>Channel</th><th>Stage</th><th>Loaded by</th><th>R2 target</th></tr></thead><tbody>` +
      items.slice(0, 15).map((x) => `<tr><td><b>${esc(x.title)}</b><div class="small muted">${esc(x.guid)}</div></td><td>${esc(x.channel_name || x.channel_id)}</td><td><span class="pill ${x.state === 'error' ? 'b' : 'ok'}">${esc(x.stage || 'validated')}</span></td><td>${esc(x.uploaded_by || 'Operator')}</td><td><code class="small">${esc(x.r2_media_key || '')}</code></td></tr>`).join('') +
      '</tbody></table></div>' : '<p class="small muted">No XML or provider intake items queued yet. Load a sample XML above or upload a clip to see it move through the pipeline.</p>';
    const evs = wf.audit_log || [];
    $('inAudit').innerHTML = evs.length ? evs.slice(0, 20).map((e) => `<div class="audit-row"><span class="pill s">${esc(e.actor)}</span><div><b>${esc(e.summary)}</b><span class="small muted">${esc(e.action)} · ${esc(new Date(e.ts).toLocaleString())}</span></div></div>`).join('') : '<p class="small muted">Activity will appear here as operators load XML feeds, upload clips, or route channels into playlists.</p>';
  }

  function setMode(m) {
    mode = m;
    document.querySelectorAll('#xmlModes button').forEach((b) => b.setAttribute('aria-selected', b.dataset.m === m));
    $('xmlFileBox').hidden = m !== 'file';
    $('xmlPasteBox').hidden = m !== 'paste';
    $('xmlUrlBox').hidden = m !== 'url';
  }

  function buildXmlPayload() {
    const ch = $('xmlCh').value, fullEp = $('xmlFullEp').checked;
    if (mode === 'file') {
      const f = $('xmlFile').files[0];
      if (!f) throw new Error('Choose or drop an .xml or .mrss file first.');
      const fd = new FormData(); fd.append('file', f); fd.append('channel_id', ch); fd.append('full_episode', String(fullEp)); fd.append('operator', operator());
      return { body: fd };
    }
    if (mode === 'paste') {
      const xml = $('xmlText').value.trim();
      if (!xml) throw new Error('Paste an XML document or click "Load FINTECH.TV sample format".');
      return { json: { xml, channel_id: ch, full_episode: fullEp, operator: operator(), source_kind: 'xml_paste' } };
    }
    const url = $('xmlUrl').value.trim();
    if (!url) throw new Error('Enter a feed URL starting with https://.');
    return { json: { url, channel_id: ch, full_episode: fullEp, operator: operator(), source_kind: 'xml_url' } };
  }

  function drawPreview(d) {
    parsed = d;
    const rows = d.items.map((it) => {
      const badge = it.state === 'error' ? '<span class="pill b">Error</span>' : it.state === 'warning' ? '<span class="pill b">Warning</span>' : '<span class="pill ok">Valid</span>';
      const dup = it.duplicate ? ' <span class="pill">Duplicate</span>' : '';
      const dur = it.duration != null ? `${Math.floor(it.duration / 60)}:${String(Math.round(it.duration % 60)).padStart(2, '0')}` : 'Probe';
      const notes = [...it.errors, ...it.warnings].join(' ');
      return `<tr><td><b>${esc(it.title)}</b><div class="small muted">${esc(notes || it.r2_media_key)}</div></td><td>${dur}</td><td>${badge}${dup}</td></tr>`;
    }).join('');
    $('xmlPreview').hidden = false;
    $('xmlPreview').innerHTML = `<div class="panel-h"><span>${esc(d.feed_title)} → ${esc(d.channel_name)}</span><span class="small muted">${d.total} items · ${d.valid} valid · ${d.warnings} warnings · ${d.errors} errors · ${d.duplicates} duplicates</span></div>
      <div class="tbl"><table><thead><tr><th>Item &amp; validation / R2 key</th><th>Length</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="actions" style="margin-top:12px"><button type="button" class="btn primary" id="xmlImportBtn" ${d.valid + d.warnings ? '' : 'disabled'}>Import ${d.valid + d.warnings} valid item${d.valid + d.warnings === 1 ? '' : 's'} into ${esc(d.channel_name)}</button><a class="btn ghost sm" href="${LT.API}/api/channels/${esc(d.channel_id)}/mrss.xml" target="_blank" rel="noopener">Preview Normalized MRSS XML</a></div>`;
    $('xmlImportBtn').onclick = (e) => run(e.target, async () => {
      const res = await api('/api/xml/import', buildXmlPayload());
      toast(`Imported ${res.imported} item${res.imported === 1 ? '' : 's'} into ${res.channel_name} (${res.duplicates} duplicates skipped).`);
      await load(res.channel_id);
    }, 'Importing');
  }

  function wire() {
    if (wired) return; wired = true;
    $('inChPick').onchange = (e) => loadChannelCard(e.target.value);
    $('xmlCh').onchange = (e) => loadChannelCard(e.target.value);
    $('upCh').onchange = (e) => loadChannelCard(e.target.value);
    $('upLane').onchange = syncUpLane;
    document.querySelectorAll('#xmlModes button').forEach((b) => b.onclick = () => setMode(b.dataset.m));
    $('xmlSampleBtn').onclick = (e) => run(e.target, async () => {
      const s = await api('/api/xml/sample');
      setMode('paste'); $('xmlText').value = s.xml;
      toast('Loaded sanitized FINTECH.TV sample XML.');
    });
    $('xmlParseBtn').onclick = (e) => run(e.target, async () => {
      const d = await api('/api/xml/parse', buildXmlPayload());
      drawPreview(d);
    }, 'Validating');
    // Drag-and-drop for XML file
    const dz = $('xmlDrop');
    dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('over'); };
    dz.ondragleave = () => dz.classList.remove('over');
    dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove('over'); if (e.dataTransfer.files[0]) { $('xmlFile').files = e.dataTransfer.files; $('xmlFileName').textContent = e.dataTransfer.files[0].name; } };
    $('xmlFile').onchange = () => { $('xmlFileName').textContent = $('xmlFile').files[0]?.name || 'No file selected'; };
    // Presign R2 direct upload check
    $('upPresignBtn').onclick = (e) => run(e.target, async () => {
      const f = $('upFile').files[0];
      const res = await api('/api/storage/presign', { json: { channel_id: $('upCh').value, filename: f ? f.name : 'partner-clip.mp4', content_type: f?.type || 'video/mp4', lane: $('upLane').value } });
      $('upPresignOut').hidden = false;
      $('upPresignOut').innerHTML = `<span class="pill ${res.configured ? 'ok' : 'b'}">${res.configured ? 'Direct R2 URL ready' : 'Staged locally'}</span> <span class="small muted">${esc(res.message)} Target key: <code>${esc(res.intake_key)}</code></span>`;
    }, 'Checking R2');
    // Upload & convert-once form
    $('upForm').onsubmit = (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const fd = new FormData(e.target);
        for (const k of ['interleave', 'full_episode', 'rights']) fd.set(k, fd.has(k));
        fd.set('operator', operator());
        if (!fd.get('file')?.size) fd.delete('file');
        if (!fd.get('artwork')?.size) fd.delete('artwork');
        await api('/api/ingest/partner', { body: fd });
        e.target.reset(); syncUpLane();
        toast('Received. Converting once for every screen.');
        await load(selectedCh);
      }, 'Uploading');
    };
  }

  return { async show(chId) { wire(); try { await load(chId); } catch (e) { toast(e.message, true); } } };
})();
