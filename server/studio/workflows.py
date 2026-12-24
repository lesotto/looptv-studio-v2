"""Per-provider upload-to-cloud workflows, 6-stage pipeline tracking, operator attribution, and audit log."""
from __future__ import annotations
from . import channels, convert, playlist, storage, store
from .store import DB

OPERATORS = [
    "Marko Turkalj",
    "Pete MacKenzie",
    "Dalibor Franjkic",
    "John Dermody",
    "John Dulay",
    "Les Ottolenghi",
    "Other",
]

OPERATOR_ROLES = [
    {"name": "Pete MacKenzie", "focus": "Content operations & partner file intake", "steps": "Receives partner drops (Google Drive / Vimeo legacy), uploads clips or XML feeds into Intake, reviews QA flags."},
    {"name": "Dalibor Franjkic", "focus": "Content Hub, MRSS mapping & player encoding spec", "steps": "Confirms the 1920x1080 target MP4 profile & 900s cap, confirms hourly vs 4-hour Content Hub polling, registers R2 MRSS feeds."},
    {"name": "Marko Turkalj", "focus": "My Loop, CMS / EPG & platform architecture", "steps": "Confirms player profile & polling cadence with Dalibor, oversees My Loop / EPG activation and legacy Admin Portal retirement."},
    {"name": "John Dermody", "focus": "Operations documentation & partner alignment", "steps": "Tracks Section 2.C MRSS requirements, channel launch readiness (1-hour minimum), and partner onboarding."},
    {"name": "John Dulay", "focus": "Operations & channel workflows", "steps": "Runs partner uploads, XML imports, channel readiness checks, and playlist placement."},
    {"name": "Les Ottolenghi", "focus": "Executive oversight, PBS/NETA lane & go-live sign-off", "steps": "Approves vendor/R2 keys, PBS clean lane separation, and channel go-live switches."},
]

STAGES = [
    ("received", "1. Receive (Upload / XML)"),
    ("validated", "2. Validate & QA"),
    ("convert_once", "3. Convert-Once (1080p30 / -16 LUFS)"),
    ("cloud_storage", "4. Cloud Storage (R2)"),
    ("published_mrss", "5. Content Hub MRSS"),
    ("playlist_routed", "6. Playlist & Screens"),
]


def log_audit(actor: str | None, action: str, channel_id: str | None, summary: str, detail: dict | None = None) -> dict:
    entry = {
        "ts": store.now(),
        "actor": (actor or "Operator").strip()[:80],
        "action": action,
        "channel_id": channel_id,
        "summary": summary[:240],
        "detail": detail or {},
    }
    log = DB.setdefault("audit_log", [])
    log.insert(0, entry)
    del log[200:]
    store.save()
    return entry


