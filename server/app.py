"""LoopTV Studio API. Run: python app.py  (port 8000)"""
import asyncio, base64, hmac, json, os, shutil, tempfile, time
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from studio import pipeline
from studio.catalog import CHANNELS, CHARACTERS, LIMITS, PREVIEW_STACK, VIDEO_MODELS, OTHER_PRICES
from studio import media, llm, convert, ingest, playlist, providers, store, venue, channels, storage, xml_loader, workflows, dropzone
from studio.store import DB, LIB


async def rescan_loop():
    """Optional: re-read venue websites every RESCAN_HOURS and draft promos for anything new. Off by default."""
    h = float(os.environ.get("RESCAN_HOURS", 0))
    while h:
        await asyncio.sleep(h * 3600)
        for v in list(DB["venues"].values()):
            if v["status"] == "live" and v["profile"].get("website") and not v.get("sample"): await venue.rescan(v)


@asynccontextmanager
async def lifespan(app):
    pipeline.load_runs()
    channels.registry()
    for v in DB["venues"].values():
        if (v.get("job") or {}).get("status") == "running":
            v["job"].update(status="failed", error="The server restarted. Try again.")
            if v["status"] == "building": v["status"] = "ready_to_build"
    for r in list(pipeline.RUNS.values()):  # finish conversions a restart interrupted
        if r["status"] == "approved" and not r.get("asset_guid"): convert_run(r)
    tasks = [asyncio.create_task(pipeline.worker()), asyncio.create_task(rescan_loop())]
    yield
    for t in tasks: t.cancel()

