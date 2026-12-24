"""Per-channel partner upload drop zones (/drop/{channel}), scrypt passcode auth, and operator approval queue."""
from __future__ import annotations
import hashlib, hmac, os, secrets, tempfile
from pathlib import Path
from . import channels, convert, storage, store, workflows, xml_loader
from . import store as _store
from .store import LIB

_SIGN_SECRET = (os.environ.get("DROP_TOKEN_SECRET") or os.environ.get("WORKER_TOKEN") or "looptv-drop-session-v1").encode("utf-8")

DIAGRAMS = [
    {
        "id": "diagram1_today_vs_new",
        "file": "/diagrams/diagram1_today_vs_new.png",
        "title": "1. Old Way vs. New Way",
        "caption": "Shows how Loop TV used to move files by hand through Google Drive and Vimeo, compared to the new straight line into Cloudflare R2. Fewer handoffs mean faster launches and no double-encoding.",
    },
    {
        "id": "diagram2_end_to_end_platform",
        "file": "/diagrams/diagram2_end_to_end_platform.png",
        "title": "2. The Whole Platform End-to-End",
        "caption": "Maps every input (partner feeds, uploads, live streams, music, and studio clips) going through Convert-Once into Cloudflare R2 and out to venue TV boxes.",
    },
    {
        "id": "diagram_convert_once_ffmpeg_v2",
        "file": "/diagrams/diagram_convert_once_ffmpeg_v2.png",
        "title": "3. Inside Convert-Once (Partner Video & Artwork)",
        "caption": "Zooms inside the FFmpeg cleanup machine when a partner only has an MP4 video and a logo or poster — no XML needed. It checks the clip, evens the sound, pads the artwork to 16:9, and builds the XML feed automatically.",
    },
    {
        "id": "diagram_convert_once_python_combined",
        "file": "/diagrams/diagram_convert_once_python_combined.png",
        "title": "4. How Python + FFmpeg + Docker Work Together",
        "caption": "Shows the single Docker worker wrapping FFmpeg so all four input shapes (partner files, live streams, MRSS feeds, and music videos) come out as one clean 1080p file in Cloudflare R2.",
    },
    {
        "id": "diagram3_venue_channel_ads",
        "file": "/diagrams/diagram3_venue_channel_ads.png",
        "title": "5. Venue Playlists, Local Promos & Ads",
        "caption": "Explains how each bar or restaurant gets its own playlist recipe mixing Loop shows, its own 30-second promos with QR codes, and optional sponsor ads — without ever copying video files.",
    },
    {
        "id": "diagram4_music_video_studio",
        "file": "/diagrams/diagram4_music_video_studio.png",
        "title": "6. Music Video Studio",
        "caption": "Shows how a licensed song is matched with visuals, cut to the beat, checked for TV rights, and saved once into the shared library.",
    },
    {
        "id": "diagram5_two_lanes_rule",
        "file": "/diagrams/diagram5_two_lanes_rule.png",
        "title": "7. The Two-Lane Safety Rule (Commercial vs. PBS Clean)",
        "caption": "Shows the hard wall between Commercial Loop TV channels (ads and venue promos allowed) and the PBS Clean lane (zero ads, zero QR codes, plus separate 29.97i MXF broadcast masters).",
    },
    {
        "id": "diagram6_strangler_roadmap",
        "file": "/diagrams/diagram6_strangler_roadmap.png",
        "title": "8. Zero-Downtime 3-Phase Rollout Plan",
        "caption": "Shows how the new platform runs side-by-side with the existing 5,000 venue boxes via one MRSS adapter, then safely retires manual Vimeo steps and the 2016 Core API.",
    },
]


def _locks() -> dict:
    return _store.DB.setdefault("channel_locks", {})


