"""Channels & partner feeds registry.

The Loop TV channel inventory: all 53 unique channels live on loop.tv (seeded from the live EPG snapshot
"FinTech 07122026", updated Dec 7, 2026), the five Studio AI channels, and any channel or partner feed an
operator adds. Operators record how each channel's content arrives (direct MRSS feed, the legacy Vimeo
Showcase path, or the Loop EPG), paste its feed URL, and choose which channels venue playlists can use.

Feed URLs are never guessed: they stay empty until someone pastes the real one.
"""
from __future__ import annotations
import json, re, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from . import store
from .catalog import CHANNELS
from .store import DB

SEED = json.loads((Path(__file__).resolve().parent / "loop_channels.json").read_text())
EPG_PREVIEW_URL = "https://b2b.loop-api.tv/api/epg/preview/live.js"
EPG_INFO = {
    "title": SEED["epg_title"], "code": SEED["epg_code"], "updated": SEED["epg_updated"],
    "updated_label": "Dec 7, 2026 MT", "source": SEED["source"],
    "channels": len(SEED["channels"]),
}
CATEGORIES = ["Music", "Action & Adventure", "Travel & Places", "Nature & Wildlife", "Lifestyle & Culture", "News", "Kids & Family", "Featured", "Studio AI", "Partner"]
INTAKE_PATHS = {
    "mrss": "Direct MRSS feed (Path A)",
    "vimeo_showcase": "Vimeo Showcase, legacy (Path B)",
    "loop_epg": "Loop EPG playlist",
    "studio": "Made in LoopTV Studio",
    "manual": "Manual upload",
}
STATUSES = ("live_epg", "active", "paused")
LANES = ("commercial", "pbs_clean")
RESERVED = set(CHANNELS) | {"partner", "music", "live", "venue", "network_ads"}
EDITABLE = ("name", "description", "category", "provider", "intake_path", "feed_url", "poll_interval_minutes", "lane",
            "allow_interleave", "status", "epg_enabled", "in_playlists", "notes")

PARTNER_SOURCES = [
    {"name": "Airvuz", "path": "mrss", "feeds": "Drone and action channels", "note": "Partner sends its own MRSS feed; Content Hub pulls the videos and metadata."},
    {"name": "FINTECH.TV", "path": "mrss", "feeds": "FinTech", "channel_id": "fintech", "note": "Direct partner feed for the FinTech channel."},
    {"name": "USA Today", "path": "mrss", "feeds": "News and lifestyle (onboarding)", "note": "Discussed as a partner feed. Needs at least one hour of content before a channel goes live."},
    {"name": "AOL", "path": "mrss", "feeds": "Partner feed", "note": "Partner sends its own feed; no files to move and no Vimeo step."},
    {"name": "Tennis Channel", "path": "vimeo_showcase", "feeds": "Tennis Channel", "channel_id": "tennis-channel", "note": "Files arrive on Google Drive, are moved into the Vimeo team library, then added to the channel's Showcase."},
    {"name": "Google Drive / Dropbox drops", "path": "vimeo_showcase", "feeds": "Partners that send files", "note": "Files are downloaded to the shared drive and uploaded to Vimeo by hand. Dropbox is largely retired."},
]
REDESIGN_NOTE = "Replacing the Vimeo Showcase step with direct MRSS feeds and partner uploads converted once is the redesign target."


class ChannelError(ValueError):
    """Plain-English problem with a channel change."""


def _studio_rows():
    return [{"id": k, "loop_content_id": None, "name": v["name"], "aliases": [], "description": v.get("format", "") if isinstance(v.get("format"), str) else "",
             "category": "Studio AI", "content_type": "studio", "vibes": [], "source_origin": "studio_ai", "provider": "LoopTV Studio",
             "intake_path": "studio", "feed_url": "", "poll_interval_minutes": None, "lane": "commercial", "allow_interleave": True,
             "status": "active", "epg_enabled": True, "in_playlists": True, "notes": ""} for k, v in CHANNELS.items()]


def registry() -> dict:
    """Seed once; add any newly shipped seed rows later without touching operator edits."""
    reg = DB.setdefault("channel_registry", {})
    added = False
    for row in SEED["channels"] + _studio_rows():
        if row["id"] not in reg:
            reg[row["id"]] = dict(row); added = True
    if added: store.save()
    return reg


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "").replace("\u2019", "")).strip("-")
    return re.sub(r"-+", "-", s) or "channel"


def _url_ok(u: str) -> bool:
    return bool(re.fullmatch(r"https?://[^\s/$.?#].[^\s]*", u))