app = FastAPI(title="LoopTV Studio", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/media", StaticFiles(directory=str(pipeline.RUNS_DIR)), name="media")
app.mount("/characters", StaticFiles(directory=str(pipeline.CHAR_DIR)), name="characters")
app.mount("/library", StaticFiles(directory=str(LIB)), name="library")


class RunIn(BaseModel):
    prompt: str
    channel: str | None = None
    engine: str | None = None
    track_id: str | None = None

class AutoIn(BaseModel):
    count: int = 3
    run: bool = True
    engine: str | None = None


def summary(r):
    return {k: r.get(k) for k in ("id", "prompt", "status", "created", "source", "engine", "venue_id", "asset_guid", "slate_id", "current_stage",
                                   "thumbnail", "approved", "error")} | {
        "title": (r.get("brief") or {}).get("title"),
        "channel": (r.get("brief") or {}).get("channel_id") or r.get("channel_hint")}


def engines():
    return [{"id": k, "name": n, "missing": media.missing(k)} for k, n in media.ENGINES.items() if k != "mock" or media.PROFILE == "mock"]

def need_engine(name, channel=None):
    name = name or media.PROFILE
    if name not in media.ENGINES: raise HTTPException(400, "Unknown render engine")
    miss = media.missing(name, channel)
    if miss: raise HTTPException(409, f"{media.ENGINES[name]} is not ready yet. " + " | ".join(miss))
    return name


@app.get("/api/catalog")
def catalog():
    return {"channels": CHANNELS, "characters": CHARACTERS, "limits": LIMITS, "preview_stack": PREVIEW_STACK,
            "video_models": VIDEO_MODELS, "other_prices": OTHER_PRICES, "stages": pipeline.STAGES,
            "stage_labels": pipeline.STAGE_LABELS, "profiles": {"llm": llm.PROFILE, "media": media.PROFILE}, "engines": engines(),
            "tracks": list(DB["tracks"].values()), "venues": [{"id": v["id"], "name": v["profile"]["name"], "sample": v["sample"], "status": v["status"], "edit_protected": bool(v.get("edit_lock"))} for v in DB["venues"].values()]}


@app.post("/api/runs")
def create_run(body: RunIn):
    p = body.prompt.strip()
    if not p:
        raise HTTPException(400, "Prompt is empty")
    if len(p) > 600:
        raise HTTPException(400, "Prompt is too long (600 characters max)")
    if len(pipeline.QUEUE) >= 6:
        raise HTTPException(429, "The render queue is full. Try again after the current runs finish.")
    ch = body.channel if body.channel in CHANNELS else None
    eng = need_engine(body.engine, ch)
    if body.track_id and body.track_id not in DB["tracks"]: raise HTTPException(400, "That song is not in the library")
    r = pipeline.enqueue(p, ch, engine=eng, track_id=body.track_id)
    return summary(r) | {"queue_position": len(pipeline.QUEUE)}


@app.get("/api/runs")
def list_runs():
    runs = sorted(pipeline.RUNS.values(), key=lambda r: r["created"], reverse=True)[:30]
    return {"runs": [summary(r) for r in runs], "queue": list(pipeline.QUEUE),
            "busy": pipeline.RUN_LOCK.locked(), "slates": list(pipeline.SLATES.values())[-5:]}


@app.get("/api/runs/{rid}")
def get_run(rid: str):
    r = pipeline.RUNS.get(rid)
    if not r:
        raise HTTPException(404, "Run not found")
    pos = pipeline.QUEUE.index(rid) + 1 if rid in pipeline.QUEUE else 0
    return r | {"queue_position": pos}


def convert_run(r):
    rid = r["id"]
    run = pipeline.Run(r)
    run.log("publisher", "Approved. Converting once for every screen.")
    async def go(j):
        d = pipeline.RUNS_DIR / rid
        art = d / "thumbnail.jpg"
        a = await ingest._one(j, d / "final.mp4", pipeline.asset_meta(r), artwork=art if art.exists() else None)
        r["asset_guid"] = a["guid"]
        run.log("publisher", "In the library" + (" for this venue only" if r.get("venue_id") else " and available to every venue playlist"), {"guid": a["guid"]}, kind="output")
    return ingest.start("Convert once", go)


@app.post("/api/runs/{rid}/approve")
async def approve(rid: str):
    r = pipeline.RUNS.get(rid)
    if not r:
        raise HTTPException(404, "Run not found")
    if r["status"] != "awaiting_approval":
        raise HTTPException(400, "Only finished runs can be approved")
    r["approved"] = True; r["status"] = "approved"
    return summary(r) | {"job": convert_run(r)}


@app.post("/api/autopilot")
async def autopilot(body: AutoIn):
    if len(pipeline.QUEUE) >= 3:
        raise HTTPException(429, "A slate is already in the queue.")
    try:
        if body.run: need_engine(body.engine)
        return await pipeline.plan_slate(body.count, body.run, body.engine)
    except HTTPException:
        raise
    except llm.LLMNotConfigured as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(500, f"Programming Director failed: {e}")


# ================================================================== venue window
class VenueIn(BaseModel):
    name: str
    website: str = ""

class TextIn(BaseModel):
    text: str
    engine: str | None = None

class PatchIn(BaseModel):
    recipe: dict | None = None
    profile: dict | None = None

class EngineIn(BaseModel):
    engine: str | None = None

class LockIn(BaseModel):
    passcode: str | None = None
    current_passcode: str | None = None


def V(vid):
    v = DB["venues"].get(vid)
    if not v: raise HTTPException(404, "Venue not found")
    return v

def idle(v):
    if (v.get("job") or {}).get("status") == "running": raise HTTPException(409, "Your last request is still being made. It will be done shortly.")

def bg(coro):
    t = asyncio.create_task(coro); TASKS.add(t); t.add_done_callback(TASKS.discard)
TASKS = set()

def require_venue_edit(v, req: Request, token: str | None = None):
    if not v.get("edit_lock"):
        return
    cand = token if token is not None else req.headers.get("x-venue-token")
    if not venue.verify_edit_lock(v, cand):
        raise HTTPException(401, "This venue is edit-protected. Enter the venue passcode to make changes.")

def venue_view(v):
    mine = sorted((a for a in DB["assets"].values() if a.get("venue_id") == v["id"] and a["status"] != "stopped"), key=lambda a: a["published"], reverse=True)
    shows = [summary(r) | {"final": r.get("final")} for r in (pipeline.RUNS.get(x) for x in v.get("shows", [])) if r and not r.get("asset_guid")]
    return {k: x for k, x in v.items() if k not in ("site_hash", "edit_lock")} | {"edit_protected": bool(v.get("edit_lock")), "assets": mine, "shows": shows, "channels": playlist.channel_status()}


@app.post("/api/venues")
async def create_venue(body: VenueIn):
    n = body.name.strip()
    if not 2 <= len(n) <= 80: raise HTTPException(400, "Add your venue's name")
    if body.website.strip():
        try: await asyncio.to_thread(venue.public_url, body.website)
        except ValueError as e: raise HTTPException(400, str(e))
    if len(DB["venues"]) >= 500: raise HTTPException(429, "Venue limit reached on this server")
    try:
        return venue_view(await venue.new_venue(n, body.website.strip()))
    except llm.LLMNotConfigured as e:
        raise HTTPException(503, str(e))

@app.get("/api/venues/{vid}")
def get_venue(vid: str): return venue_view(V(vid))

@app.post("/api/venues/{vid}/lock")
def lock_venue(vid: str, body: LockIn, req: Request):
    v = V(vid)
    if v.get("edit_lock"):
        require_venue_edit(v, req, body.current_passcode if body.current_passcode is not None else req.headers.get("x-venue-token"))
    try:
        venue.set_edit_lock(v, body.passcode)
    except ValueError as e:
        raise HTTPException(400, str(e))
    store.save()
    return venue_view(v)

@app.post("/api/venues/{vid}/answer")
async def answer(vid: str, body: TextIn, req: Request):
    v = V(vid); require_venue_edit(v, req)
    if v["status"] != "asking" or not body.text.strip(): raise HTTPException(400, "There is no open question")
    try:
        await venue.answer(v, body.text.strip()); return venue_view(v)
    except llm.LLMNotConfigured as e:
        raise HTTPException(503, str(e))

@app.post("/api/venues/{vid}/skip")
async def skip(vid: str, req: Request):
    v = V(vid); require_venue_edit(v, req); v["question"], v["status"] = None, "ready_to_build"; store.save(); return venue_view(v)

@app.post("/api/venues/{vid}/build")
async def build(vid: str, body: EngineIn, req: Request):
    v = V(vid); require_venue_edit(v, req); idle(v); eng = need_engine(body.engine); bg(venue.build(v, eng)); await asyncio.sleep(0.05); return venue_view(v)

@app.post("/api/venues/{vid}/ask")
async def ask(vid: str, body: TextIn, req: Request):
    v = V(vid); require_venue_edit(v, req); idle(v)
    if not body.text.strip(): raise HTTPException(400, "Type what you want on your screens")
    if len(pipeline.QUEUE) >= 6: raise HTTPException(429, "The studio queue is full. Try again shortly.")
    eng = need_engine(body.engine); bg(venue.ask(v, body.text.strip(), eng, pipeline.enqueue)); await asyncio.sleep(0.05); return venue_view(v)

@app.post("/api/venues/{vid}/rescan")
async def rescan(vid: str, req: Request):
    v = V(vid); require_venue_edit(v, req); idle(v)
    if not v["profile"].get("website"): raise HTTPException(400, "Add a website first")
    bg(venue.rescan(v)); await asyncio.sleep(0.05); return venue_view(v)

@app.patch("/api/venues/{vid}")
def patch_venue(vid: str, body: PatchIn, req: Request):
    v = V(vid); require_venue_edit(v, req)
    if body.recipe is not None: v["recipe"] = playlist.clean_recipe(v["recipe"] | body.recipe)
    if body.profile is not None: v["profile"] = venue.merge_profile(v["profile"], body.profile)
    venue.write_bundle(v); store.save(); return venue_view(v)

@app.post("/api/venues/{vid}/photo")
async def photo(vid: str, req: Request, file: UploadFile = File(...)):
    v = V(vid); require_venue_edit(v, req); b = await file.read(15_000_001)
    if len(b) > 15_000_000: raise HTTPException(400, "Use a photo under 15 MB")
    from PIL import Image, ImageOps
    import io
    try: im = ImageOps.exif_transpose(Image.open(io.BytesIO(b))).convert("RGB")
    except Exception: raise HTTPException(400, "That file is not a photo. Use a JPG or PNG.")
    if im.width < 800: raise HTTPException(400, "That photo is too small for a TV. Use one at least 800 pixels wide.")
    im.thumbnail((3000, 3000)); d = LIB / "venues" / vid / "photos"; d.mkdir(parents=True, exist_ok=True)
    k = f"venues/{vid}/photos/{int(time.time()*1000)}.jpg"; im.save(LIB / k, quality=92); v["photos"].append(k); store.save(); return venue_view(v)


# ================================================================== library
@app.get("/api/library")
def library():
    return {"assets": sorted(DB["assets"].values(), key=lambda a: a["published"], reverse=True), "channels": playlist.channel_status(),
            "tracks": list(DB["tracks"].values()), "jobs": [ingest.public(j) for j in list(ingest.JOBS.values())[-6:]][::-1], "r2_missing": convert.r2_missing(),
            "music_ready": providers.readiness()["cloud"][-1]["ready"]}

@app.post("/api/assets/{guid}/{action}")
def asset_action(guid: str, action: str, req: Request):
    a = DB["assets"].get(guid)
    if not a: raise HTTPException(404, "Clip not found")
    if a.get("venue_id") and a["venue_id"] in DB["venues"]:
        require_venue_edit(DB["venues"][a["venue_id"]], req)
    if action == "approve":
        p = convert.feed_problems(a)
        if p: raise HTTPException(400, " ".join(p))
        a["status"] = "approved"
    elif action == "stop": a["status"] = "stopped"
    else: raise HTTPException(404, "Unknown action")
    store.save()
    for v in DB["venues"].values():
        if v["status"] == "live": venue.write_bundle(v)
    return a

@app.post("/api/channels/{cid}/live")
def channel_live(cid: str, on: bool = True):
    s = playlist.channel_status().get(cid)
    if not s: raise HTTPException(404, "Channel not found")
    if on and not s["ready"]: raise HTTPException(409, f"{s['name']} needs {s['needs_seconds']/60:.0f} more minutes of approved, rights-cleared clips before it can go live.")
    DB["channels"][cid] = {"live": on, "at": store.now()}; store.save(); return playlist.channel_status()[cid]

class DryRunIn(BaseModel):
    title: str = ""
    description: str = ""
    rights_holder: str = ""
    rights_cleared: bool = True
    channel: str = "partner"
    lane: str = "commercial"
    allow_interleave: bool = False
    full_episode: bool = False
    venue_id: str | None = None
    qr_target: str | None = None
    expires: str | None = None
    duration: float = 60.0
    height: int = 1080
    has_video: bool = True

@app.post("/api/library/dry-run")
def library_dry_run(body: DryRunIn):
    meta = body.model_dump(exclude={"duration", "height", "has_video"})
    info = {"has_video": body.has_video, "duration": body.duration, "height": body.height}
    problems = convert.preflight(info, meta)
    return {"ok": not problems, "problems": problems, "max_seconds": convert.max_seconds_for(meta), "target_spec": convert.TARGET_SPEC}

@app.post("/api/ingest/partner")
async def ingest_partner(req: Request, title: str = Form(...), description: str = Form(""), partner: str = Form(...), expires: str = Form(""), channel: str = Form("partner"), lane: str = Form("commercial"),
                         interleave: bool = Form(False), full_episode: bool = Form(False), rights: bool = Form(False), url: str = Form(""), seconds: int = Form(60), blocks: int = Form(1),
                         operator: str = Form(""), file: UploadFile | None = File(None), artwork: UploadFile | None = File(None)):
    actor = operator.strip() or req.headers.get("x-operator") or partner[:80]
    ch_target = channel if (channel in playlist.all_channels() or channel in channels.registry()) else "partner"
    meta = {"title": title[:120], "description": description[:400] or title, "rights_holder": partner[:80], "expires": expires or None, "channel": ch_target, "lane": lane, "uploaded_by": actor,
            "allow_interleave": interleave, "full_episode": full_episode, "rights_cleared": rights, "rights_note": f"Confirmed at upload by {partner[:80]}", "source": "partner"}
    pre = convert.preflight({"has_video": True, "duration": 60, "height": 1080}, meta)
    if pre: raise HTTPException(400, " ".join(pre))
    if url.strip():
        u = url.strip()
        try: u = await asyncio.to_thread(venue.public_url, u)
        except ValueError as e: raise HTTPException(400, str(e).replace("website", "link"))
        workflows.log_audit(actor, "partner_url_ingest", ch_target, f"Queued URL/feed ingest for {title[:80]} into {ch_target}", {"url": u[:200]})
        if u.split("?")[0].lower().endswith((".xml", ".rss", "/feed", "/mrss")): return ingest.from_feed(u, meta)
        return ingest.from_url(u, meta, seconds, blocks)
    if not file or not file.filename: raise HTTPException(400, "Choose a video file or paste a link")
    tmp = Path(tempfile.mkdtemp(prefix="drop_")); src = await spool(file, tmp / "in.bin"); art = await spool(artwork, tmp / "art.bin") if artwork and artwork.filename else None
    async def go(j):
        try: ingest.step(j, "Checking the clip"); await ingest._one(j, src, meta, artwork=art)
        finally: shutil.rmtree(tmp, ignore_errors=True)
    workflows.log_audit(actor, "partner_upload", ch_target, f"Uploaded clip \"{title[:80]}\" for {ch_target} ({lane})", {"partner": partner[:80], "lane": lane, "full_episode": full_episode})
    return ingest.start(f"Partner clip: {title}", go)

async def spool(f, dest):
    n = 0
    with open(dest, "wb") as o:
        while b := await f.read(1 << 20):
            n += len(b)
            if n > ingest.MAX_BYTES: raise HTTPException(413, "That file is over 600 MB. Send a smaller MP4.")
            o.write(b)
    return dest

@app.post("/api/tracks")
async def tracks(title: str = Form(...), artist: str = Form(...), proof: str = Form(...), origin: str = Form("suno"), file: UploadFile = File(...)):
    with tempfile.TemporaryDirectory() as t:
        src = await spool(file, Path(t, "song"))
        try: return await asyncio.to_thread(ingest.add_track, src, title.strip(), artist.strip(), proof, origin)
        except convert.Rejected as e: raise HTTPException(400, str(e))

class ComposeIn(BaseModel):
    prompt: str
    title: str
    seconds: int = 60

@app.post("/api/tracks/compose")
async def compose(body: ComposeIn):
    if not providers.readiness()["cloud"][-1]["ready"]: raise HTTPException(409, "Composing needs ELEVENLABS_API_KEY and a confirmed license that covers TV. You can upload a Suno or licensed song now.")
    b = await providers.eleven_music(body.prompt, body.seconds)
    with tempfile.TemporaryDirectory() as t:
        p = Path(t, "s.mp3"); p.write_bytes(b); return await asyncio.to_thread(ingest.add_track, p, body.title, "Loop TV Originals", "ElevenLabs Enterprise license, confirmed in settings", "elevenlabs")

class MusicIn(BaseModel):
    track_id: str
    channel: str | None = None
    venue_id: str | None = None
    qr: str | None = None

@app.post("/api/music-video")
async def music_video(body: MusicIn):
    t = DB["tracks"].get(body.track_id)
    if not t: raise HTTPException(404, "Song not found")
    if body.venue_id: V(body.venue_id)
    if body.qr and not body.qr.startswith(("http://", "https://")): raise HTTPException(400, "The scan link must be a web address")
    return ingest.music_video(t, body.channel, body.venue_id, body.qr)

@app.get("/api/jobs/{jid}")
def job(jid: str):
    if jid not in ingest.JOBS: raise HTTPException(404, "Job not found")
    return ingest.public(ingest.JOBS[jid])


# ================================================================== playlists, feeds, proof of play
@app.get("/api/venues/{vid}/manifest")
def manifest(vid: str, daypart: str = "lunch", minutes: int = 30, network: bool = False):
    v = V(vid)
    if daypart not in playlist.DAYPARTS: raise HTTPException(400, "Daypart must be morning, lunch or evening")
    m = playlist.compile_manifest(v, daypart, max(5, min(minutes, 720)), network); return m | {"problems": playlist.verify_manifest(m, v)}

def base(req: Request): return os.environ.get("R2_PUBLIC_BASE_URL", "").rstrip("/") or str(req.base_url).rstrip("/") + "/library"

def venue_xml(v, m, b):
    items = [DB["assets"][i["guid"]] | {"guid": f"{i['guid']}-{n:04d}", "slot_type": i["slot_type"]} for n, i in enumerate(m["items"])]
    return convert.build_feed(items, f"{v['profile']['name']} {m['daypart']}", b)

@app.get("/feeds/venue/{vid}.xml")
def venue_feed(vid: str, req: Request, daypart: str = "lunch", minutes: int = 60):
    """The play order as MRSS. Repeats get a sequence suffix so players keep every slot."""
    v = V(vid); m = playlist.compile_manifest(v, daypart if daypart in playlist.DAYPARTS else "lunch", max(5, min(minutes, 720)))
    if playlist.verify_manifest(m, v): raise HTTPException(409, "This playlist did not pass its checks")
    return Response(venue_xml(v, m, base(req)), media_type="application/rss+xml")

@app.get("/feeds/channel/{cid}.xml")
def channel_feed(cid: str, req: Request):
    items = [a for a in DB["assets"].values() if a["channel"] == cid and a["slot_type"] == "content" and not a.get("venue_id") and playlist.alive(a)]
    return Response(convert.build_feed(items, playlist.channel_name(cid), base(req)), media_type="application/rss+xml")

class EventIn(BaseModel):
    venue_id: str
    asset: str
    slot_type: str
    kind: str = "play"
    box_id: str = "preview"
    daypart: str | None = None

@app.post("/api/events")
def event(e: EventIn):
    v = V(e.venue_id); a = DB["assets"].get(e.asset)
    if not a or a.get("venue_id") not in (None, v["id"]) or e.kind not in ("play", "scan") or e.slot_type not in ("content", "venue_promo", "network_ad"): raise HTTPException(400, "Unknown event")
    store.log_event(**e.model_dump(), title=a["title"]); return {"ok": True}

@app.get("/q/{guid}")
def scan(guid: str):
    a = DB["assets"].get(guid) or next((x for x in DB["assets"].values() if x.get("scan_id") == guid), None)
    if not a or not a.get("qr_target"): raise HTTPException(404)
    store.log_event(venue_id=a.get("venue_id"), box_id="phone", asset=a["guid"], title=a["title"], slot_type=a["slot_type"], kind="scan", daypart=None); return RedirectResponse(a["qr_target"], 302)

@app.get("/api/analytics/scans")
def analytics_scans():
    out = {"public_base_url": convert.public_base_url() or None, "scan_tracking_enabled": bool(convert.public_base_url())}
    for sim in (False, True):
        ev = [e for e in store.EVENTS if e.get("simulated") == sim]
        rows = {}
        for e in ev:
            r = rows.setdefault(e["asset"], {"asset": e["asset"], "venue_id": e.get("venue_id"), "title": e["title"], "slot_type": e["slot_type"], "plays": 0, "scans": 0})
            if e["kind"] == "play": r["plays"] += 1
            elif e["kind"] == "scan": r["scans"] += 1
        out["simulated" if sim else "real"] = {
            "plays": sum(e["kind"] == "play" for e in ev),
            "scans": sum(e["kind"] == "scan" for e in ev),
            "rows": sorted(rows.values(), key=lambda r: (-r["scans"], -r["plays"]))[:50],
        }
    return out

@app.get("/api/venues/{vid}/report")
def report(vid: str):
    V(vid); out = {}
    for sim in (False, True):
        ev = [e for e in store.EVENTS if e["venue_id"] == vid and e["simulated"] == sim]; rows = {}
        for e in ev:
            r = rows.setdefault(e["asset"], {"title": e["title"], "slot_type": e["slot_type"], "play": 0, "scan": 0}); r[e["kind"]] += 1
        out["simulated" if sim else "real"] = {"plays": sum(e["kind"] == "play" for e in ev), "scans": sum(e["kind"] == "scan" for e in ev), "rows": sorted(rows.values(), key=lambda r: (r["slot_type"] == "content", -r["play"]))[:20]}
    return out

@app.post("/api/venues/{vid}/simulate")
def simulate(vid: str):
    v = V(vid); store.clear_simulated(vid); evs = []
    playlist.simulate_day(v, lambda **e: evs.append(e))
    with store._ev.open("a") as f: f.write("".join(json.dumps(e) + "\n" for e in evs))
    store.EVENTS.extend(evs); return report(vid)


# ================================================================== going live
def publish_plan(vid=None):
    """Exactly what would be uploaded. Only approved items, only live channels, plus venue folders."""
    st = playlist.channel_status(); files = []; feeds = {}
    for a in DB["assets"].values():
        if not playlist.alive(a) or a.get("sample"): continue
        if a.get("venue_id"):
            if (vid and a["venue_id"] != vid) or DB["venues"].get(a["venue_id"], {}).get("sample"): continue
        elif a["slot_type"] == "content":
            if not st[a["channel"]]["live"]: continue
            feeds.setdefault(a["channel"], []).append(a)
        files += [(LIB / a["media_key"], a["media_key"], "video/mp4"), (LIB / a["thumb_key"], a["thumb_key"], "image/jpeg")]
    b = os.environ.get("R2_PUBLIC_BASE_URL", "https://media.example.com").rstrip("/")
    for c, items in feeds.items(): files.append((convert.build_feed(items, playlist.channel_name(c), b), f"public/feeds/{c}.xml", "application/rss+xml"))
    for v in DB["venues"].values():
        if v["sample"] or v["status"] != "live" or (vid and v["id"] != vid): continue
        for dp in playlist.DAYPARTS:
            m = playlist.compile_manifest(v, dp, 60, network_only=True)
            if m["items"] and not playlist.verify_manifest(m, v): files += [(json.dumps(m).encode(), f"venues/{v['id']}/manifest-{dp}.json", "application/json"), (venue_xml(v, m, b), f"venues/{v['id']}/{dp}.xml", "application/rss+xml")]
        d = LIB / "venues" / v["id"]
        for n, ct in (("agentready_profile.json", "application/json"), ("llms.txt", "text/plain"), ("recipe.json", "application/json")):
            if (d / n).exists(): files.append(((d / n).read_bytes(), f"venues/{v['id']}/{n}", ct))
    return files

@app.post("/api/publish")
async def publish(dry_run: bool = True):
    files = publish_plan(); miss = convert.r2_missing(); st = playlist.channel_status()
    out = {"files": [{"key": k, "bytes": len(s) if isinstance(s, bytes) else s.stat().st_size} for s, k, _ in files], "missing": miss, "dry_run": dry_run or bool(miss),
           "channels_live": [s["name"] for s in st.values() if s["live"]]}
    if not dry_run and miss: raise HTTPException(409, "Nothing was sent. Cloudflare R2 needs: " + ", ".join(miss))
    if not dry_run: out["uploaded"] = await asyncio.to_thread(convert.push_r2, files)
    return out

@app.get("/api/readiness")
def ready():
    ch = playlist.channel_status()
    pub_base = convert.public_base_url()
    venues_list = list(DB["venues"].values())
    protected = sum(1 for v in venues_list if v.get("edit_lock"))
    llm_miss = llm.missing()
    return providers.readiness() | {
        "default_engine": media.PROFILE,
        "llm": llm.PROFILE,
        "llm_ready": not bool(llm_miss),
        "llm_missing": llm_miss,
        "worker_token_set": bool(os.environ.get("WORKER_TOKEN")),
        "target_spec": convert.TARGET_SPEC,
        "pbs_neta_spec": convert.PBS_NETA_SPEC,
        "channels": ch,
        "channel_readiness": {
            "min_seconds": playlist.READY_SECONDS,
            "ready_channels": sum(1 for c in ch.values() if c["ready"]),
            "total_channels": len(ch),
        },
        "scan_tracking": {
            "enabled": bool(pub_base),
            "public_base_url": pub_base or None,
            "note": f"QR codes route through {pub_base}/q/{{id}} to count scans." if pub_base else "Set PUBLIC_BASE_URL to route QR codes through /q/{id} and count scans.",
        },
        "venue_protection": {
            "protected_venues": protected,
            "total_venues": len(venues_list),
            "note": "Per-venue edit passcode is available in each venue window. Public views and screen feeds stay open.",
        },
        "retired_platforms": [
            {"name": "Muvi One", "status": "cancelled", "date": "2026-12-20", "note": "Cancelled Dec 20, 2026; not part of the Loop TV stack."}
        ],
    }



# ================================================================== channels & partner feeds
class ChannelIn(BaseModel):
    name: str = ""
    description: str | None = None
    category: str | None = None
    provider: str | None = None
    intake_path: str | None = None
    feed_url: str | None = None
    poll_interval_minutes: int | str | None = None
    lane: str | None = None
    allow_interleave: bool | None = None
    status: str | None = None
    epg_enabled: bool | None = None
    in_playlists: bool | None = None
    notes: str | None = None

class AddToPlaylistIn(BaseModel):
    venue_id: str
    daypart: str | None = None
    weight: int | None = 20

@app.get("/api/channels")
def list_channels(category: str | None = None, intake_path: str | None = None, q: str | None = None, origin: str | None = None):
    out = channels.listing(category, intake_path, q, origin)
    st = playlist.channel_status()
    out["channels"] = [c | {"clips": st.get(c["id"], {}).get("clips", 0), "approved_seconds": st.get(c["id"], {}).get("seconds", 0), "drop_locked": dropzone.is_locked(c["id"]), "drop_url": f"/drop/{c['id']}"} for c in out["channels"]]
    out["venues"] = [{"id": v["id"], "name": v["profile"]["name"], "lane": v["recipe"].get("lane", "commercial"), "status": v["status"]} for v in DB["venues"].values()]
    return out

@app.post("/api/channels")
def create_channel(body: ChannelIn):
    try: return channels.create(body.model_dump())
    except channels.ChannelError as e: raise HTTPException(400, str(e))

@app.post("/api/channels/sync-epg-preview")
async def sync_epg_preview():
    return await asyncio.to_thread(channels.refresh_epg)

@app.get("/api/channels/{cid}")
def get_channel(cid: str):
    c = channels.registry().get(cid)
    if not c: raise HTTPException(404, "Channel not found")
    return c

@app.patch("/api/channels/{cid}")
def patch_channel(cid: str, body: ChannelIn):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    skip = set() if body.name else {"name"}
    try: return channels.update(cid, body.model_dump(exclude_unset=True, exclude=skip))
    except channels.ChannelError as e: raise HTTPException(400, str(e))

@app.post("/api/channels/{cid}/add-to-playlist")
def add_channel_to_playlist(cid: str, body: AddToPlaylistIn, req: Request):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    v = V(body.venue_id)
    try: channels.add_to_playlist(cid, v, body.daypart, body.weight)
    except channels.ChannelError as e: raise HTTPException(409 if "lane" in str(e) else 400, str(e))
    venue.write_bundle(v); store.save()
    workflows.log_audit(req.headers.get("x-operator"), "playlist_route", cid, f"{'Added' if (body.weight or 0) > 0 else 'Removed'} {channels.registry()[cid]['name']} ({body.daypart or 'all day'}) for {v['profile']['name']}")
    return {"channel": channels.registry()[cid], "venue_id": v["id"], "recipe": v["recipe"]}

@app.post("/api/channels/{cid}/sync")
async def sync_channel(cid: str):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    return await asyncio.to_thread(channels.check_feed, cid)


# ================================================================== provider workflows, R2 presign, XML/MRSS loader & audit log
class PresignIn(BaseModel):
    channel_id: str = "partner"
    filename: str = "clip.mp4"
    content_type: str = "video/mp4"
    lane: str = "commercial"

class XmlParseIn(BaseModel):
    xml: str | None = None
    url: str | None = None
    channel_id: str = "partner"
    full_episode: bool = False

class XmlImportIn(BaseModel):
    xml: str | None = None
    url: str | None = None
    channel_id: str = "partner"
    full_episode: bool = False
    operator: str | None = None
    source_kind: str = "xml_paste"

@app.get("/api/workflows")
def get_workflows():
    return workflows.overview()

@app.get("/api/workflows/channel/{cid}")
def get_channel_workflow(cid: str):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    return workflows.channel_pipeline(cid)

@app.post("/api/storage/presign")
def storage_presign(body: PresignIn):
    return storage.presign_upload(body.channel_id, body.filename, body.content_type, body.lane)

@app.get("/api/xml/sample")
def xml_sample():
    return {"title": "FINTECH.TV Sample Format (Sanitized Reference)", "xml": xml_loader.SAMPLE_FINTECH_XML}

@app.post("/api/xml/parse")
async def xml_parse(req: Request):
    ct = req.headers.get("content-type", "")
    raw_xml, url, ch_id, full_ep = None, None, "partner", False
    if "multipart/form-data" in ct:
        form = await req.form()
        f = form.get("file")
        ch_id = str(form.get("channel_id") or "partner")
        full_ep = str(form.get("full_episode") or "").lower() in ("true", "1", "on", "yes")
        if f and hasattr(f, "read"):
            raw_xml = (await f.read(8_000_001)).decode("utf-8", "replace")
        else:
            raw_xml = str(form.get("xml") or "")
            url = str(form.get("url") or "").strip() or None
    else:
        body = XmlParseIn(**(await req.json()))
        raw_xml, url, ch_id, full_ep = body.xml, body.url, body.channel_id, body.full_episode
    try:
        if url and not raw_xml:
            raw_xml = await asyncio.to_thread(xml_loader.fetch_xml_url, url)
        return xml_loader.parse_mrss(raw_xml or "", ch_id, full_ep)
    except (xml_loader.XMLParseError, ValueError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Could not fetch or parse XML: {str(e)[:180]}")

@app.post("/api/xml/import")
async def xml_import(req: Request):
    ct = req.headers.get("content-type", "")
    raw_xml, url, ch_id, full_ep, actor, kind = None, None, "partner", False, req.headers.get("x-operator"), "xml_paste"
    if "multipart/form-data" in ct:
        form = await req.form()
        f = form.get("file")
        ch_id = str(form.get("channel_id") or "partner")
        full_ep = str(form.get("full_episode") or "").lower() in ("true", "1", "on", "yes")
        actor = str(form.get("operator") or "").strip() or actor
        kind = "xml_file"
        if f and hasattr(f, "read"):
            raw_xml = (await f.read(8_000_001)).decode("utf-8", "replace")
        else:
            raw_xml = str(form.get("xml") or "")
    else:
        body = XmlImportIn(**(await req.json()))
        raw_xml, url, ch_id, full_ep = body.xml, body.url, body.channel_id, body.full_episode
        actor = (body.operator or "").strip() or actor
        kind = "xml_url" if (url and not raw_xml) else body.source_kind
    if ch_id not in channels.registry():
        raise HTTPException(404, "Target channel not found")
    try:
        if url and not raw_xml:
            raw_xml = await asyncio.to_thread(xml_loader.fetch_xml_url, url)
        parsed = xml_loader.parse_mrss(raw_xml or "", ch_id, full_ep)
        return workflows.import_xml_items(parsed, ch_id, actor=actor, source_kind=kind)
    except (xml_loader.XMLParseError, ValueError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Could not import XML: {str(e)[:180]}")

@app.get("/api/channels/{cid}/mrss.xml")
def channel_normalized_mrss(cid: str, req: Request):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    return Response(xml_loader.export_channel_mrss(cid, base(req)), media_type="application/rss+xml")

@app.get("/api/audit")
def get_audit(limit: int = 50, channel_id: str | None = None):
    rows = DB.get("audit_log", [])
    if channel_id:
        rows = [r for r in rows if r.get("channel_id") == channel_id]
    return {"events": rows[:max(1, min(limit, 200))], "total": len(rows)}


# ================================================================== per-channel drop zones, approvals & visual diagrams
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

class ChannelPasscodeIn(BaseModel):
    passcode: str | None = None
    generate: bool = False

class DropLoginIn(BaseModel):
    passcode: str

class SendBackIn(BaseModel):
    note: str = ""

def require_drop_auth(cid: str, req: Request):
    if dropzone.is_locked(cid) and not dropzone.verify_token(cid, req.headers.get("x-channel-token")):
        raise HTTPException(401, "Sign in with this channel's partner passcode to upload or view submissions.")

@app.get("/drop/{cid}")
def drop_page(cid: str):
    if cid not in channels.registry():
        raise HTTPException(404, "Channel not found")
    return FileResponse(str(WEB_DIR / "drop.html"), media_type="text/html")

@app.get("/api/diagrams")
def list_diagrams():
    return {"diagrams": dropzone.DIAGRAMS}

@app.get("/diagrams/{name}")
def serve_diagram(name: str):
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(400, "Invalid filename")
    p = Path(__file__).resolve().parent.parent / "web" / "diagrams" / name
    if not p.is_file():
        raise HTTPException(404, "Diagram not found")
    return FileResponse(p)

@app.post("/api/channels/{cid}/passcode")
def set_channel_passcode(cid: str, body: ChannelPasscodeIn, req: Request):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    try:
        return dropzone.set_passcode(cid, body.passcode, generate=body.generate, actor=req.headers.get("x-operator"))
    except ValueError as e:
        raise HTTPException(400, str(e))

@app.get("/api/drop/{cid}/info")
def get_drop_info(cid: str, req: Request):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    return dropzone.drop_info(cid, req.headers.get("x-channel-token"))

@app.post("/api/drop/{cid}/login")
def drop_login(cid: str, body: DropLoginIn):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    if not dropzone.verify_passcode(cid, body.passcode):
        raise HTTPException(401, "That passcode did not match. Ask your Loop TV contact for the channel code.")
    return {"ok": True, "channel_id": cid, "token": dropzone.mint_token(cid)}

@app.post("/api/drop/{cid}/upload")
async def drop_upload(cid: str, req: Request, title: str = Form(...), partner: str = Form(""), expires: str = Form(""),
                      interleave: bool = Form(False), full_episode: bool = Form(False), rights: bool = Form(False),
                      file: UploadFile = File(...), artwork: UploadFile | None = File(None)):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    require_drop_auth(cid, req)
    if not file or not file.filename:
        raise HTTPException(400, "Choose a video file to upload.")
    # Read size safely (capped for serverless staging)
    n = 0
    while chunk := await file.read(1 << 20):
        n += len(chunk)
        if n > ingest.MAX_BYTES:
            raise HTTPException(413, "That file is over 600 MB. Use direct Cloudflare R2 upload.")
    try:
        item = dropzone.submit_partner_video(cid, title, file.filename, n, partner, expires, interleave, full_episode, rights)
    except convert.Rejected as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "item": item}

@app.post("/api/drop/{cid}/xml")
async def drop_xml(cid: str, req: Request):
    if cid not in channels.registry(): raise HTTPException(404, "Channel not found")
    require_drop_auth(cid, req)
    ct = req.headers.get("content-type", "")
    raw_xml, url, full_ep, partner, kind = None, None, False, None, "partner_drop_xml"
    if "multipart/form-data" in ct:
        form = await req.form()
        f = form.get("file")
        full_ep = str(form.get("full_episode") or "").lower() in ("true", "1", "on", "yes")
        partner = str(form.get("partner") or "").strip() or None
        if f and hasattr(f, "read"):
            raw_xml = (await f.read(8_000_001)).decode("utf-8", "replace")
        else:
            raw_xml = str(form.get("xml") or "")
            url = str(form.get("url") or "").strip() or None
    else:
        body = await req.json()
        raw_xml = body.get("xml")
        url = (body.get("url") or "").strip() or None
        full_ep = bool(body.get("full_episode"))
        partner = (body.get("partner") or "").strip() or None
        kind = "partner_drop_url" if (url and not raw_xml) else "partner_drop_xml"
    try:
        if url and not raw_xml:
            raw_xml = await asyncio.to_thread(xml_loader.fetch_xml_url, url)
        return dropzone.submit_partner_xml(cid, raw_xml or "", full_episode=full_ep, partner_name=partner, source_kind=kind)
    except (xml_loader.XMLParseError, ValueError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Could not read XML: {str(e)[:160]}")

@app.get("/api/approvals")
def get_approvals(status: str | None = None, channel_id: str | None = None):
    return dropzone.list_approvals(status, channel_id)

@app.post("/api/approvals/{guid}/approve")
def post_approve(guid: str, req: Request):
    try:
        return {"ok": True, "item": dropzone.approve_item(guid, req.headers.get("x-operator"))}
    except KeyError:
        raise HTTPException(404, "Submission not found")

@app.post("/api/approvals/{guid}/send-back")
def post_send_back(guid: str, body: SendBackIn, req: Request):
    try:
        return {"ok": True, "item": dropzone.send_back_item(guid, body.note, req.headers.get("x-operator"))}
    except KeyError:
        raise HTTPException(404, "Submission not found")

# ================================================================== Mac workers (token required)
def worker_auth(req: Request):
    t = os.environ.get("WORKER_TOKEN")
    if not t or not hmac.compare_digest(req.headers.get("x-worker-token", ""), t): raise HTTPException(401, "Worker token required")

@app.post("/api/worker/claim")
async def claim(req: Request):
    worker_auth(req); b = await req.json(); providers.WORKERS[b["name"]] = {"seen": time.time(), "tools": b["tools"]}
    if b.get("beat"): return {}
    for j in providers.JOBS.values():
        w = providers.WORKERS.get(j["worker"])
        if j["kind"].split("_")[0] in b["tools"] and (not j["worker"] or not w or time.time() - w["seen"] > 60):
            j["worker"] = b["name"]; return {"job": {k: j[k] for k in ("id", "kind", "args", "files")}}
    return {"job": None}

@app.post("/api/worker/{jid}/done")
async def worker_done(jid: str, req: Request):
    worker_auth(req); b = await req.json(); j = providers.JOBS.get(jid)
    if j and not j["fut"].done():
        if b["ok"]: j["fut"].set_result(base64.b64decode(b["data"]))
        else: j["fut"].set_exception(RuntimeError(b["error"]))
    return {"ok": True}


if os.environ.get("STUDIO_WEB"):  # self-hosted: one process serves the app too
    app.mount("/", StaticFiles(directory=str(Path(__file__).resolve().parent.parent / "web"), html=True), name="web")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
