"""Run orchestration: prompt -> agents -> renders -> edit -> QA -> publish package.

Every agent turn and every generated prompt is logged as an event so the UI can
show exactly what the system wrote and executed.
"""
import asyncio, json, os, time, traceback, uuid
from datetime import datetime, timezone
from pathlib import Path

from . import agents, editor, media, store
from .catalog import CHANNELS, CHARACTERS, LIMITS, OTHER_PRICES, PREVIEW_STACK, VIDEO_MODELS

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = Path(os.environ.get("STUDIO_RUNS", ROOT / "runs"))
RUNS_DIR.mkdir(parents=True, exist_ok=True)
CHAR_DIR = ROOT / "assets" / "characters"

STAGES = ["showrunner", "writer", "director", "prompt_engineer", "producer", "render", "editor", "qa", "publisher"]
STAGE_LABELS = {"showrunner": "Showrunner", "writer": "Writer", "director": "Director",
                "prompt_engineer": "Prompt Engineer", "producer": "Producer", "render": "Render crew",
                "editor": "Editor", "qa": "QA Inspector", "publisher": "Publisher"}

RUNS: dict[str, dict] = {}
RUN_LOCK = asyncio.Lock()
QUEUE: list[str] = []


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_runs():
    for f in sorted(RUNS_DIR.glob("*/run.json")):
        try:
            r = json.loads(f.read_text())
            if r.get("status") in ("running", "queued"):
                r["status"] = "failed"; r["error"] = "Server restarted during this run."
            RUNS[r["id"]] = r
        except Exception:
            pass


class Run:
    def __init__(self, r: dict):
        self.r = r
        self.dir = RUNS_DIR / r["id"]
        self.dir.mkdir(exist_ok=True)

    def save(self):
        (self.dir / "run.json").write_text(json.dumps(self.r, indent=1))

    def stage(self, name, state):
        self.r["stages"][name] = state
        if state == "active":
            self.r["current_stage"] = name
        self.save()

    def log(self, agent, title, detail=None, kind="status"):
        self.r["events"].append({"t": _now(), "agent": agent, "kind": kind, "title": title, "detail": detail})
        self.save()

    def count(self, key, n=1):
        self.r["generations"][key] = self.r["generations"].get(key, 0) + n

    def url(self, name):
        return f"/media/{self.r['id']}/{name}"


def new_run(prompt: str, channel: str | None, source: str = "human", slate_id: str | None = None,
            engine: str | None = None, venue_id: str | None = None, track_id: str | None = None) -> dict:
    rid = time.strftime("%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    r = {"id": rid, "prompt": prompt, "channel_hint": channel, "source": source, "slate_id": slate_id,
         "engine": engine or media.PROFILE, "venue_id": venue_id, "track_id": track_id, "asset_guid": None,
         "status": "queued", "created": _now(), "stages": {s: "pending" for s in STAGES}, "current_stage": None,
         "events": [], "generations": {"llm_calls": 0, "images": 0, "video_clips": 0, "voice_lines": 0},
         "brief": None, "script": None, "shots": [], "prompts": None, "producer": None, "qa": None,
         "publish": None, "final": None, "thumbnail": None, "approved": False, "error": None}
    RUNS[rid] = r
    Run(r).save()
    return r


