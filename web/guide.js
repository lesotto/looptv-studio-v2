/* Visual Guide (#guide) — 5th-grade plain-English illustrated workflows + earlier architecture diagrams */
window.GuideView = (() => {
  const { api, esc, toast } = LT, $ = (id) => document.getElementById(id);

  function boxFlow(steps) {
    const w = 166, gap = 28, pad = 12, totalW = pad * 2 + steps.length * w + (steps.length - 1) * gap;
    const svgBoxes = steps.map((s, i) => {
      const x = pad + i * (w + gap);
      const stroke = s.color || (i === steps.length - 1 ? '#4fd1a1' : i === 0 ? '#ec4899' : '#a855f7');
      const fill = i === steps.length - 1 ? '#0c261f' : '#130b29';
      const arrow = i < steps.length - 1 ? `<line x1="${x + w + 4}" y1="54" x2="${x + w + gap - 10}" y2="54" stroke="#d946ef" stroke-width="3"/><polygon points="${x + w + gap - 12},47 ${x + w + gap - 2},54 ${x + w + gap - 12},61" fill="#d946ef"/>` : '';
      return `<rect x="${x}" y="10" width="${w}" height="88" rx="14" fill="${fill}" stroke="${stroke}" stroke-width="2"/>
        <text x="${x + w / 2}" y="35" fill="${stroke}" font-size="11" font-weight="700" text-anchor="middle">STEP ${i + 1}</text>
        <text x="${x + w / 2}" y="56" fill="#f8fafc" font-size="13.5" font-weight="700" text-anchor="middle">${esc(s.t)}</text>
        <text x="${x + w / 2}" y="76" fill="#94a3b8" font-size="11" text-anchor="middle">${esc(s.d)}</text>${arrow}`;
    }).join('');
    return `<svg viewBox="0 0 ${totalW} 108" class="wf-svg">${svgBoxes}</svg>`;
  }

  const FLOWS = [
    {
      title: '1. The Big Picture: From Partner to TV Screen',
      blurb: 'Every video follows the same 6 easy steps. Nobody has to move files by hand or guess where they go.',
      steps: [
        { t: 'Partner Drops File', d: 'Video or XML link' },
        { t: 'Auto Check', d: 'Checks length & rights' },
        { t: 'Clean Up Once', d: '1080p HD · even sound' },
        { t: 'Loop Approves', d: '1 click in Operator Hub' },
        { t: 'Cloud Closet (R2)', d: 'Saved once, zero fees' },
        { t: 'Plays on TV', d: '5,000+ venue screens' },
      ],
    },
    {
      title: '2. Way 1 — Partner Sends an XML Link (Airvuz, FINTECH.TV, USA Today, AOL)',
      blurb: 'Big partners already have an XML list of their videos. Paste their link or drop their XML file once.',
      steps: [
        { t: 'Partner Gives XML', d: 'URL or .xml file' },
        { t: 'XML Loader Checks', d: 'Finds new videos' },
        { t: 'No Duplicates', d: 'Permanent ID tag' },
        { t: 'Operator Approves', d: 'Checks green badges' },
        { t: 'Content Hub MRSS', d: 'Clean Loop XML feed' },
      ],
    },
    {
      title: '3. Way 2 — Partner Drops a Video File (Tennis Channel & Drive Drops — Bye-Bye Vimeo!)',
      blurb: 'No more downloading from Google Drive and uploading to Vimeo by hand. Send the partner their own private /drop/ link.',
      steps: [
        { t: 'Partner Opens Link', d: '/drop/tennis-channel' },
        { t: 'Types Password', d: 'Only sees their channel' },
        { t: 'Drops MP4 + Art', d: 'Auto-sized to 16:9' },
        { t: 'Wait for Review', d: 'Operator clicks Approve' },
        { t: 'Saved to R2 & TV', d: 'Zero Vimeo needed' },
      ],
    },
    {
      title: '4. Way 3 — PBS / Public TV Clean Lane (No Ads Shield)',
      blurb: 'Public TV can NEVER have bar promos, sponsor ads, or QR codes. The computer blocks them automatically.',
      steps: [
        { t: 'Mark PBS Clean', d: 'No-Ads shield ON', color: '#38bdf8' },
        { t: '26:46 OK Here', d: 'Full episodes allowed', color: '#38bdf8' },
        { t: 'Loop 1080p Copy', d: 'Clean MP4, zero ads', color: '#a855f7' },
        { t: 'PBS MXF Master', d: '29.97i · -24 LKFS', color: '#a855f7' },
        { t: 'Safe Public TV', d: '100% ad-free lane', color: '#4fd1a1' },
      ],
    },
    {
      title: '5. Way 4 — Studio AI Channels (SkyLoop, Air Time, Loopy Town, Brain Freeze, Synth Stage)',
      blurb: 'Type one sentence in the Studio tab. The AI crew writes, renders, and hands it to a human to approve.',
      steps: [
        { t: 'Type One Line', d: 'Pick a Studio channel' },
        { t: 'AI Crew Builds It', d: 'Script, shots & edit' },
        { t: 'Check TV Music', d: 'Licensed songs only' },
        { t: 'Human Approves', d: '1 click to approve' },
        { t: 'Plays Everywhere', d: 'Ready for playlists' },
      ],
    },
    {
      title: '6. Adding a Brand-New Partner in 5 Easy Steps',
      blurb: 'Anyone on the team can onboard a new channel in two minutes — no developer needed.',
      steps: [
        { t: 'Add Channel', d: 'In Channels tab' },
        { t: 'Set Password', d: 'Click Generate Code' },
        { t: 'Send /drop/ Link', d: 'Give partner code' },
        { t: 'Click Approve', d: 'In Operator Hub' },
        { t: 'Add to Playlist', d: 'Live at 60 min total' },
      ],
    },
    {
      title: '7. Where Every File Goes in the Cloud (Cloudflare R2 Map)',
      blurb: 'Think of Cloudflare R2 as one giant organized closet. Every clip is cleaned once so we never pay twice.',
      steps: [
        { t: 'Partner Drop Box', d: 'channels/{name}/intake/' },
        { t: 'FFmpeg Machine', d: '1080p30 · -16 LUFS' },
        { t: 'Video & Art Shelf', d: 'public/media/{lane}/' },
        { t: 'MRSS Feed Shelf', d: 'public/feeds/{name}.xml' },
        { t: 'Venue TV Boxes', d: 'Download once, loop' },
      ],
    },
  ];

  async function show() {
    $('gdFlows').innerHTML = FLOWS.map((f) => `<div class="panel"><div class="panel-h"><span>${esc(f.title)}</span></div><p class="small muted" style="margin:0 0 12px">${esc(f.blurb)}</p>${boxFlow(f.steps)}</div>`).join('');
    try {
      const { diagrams } = await api('/api/diagrams');
      $('gdGallery').innerHTML = diagrams.map((d) => `<figure class="panel diag-card" data-src="${esc(d.file)}" data-title="${esc(d.title)}" data-cap="${esc(d.caption)}">
        <div class="panel-h"><span>${esc(d.title)}</span><span class="small muted">Click to zoom</span></div>
        <img src="${esc(d.file)}" alt="${esc(d.title)}" loading="lazy">
        <figcaption class="small muted" style="margin-top:10px">${esc(d.caption)}</figcaption>
      </figure>`).join('');
      $('gdGallery').querySelectorAll('.diag-card').forEach((el) => el.onclick = () => {
        const lb = $('gdLightbox');
        lb.querySelector('img').src = el.dataset.src;
        lb.querySelector('h3').textContent = el.dataset.title;
        lb.querySelector('p').textContent = el.dataset.cap;
        lb.hidden = false;
      });
    } catch (e) { toast(e.message, true); }
    const lb = $('gdLightbox');
    if (lb) lb.onclick = (e) => { if (e.target === lb || e.target.dataset.close) lb.hidden = true; };
  }

  return { show };
})();
