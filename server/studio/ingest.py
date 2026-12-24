"""Partner drop, live blocks, partner feeds and music videos. All of them end in convert.convert()."""
import asyncio, os, subprocess, tempfile, time, uuid
import xml.etree.ElementTree as ET
from pathlib import Path
import httpx, numpy as np
from PIL import Image, ImageDraw
from . import convert, editor, store, venue
from .store import DB, LIB

JOBS = {}
CPU = asyncio.Semaphore(1)
MAX_BYTES = 600 * 1024 * 1024

def start(title, fn):
    j = {"id": uuid.uuid4().hex[:8], "title": title, "status": "running", "steps": [], "assets": [], "started": time.time()}; JOBS[j["id"]] = j
    async def go():
        try: await fn(j); j["status"] = "done"
        except convert.Rejected as e: j["status"], j["error"] = "rejected", str(e)
        except ValueError as e: j["status"], j["error"] = "rejected", str(e)
        except Exception as e: j["status"], j["error"] = "failed", "This could not be processed. " + str(e)[-300:]
        j["seconds"] = round(time.time() - j["started"])
    j["task"] = asyncio.create_task(go()); return public(j)
def public(j): return {k: v for k, v in j.items() if k != "task"}
def step(j, t): j["steps"].append({"t": store.now(), "text": t})

async def _one(j, src, meta, **kw):
    async with CPU: a = await asyncio.to_thread(convert.convert, src, LIB, meta, **kw)
    known = a["guid"] in DB["assets"]; store.put_asset(a); j["assets"].append(a["guid"])
    step(j, f"\"{a['title']}\" is {'already in the library, details updated' if known else 'converted and added as a draft'} ({a['duration']:.0f} s, {a['bytes']/1e6:.1f} MB)"); return a

async def fetch(url, dest):
    async with httpx.AsyncClient(timeout=120, follow_redirects=False) as c:
        for _ in range(5):
            await asyncio.to_thread(venue.public_url, url)
            async with c.stream("GET", url) as r:
                if r.is_redirect: url = str(r.url.join(r.headers["location"])); continue
                r.raise_for_status(); n = 0
                with open(dest, "wb") as f:
                    async for b in r.aiter_bytes(1 << 20):
                        n += len(b)
                        if n > MAX_BYTES: raise ValueError("That file is over 600 MB. Send a smaller MP4.")
                        f.write(b)
                return dest
    raise ValueError("That link redirects too many times.")

def partner(tmp: Path, src, meta, artwork=None):
    async def go(j):
        step(j, "Checking the clip"); await _one(j, src, meta, artwork=artwork)
    return start(f"Partner clip: {meta['title']}", go)

def from_url(url, meta, seconds=None, blocks=1):
    async def go(j):
        await asyncio.to_thread(venue.public_url, url)
        with tempfile.TemporaryDirectory() as t:
            f = Path(t, "in.mp4")
            if ".m3u8" in url.split("?")[0]:
                n, sec = max(1, min(int(blocks), 6)), max(10, min(int(seconds or 60), 900))
                step(j, f"Recording {n} block{'s' if n > 1 else ''} of {sec} seconds from the stream")
                f = Path(t, "in.mkv")
                await asyncio.to_thread(convert.run_cmd, ["ffmpeg", "-y", *convert.NET, "-i", url, "-t", n * sec, "-c", "copy", f], n * sec * 2 + 120)
                got = convert.inspect(f)["duration"] or 0
                for i in range(n):
                    if got - i * sec < 5: step(j, "The stream ended early, so later blocks were skipped"); break
                    part = min(sec, got - i * sec)
                    await _one(j, f, meta | {"title": meta["title"] + (f" part {i+1}" if n > 1 else ""), "channel": meta.get("channel") or "live"}, start=i * sec or None, seconds=round(part, 2), salt=f"{url}#{i}")
            else:
                step(j, "Fetching the file"); await fetch(url, f); await _one(j, f, meta)
    return start(f"Link: {meta['title']}", go)

