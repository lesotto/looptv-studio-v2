"""Render engines beyond the hosted preview: Mac mini (local) and production cloud APIs.

Request and response shapes follow each vendor's public docs as of December 2026. The cloud adapters have been tested
against recorded-shape fakes (tests/), not against live vendor accounts: run `python -m studio.doctor --clip` once per key.
"""
import asyncio, base64, os, random, shlex, shutil, tempfile, time, uuid
from pathlib import Path
import httpx

E = os.environ.get
def b64(b): return base64.b64encode(b).decode()
def mime(b): return "image/png" if b[:4] == b"\x89PNG" else "image/jpeg"
def data_uri(b): return f"data:{mime(b)};base64,{b64(b)}"
CLIENT = None  # tests inject a fake transport
def client(): return CLIENT or httpx.AsyncClient(timeout=180, follow_redirects=True)
POLL = float(E("STUDIO_POLL_SECONDS", "6"))


async def _poll(fetch, limit=900):
    end = time.time() + limit
    while time.time() < end:
        r = await fetch()
        if r is not None: return r
        await asyncio.sleep(POLL + random.random() * POLL / 6)
    raise RuntimeError("The video service did not finish within 15 minutes.")

def _ok(r):
    if r.status_code >= 400: raise RuntimeError(f"{r.request.url.host} answered {r.status_code}: {r.text[:300]}")
    return r.json()

async def _download(c, url):
    r = await c.get(url)
    if r.status_code >= 400: raise RuntimeError(f"Finished clip could not be downloaded ({r.status_code}).")
    return r.content

def _fit(sec, allowed): return min(allowed, key=lambda v: (abs(v - sec), -v))


async def kling(prompt, still, sec):
    base, h = E("KLING_BASE_URL", "https://api-singapore.klingai.com"), {"Authorization": f"Bearer {E('KLING_API_KEY')}"}
    async with client() as c:
        d = _ok(await c.post(f"{base}/image-to-video/kling-3.0", headers=h, json={
            "contents": [{"type": "prompt", "text": prompt[:2400]}, {"type": "first_frame", "base64": b64(still)}],
            "settings": {"resolution": "1080p", "duration": max(3, min(15, int(sec))), "audio": "off", "multi_shot": False}}))
        tid = d["data"]["id"]
        async def f():
            t = _ok(await c.get(f"{base}/tasks", headers=h, params={"task_ids": tid}))["data"][0]
            if t["status"] == "failed": raise RuntimeError(f"Kling: {t.get('message') or 'generation failed'}")
            if t["status"] == "succeeded":
                return next(o["url"] for o in (t.get("outputs") or t.get("results") or []) if o.get("type") == "video")
        return await _download(c, await _poll(f))