# ------------------------------------------------------------------ producer (code agent)
def producer_plan(brief, shots):
    ch = CHANNELS[brief["channel_id"]]
    heroes = sorted([s for s in shots if s["kind"] == "hero_motion"], key=lambda s: s.get("priority", 3))
    keep = {s["id"] for s in heroes[: LIMITS["max_video_clips_per_run"]]}
    downgraded = []
    for s in shots:
        if s["kind"] == "hero_motion" and s["id"] not in keep:
            s["kind"] = "still_motion"; downgraded.append(s["id"])
        if s["kind"] == "hero_motion":
            s["seconds"] = min([4, 6, 8], key=lambda v: abs(v - int(s.get("seconds", 6))))
        else:
            s["seconds"] = max(3, min(int(s.get("seconds", 4)), 6))
    total = sum(s["seconds"] for s in shots)

    # Production estimate: every shot as real motion on the channel's LoopTV production model
    vm = VIDEO_MODELS[ch["production_video_model"]]
    motion_secs = sum(s["seconds"] for s in shots if s["kind"] != "card")
    n_images = sum(1 for s in shots) + 1
    lines = []
    video_cost = motion_secs * ch["retake_ratio"] * vm["usd_per_sec"]
    lines.append({"item": f"Video: {motion_secs}s x {ch['retake_ratio']} retakes x ${vm['usd_per_sec']}/s ({vm['label']})",
                  "usd": round(video_cost, 2)})
    lip = 0.0
    if brief["channel_id"] in ("synthstage", "loopytown"):
        rate = OTHER_PRICES["sync_3_per_sec"] if brief["channel_id"] == "synthstage" else OTHER_PRICES["lipsync_2_per_sec"]
        perf = sum(s["seconds"] for s in shots if s.get("characters") and s["kind"] != "card")
        lip = perf * rate
        lines.append({"item": f"Lip-sync: {perf}s x ${rate}/s ({'sync-3' if rate > 0.1 else 'lipsync-2'})", "usd": round(lip, 2)})
    img = n_images * OTHER_PRICES["image_flux_klein_api"]
    lines.append({"item": f"Images: {n_images} x ${OTHER_PRICES['image_flux_klein_api']} (FLUX Klein API; $0 on Mac mini)", "usd": round(img, 2)})
    lines.append({"item": "Voice: Kokoro on Mac mini", "usd": 0.0})
    music = OTHER_PRICES["music_suno_premier_month"] / 60
    lines.append({"item": f"Music: Suno Premier ${OTHER_PRICES['music_suno_premier_month']:.0f}/mo / 60 downloads", "usd": round(music, 2)})
    cloud = video_cost + lip + img + music
    local = lip + music  # video + images + voice on Mac minis
    return {"hero_shot_ids": sorted(keep), "downgraded_to_still": downgraded, "total_seconds": total,
            "preview_plan": {"images": n_images, "video_clips": len(keep),
                             "voice_lines": sum(1 for s in shots if (s.get("vo_line") or "").strip()),
                             "stack": PREVIEW_STACK},
            "production_estimate": {"lines": lines, "cloud_usd": round(cloud, 2), "macmini_usd": round(local, 2),
                                    "per_minute_cloud": round(cloud / max(total, 1) * 60, 2)},
            "approved": True,
            "note": f"Auto-approved: {len(keep)} motion clip(s) within the {LIMITS['max_video_clips_per_run']}-clip cap."}


def _voice_for(shot, brief):
    for name in [shot.get("speaker")] + (shot.get("characters") or []):
        if name in CHARACTERS:
            return CHARACTERS[name]["voice_preview"], CHARACTERS[name]["voice_local"]
    if brief["channel_id"] == "brainfreeze":
        return "kore", "af_bella"
    return "charon", "am_michael"


def _ref_for(shot):
    for name in shot.get("characters") or []:
        if name in CHARACTERS:
            return (CHAR_DIR / CHARACTERS[name]["ref"]).read_bytes(), name
    return None, None


def _trivia_card(shot, script):
    trivia = (script or {}).get("trivia") or []
    i = shot.get("trivia_index")
    if isinstance(i, int) and 0 <= i < len(trivia):
        return trivia[i]
    return None


# ------------------------------------------------------------------ main run
async def execute(rid: str):
    r = RUNS[rid]
    run = Run(r)
    media.ENGINE.set(r.get("engine"))
    r["status"] = "running"; r["started"] = _now(); run.save()
    try:
        await _execute(run)
        r["status"] = "awaiting_approval"
        run.log("publisher", "Package ready. Waiting for your approval. Nothing has been published.")
    except Exception as e:
        r["status"] = "failed"; r["error"] = str(e)[:500]
        if r.get("current_stage"):
            r["stages"][r["current_stage"]] = "failed"
        run.log("system", "Run stopped", traceback.format_exc()[-1500:], kind="error")
    r["finished"] = _now(); run.save()


async def _agent(run: Run, stage, title, coro):
    run.stage(stage, "active")
    run.log(stage, title)
    parsed, raw = await coro
    run.count("llm_calls")
    return parsed