M, L = "{http://search.yahoo.com/mrss/}", "{https://loop.tv/ns/mrss/1.0}"
def from_feed(url, meta, limit=5):
    async def go(j):
        with tempfile.TemporaryDirectory() as t:
            await fetch(url, Path(t, "f.xml")); raw = Path(t, "f.xml").read_bytes()
            if b"<!ENTITY" in raw: raise ValueError("This feed uses XML features that are not allowed.")
            try: root = ET.fromstring(raw)
            except ET.ParseError: raise ValueError("That link is not a valid media feed.")
            items = root.findall(".//item"); step(j, f"Found {len(items)} clips, bringing in the first {min(limit, len(items))}")
            if not items: raise ValueError("The feed opened but has no clips in it.")
            for i, e in enumerate(items[:limit]):
                title = (e.findtext("title") or "").strip() or f"Clip {i+1}"
                mc = e.find(f".//{M}content"); en = e.find("enclosure"); link = (mc.get("url") if mc is not None else None) or (en.get("url") if en is not None else None)
                if not link: step(j, f"Left out \"{title}\": it has no video link."); continue
                th = e.find(f".//{M}thumbnail"); art = None
                try:
                    f = await fetch(link, Path(t, f"{i}.mp4"))
                    if th is not None and th.get("url"):
                        try:
                            art = await fetch(th.get("url"), Path(t, f"{i}.img"))
                            with Image.open(art) as im: im.verify()
                        except Exception: art = None; step(j, f"The artwork for \"{title}\" did not open, so a frame from the video is used")
                    await _one(j, f, meta | {"title": title[:120], "description": (e.findtext("description") or title)[:400], "explicit": (e.findtext(f".//{M}rating") or "").strip() == "adult",
                        "expires": e.findtext(f"{L}expires")}, artwork=art)
                except (convert.Rejected, ValueError, httpx.HTTPError) as x: step(j, f"Left out \"{title}\": {x}")
        if not j["assets"]: raise ValueError("None of the clips could be used. The reasons are listed.")
    return start("Partner feed", go)