def _hash_code(code: str, salt_hex: str | None = None) -> dict:
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    dk = hashlib.scrypt(code.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return {"salt": salt.hex(), "hash": dk.hex()}


def is_locked(cid: str) -> bool:
    return bool(_locks().get(cid))


def generate_friendly_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    p1 = "".join(secrets.choice(alphabet) for _ in range(4))
    p2 = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"LOOP-{p1}-{p2}"


def set_passcode(cid: str, passcode: str | None = None, generate: bool = False, actor: str | None = None) -> dict:
    if cid not in channels.registry():
        raise ValueError("Channel not found")
    locks = _locks()
    generated = None
    if generate:
        generated = generate_friendly_code()
        code = generated
    else:
        code = (passcode or "").strip()

    if not code:
        locks.pop(cid, None)
        store.save()
        workflows.log_audit(actor, "channel_lock_removed", cid, f"Removed partner upload passcode for {channels.registry()[cid]['name']}")
        return {"channel_id": cid, "locked": False, "drop_url": f"/drop/{cid}"}

    if len(code) < 4:
        raise ValueError("Use a passcode of at least 4 characters.")
    locks[cid] = _hash_code(code)
    store.save()
    workflows.log_audit(actor, "channel_lock_set", cid, f"Set partner upload passcode for {channels.registry()[cid]['name']}")
    out = {"channel_id": cid, "locked": True, "drop_url": f"/drop/{cid}"}
    if generated:
        out["generated_code"] = generated
        out["generated_passcode"] = generated
    return out


def verify_passcode(cid: str, candidate: str | None) -> bool:
    lock = _locks().get(cid)
    if not lock:
        return True
    if not candidate:
        return False
    check = _hash_code(candidate.strip(), lock["salt"])
    return hmac.compare_digest(check["hash"], lock["hash"])


def mint_token(cid: str) -> str:
    lock = _locks().get(cid)
    sig_seed = f"{cid}:{lock['hash'][:16]}" if lock else f"{cid}:open"
    sig = hmac.new(_SIGN_SECRET, sig_seed.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{cid}.{sig}"


def verify_token(cid: str, token: str | None) -> bool:
    if not is_locked(cid):
        return True
    if not token:
        return False
    return hmac.compare_digest(token.strip(), mint_token(cid))


def channel_submissions(cid: str) -> list[dict]:
    items = [it for it in _store.DB.get("intake_items", {}).values() if it.get("channel_id") == cid]
    return sorted(items, key=lambda x: x.get("imported_at", ""), reverse=True)[:50]


def drop_info(cid: str, token: str | None = None) -> dict:
    reg = channels.registry()
    c = reg.get(cid)
    if not c:
        raise ValueError("Channel not found")
    locked = is_locked(cid)
    authed = verify_token(cid, token) if locked else True
    wf = workflows.channel_pipeline(cid)
    base_out = {
        "channel": {
            "id": c["id"],
            "name": c["name"],
            "category": c.get("category"),
            "provider": c.get("provider"),
            "lane": c.get("lane", "commercial"),
            "intake_path": c.get("intake_path"),
            "description": c.get("description", ""),
        },
        "locked": locked,
        "authenticated": authed,
        "workflow": wf["workflow"],
        "r2": wf["r2"],
        "canonical_paths": wf["canonical_paths"],
    }
    if authed:
        base_out["submissions"] = channel_submissions(cid)
    else:
        base_out["submissions"] = []
    return base_out


def submit_partner_xml(cid: str, raw_xml: str, full_episode: bool = False, partner_name: str | None = None, source_kind: str = "partner_drop_xml") -> dict:
    reg = channels.registry()
    c = reg.get(cid)
    if not c:
        raise ValueError("Channel not found")
    parsed = xml_loader.parse_mrss(raw_xml, cid, full_episode)
    queue = _store.DB.setdefault("intake_items", {})
    now = store.now()
    who = (partner_name or c.get("provider") or f"{c['name']} Partner").strip()[:80]
    added = dups = errs = 0
    added_items = []
    for it in parsed["items"]:
        if it["state"] == "error":
            errs += 1
            continue
        if it["guid"] in queue:
            dups += 1
            continue
        queue[it["guid"]] = dict(it) | {
            "channel_id": cid,
            "channel_name": c["name"],
            "source_kind": source_kind,
            "source_origin": "partner_drop",
            "uploaded_by": who,
            "imported_at": now,
            "review_status": "pending_review",
            "review_note": "",
            "stage": "pending_review",
            "cloud_status": "waiting_approval",
        }
        added_items.append(queue[it["guid"]])
        added += 1
    store.save()
    workflows.log_audit(who, "partner_drop_xml", cid, f"Partner submitted {added} XML item{'s' if added != 1 else ''} to {c['name']} (waiting for Loop review)")
    return {"ok": True, "channel_id": cid, "submitted": added, "duplicates": dups, "errors_skipped": errs, "items": added_items, "parsed": parsed}


def submit_partner_video(cid: str, title: str, filename: str, size_bytes: int, partner_name: str, expires: str | None, allow_interleave: bool, full_episode: bool, rights_cleared: bool) -> dict:
    reg = channels.registry()
    c = reg.get(cid)
    if not c:
        raise ValueError("Channel not found")
    lane = c.get("lane", "commercial")
    meta = {
        "title": title.strip()[:120],
        "rights_holder": (partner_name or c.get("provider") or c["name"]).strip()[:80],
        "rights_cleared": bool(rights_cleared),
        "lane": lane,
        "allow_interleave": False if lane == "pbs_clean" else bool(allow_interleave),
        "full_episode": bool(full_episode) and lane == "pbs_clean",
        "expires": (expires or "").strip() or None,
    }
    probs = convert.preflight({"has_video": True, "duration": 60, "height": 1080}, meta)
    if probs:
        raise convert.Rejected(" ".join(probs))

    now = store.now()
    seed = f"{cid}|{title}|{filename}|{size_bytes}|{now}".encode("utf-8")
    guid = f"loop-{lane.replace('_', '-')}-{hashlib.sha256(seed).hexdigest()[:20]}"
    r2 = storage.canonical_paths(cid, guid, lane)
    who = meta["rights_holder"]

    item = {
        "guid": guid,
        "title": meta["title"],
        "description": f"Uploaded via {c['name']} drop zone ({filename})",
        "channel_id": cid,
        "channel_name": c["name"],
        "filename": filename,
        "bytes": size_bytes,
        "media_url": r2["public_media_url"] or f"/library/{r2['media_key']}",
        "media_type": "video/mp4",
        "thumb_url": "",
        "pub_date": now,
        "duration": None,
        "rights_holder": who,
        "explicit": False,
        "lane": lane,
        "allow_interleave": meta["allow_interleave"],
        "full_episode": meta["full_episode"],
        "expires": meta["expires"],
        "state": "valid",
        "errors": [],
        "warnings": [],
        "r2_media_key": r2["media_key"],
        "r2_media_uri": r2["r2_media_uri"],
        "source_kind": "partner_drop_video",
        "source_origin": "partner_drop",
        "uploaded_by": who,
        "imported_at": now,
        "review_status": "pending_review",
        "review_note": "",
        "stage": "pending_review",
        "cloud_status": "waiting_approval",
    }
    _store.DB.setdefault("intake_items", {})[guid] = item
    store.save()
    workflows.log_audit(who, "partner_drop_video", cid, f'Partner uploaded "{meta["title"]}" ({filename}) to {c["name"]} (waiting for Loop review)')
    return item


def approve_item(guid: str, actor: str | None = None) -> dict:
    queue = _store.DB.setdefault("intake_items", {})
    it = queue.get(guid)
    if not it:
        raise KeyError("Submission not found")
    r2_ready = storage.is_configured()
    it["review_status"] = "approved"
    it["review_note"] = ""
    it["reviewed_by"] = (actor or "Operator").strip()[:80]
    it["reviewed_at"] = store.now()
    it["stage"] = "r2_ready" if r2_ready else "staged_local"
    it["cloud_status"] = "ready_for_r2" if r2_ready else "staged_local"
    store.save()
    workflows.log_audit(actor, "approve_submission", it.get("channel_id"), f'Approved "{it["title"]}" for {it.get("channel_name", it.get("channel_id"))} → ready for MRSS & R2')
    return it


def send_back_item(guid: str, note: str, actor: str | None = None) -> dict:
    queue = _store.DB.setdefault("intake_items", {})
    it = queue.get(guid)
    if not it:
        raise KeyError("Submission not found")
    clean_note = (note or "").strip()[:300] or "Please check the file format, audio, or rights details and re-upload."
    it["review_status"] = "needs_fix"
    it["review_note"] = clean_note
    it["reviewed_by"] = (actor or "Operator").strip()[:80]
    it["reviewed_at"] = store.now()
    it["stage"] = "needs_fix"
    it["cloud_status"] = "needs_fix"
    store.save()
    workflows.log_audit(actor, "send_back_submission", it.get("channel_id"), f'Sent back "{it["title"]}" ({it.get("channel_name", it.get("channel_id"))}): {clean_note[:100]}')
    return it


def list_approvals(status: str | None = None, channel_id: str | None = None) -> dict:
    queue = list(_store.DB.get("intake_items", {}).values())
    # Default legacy operator imports without review_status to "approved"
    norm = []
    for it in queue:
        rs = it.get("review_status") or "approved"
        norm.append(it | {"review_status": rs})
    counts = {
        "pending_review": sum(1 for x in norm if x["review_status"] == "pending_review"),
        "approved": sum(1 for x in norm if x["review_status"] == "approved"),
        "needs_fix": sum(1 for x in norm if x["review_status"] == "needs_fix"),
        "total": len(norm),
    }
    rows = norm
    if status and status != "all":
        rows = [x for x in rows if x["review_status"] == status]
    if channel_id:
        rows = [x for x in rows if x.get("channel_id") == channel_id]
    rows.sort(key=lambda x: (x["review_status"] != "pending_review", x.get("imported_at", "")), reverse=False)
    # Sort newest first within each group
    pending = sorted([x for x in rows if x["review_status"] == "pending_review"], key=lambda x: x.get("imported_at", ""), reverse=True)
    others = sorted([x for x in rows if x["review_status"] != "pending_review"], key=lambda x: x.get("imported_at", ""), reverse=True)

    reg = channels.registry()
    st = channels.listing()["channels"]
    locks = _locks()
    drop_zones = []
    for c in st:
        cid = c["id"]
        c_items = [x for x in norm if x.get("channel_id") == cid]
        drop_zones.append({
            "id": cid,
            "name": c["name"],
            "category": c.get("category"),
            "intake_path": c.get("intake_path"),
            "lane": c.get("lane", "commercial"),
            "locked": bool(locks.get(cid)),
            "drop_url": f"/drop/{cid}",
            "pending": sum(1 for x in c_items if x["review_status"] == "pending_review"),
            "approved": sum(1 for x in c_items if x["review_status"] == "approved"),
            "needs_fix": sum(1 for x in c_items if x["review_status"] == "needs_fix"),
        })

    return {
        "counts": counts | {"locked_channels": sum(1 for d in drop_zones if d["locked"]), "total_channels": len(drop_zones)},
        "items": pending + others,
        "drop_zones": drop_zones,
        "r2": storage.status(),
    }