def _path_type(c: dict) -> dict:
    if c.get("lane") == "pbs_clean":
        return {
            "code": "path_c_pbs",
            "label": "Path C · PBS / NETA Broadcast (Zero-Ad Clean Lane)",
            "steps": [
                "Upload source master or load clean MRSS XML with full-episode exemption (26:46 permitted up to 60 min).",
                "Preflight enforces pbs_clean: blocks ads, venue_id, allow_interleave, and QR codes.",
                "Convert-once renders Loop 1080p MP4; separate PBS/NETA export renders 29.97i TFF MXF at -24 LKFS from original source.",
                "Publish clean assets to Cloudflare R2 under public/media/pbs_clean/ and clean MRSS feed.",
            ],
        }
    if c.get("source_origin") == "studio_ai":
        return {
            "code": "studio_ai",
            "label": "Studio AI · Generated In-House",
            "steps": [
                "Generate piece in Studio tab (confirm ELEVENLABS_TV_LICENSE if using ElevenLabs Music).",
                "Approve cut to trigger Convert-once (1920x1080 30fps H.264, -16 LUFS) and permanent SHA-256 GUID.",
                "Push approved asset & thumbnail to Cloudflare R2 (public/media/commercial/).",
                "Channel becomes eligible for Content Hub MRSS and venue playlists once approved runtime reaches 60:00.",
            ],
        }
    if c.get("intake_path") == "mrss":
        return {
            "code": "path_a_mrss",
            "label": "Path A · Direct Partner MRSS / XML Feed",
            "steps": [
                "Load partner XML file, paste raw XML, or fetch their MRSS URL in Intake & XML.",
                "Parser validates Loop MRSS v1 contract, deduplicates by permanent SHA-256 GUID, and flags missing fields or expired dates.",
                "Convert-once normalizes clips to 1920x1080 30fps H.264 (-16 LUFS) with 1280x720 16:9 thumbnail.",
                "Write finished MP4 + JPEG + normalized MRSS XML to Cloudflare R2 for Content Hub pickup and venue playlists.",
            ],
        }
    return {
        "code": "path_b_drop",
        "label": "Path B · Cloud Drop / Vimeo Showcase → Direct Upload",
        "steps": [
            "Replace manual Google Drive → Vimeo Showcase handling by uploading partner MP4/MOV + artwork directly here (or loading existing Showcase XML).",
            "Preflight checks codec, audio (inserts silent stereo if needed), 900s cap, rights clearance, and expiry.",
            "Convert-once produces one 1920x1080 30fps H.264 MP4 (-16 LUFS) and 16:9 navy-matte JPEG thumbnail.",
            "Store in Cloudflare R2 (zero egress) and auto-publish normalized MRSS XML for Content Hub & venue playlists.",
        ],
    }


def channel_pipeline(cid: str) -> dict:
    reg = channels.registry()
    c = reg.get(cid)
    if not c:
        raise ValueError("Channel not found")
    r2 = storage.status()
    st = playlist.channel_status().get(cid, {"clips": 0, "seconds": 0, "ready": False, "live": False, "needs_seconds": 3600})
    items = [it for it in DB.get("intake_items", {}).values() if it.get("channel_id") == cid]
    assets = [a for a in DB["assets"].values() if a.get("channel") == cid and not a.get("venue_id")]
    in_any_venue = any(
        cid in (dp.get("channels") or {})
        for v in DB["venues"].values()
        for dp in (v.get("recipe", {}).get("dayparts") or {}).values()
    )

    has_received = bool(items or assets or c.get("feed_url"))
    has_valid = any(it.get("state") != "error" for it in items) or bool(assets)
    has_converted = bool(assets)
    has_errors = any(it.get("state") == "error" for it in items)

    stepper = [
        {"id": "received", "label": "1. Receive (Upload / XML)", "status": "complete" if has_received else "needs_input"},
        {"id": "validated", "label": "2. Validate & QA", "status": "failed" if (has_errors and not has_valid) else ("complete" if has_valid else "needs_input")},
        {"id": "convert_once", "label": "3. Convert-Once (1080p30 / -16 LUFS)", "status": "complete" if has_converted else ("ready" if has_valid else "needs_input")},
        {"id": "cloud_storage", "label": "4. Cloud Storage (R2)", "status": "ready" if r2["configured"] else ("staged_local" if has_converted or has_valid else "needs_keys")},
        {"id": "published_mrss", "label": "5. Content Hub MRSS", "status": "complete" if (has_converted or has_valid) else "needs_input"},
        {"id": "playlist_routed", "label": "6. Playlist & Screens", "status": "complete" if (in_any_venue or c.get("in_playlists")) else "ready"},
    ]

    paths = storage.canonical_paths(cid, "<sha256-guid>", c.get("lane", "commercial"))
    wf = _path_type(c)
    handoff = "\n".join([
        f"Loop TV Partner Delivery Spec — {c['name']} ({cid})",
        f"Workflow: {wf['label']}",
        f"Lane: {c.get('lane', 'commercial')} | Ads/Interleave allowed: {'No (PBS Clean)' if c.get('lane') == 'pbs_clean' else ('Yes' if c.get('allow_interleave') else 'No')}",
        f"Target Video: 1920x1080, 30 fps progressive H.264 (6M), AAC 192k / 48 kHz stereo @ -16 LUFS, +faststart, max {convert.MAX_LONG_FORM_SECONDS if c.get('lane') == 'pbs_clean' else convert.MAX_SECONDS}s",
        f"Target Artwork: 1280x720 16:9 JPEG (square/portrait auto-padded on navy matte)",
        f"Cloudflare R2 Intake Key: channels/{storage.slug(cid)}/intake/<guid>.mp4",
        f"Cloudflare R2 Media Key:  {paths['r2_media_uri']}",
        f"Cloudflare R2 MRSS Feed:  {paths['r2_feed_uri']}",
        f"Content Hub Export URL:   /api/channels/{cid}/mrss.xml",
    ])
    return {
        "channel": c,
        "workflow": wf,
        "stepper": stepper,
        "canonical_paths": paths,
        "r2": r2,
        "readiness": st,
        "queue_items": sorted(items, key=lambda x: x.get("imported_at", ""), reverse=True)[:50],
        "assets_count": len(assets),
        "in_venue_playlist": in_any_venue,
        "mrss_export_path": f"/api/channels/{cid}/mrss.xml",
        "handoff_spec": handoff,
    }