async def _execute(run: Run):
    r = run.r
    # 1 Showrunner
    brief = await _agent(run, "showrunner", "Reading the request and choosing channel, cast and format",
                         agents.showrunner(r["prompt"], r["channel_hint"]))
    if brief.get("channel_id") not in CHANNELS:
        brief["channel_id"] = r["channel_hint"] if r["channel_hint"] in CHANNELS else "loopytown"
    brief["target_seconds"] = max(LIMITS["target_seconds_min"], min(int(brief.get("target_seconds", 30)), LIMITS["target_seconds_max"]))
    r["brief"] = brief
    media.CHANNEL.set(brief["channel_id"])
    run.log("showrunner", f"Brief: {brief.get('title')} on {CHANNELS[brief['channel_id']]['name']}", brief, kind="output")
    run.stage("showrunner", "done")

    # 2 Writer
    script = await _agent(run, "writer", "Writing beats, captions and narration", agents.writer(brief))
    r["script"] = script
    run.log("writer", "Script written", script, kind="output")
    run.stage("writer", "done")

    # 3 Director
    sl = await _agent(run, "director", "Breaking the script into a shot list", agents.director(brief, script))
    shots = (sl.get("shots") or [])[: LIMITS["max_shots"]]
    for i, s in enumerate(shots):
        s["id"] = s.get("id") or f"s{i+1}"
        s.setdefault("kind", "still_motion")
        if s["kind"] not in ("hero_motion", "still_motion", "card"):
            s["kind"] = "still_motion"
    r["shots"] = shots
    run.log("director", f"{len(shots)} shots planned", shots, kind="output")
    run.stage("director", "done")

    # 4 Prompt Engineer
    cast_looks = {n: CHARACTERS[n]["look"] for n in brief.get("cast", []) if n in CHARACTERS}
    for c in brief.get("new_characters") or []:
        if c.get("name"):
            cast_looks[c["name"]] = c.get("look", "")
    pe = await _agent(run, "prompt_engineer", "Writing the image, motion, music and thumbnail prompts",
                      agents.prompt_engineer(brief, shots, cast_looks))
    by_id = {p.get("id"): p for p in pe.get("shots", [])}
    for s in shots:
        p = by_id.get(s["id"], {})
        s["image_prompt"] = p.get("image_prompt") or s.get("description", "")
        s["motion_prompt"] = p.get("motion_prompt") or "slow cinematic camera push-in, subtle natural motion"
        s["background_prompt"] = p.get("background_prompt") or s["image_prompt"]
    r["prompts"] = {"music": pe.get("music_prompt"), "thumbnail": pe.get("thumbnail_prompt")}
    for s in shots:
        run.log("prompt_engineer", f"{s['id']} image prompt", s["image_prompt"] if s["kind"] != "card" else s["background_prompt"], kind="prompt")
        if s["kind"] == "hero_motion":
            run.log("prompt_engineer", f"{s['id']} motion prompt", s["motion_prompt"], kind="prompt")
    run.log("prompt_engineer", "Suno music prompt (handoff lane)", pe.get("music_prompt"), kind="prompt")
    run.stage("prompt_engineer", "done")

    # 5 Producer
    run.stage("producer", "active")
    plan = producer_plan(brief, shots)
    r["producer"] = plan
    run.log("producer", plan["note"], plan, kind="output")
    run.stage("producer", "done")

    # 6 Render crew
    run.stage("render", "active")
    await _render(run, brief, script, shots)
    run.stage("render", "done")

    # 7 Editor
    run.stage("editor", "active")
    run.log("editor", "Cutting segments, captions, bug, voice and music bed")
    await asyncio.to_thread(_edit, run, brief, script, shots)
    run.log("editor", f"Final cut {r['final']['seconds']:.1f}s at 1920x1080", r["final"], kind="output")
    run.stage("editor", "done")

    # 8 QA (+ one agentic retake round)
    qa = await _qa(run, brief, shots)
    for _ in range(LIMITS["qa_retake_rounds"]):
        retakes = [s for s in shots if s["id"] in (qa.get("retake_shot_ids") or [])
                   and s["kind"] in ("still_motion", "card")][:2]
        if not retakes or qa.get("pass"):
            break
        issues = {i.get("shot_id"): i for i in qa.get("issues", [])}
        for s in retakes:
            iss = issues.get(s["id"], {})
            rev, _ = await agents.reviser(s, iss.get("issue", "quality"), iss.get("fix", "improve clarity"))
            run.count("llm_calls")
            key = "background_prompt" if s["kind"] == "card" else "image_prompt"
            s[key] = rev.get("image_prompt") or s[key]
            run.log("qa", f"Retake {s['id']}: revised prompt sent back to the render crew", s[key], kind="prompt")
            await _image_for(run, brief, s)
        await asyncio.to_thread(_edit, run, brief, script, shots)
        qa = await _qa(run, brief, shots, again=True)
    r["qa"] = qa
    run.stage("qa", "done")

    # 9 Publisher
    pub = await _agent(run, "publisher", "Writing YouTube metadata, disclosure and Loop rundown", agents.publisher(brief, script, qa))
    pub["mrss_item"] = _mrss(run, brief, pub)
    pub["destinations"] = ["Loop venue network (MRSS)", "YouTube", "Smart TV FAST feed"]
    r["publish"] = pub
    run.log("publisher", "Publish package written", {k: v for k, v in pub.items() if k != "mrss_item"}, kind="output")
    run.stage("publisher", "done")