def _apply(c: dict, patch: dict) -> None:
    for k in EDITABLE:
        if k not in patch or patch[k] is None: continue
        v = patch[k]
        if k in ("epg_enabled", "in_playlists", "allow_interleave"):
            c[k] = bool(v)
        elif k == "poll_interval_minutes":
            if v == "": c[k] = None; continue
            try: n = int(v)
            except (TypeError, ValueError): raise ChannelError("The feed check interval must be a number of minutes.")
            if not 5 <= n <= 1440: raise ChannelError("The feed check interval must be between 5 and 1440 minutes.")
            c[k] = n
        elif k == "lane":
            if v not in LANES: raise ChannelError("Lane must be commercial or pbs_clean.")
            c[k] = v
        elif k == "intake_path":
            if v not in INTAKE_PATHS: raise ChannelError("Intake path must be one of: " + ", ".join(INTAKE_PATHS) + ".")
            c[k] = v
        elif k == "status":
            if v not in STATUSES: raise ChannelError("Status must be live_epg, active or paused.")
            c[k] = v
        elif k == "feed_url":
            v = str(v).strip()
            if v and not _url_ok(v): raise ChannelError("The feed URL must be a full web address starting with https://.")
            c[k] = v[:600]
        elif k == "name":
            v = str(v).strip()
            if not 2 <= len(v) <= 80: raise ChannelError("Add a channel name between 2 and 80 characters.")
            c[k] = v
        else:
            c[k] = str(v).strip()[:600]
    if c["lane"] == "pbs_clean":
        if patch.get("allow_interleave") is True:
            raise ChannelError("The PBS clean lane cannot carry ads, venue promos or venue QR codes, so inserts stay off for this channel.")
        c["allow_interleave"] = False


def create(data: dict) -> dict:
    reg = registry()
    name = str(data.get("name") or "").strip()
    if not 2 <= len(name) <= 80: raise ChannelError("Add a channel name between 2 and 80 characters.")
    cid = slug(str(data.get("id") or name))
    base, n = cid, 2
    while cid in reg or cid in RESERVED:
        if data.get("id"): raise ChannelError("That channel ID is already taken.")
        cid = f"{base}-{n}"; n += 1
    c = {"id": cid, "loop_content_id": None, "name": name, "aliases": [], "description": "", "category": "Partner", "content_type": "partner",
         "vibes": [], "source_origin": "operator", "provider": "", "intake_path": "mrss", "feed_url": "", "poll_interval_minutes": 60,
         "lane": "commercial", "allow_interleave": True, "status": "active", "epg_enabled": True, "in_playlists": False, "notes": "",
         "created": store.now()}
    if data.get("category") and data["category"] not in CATEGORIES: raise ChannelError("Unknown category.")
    _apply(c, dict(data) | ({"allow_interleave": False} if data.get("lane") == "pbs_clean" else {}))
    reg[cid] = c; store.save()
    return c


def update(cid: str, patch: dict) -> dict:
    reg = registry()
    c = reg.get(cid)
    if not c: raise ChannelError("Channel not found")
    if patch.get("category") and patch["category"] not in CATEGORIES: raise ChannelError("Unknown category.")
    trial = dict(c)
    _apply(trial, patch)
    c.clear(); c.update(trial); store.save()
    return c


def playlist_channels() -> dict:
    """Managed channels an operator switched on for venue playlists (Studio AI channels are already listed separately)."""
    return {k: c for k, c in registry().items() if c.get("source_origin") != "studio_ai" and c.get("in_playlists") and c.get("epg_enabled") and c.get("status") != "paused"}


def referenced_channels() -> set:
    out = set()
    for v in DB["venues"].values():
        for d in ((v.get("recipe") or {}).get("dayparts") or {}).values():
            out |= {k for k, w in ((d or {}).get("channels") or {}).items() if w}
    return out


def add_to_playlist(cid: str, venue: dict, daypart: str | None, weight) -> dict:
    from . import playlist
    reg = registry(); c = reg.get(cid)
    if not c: raise ChannelError("Channel not found")
    try: w = 20 if weight is None else max(0, min(100, int(weight)))
    except (TypeError, ValueError): raise ChannelError("Weight must be a number from 0 to 100.")
    parts = [daypart] if daypart else list(playlist.DAYPARTS)
    if any(p not in playlist.DAYPARTS for p in parts): raise ChannelError("Daypart must be morning, lunch or evening.")
    lane = venue["recipe"].get("lane", "commercial")
    if w and lane == "pbs_clean" and c["lane"] != "pbs_clean":
        raise ChannelError(f"{venue['profile'].get('name', 'This venue')} uses the PBS clean lane, so the commercial channel {c['name']} cannot be added.")
    if w and c["lane"] == "pbs_clean" and lane != "pbs_clean":
        raise ChannelError(f"{c['name']} is a PBS clean channel and can only go into a PBS clean venue playlist.")
    recipe = json.loads(json.dumps(venue["recipe"]))
    for p in parts:
        ch = recipe["dayparts"].setdefault(p, {"channels": {}})["channels"]
        if w: ch[cid] = w
        else: ch.pop(cid, None)
        if not ch: raise ChannelError("Keep at least one channel on in each part of the day.")
    if w:
        c["in_playlists"] = True
        if c.get("status") == "paused": c["status"] = "active"
        c["epg_enabled"] = True
    venue["recipe"] = playlist.clean_recipe(recipe)
    store.save()
    return venue


def _fetch(url: str, limit=3_000_000) -> bytes:
    from .venue import public_url
    public_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "LoopTV-Studio/2.0 (feed check)"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(limit)


