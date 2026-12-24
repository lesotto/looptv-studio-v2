"""Playlists are recipes, not video copies. compile_manifest() turns a venue recipe into the exact play order:
shared channels by weight, the venue's own shows, its 30-second promos and optional network ads.

Hard rules, enforced here for every channel:
  * venue A never plays venue B's assets        * expired assets drop out
  * inserts go only next to clips marked allow_interleave
  * pbs_clean recipes play pbs_clean assets only and never carry an insert
"""
import random
from datetime import datetime, timedelta
from .catalog import CHANNELS
from . import convert
from .store import DB

DAYPARTS = {"morning": [6, 11], "lunch": [11, 16], "evening": [16, 24]}
READY_SECONDS = 3600
EXTRA = {"partner": "Partner clips", "music": "Music videos", "live": "Live blocks"}
def _managed(k):
    from . import channels
    return channels.registry().get(k)
def channel_name(k):
    if k in CHANNELS: return CHANNELS[k]["name"]
    if k in EXTRA: return EXTRA[k]
    m = _managed(k)
    return m["name"] if m else k.replace("_", " ").replace("-", " ").title()


def default_recipe():
    return {"lane": "commercial", "promo_every_minutes": 5, "promo_every_clips": 3, "network_ads": False, "network_ad_every_promos": 2,
            "dayparts": {"morning": {"channels": {"skyloop": 50, "brainfreeze": 50}},
                         "lunch": {"channels": {"brainfreeze": 40, "loopytown": 40, "skyloop": 20}},
                         "evening": {"channels": {"airtime": 40, "synthstage": 30, "loopytown": 30}}}}


def clean_recipe(r: dict) -> dict:
    """Clamp anything an agent or a person sends into a recipe that is always playable."""
    base = default_recipe(); known = set(all_channels())
    out = base | {k: r[k] for k in ("network_ads",) if isinstance(r.get(k), bool)}
    out["lane"] = "pbs_clean" if r.get("lane") == "pbs_clean" else "commercial"
    for k, lo, hi in (("promo_every_minutes", 2, 30), ("promo_every_clips", 1, 20), ("network_ad_every_promos", 1, 6)):
        try: out[k] = max(lo, min(hi, int(r.get(k, base[k]))))
        except (TypeError, ValueError): pass
    for d in DAYPARTS:
        ch = ((r.get("dayparts") or {}).get(d) or {}).get("channels") or {}
        ok = {}
        for c, w in ch.items():
            try: w = max(0, min(100, int(w)))
            except (TypeError, ValueError): continue
            if c in known and w: ok[c] = w
        if ok: out["dayparts"][d] = {"channels": ok}
    if out["lane"] == "pbs_clean": out["network_ads"] = False
    return out


def alive(a, today=None):
    today = today or datetime.now().date().isoformat()
    return a["status"] == "approved" and a["rights_cleared"] and not (a.get("expires") and a["expires"][:10] < today)


def all_channels():
    ks = list(CHANNELS) + list(EXTRA)
    for a in DB["assets"].values():
        if a["slot_type"] == "content" and not a.get("venue_id") and a["channel"] not in ks: ks.append(a["channel"])
    from . import channels
    for k in list(channels.playlist_channels()) + sorted(channels.referenced_channels()):
        if k not in ks: ks.append(k)
    return ks


def channel_status():
    out = {}
    for k in all_channels():
        s = [a for a in DB["assets"].values() if a["channel"] == k and a["slot_type"] == "content" and not a.get("venue_id")]
        good = [a for a in s if alive(a)]; sec = sum(a["duration"] for a in good)
        ready = sec >= READY_SECONDS and all(a["rights_cleared"] for a in s)
        m = _managed(k) if k not in CHANNELS and k not in EXTRA else None
        out[k] = {"id": k, "name": channel_name(k), "clips": len(good), "category": (m or {}).get("category"), "lane": (m or {}).get("lane"), "drafts": len(s) - len(good), "seconds": round(sec), "ready": ready,
                  "live": ready and bool(DB["channels"].get(k, {}).get("live")), "needs_seconds": max(0, round(READY_SECONDS - sec))}
    return out