async def _image_for(run: Run, brief, s, sem=None):
    ref, who = _ref_for(s)
    prompt = s["background_prompt"] if s["kind"] == "card" else s["image_prompt"]
    if ref:
        prompt = (f"The attached image is a character reference sheet. Keep {who}'s design exactly consistent with it, "
                  f"but create a brand-new 16:9 scene: {prompt}")
    model = PREVIEW_STACK["image"]
    b = await media.image(prompt, ref_bytes=ref, model=model)
    (run.dir / f"{s['id']}.png").write_bytes(b)
    s["still"] = run.url(f"{s['id']}.png")
    run.count("images")
    return b


async def _render(run: Run, brief, script, shots):
    sem = asyncio.Semaphore(3)
    run.log("render", f"Generating {len(shots)+1} images ({media.stack()['image']}) in parallel")

    async def img(s):
        async with sem:
            await _image_for(run, brief, s)
            run.log("render", f"{s['id']} still rendered", s["still"], kind="asset")

    async def thumb():
        async with sem:
            cast = [n for n in (brief.get("cast") or []) if n in CHARACTERS]
            tp = run.r["prompts"].get("thumbnail") or shots[0]["image_prompt"]
            ref = (CHAR_DIR / CHARACTERS[cast[0]]["ref"]).read_bytes() if cast else None
            if ref:
                tp = f"The attached image is a character reference sheet. Keep {cast[0]}'s design exactly consistent with it. New 16:9 thumbnail: {tp}"
            b = await media.image(tp, ref_bytes=ref, model=PREVIEW_STACK["image"])
            (run.dir / "thumb_src.png").write_bytes(b)
            run.count("images")

    await asyncio.gather(*[img(s) for s in shots], thumb())

    async def clip(s):
        run.log("render", f"{s['id']} animating {s['seconds']}s clip ({media.stack()['video']})", s["motion_prompt"], kind="prompt")
        b = await media.video(s["motion_prompt"], (run.dir / f"{s['id']}.png").read_bytes(), s["seconds"], model=PREVIEW_STACK["video"])
        (run.dir / f"{s['id']}.mp4").write_bytes(b)
        s["clip"] = run.url(f"{s['id']}.mp4")
        run.count("video_clips")
        run.log("render", f"{s['id']} clip rendered", s["clip"], kind="asset")

    async def vo(s):
        line = (s.get("vo_line") or "").strip()
        if not line:
            return
        async with sem:
            v, lv = _voice_for(s, brief)
            b = await media.voice(line, v, lv)
            (run.dir / f"{s['id']}_vo.mp3").write_bytes(b)
            s["vo_file"] = f"{s['id']}_vo.mp3"; s["voice"] = v
            run.count("voice_lines")

    async def lips(s):
        """Production only: match the mouth to the recorded line."""
        from . import providers
        if media.engine() != "cloud" or not providers.E("SYNC_API_KEY") or brief["channel_id"] not in ("synthstage", "loopytown"): return
        if not (s.get("vo_file") and s.get("clip")): return
        p = run.dir / f"{s['id']}.mp4"
        try:
            p.write_bytes(await providers.sync_lips(p.read_bytes(), (run.dir / s["vo_file"]).read_bytes(), "sync-3" if brief["channel_id"] == "synthstage" else "lipsync-2"))
            run.log("render", f"{s['id']} lip-synced")
        except Exception as e:
            run.log("render", f"{s['id']} lip-sync failed, kept the original clip", str(e)[:300], kind="error")

    heroes = [s for s in shots if s["kind"] == "hero_motion"]
    voiced = [s for s in shots if (s.get("vo_line") or "").strip()][: LIMITS["max_voice_lines_per_run"]]
    if voiced:
        run.log("render", f"Recording {len(voiced)} voice lines ({media.stack()['tts']})")
    results = await asyncio.gather(*[clip(s) for s in heroes], *[vo(s) for s in voiced], return_exceptions=True)
    for s, res in zip(heroes, results[: len(heroes)]):
        if isinstance(res, Exception):
            s["kind"] = "still_motion"
            run.log("render", f"{s['id']} clip failed, Producer fell back to a still push-in", str(res)[:300], kind="error")
    for res in results[len(heroes):]:
        if isinstance(res, Exception):
            run.log("render", "A voice line failed and was skipped", str(res)[:300], kind="error")
    for s in heroes: await lips(s)


