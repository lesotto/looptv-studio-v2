/* Dedicated Per-Channel Partner Upload Zone (/drop/{channel_id}) */
(() => {
  const { esc, toast, run } = LT;
  const cid = decodeURIComponent(location.pathname.replace(/^\/drop\//, '').replace(/\/$/, ''));
  const tokKey = 'lt_drop_tok_' + cid;
  const getTok = () => { try { return localStorage.getItem(tokKey) || ''; } catch { return ''; } };
  const setTok = (t) => { try { t ? localStorage.setItem(tokKey, t) : localStorage.removeItem(tokKey); } catch {} };

  async function dapi(path, opts = {}) {
    const form = opts.body instanceof FormData;
    const headers = form ? {} : { 'Content-Type': 'application/json' };
    const tok = getTok();
    if (tok) headers['X-Channel-Token'] = tok;
    const res = await fetch(path, {
      method: opts.method || (opts.json || form ? 'POST' : 'GET'),
      body: opts.json ? JSON.stringify(opts.json) : opts.body,
      headers,
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `Request failed (${res.status})`);
    return d;
  }

  function miniDiagram(c, wf) {
    const isPbs = c.lane === 'pbs_clean';
    const step2 = isPbs ? 'No-Ads PBS Check' : 'Auto Check & Clean';
    const step3 = isPbs ? 'Loop + PBS Master' : 'Cloudflare R2 Cloud';
    return `<svg viewBox="0 0 920 110" class="wf-svg" role="img" aria-label="Where your file goes">
      <defs><linearGradient id="dg" x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stop-color="#ec4899"/><stop offset="100%" stop-color="#9333ea"/></linearGradient></defs>
      <rect x="8" y="16" width="190" height="78" rx="14" fill="#130b29" stroke="#ec4899" stroke-width="2"/>
      <text x="103" y="48" fill="#f8fafc" font-size="15" font-weight="700" text-anchor="middle">1. You Upload Here</text>
      <text x="103" y="70" fill="#94a3b8" font-size="12" text-anchor="middle">Video file or XML feed</text>
      <path d="M204 55 L236 55" stroke="url(#dg)" stroke-width="3" marker-end="url(#arr)"/>
      <polygon points="234,48 246,55 234,62" fill="#d946ef"/>
      <rect x="250" y="16" width="190" height="78" rx="14" fill="#130b29" stroke="#a855f7" stroke-width="2"/>
      <text x="345" y="48" fill="#f8fafc" font-size="15" font-weight="700" text-anchor="middle">2. ${esc(step2)}</text>
      <text x="345" y="70" fill="#94a3b8" font-size="12" text-anchor="middle">1080p HD · even volume</text>
      <path d="M446 55 L478 55" stroke="url(#dg)" stroke-width="3"/>
      <polygon points="476,48 488,55 476,62" fill="#d946ef"/>
      <rect x="492" y="16" width="190" height="78" rx="14" fill="#130b29" stroke="#a855f7" stroke-width="2"/>
      <text x="587" y="48" fill="#f8fafc" font-size="15" font-weight="700" text-anchor="middle">3. Loop Team Approves</text>
      <text x="587" y="70" fill="#94a3b8" font-size="12" text-anchor="middle">${esc(step3)}</text>
      <path d="M688 55 L720 55" stroke="url(#dg)" stroke-width="3"/>
      <polygon points="718,48 730,55 718,62" fill="#4fd1a1"/>
      <rect x="734" y="16" width="178" height="78" rx="14" fill="#0d261f" stroke="#4fd1a1" stroke-width="2"/>
      <text x="823" y="48" fill="#f8fafc" font-size="15" font-weight="700" text-anchor="middle">4. Plays on TV</text>
      <text x="823" y="70" fill="#a7f3d0" font-size="12" text-anchor="middle">5,000+ Loop venues</text>
    </svg>`;
  }

  function statusBadge(it) {
    const s = it.review_status || 'pending_review';
    if (s === 'approved') return '<span class="pill ok">Approved — Ready for Cloud</span>';
    if (s === 'needs_fix') return '<span class="pill b">Needs Fix</span>';
    return '<span class="pill a">Waiting for Loop Review</span>';
  }

  function drawLogin(info) {
    const c = info.channel;
    document.title = `Sign In · ${c.name} · Loop TV`;
    document.getElementById('drBrand').textContent = c.name;
    document.getElementById('drSignOut').hidden = true;
    document.getElementById('drMain').innerHTML = `<div class="panel" style="max-width:460px;margin:48px auto;padding:28px">
      <div class="kicker">Partner Sign-In</div>
      <h1 style="margin-top:6px">${esc(c.name)}</h1>
      <p class="lede">Enter your channel passcode to upload videos, send XML feeds, and check approval status for ${esc(c.name)}.</p>
      <form id="drLoginForm" class="form">
        <label>Channel passcode<input type="password" id="drPass" required autocomplete="current-password" placeholder="e.g. LOOP-XXXX-XXXX"></label>
        <button type="submit" class="btn primary">Sign in to ${esc(c.name)}</button>
      </form>
      <p class="small muted" style="margin-top:14px">Need your passcode? Ask your Loop TV contact to set or reset it in the Operator Hub.</p>
    </div>`;
    document.getElementById('drLoginForm').onsubmit = (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const res = await dapi(`/api/drop/${encodeURIComponent(cid)}/login`, { json: { passcode: document.getElementById('drPass').value } });
        setTok(res.token);
        toast('Signed in to ' + c.name);
        await load();
      }, 'Signing in');
    };
  }

  function drawPortal(info) {
    const c = info.channel, isPbs = c.lane === 'pbs_clean';
    document.title = `${c.name} Upload Zone · Loop TV`;
    document.getElementById('drBrand').textContent = c.name + ' Upload Zone';
    document.getElementById('drSub').textContent = `${c.category || 'Loop TV Channel'} · ${isPbs ? 'PBS Clean (No Ads)' : 'Commercial'}`;
    const so = document.getElementById('drSignOut');
    so.hidden = !info.locked;
    so.onclick = () => { setTok(''); toast('Signed out.'); load(); };

    const unlockNotice = info.locked ? '' : `<div class="note" style="margin-bottom:16px"><b>No partner password set yet.</b> An operator should set a passcode in the Operator Hub before sharing this link externally.</div>`;
    const subs = info.submissions || [];
    const subRows = subs.length ? `<div class="tbl"><table><thead><tr><th>Title</th><th>Type</th><th>Status</th><th>Submitted</th></tr></thead><tbody>` +
      subs.map((x) => `<tr><td><b>${esc(x.title)}</b>${x.review_note ? `<div class="small warn" style="margin-top:3px">Loop Team Note: ${esc(x.review_note)}</div>` : ''}</td><td class="small muted">${esc((x.source_kind || '').replaceAll('_', ' '))}</td><td>${statusBadge(x)}</td><td class="small muted">${esc(x.imported_at ? new Date(x.imported_at).toLocaleString() : '')}</td></tr>`).join('') +
      '</tbody></table></div>' : '<p class="small muted">Nothing uploaded for ' + esc(c.name) + ' yet. Drop a video or XML feed above to start.</p>';

    document.getElementById('drMain').innerHTML = `
      ${unlockNotice}
      <h1>${esc(c.name)} Upload Zone</h1>
      <p class="lede">Everything you drop here goes straight into the ${esc(c.name)} review queue. The Loop TV team checks it and clicks Approve before it goes on TV.</p>
      <div class="panel" style="margin-bottom:16px">${miniDiagram(c, info.workflow)}</div>
      <div class="grid2 even">
        <form class="panel form" id="drVidForm">
          <div class="panel-h"><span>1. Drop a Video File</span><span class="small muted">MP4 or MOV · 4.5 MB limit on preview</span></div>
          <label>Video title<input name="title" required maxlength="120" placeholder="Episode or clip name"></label>
          <label>Your name or company<input name="partner" maxlength="80" value="${esc(c.provider || c.name)}"></label>
          <label>Choose video file (.mp4, .mov)<input type="file" name="file" accept="video/*" required></label>
          <div class="two">
            <label>Cover image (optional)<input type="file" name="artwork" accept="image/*"></label>
            <label>End date (optional)<input type="date" name="expires"></label>
          </div>
          ${isPbs ? '<p class="small muted">PBS clean lane: no ads or venue promos are allowed.</p><label class="ck"><input type="checkbox" name="full_episode" checked> Full-length PBS episode (up to 60 min, e.g. 26:46)</label>' : '<label class="ck"><input type="checkbox" name="interleave" checked> Venue promos may play around this clip</label>'}
          <label class="ck"><input type="checkbox" name="rights" required> We own or have TV rights to the video and sound</label>
          <button type="submit" class="btn primary">Send Video for Loop Review</button>
        </form>
        <div class="panel">
          <div class="panel-h"><span>2. Send an XML / MRSS Feed</span><span class="small muted">Upload file, paste XML, or link</span></div>
          <div class="form">
            <div class="seg" id="drXmlModes"><button type="button" aria-selected="true" data-m="file">Upload .xml</button><button type="button" aria-selected="false" data-m="paste">Paste XML</button><button type="button" aria-selected="false" data-m="url">Feed URL</button></div>
            <div id="drXmlFileBox"><input type="file" id="drXmlFile" accept=".xml,.mrss,.rss,application/xml,text/xml"></div>
            <div id="drXmlPasteBox" hidden><textarea id="drXmlText" rows="6" placeholder="&lt;rss version=&quot;2.0&quot; xmlns:media=&quot;http://search.yahoo.com/mrss/&quot;&gt;...&lt;/rss&gt;"></textarea></div>
            <div id="drXmlUrlBox" hidden><input id="drXmlUrl" inputmode="url" placeholder="https://your-site.com/feed.xml"></div>
            <label>Your name or company<input id="drXmlPartner" maxlength="80" value="${esc(c.provider || c.name)}"></label>
            <button type="button" class="btn primary" id="drXmlGo">Send XML Feed for Loop Review</button>
          </div>
          <div id="drXmlResult" style="margin-top:12px" hidden></div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-h"><span>Your Recent Submissions (${esc(c.name)} only)</span><span class="small muted">${subs.length} item${subs.length === 1 ? '' : 's'}</span></div>
        ${subRows}
      </div>
    `;

    // Video submit
    document.getElementById('drVidForm').onsubmit = (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const fd = new FormData(e.target);
        for (const k of ['interleave', 'full_episode', 'rights']) fd.set(k, fd.has(k));
        if (!fd.get('artwork')?.size) fd.delete('artwork');
        await dapi(`/api/drop/${encodeURIComponent(cid)}/upload`, { body: fd });
        toast('Sent! Your video is now waiting for Loop TV approval.');
        await load();
      }, 'Sending');
    };

    // XML mode switch & submit
    let xmode = 'file';
    document.querySelectorAll('#drXmlModes button').forEach((b) => b.onclick = () => {
      xmode = b.dataset.m;
      document.querySelectorAll('#drXmlModes button').forEach((x) => x.setAttribute('aria-selected', x === b));
      document.getElementById('drXmlFileBox').hidden = xmode !== 'file';
      document.getElementById('drXmlPasteBox').hidden = xmode !== 'paste';
      document.getElementById('drXmlUrlBox').hidden = xmode !== 'url';
    });
    document.getElementById('drXmlGo').onclick = (e) => run(e.target, async () => {
      const partner = document.getElementById('drXmlPartner').value.trim();
      let opts;
      if (xmode === 'file') {
        const f = document.getElementById('drXmlFile').files[0];
        if (!f) throw new Error('Choose an .xml or .mrss file first.');
        const fd = new FormData(); fd.append('file', f); fd.append('partner', partner); fd.append('full_episode', String(isPbs));
        opts = { body: fd };
      } else if (xmode === 'paste') {
        const xml = document.getElementById('drXmlText').value.trim();
        if (!xml) throw new Error('Paste your XML document first.');
        opts = { json: { xml, partner, full_episode: isPbs } };
      } else {
        const url = document.getElementById('drXmlUrl').value.trim();
        if (!url) throw new Error('Enter your feed URL starting with https://.');
        opts = { json: { url, partner, full_episode: isPbs } };
      }
      const res = await dapi(`/api/drop/${encodeURIComponent(cid)}/xml`, opts);
      toast(`Sent ${res.submitted} item${res.submitted === 1 ? '' : 's'} for Loop TV approval!`);
      await load();
    }, 'Sending XML');
  }

  async function load() {
    try {
      const info = await dapi(`/api/drop/${encodeURIComponent(cid)}/info`);
      if (info.locked && !info.authenticated) drawLogin(info);
      else drawPortal(info);
    } catch (e) {
      document.getElementById('drMain').innerHTML = `<div class="panel"><h2>Channel not found</h2><p class="muted">${esc(e.message)}</p><a class="btn ghost sm" href="/">Back to LoopTV Studio</a></div>`;
    }
  }
  load();
})();