def compile_manifest(venue: dict, daypart: str, minutes=30, network_only=False):
    r, vid, notes = venue["recipe"], venue["id"], []
    assets = [a for a in DB["assets"].values() if alive(a) and a["lane"] == r["lane"] and a.get("venue_id") in (None, vid)]
    st = channel_status()
    pools, empty = {}, []
    for c, w in r["dayparts"][daypart]["channels"].items():
        p = [a for a in assets if a["slot_type"] == "content" and a["channel"] == c and not a.get("venue_id")
             and (not network_only or st[c]["live"])]
        if p: pools[c] = {"w": w, "items": p, "i": 0, "played": 0.0}
        else: empty.append(channel_name(c))
    own = [a for a in assets if a["slot_type"] == "content" and a.get("venue_id") == vid]
    if own: pools["_own"] = {"w": max(10, sum(p["w"] for p in pools.values()) * .15), "items": own, "i": 0, "played": 0.0}
    if sum(len(p["items"]) for p in pools.values()) < 6:  # thin library: borrow from every other channel before repeating
        extra = [a for a in assets if a["slot_type"] == "content" and not a.get("venue_id") and a["channel"] not in pools and (not network_only or st[a["channel"]]["live"])]
        if extra: pools["_more"] = {"w": max(10, sum(p["w"] for p in pools.values()) * .25), "items": extra, "i": 0, "played": 0.0}; notes.append("These channels have few clips so far, so the playlist borrows from the others to avoid repeats.")
    if empty: notes.append("No approved clips yet in " + ", ".join(empty) + ", so the other channels fill that time.")
    promos = [a for a in assets if a["slot_type"] == "venue_promo" and a.get("venue_id") == vid and (not a["dayparts"] or daypart in a["dayparts"])]
    ads = [a for a in assets if a["slot_type"] == "network_ad"] if r["network_ads"] else []
    if r["lane"] == "pbs_clean":
        promos, ads = [], []; notes.append("PBS clean lane: no ads, offers or venue QR codes are inserted.")
    items, t, since, clips, pi, ai, breaks = [], 0.0, 0.0, 0, 0, 0, 0
    if not pools: return {"venue_id": vid, "daypart": daypart, "items": [], "notes": notes + ["Nothing approved to play yet."], "seconds": 0}
    start = datetime.now().replace(hour=DAYPARTS[daypart][0], minute=0, second=0, microsecond=0)
    tot = sum(p["w"] for p in pools.values())
    def add(a, slot):
        nonlocal t
        items.append({"guid": a["guid"], "slot_type": slot, "title": a["title"], "channel": a["channel"], "duration": a["duration"],
                      "at": (start + timedelta(seconds=t)).isoformat(timespec="seconds"), "offset": round(t, 1), "media_key": a["media_key"],
                      "thumb_key": a["thumb_key"], "qr_target": a.get("qr_target"), "qr_scan_url": convert.qr_scan_url(a["guid"], a.get("qr_target"), a.get("scan_id")), "venue_id": a.get("venue_id")})
        t += a["duration"]
    last = prev = None
    while t < minutes * 60 and len(items) < 600:
        # the channel furthest behind its share plays next
        nxt = lambda k: pools[k]["items"][pools[k]["i"] % len(pools[k]["items"])]["guid"]
        c = min(pools, key=lambda k: (nxt(k) == prev, pools[k]["played"] / (pools[k]["w"] / tot), k == last))
        p = pools[c]; a = p["items"][p["i"] % len(p["items"])]; p["i"] += 1; p["played"] += a["duration"]
        add(a, "content"); last, prev = c, a["guid"]; since += a["duration"]; clips += 1
        if a["allow_interleave"] and (since >= r["promo_every_minutes"] * 60 or clips >= r["promo_every_clips"]) and (promos or ads):
            if promos: add(promos[pi % len(promos)], "venue_promo"); pi += 1
            breaks += 1
            if ads and (not promos or breaks % r["network_ad_every_promos"] == 0): add(ads[ai % len(ads)], "network_ad"); ai += 1
            since = clips = 0
    share = {}
    for i in items: share[i["slot_type"]] = share.get(i["slot_type"], 0) + i["duration"]
    return {"version": 1, "venue_id": vid, "venue": venue["profile"].get("name"), "daypart": daypart, "hours": DAYPARTS[daypart], "lane": r["lane"],
            "seconds": round(t, 1), "share_seconds": {k: round(v) for k, v in share.items()}, "notes": notes, "items": items}


def verify_manifest(m: dict, venue: dict) -> list[str]:
    """Independent check, run on every manifest before it is shown or sent."""
    bad = []
    for i, it in enumerate(m["items"]):
        a = DB["assets"].get(it["guid"])
        if not a or not alive(a): bad.append(f"{it['title']} is not cleared to play."); continue
        if a.get("venue_id") not in (None, venue["id"]): bad.append(f"{it['title']} belongs to another venue.")
        if it["slot_type"] != "content":
            if m["lane"] == "pbs_clean": bad.append("An insert reached the PBS clean lane.")
            j = i - 1
            while j >= 0 and m["items"][j]["slot_type"] != "content": j -= 1
            if j < 0 or not DB["assets"][m["items"][j]["guid"]]["allow_interleave"]: bad.append(f"{it['title']} was placed after a clip that does not allow inserts.")
    return sorted(set(bad))


def simulate_day(venue, log):
    """Clearly marked demo data: 6am to midnight on one screen, scans drawn at an ASSUMED 0-3 per promo hour."""
    rnd = random.Random(venue["id"])
    for d, (a, b) in DAYPARTS.items():
        m = compile_manifest(venue, d, (b - a) * 60)
        for it in m["items"]:
            log(venue_id=venue["id"], box_id="sim-box-1", asset=it["guid"], title=it["title"], slot_type=it["slot_type"], kind="play", daypart=d, ts=it["at"], simulated=True)
            if it["slot_type"] == "venue_promo" and rnd.random() < .08:
                log(venue_id=venue["id"], box_id="sim-box-1", asset=it["guid"], title=it["title"], slot_type=it["slot_type"], kind="scan", daypart=d, ts=it["at"], simulated=True)