def _edit(run: Run, brief, script, shots):
    ch = CHANNELS[brief["channel_id"]]
    bug = f"LOOPTV  {ch['name'].upper()}"
    ai_label = bool(ch["disclosure_required"])
    segs, starts, vo, t = [], [], [], 0.0
    for i, s in enumerate(shots):
        still = run.dir / f"{s['id']}.png"
        seconds = float(s["seconds"])
        vo_path = run.dir / s["vo_file"] if s.get("vo_file") else None
        if vo_path and vo_path.exists():
            seconds = max(seconds, editor.probe_duration(vo_path) + 0.6)
        if s["kind"] == "card":
            tv = _trivia_card(s, script)
            card = run.dir / f"{s['id']}_card.png"
            if tv:
                q = tv.get("question", s.get("card_text", ""))
                if s.get("reveal"):
                    ans = tv["choices"][tv.get("answer_index", 0)] if tv.get("choices") else ""
                    editor.render_card(still.read_bytes() if still.exists() else None, f"Answer: {ans}",
                                       "Brain Freeze  Answer", card, tv.get("choices"), tv.get("answer_index"))
                else:
                    editor.render_card(still.read_bytes() if still.exists() else None, q,
                                       f"Brain Freeze  Question {s['trivia_index']+1}", card, tv.get("choices"))
            else:
                editor.render_card(still.read_bytes() if still.exists() else None,
                                   s.get("card_text") or brief.get("title", ""), ch["name"], card)
            src = card
            s["card"] = run.url(card.name)
            caption = "" if tv else s.get("caption", "")
        elif s["kind"] == "hero_motion" and (run.dir / f"{s['id']}.mp4").exists():
            src = run.dir / f"{s['id']}.mp4"; caption = s.get("caption", "")
        else:
            src = still; caption = s.get("caption", "")
        out = run.dir / f"seg_{i:02d}.mp4"
        editor.build_segment(s["kind"], src, seconds, caption, bug, ai_label, out, i)
        segs.append(out); starts.append(t)
        if vo_path and vo_path.exists():
            vo.append((t + 0.3, vo_path))
        s["start"], s["dur"] = round(t, 2), round(seconds, 2)
        t += seconds
    bed = run.dir / "music_bed.m4a"
    track = store.DB["tracks"].get(run.r.get("track_id") or "")
    if track: editor.song_bed(store.LIB / track["key"], t, bed)
    else: editor.music_bed(t, (brief.get("music") or {}).get("bpm", 110), bed)
    final = run.dir / "final.mp4"
    editor.assemble(segs, starts, t, vo, bed, final)
    if (run.dir / "thumb_src.png").exists():
        editor.thumbnail((run.dir / "thumb_src.png").read_bytes(), brief.get("title", ""), ch["name"], run.dir / "thumbnail.jpg")
        run.r["thumbnail"] = run.url("thumbnail.jpg") + f"?v={int(time.time())}"
    run.r["final"] = {"url": run.url("final.mp4") + f"?v={int(time.time())}", "seconds": editor.probe_duration(final),
                      "resolution": "1920x1080", "fps": 30, "music": track["title"] if track else "placeholder bed"}
    run.save()