async def minimax(prompt, still, sec):
    base, h = "https://api.minimax.io/v2", {"Authorization": f"Bearer {E('MINIMAX_API_KEY')}"}
    async with client() as c:
        d = _ok(await c.post(f"{base}/video_generation", headers=h, json={"model": "MiniMax-H3-Lite", "content": [
            {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": data_uri(still)}, "role": "first_frame"}],
            "duration": int(sec), "resolution": "768P", "generate_audio": False}))
        async def f():
            t = _ok(await c.get(f"{base}/query/video_generation/{d['task_id']}", headers=h))["task"]
            if t["status"] in ("failed", "cancelled", "expired"): raise RuntimeError(f"MiniMax: {t.get('error') or t['status']}")
            if t["status"] == "succeeded": return t["content"]["url"]
        return await _download(c, await _poll(f))

async def ltx_api(prompt, still, sec):
    base, h = "https://api.ltx.io/v2/image-to-video", {"Authorization": f"Bearer {E('LTX_API_KEY')}"}
    async with client() as c:
        d = _ok(await c.post(base, headers=h | {"Idempotency-Key": uuid.uuid4().hex}, json={"image_uri": data_uri(still), "prompt": prompt,
            "model": "ltx-2-3-fast", "duration": _fit(sec, [6, 8, 10]), "resolution": "1920x1080", "generate_audio": False}))
        async def f():
            t = _ok(await c.get(f"{base}/{d['id']}", headers=h))
            if t["status"] == "failed": raise RuntimeError(f"LTX: {(t.get('error') or {}).get('message', 'failed')}")
            if t["status"] == "completed": return t["result"]["video_url"]
        return await _download(c, await _poll(f))

async def veo_lite(prompt, still, sec):
    p, loc = E("GOOGLE_CLOUD_PROJECT"), E("GOOGLE_CLOUD_LOCATION", "us-central1")
    tok = E("GOOGLE_ACCESS_TOKEN")
    if not tok:
        proc = await asyncio.create_subprocess_exec("gcloud", "auth", "print-access-token", stdout=asyncio.subprocess.PIPE)
        tok = (await proc.communicate())[0].decode().strip()
    base = f"https://{loc}-aiplatform.googleapis.com/v1/projects/{p}/locations/{loc}/publishers/google/models/veo-3.1-lite-generate-001"
    h = {"Authorization": f"Bearer {tok}"}
    async with client() as c:
        op = _ok(await c.post(base + ":predictLongRunning", headers=h, json={
            "instances": [{"prompt": prompt, "image": {"bytesBase64Encoded": b64(still), "mimeType": mime(still)}}],
            "parameters": {"durationSeconds": 8, "aspectRatio": "16:9", "resolution": "1080p", "sampleCount": 1, "generateAudio": False}}))
        async def f():
            t = _ok(await c.post(base + ":fetchPredictOperation", headers=h, json={"operationName": op["name"]}))
            if t.get("error"): raise RuntimeError(f"Veo: {t['error'].get('message')}")
            if t.get("done"):
                v = (t.get("response") or {}).get("videos") or []
                if not v: raise RuntimeError("Veo returned no clip, usually a safety filter. Reword the shot.")
                return base64.b64decode(v[0]["bytesBase64Encoded"])
        return await _poll(f)

async def gemini_image(prompt, ref=None):
    m = E("CLOUD_IMAGE_MODEL", "gemini-3.1-flash-image" if ref else "gemini-3.1-flash-lite-image")
    parts = ([{"inlineData": {"mimeType": mime(ref), "data": b64(ref)}}] if ref else []) + [{"text": prompt}]
    async with client() as c:
        d = _ok(await c.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", headers={"x-goog-api-key": E("GEMINI_API_KEY", "")},
            json={"contents": [{"parts": parts}], "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "16:9"}}}))
    for p in (d.get("candidates") or [{}])[0].get("content", {}).get("parts", []):
        if "inlineData" in p: return base64.b64decode(p["inlineData"]["data"])
    raise RuntimeError("The image service returned no picture.")

async def sync_lips(video: bytes, audio: bytes, model="lipsync-2"):
    h = {"x-api-key": E("SYNC_API_KEY", "")}
    async with client() as c:
        d = _ok(await c.post("https://api.sync.so/v2/generate", headers=h, data={"model": model}, files={"video": ("v.mp4", video, "video/mp4"), "audio": ("a.wav", audio, "audio/wav")}))
        async def f():
            t = _ok(await c.get(f"https://api.sync.so/v2/generate/{d['id']}", headers=h))
            if t["status"] in ("FAILED", "REJECTED"): raise RuntimeError(f"Sync: {t.get('error')}")
            if t["status"] == "COMPLETED": return t["outputUrl"]
        return await _download(c, await _poll(f))

async def eleven_music(prompt, seconds):
    async with client() as c:
        r = await c.post("https://api.elevenlabs.io/v1/music", headers={"xi-api-key": E("ELEVENLABS_API_KEY", "")},
                         json={"prompt": prompt, "music_length_ms": int(max(3, min(600, seconds)) * 1000), "model_id": "music_v2_5", "force_instrumental": True})
        if r.status_code >= 400: raise RuntimeError(f"Music service answered {r.status_code}: {r.text[:200]}")
        return r.content

VIDEO = {"kling_3_0": kling, "minimax_h3_lite": minimax, "ltx_2_3_fast": ltx_api, "veo_3_1_lite": veo_lite}
KEYS = {"kling_3_0": ["KLING_API_KEY"], "minimax_h3_lite": ["MINIMAX_API_KEY"], "ltx_2_3_fast": ["LTX_API_KEY"], "veo_3_1_lite": ["GOOGLE_CLOUD_PROJECT"]}
def video_missing(model): return [k for k in KEYS[model] if not E(k)]

# ------------------------------------------------------------------ Mac mini
LTX_DIR = E("LTX_MLX_DIR", str(Path.home() / "looptv-engines" / "ltx-2-mlx"))
KOKORO_PY = E("KOKORO_PYTHON", str(Path.home() / "looptv-engines" / "kokoro" / "bin" / "python"))
CMD = {
    "image": E("MAC_IMAGE_CMD", "mflux-generate-flux2 --model flux2-klein-4b --prompt {prompt} --steps 4 --width 1344 --height 768 --output {out}"),
    "image_ref": E("MAC_IMAGE_REF_CMD", "mflux-generate-flux2-edit --image-paths {ref} --prompt {prompt} --steps 4 --width 1344 --height 768 --output {out}"),
    "video": E("MAC_VIDEO_CMD", f"uv run --project {shlex.quote(LTX_DIR)} ltx-2-mlx generate --prompt {{prompt}} --image {{image}} --distilled "
                                "-H 576 -W 1024 -f {frames} --frame-rate 24 -o {out} --model dgrauet/ltx-2.3-mlx-q8" + (" --low-ram" if E("MAC_LOW_RAM") else "")),
    "voice": E("MAC_TTS_CMD", f"{shlex.quote(KOKORO_PY)} -m kokoro --text {{text}} --voice {{voice}} --output-file {{out}}"),
}
EXT = {"image": ".png", "image_ref": ".png", "video": ".mp4", "voice": ".wav"}
def frames_for(sec): return round(sec * 24 / 8) * 8 + 1   # LTX wants 8n+1

async def run_local(kind, files=None, **kw):
    with tempfile.TemporaryDirectory() as t:
        out = Path(t, "out" + EXT[kind]); args = {k: shlex.quote(str(v)) for k, v in kw.items()}
        for k, b in (files or {}).items():
            p = Path(t, k + (".png" if mime(b) == "image/png" else ".jpg")); p.write_bytes(b); args[k] = shlex.quote(str(p))
        proc = await asyncio.create_subprocess_shell(CMD[kind].format(out=shlex.quote(str(out)), **args), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, err = await proc.communicate()
        # Kokoro exits cleanly but writes an empty file on unsupported Python versions, so check size too
        if proc.returncode or not out.exists() or out.stat().st_size < 1000: raise RuntimeError(f"Local {kind} command failed: {err.decode()[-300:]}")
        return out.read_bytes()

def local_tools():
    exe = lambda k: shlex.split(CMD[k].replace("{", "").replace("}", ""))[0]
    return {"image": bool(shutil.which(exe("image"))), "video": bool(shutil.which(exe("video"))) and ("ltx-2-mlx" not in CMD["video"] or Path(LTX_DIR).exists()),
            "voice": bool(shutil.which(exe("voice")))}

# Other Macs on the network pull render jobs from this queue (worker/mac_worker.py).
JOBS, WORKERS = {}, {}
def workers_online(): return [w for w, t in WORKERS.items() if time.time() - t["seen"] < 40]

def worker_can(tool): return any(tool in WORKERS[w]["tools"] for w in workers_online())

async def mac(kind, files=None, **kw):
    """Prefer this machine if the tools are installed; otherwise hand the job to a Mac worker."""
    if local_tools()[kind.split("_")[0]]: return await run_local(kind, files, **kw)
    if not worker_can(kind.split("_")[0]): raise RuntimeError(f"No connected Mac mini has the {kind.split('_')[0]} tool. Run ./setup_mac.sh on one.")
    j = {"id": uuid.uuid4().hex[:10], "kind": kind, "args": kw, "files": {k: b64(b) for k, b in (files or {}).items()}, "fut": asyncio.get_running_loop().create_future(), "worker": None}
    JOBS[j["id"]] = j
    try: return await asyncio.wait_for(j["fut"], 3600)
    finally: JOBS.pop(j["id"], None)


def readiness():
    lt, wk = local_tools(), workers_online()
    from .convert import r2_missing
    def row(id, name, does, missing, fix, cost): return {"id": id, "name": name, "does": does, "ready": not missing, "missing": missing, "fix": fix, "cost": cost}
    cloud = [row("kling_3_0", "Kling 3.0", "Stunts and synthetic artists", video_missing("kling_3_0"), "Add KLING_API_KEY", "$0.112 a second"),
             row("veo_3_1_lite", "Veo 3.1 Lite", "Drone and scenery", video_missing("veo_3_1_lite"), "Add GOOGLE_CLOUD_PROJECT and sign in to gcloud", "$0.05 a second"),
             row("minimax_h3_lite", "MiniMax H3-Lite", "Cartoons", video_missing("minimax_h3_lite"), "Add MINIMAX_API_KEY", "$0.04 a second"),
             row("ltx_2_3_fast", "LTX-2.3 Fast", "Trivia host and simple shots", video_missing("ltx_2_3_fast"), "Add LTX_API_KEY", "$0.06 a second"),
             row("image", "Gemini image", "Stills for every shot", [] if E("GEMINI_API_KEY") else ["GEMINI_API_KEY"], "Add GEMINI_API_KEY", "Vendor list price"),
             row("lips", "Sync Labs", "Lip-sync (optional)", [] if E("SYNC_API_KEY") else ["SYNC_API_KEY"], "Add SYNC_API_KEY", "Up to $0.05 a second"),
             row("music", "ElevenLabs Music", "New songs (optional)", [] if E("ELEVENLABS_API_KEY") and E("ELEVENLABS_TV_LICENSE") == "confirmed" else [k for k in ("ELEVENLABS_API_KEY", "ELEVENLABS_TV_LICENSE") if E(k) != "confirmed" and not (k == "ELEVENLABS_API_KEY" and E(k))],
                 "Self-serve plans exclude TV. Confirm an Enterprise license, then set ELEVENLABS_TV_LICENSE=confirmed", "$0.15 a minute")]
    on = lambda k: [] if lt[k] or worker_can(k) else [f"{k} tool or a connected Mac"]
    local = [row("mac_image", "FLUX.2 Klein (mflux)", "Stills", on("image"), "Run ./setup_mac.sh", "$0 per image"),
             row("mac_video", "LTX-2.3 (MLX)", "Motion clips", on("video"), "Run ./setup_mac.sh. 32 GB memory or more is recommended", "$0 per clip"),
             row("mac_voice", "Kokoro", "Voices", on("voice"), "Run ./setup_mac.sh", "$0 per line")]
    return {"local": local, "cloud": cloud, "workers": wk, "delivery": [row("r2", "Cloudflare R2", "Delivers clips and feeds to screens", r2_missing(), "Add the five R2 values to .env", "Usage based")]}