# ------------------------------------------------------------------ music videos
def beats(path) -> tuple[float, float, float]:
    """(bpm, first beat, length) from onset energy; good enough to cut on the beat for steady music."""
    sr = 11025; raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True).stdout
    x = np.frombuffer(raw, np.float32); hop = 128
    if len(x) < sr * 5: raise convert.Rejected("The song needs to be at least 5 seconds long.")
    e = np.sqrt((x[:len(x) // hop * hop].reshape(-1, hop) ** 2).mean(1)); o = np.maximum(0, np.diff(np.log1p(100 * e))); o = o - o.mean(); fps = sr / hop
    y = o[:int(fps * 90)]; ac = np.correlate(y, y, "full")[len(y) - 1:]
    lags = np.arange(int(fps * 60 / 170), int(fps * 60 / 70) + 1); w = np.exp(-.5 * (np.log2(60 * fps / lags / 115) / .7) ** 2)
    lag = lags[np.argmax(ac[lags] * w)]
    if 0 < lag < len(ac) - 1:  # sub-sample peak
        a, b, c = ac[lag - 1:lag + 2]; lag = lag + (a - c) / (2 * (a - 2 * b + c) or 1)
    ph = max(np.arange(0, int(lag)), key=lambda p: o[(p + np.arange(int((len(o) - p - 1) / lag)) * lag).astype(int)].sum())
    return 60 * fps / lag, ph / fps, len(x) / sr

def visuals():
    """Clean shots (no captions) from finished runs, best for recutting."""
    from . import pipeline
    out = []
    for r in pipeline.RUNS.values():
        for s in r.get("shots") or []:
            if s.get("kind") == "card": continue
            for ext in ("mp4", "png"):
                p = pipeline.RUNS_DIR / r["id"] / f"{s['id']}.{ext}"
                if p.exists(): out.append({"path": str(p), "channel": (r.get("brief") or {}).get("channel_id"), "run": r["id"], "still": f"/media/{r['id']}/{s['id']}.png"}); break
    return out

def _music_cut(song, srcs, title, artist, tmp, qr=None):
    bpm, first, dur = beats(song); beat = 60 / bpm; per = max(1, round(2.6 / beat / 4) * 4 or 4); step_s = per * beat
    cuts = [0.0]; t = first + step_s if first < step_s else first
    while t < dur - step_s * .6: cuts.append(t); t += step_s
    cuts.append(dur); segs = []; frames = [round(c * 30) for c in cuts]; lengths = {}
    for i in range(len(cuts) - 1):
        n = frames[i + 1] - frames[i]; s = srcs[i % len(srcs)]; out = tmp / f"m{i:04d}.mp4"
        if s["path"].endswith(".mp4"):
            L_ = lengths.setdefault(s["path"], editor.probe_duration(s["path"])); off = (i // len(srcs) * step_s) % max(.1, L_ - 0.1)
            cmd = ["ffmpeg", "-y", "-stream_loop", "-1", "-ss", f"{off:.2f}", "-i", s["path"], "-an", "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps=30"]
        else:
            z = "1+0.0016*on" if i % 2 else "1.16-0.0016*on"
            cmd = ["ffmpeg", "-y", "-i", s["path"], "-vf", f"scale=2880:1620:force_original_aspect_ratio=increase,crop=2880:1620,zoompan=z='max(1,{z})':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s=1920x1080:fps=30,setsar=1"]
        editor.run(cmd + ["-frames:v", str(n), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(out)]); segs.append(out)
    im = Image.new("RGBA", (1920, 1080)); d = ImageDraw.Draw(im); f1, f2 = venue.font("ExtraBold", 58), venue.font("SemiBold", 34)
    w = max(d.textlength(title, font=f1), d.textlength(artist, font=f2)) + 90
    d.rectangle([90, 850, 90 + w, 990], fill=(10, 12, 18, 205)); d.rectangle([90, 850, 100, 990], fill=(255, 94, 77, 255))
    d.text((130, 862), title, font=f1, fill="white"); d.text((130, 936), artist, font=f2, fill=(225, 228, 235)); im.save(tmp / "lt.png")
    if qr: venue.qr_image(qr, 230, (10, 12, 18)).save(tmp / "qr.png")
    (tmp / "l.txt").write_text("".join(f"file '{s}'\n" for s in segs))
    fc = f"[1:v]format=rgba,fade=t=in:st=1:d=0.5:alpha=1,fade=t=out:st=7:d=0.5:alpha=1[l];[0:v][l]overlay=0:0:eof_action=pass" + ("[x];[x][2:v]overlay=W-w-90:H-h-90" if qr else "") + "[v]"
    editor.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "l.txt"), "-loop", "1", "-framerate", "30", "-t", "8", "-i", str(tmp / "lt.png"), *(["-i", str(tmp / "qr.png")] if qr else []),
                "-filter_complex", fc, "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", str(tmp / "cut.mp4")])
    return tmp / "cut.mp4", bpm, len(segs)

def add_track(src: Path, title, artist, proof, origin):
    info = convert.inspect(src)
    if not info["has_audio"]: raise convert.Rejected("There is no sound in this file.")
    if (info["duration"] or 0) > convert.MAX_SECONDS: raise convert.Rejected("The song runs over 15 minutes.")
    if len(proof.strip()) < 6: raise convert.Rejected("Say how you are allowed to use this song on venue TVs, for example your plan name and invoice number, or the license holder.")
    tid = convert.stable_guid(src, "commercial", "track")[-12:]; key = f"tracks/{tid}.m4a"; (LIB / "tracks").mkdir(exist_ok=True)
    convert.run_cmd(["ffmpeg", "-y", "-i", src, "-vn", "-c:a", "aac", "-b:a", "256k", "-ar", "48000", LIB / key])
    DB["tracks"][tid] = {"id": tid, "title": title[:80], "artist": artist[:80], "proof": proof[:300], "origin": origin, "key": key, "seconds": round(info["duration"], 1), "added": store.now()}; store.save(); return DB["tracks"][tid]

def music_video(track, channel, venue_id=None, qr=None):
    async def go(j):
        vs = visuals(); pick = [s for s in vs if not channel or s["channel"] == channel] or vs
        if not pick: raise ValueError("Make one video in the Studio first, so there are pictures to cut to the song.")
        step(j, f"Finding the beat in \"{track['title']}\" and cutting pictures to it. This takes a few minutes.")
        with tempfile.TemporaryDirectory() as t:
            async with CPU: cut, bpm, n = await asyncio.to_thread(_music_cut, LIB / track["key"], pick, track["title"], track["artist"], Path(t), qr)
            step(j, f"{n} cuts placed on the beat at about {bpm:.0f} beats a minute")
            await _one(j, cut, {"title": f"{track['title']} - {track['artist']}", "description": f"Music video cut on the beat. {track['artist']}.", "channel": "music", "rights_holder": track["artist"], "rights_cleared": True, "rights_note": track["proof"],
                "allow_interleave": True, "ai_generated": True, "source": "music", "venue_id": venue_id, "qr_target": qr}, song=LIB / track["key"])
    return start(f"Music video: {track['title']}", go)