async def _qa(run: Run, brief, shots, again=False):
    run.stage("qa", "active")
    run.log("qa", "Re-inspecting the revised cut" if again else "Inspecting contact frames from the cut")
    final = run.dir / "final.mp4"
    times = [s["start"] + s["dur"] / 2 for s in shots]
    frames = await asyncio.to_thread(editor.contact_frames, final, times)
    dur = editor.probe_duration(final)
    mech = {"duration_seconds": round(dur, 1),
            "duration_ok": LIMITS["target_seconds_min"] - 8 <= dur <= LIMITS["target_seconds_max"] + 15,
            "resolution": "1920x1080", "captions_on_every_shot": all((s.get("caption") or s["kind"] == "card") for s in shots),
            "motion_clips": sum(1 for s in shots if s["kind"] == "hero_motion"),
            "clip_cap_respected": sum(1 for s in shots if s["kind"] == "hero_motion") <= LIMITS["max_video_clips_per_run"],
            "ai_label_burned_in": CHANNELS[brief["channel_id"]]["disclosure_required"]}
    qa, _ = await agents.qa_inspector(brief, shots, frames, mech)
    run.count("llm_calls")
    qa["mechanical"] = mech
    qa["round"] = 2 if again else 1
    run.log("qa", f"QA score {qa.get('score')}/100: {qa.get('summary', '')}", qa, kind="output")
    run.r["qa"] = qa
    run.save()
    return qa


def asset_meta(r) -> dict:
    """Catalog fields for a finished run. Approval feeds this to the convert-once worker."""
    b, pub, ch = r["brief"], r["publish"] or {}, CHANNELS[r["brief"]["channel_id"]]
    return {"title": b.get("title") or r["prompt"], "description": b.get("logline") or r["prompt"], "channel": b["channel_id"], "lane": "commercial",
            "rights_holder": "Loop TV", "rights_cleared": True, "rights_note": f"Made in LoopTV Studio, run {r['id']}. Synthetic picture and voice.",
            "allow_interleave": True, "ai_generated": True, "venue_id": r.get("venue_id"), "source": "studio", "status": "approved",
            "dayparts": [], "disclosure": ch["disclosure_required"], "run_id": r["id"], "youtube": pub.get("youtube_title")}


def _mrss(run: Run, brief, pub):
    from .convert import build_feed
    m = asset_meta(run.r | {"publish": pub})
    m |= {"guid": f"assigned-at-approval-{run.r['id']}", "published": _now(), "duration": run.r["final"]["seconds"], "explicit": False,
          "slot_type": "content", "media_key": f"{run.r['id']}/final.mp4", "thumb_key": f"{run.r['id']}/thumbnail.jpg", "bytes": (run.dir / "final.mp4").stat().st_size}
    return build_feed([m], CHANNELS[brief["channel_id"]]["name"], "https://media.example.com").decode()


# ------------------------------------------------------------------ queue / autopilot
async def worker():
    while True:
        if QUEUE:
            rid = QUEUE.pop(0)
            async with RUN_LOCK:
                await execute(rid)
        else:
            await asyncio.sleep(0.5)


def enqueue(prompt, channel, source="human", slate_id=None, **kw):
    r = new_run(prompt, channel, source, slate_id, **kw)
    QUEUE.append(r["id"])
    return r


SLATES: dict[str, dict] = {}

async def plan_slate(count: int, run_now: bool, engine: str | None = None):
    count = max(1, min(count, LIMITS["slate_max"]))
    recent = [r["brief"]["title"] for r in RUNS.values() if r.get("brief")]
    hour = datetime.now().hour
    note = f"It is {datetime.now():%A %B %d}, {hour}:00 server time. Tomorrow's venue dayparts: lunch, happy hour, evening."
    sid = "slate-" + uuid.uuid4().hex[:6]
    SLATES[sid] = {"id": sid, "status": "planning", "created": _now(), "items": []}
    parsed, raw = await agents.programming_director(count, recent, note)
    items = (parsed.get("slate") or [])[:count]
    for it in items:
        if it.get("channel_id") not in CHANNELS:
            it["channel_id"] = None
        it["run_id"] = None
        if run_now:
            it["run_id"] = enqueue(it["prompt"], it["channel_id"], source="autopilot", slate_id=sid, engine=engine)["id"]
    SLATES[sid].update({"status": "queued" if run_now else "planned", "items": items})
    return SLATES[sid]