def import_xml_items(parsed: dict, channel_id: str, actor: str | None = None, source_kind: str = "xml_paste") -> dict:
    reg = channels.registry()
    if channel_id not in reg:
        raise ValueError("Target channel not found")
    c = reg[channel_id]
    queue = DB.setdefault("intake_items", {})
    imported = skipped_dup = skipped_err = 0
    now = store.now()
    r2_ready = storage.is_configured()

    for it in parsed.get("items", []):
        if it.get("state") == "error":
            skipped_err += 1
            continue
        if it["guid"] in queue:
            skipped_dup += 1
            continue
        rec = dict(it) | {
            "channel_id": channel_id,
            "channel_name": c["name"],
            "source_kind": source_kind,
            "uploaded_by": (actor or "Operator").strip()[:80],
            "imported_at": now,
            "stage": "staged_local" if not r2_ready else "validated",
            "cloud_status": "ready_for_r2" if r2_ready else "staged_local",
        }
        queue[it["guid"]] = rec
        imported += 1

    store.save()
    log_audit(
        actor,
        "xml_import",
        channel_id,
        f"Loaded {imported} item{'s' if imported != 1 else ''} into {c['name']} from {source_kind} ({skipped_dup} duplicates, {skipped_err} errors skipped)",
        {"imported": imported, "duplicates": skipped_dup, "errors": skipped_err, "feed_title": parsed.get("feed_title")},
    )
    return {
        "ok": True,
        "channel_id": channel_id,
        "channel_name": c["name"],
        "imported": imported,
        "duplicates": skipped_dup,
        "errors_skipped": skipped_err,
        "mrss_export_path": f"/api/channels/{channel_id}/mrss.xml",
        "r2_status": storage.status(),
    }


def overview() -> dict:
    reg = channels.registry()
    items = sorted(DB.get("intake_items", {}).values(), key=lambda x: x.get("imported_at", ""), reverse=True)
    return {
        "r2": storage.status(),
        "operators": OPERATORS,
        "operator_roles": OPERATOR_ROLES,
        "stages": [{"id": k, "label": v} for k, v in STAGES],
        "counts": {
            "channels_total": len(reg),
            "live_epg": sum(1 for c in reg.values() if c.get("source_origin") == "loop_live_epg"),
            "studio_ai": sum(1 for c in reg.values() if c.get("source_origin") == "studio_ai"),
            "intake_items": len(items),
            "library_assets": len(DB["assets"]),
            "audit_events": len(DB.get("audit_log", [])),
        },
        "recent_items": items[:30],
        "audit_log": DB.get("audit_log", [])[:40],
    }