def check_feed(cid: str, fetch=_fetch) -> dict:
    reg = registry(); c = reg.get(cid)
    if not c: raise ChannelError("Channel not found")
    url = (c.get("feed_url") or "").strip()
    if not url:
        if c.get("intake_path") == "vimeo_showcase":
            msg = "This channel still comes through a Vimeo Showcase. Paste its Showcase feed URL to check it, or switch it to a direct MRSS feed."
        elif c.get("intake_path") == "studio":
            msg = "Studio AI channels are made in the Studio, so there is no outside feed to check."
        else:
            msg = "No feed URL is saved for this channel yet. Paste the partner's MRSS feed URL, then check again."
        return {"ok": False, "channel": cid, "state": "missing_url", "message": msg}
    try:
        raw = fetch(url)
        root = ET.fromstring(raw)
    except ET.ParseError:
        res = {"ok": False, "state": "not_xml", "message": "That address answered, but it is not an XML feed. Check that it is the MRSS feed URL."}
    except Exception as e:
        res = {"ok": False, "state": "unreachable", "message": f"The feed could not be read: {str(e)[:160]}"}
    else:
        items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
        media = sum(1 for i in items if i.find("{http://search.yahoo.com/mrss/}content") is not None or i.find("enclosure") is not None)
        res = {"ok": bool(items), "state": "ok" if items else "empty", "items": len(items), "items_with_media": media,
               "message": f"Feed read. {len(items)} item{'s' if len(items) != 1 else ''}, {media} with a video link. Nothing was downloaded or changed." if items
               else "The feed was read but lists no items."}
    res |= {"channel": cid, "checked": store.now()}
    c["last_check"] = {k: res[k] for k in res if k != "channel"}
    store.save()
    return res


def refresh_epg(fetch=_fetch) -> dict:
    try:
        raw = fetch(EPG_PREVIEW_URL)
        text = raw.decode("utf-8", "replace")
        data = json.loads(text[text.find("{"):])["data"]
    except Exception as e:
        return {"ok": False, "message": f"The live loop.tv channel list could not be read right now: {str(e)[:160]}", "snapshot": EPG_INFO}
    ids = set()
    def walk_items(items):
        for it in items or []: ids.add(it.get("content_id"))
    for cat in data.get("categories") or []:
        walk_items(cat.get("items"))
        for sc in cat.get("sub_categories") or []: walk_items(sc.get("items"))
    ids.discard(None)
    known = {c.get("loop_content_id") for c in registry().values() if c.get("loop_content_id")}
    epg = data.get("epg") or {}
    return {"ok": True, "live_channels": len(ids), "known_channels": len(known), "new_on_loop_tv": len(ids - known), "missing_from_loop_tv": len(known - ids),
            "epg_title": epg.get("title"), "epg_updated": epg.get("updated_at"), "checked": store.now(),
            "message": f"loop.tv lists {len(ids)} channels right now; {len(ids - known)} not in this inventory. Nothing was changed."}


def listing(category=None, intake_path=None, q=None, origin=None) -> dict:
    reg = registry()
    rows = list(reg.values())
    if category: rows = [c for c in rows if c.get("category", "").lower() == category.lower()]
    if intake_path: rows = [c for c in rows if c.get("intake_path") == intake_path]
    if origin: rows = [c for c in rows if c.get("source_origin") == origin]
    if q:
        s = q.lower().strip()
        rows = [c for c in rows if s in " ".join([c["name"], c.get("description", ""), c.get("provider", ""), c.get("category", ""), " ".join(c.get("aliases") or [])]).lower()]
    allc = list(reg.values())
    by_cat = {}
    for c in allc: by_cat[c.get("category", "")] = by_cat.get(c.get("category", ""), 0) + 1
    summary = {
        "total": len(allc),
        "live_epg": sum(1 for c in allc if c.get("source_origin") == "loop_live_epg"),
        "studio_ai": sum(1 for c in allc if c.get("source_origin") == "studio_ai"),
        "operator_added": sum(1 for c in allc if c.get("source_origin") == "operator"),
        "mrss_connected": sum(1 for c in allc if c.get("intake_path") == "mrss" and c.get("feed_url")),
        "mrss": sum(1 for c in allc if c.get("intake_path") == "mrss"),
        "vimeo_legacy": sum(1 for c in allc if c.get("intake_path") == "vimeo_showcase"),
        "pbs_clean": sum(1 for c in allc if c.get("lane") == "pbs_clean"),
        "enabled_for_playlists": sum(1 for c in allc if c.get("in_playlists") and c.get("source_origin") != "studio_ai"),
        "by_category": by_cat,
    }
    return {"channels": rows, "summary": summary, "partner_sources": [p | {"path_label": INTAKE_PATHS[p["path"]]} for p in PARTNER_SOURCES],
            "redesign_note": REDESIGN_NOTE, "epg": EPG_INFO, "categories": CATEGORIES, "intake_paths": INTAKE_PATHS,
            "poll_note": "Content Hub checks partner feeds every hour according to one walkthrough and every four hours according to another. Confirm the interval with the player engineers."}
