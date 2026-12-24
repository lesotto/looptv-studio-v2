"""python -m pytest tests -q     no network, no paid models"""
import asyncio, base64, json, os, subprocess, sys, tempfile
from pathlib import Path
T = Path(tempfile.mkdtemp()); os.environ.update(STUDIO_DATA=str(T/"d"), STUDIO_LIBRARY=str(T/"l"), STUDIO_RUNS=str(T/"r"), STUDIO_MEDIA="mock", STUDIO_POLL_SECONDS="0", CONVERT_PRESET="ultrafast", WORKER_TOKEN="t")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import httpx, pytest
from studio import convert, ingest, media, playlist, providers, store, venue
import app as A
from fastapi.testclient import TestClient
import xml.etree.ElementTree as ET
ff = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, a)], check=True)
META = lambda **k: {"title": "Clip", "description": "d", "rights_holder": "P", "rights_cleared": True, "allow_interleave": True, "status": "approved", "channel": "airtime"} | k

@pytest.fixture(scope="module")
def clip():
    f = T / "c.mp4"; ff("-f", "lavfi", "-i", "testsrc=s=640x480:d=6", "-f", "lavfi", "-i", "sine=d=6", "-shortest", f); return f
@pytest.fixture(autouse=True)
def clean(): store.DB.update(assets={}, venues={}, channels={}, tracks={}); store.EVENTS.clear()
def asset(g, **k): return store.DB["assets"].setdefault(g, {"guid": g, "title": g, "description": "d", "channel": "airtime", "lane": "commercial", "rights_holder": "x", "rights_cleared": True, "explicit": False, "allow_interleave": True, "ai_generated": False, "venue_id": None, "expires": None, "slot_type": "content", "dayparts": [], "status": "approved", "published": store.now(), "duration": 60, "bytes": 1, "media_key": "a", "thumb_key": "b", "qr_target": None} | k)
def ven(i="v1", **r): v = {"id": i, "sample": False, "status": "live", "profile": {"name": i}, "photos": [], "chat": [], "recipe": playlist.clean_recipe(r)}; store.DB["venues"][i] = v; return v

def test_convert_spec_and_permanent_guid(clip):
    a, b = convert.convert(clip, T/"l", META()), convert.convert(clip, T/"l", META(title="New title"))
    assert a["guid"] == b["guid"]
    s = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(T/"l"/a["media_key"])]))["streams"]
    v = next(x for x in s if x["codec_type"] == "video"); au = next(x for x in s if x["codec_type"] == "audio")
    assert (v["width"], v["height"], v["codec_name"], v["pix_fmt"], v["r_frame_rate"], au["sample_rate"]) == (1920, 1080, "h264", "yuv420p", "30/1", "48000")
def test_silent_and_sliced(clip):
    s = T / "s.mp4"; ff("-i", clip, "-an", "-c:v", "copy", s); a = convert.convert(s, T/"l", META(), start=2, seconds=3)
    assert abs(a["duration"] - 3) < .1 and convert.inspect(T/"l"/a["media_key"])["has_audio"]
def test_song_is_not_cut(clip):
    song = T / "song.wav"; ff("-f", "lavfi", "-i", "sine=d=14", song); a = convert.convert(clip, T/"l", META(), song=song); assert abs(a["duration"] - 14) < .15
def test_rejections_are_plain(clip):
    with pytest.raises(convert.Rejected) as e: convert.convert(clip, T/"l", META(rights_holder="", lane="pbs_clean", expires="2020-01-01"))
    assert all(x in str(e.value) for x in ("rights", "PBS", "end date"))
    (T/"x.txt").write_text("hi")
    with pytest.raises(convert.Rejected): convert.convert(T/"x.txt", T/"l", META())
def test_feed_has_required_fields():
    r = ET.fromstring(convert.build_feed([asset("a"), asset("bad", description="")], "t", "https://m")); i = r.findall(".//item"); assert len(i) == 1
    for k in ("channel", "rights_holder", "explicit", "lane", "allow_interleave"): assert i[0].findtext("{https://loop.tv/ns/mrss/1.0}" + k)
def test_inserts_across_all_channels_and_isolation():
    for c in ("airtime", "synthstage", "loopytown", "music", "partner"):
        for n in range(2): asset(f"{c}{n}", channel=c, allow_interleave=c != "partner")
    asset("pA", slot_type="venue_promo", venue_id="v1", channel="venue", duration=30); asset("pB", slot_type="venue_promo", venue_id="v2", channel="venue", duration=30)
    asset("old", slot_type="venue_promo", venue_id="v1", channel="venue", expires="2020-01-01"); asset("am", slot_type="venue_promo", venue_id="v1", channel="venue", dayparts=["morning"]); asset("ad", slot_type="network_ad", channel="network_ads")
    mix = {k: 20 for k in ("airtime", "synthstage", "loopytown", "music", "partner")}
    v = ven(network_ads=True, promo_every_clips=1, dayparts={"evening": {"channels": mix}}); m = playlist.compile_manifest(v, "evening", 60); g = [i["guid"] for i in m["items"]]
    assert "pA" in g and "ad" in g and not {"pB", "old", "am"} & set(g) and playlist.verify_manifest(m, v) == []
    before = {m["items"][i-1]["channel"] for i in range(1, len(g)) if m["items"][i]["slot_type"] == "venue_promo"}; assert before == {"airtime", "synthstage", "loopytown", "music"}
    sec = {c: sum(i["duration"] for i in m["items"] if i["channel"] == c) for c in mix}; assert max(sec.values()) - min(sec.values()) <= 60
def test_thin_channel_borrows_and_never_repeats_back_to_back():
    asset("t1", channel="brainfreeze"); asset("s1", channel="skyloop"); asset("x", channel="loopytown", lane="pbs_clean")
    m = playlist.compile_manifest(ven(dayparts={"lunch": {"channels": {"brainfreeze": 100}}}), "lunch", 20); g = [i["guid"] for i in m["items"]]
    assert set(g) == {"t1", "s1"} and all(a != b for a, b in zip(g, g[1:]))
def test_pbs_clean_has_no_inserts():
    asset("k", lane="pbs_clean", allow_interleave=False); asset("c"); asset("p", slot_type="venue_promo", venue_id="v1"); asset("ad", slot_type="network_ad")
    v = ven(lane="pbs_clean", network_ads=True, dayparts={"lunch": {"channels": {"airtime": 100}}}); m = playlist.compile_manifest(v, "lunch", 20); assert {i["guid"] for i in m["items"]} == {"k"}
def test_channel_needs_an_hour():
    [(T/"l"/k).write_bytes(b"x") for k in "ab"]; c = TestClient(A.app); asset("a", duration=600); assert c.post("/api/channels/airtime/live").status_code == 409
    for n in range(6): asset(f"b{n}", duration=600)
    assert c.post("/api/channels/airtime/live").json()["live"]; ven(); f = c.post("/api/publish").json(); assert f["dry_run"] and any(x["key"] == "public/feeds/airtime.xml" for x in f["files"])
def test_fact_gate():
    assert venue.unsupported_numbers({"headline": "$2 tacos", "vo": "from 4:00 to 9"}, {"specials": ["$2 tacos 4 to 7"]}) == ["9"]
@pytest.mark.parametrize("u", ["http://127.0.0.1/", "http://169.254.169.254/x", "file:///etc/passwd", "http://localhost", "http://10.0.0.1"])
def test_private_addresses_blocked(u):
    with pytest.raises(ValueError): venue.public_url(u)
def test_beats():
    f = T / "beat.wav"; ff("-f", "lavfi", "-i", "aevalsrc='sin(2*PI*60*t)*exp(-18*mod(t,0.5))':s=44100:d=30", f); bpm, first, d = ingest.beats(f); assert abs(bpm - 120) < 1 and (first % .5 < .05 or first % .5 > .45)

PNG = media._mock_png("x", 64, 36)
def fake(req):
    u, h = str(req.url), req.headers; b = json.loads(req.content) if req.content[:1] == b"{" else {}
    if u.endswith("/clip.mp4"): return httpx.Response(200, content=b"CLIP")
    if "klingai" in u: assert h["authorization"] == "Bearer K"; return httpx.Response(200, json={"data": {"id": "1"}}) if req.method == "POST" and b["contents"][1]["type"] == "first_frame" and b["settings"]["audio"] == "off" else httpx.Response(200, json={"data": [{"status": "succeeded", "outputs": [{"type": "video", "url": "https://x.io/clip.mp4"}]}]})
    if "minimax" in u: return httpx.Response(200, json={"task_id": "1"}) if req.method == "POST" and b["content"][1]["role"] == "first_frame" else httpx.Response(200, json={"task": {"status": "succeeded", "content": {"url": "https://x.io/clip.mp4"}}})
    if "ltx.io" in u: return httpx.Response(202, json={"id": "1"}) if req.method == "POST" and b["model"] == "ltx-2-3-fast" else httpx.Response(200, json={"status": "completed", "result": {"video_url": "https://x.io/clip.mp4"}})
    if "aiplatform" in u: return httpx.Response(200, json={"name": "op"}) if u.endswith("predictLongRunning") else httpx.Response(200, json={"done": True, "response": {"videos": [{"bytesBase64Encoded": base64.b64encode(b"CLIP").decode()}]}})
    if "sync.so" in u: return httpx.Response(201, json={"id": "1", "status": "PENDING"}) if req.method == "POST" else httpx.Response(200, json={"status": "COMPLETED", "outputUrl": "https://x.io/clip.mp4"})
    if "generativelanguage" in u: return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(PNG).decode()}}]}}]})
    return httpx.Response(404)
def test_cloud_adapters(monkeypatch):
    for k in ("KLING_API_KEY", "MINIMAX_API_KEY", "LTX_API_KEY", "GOOGLE_CLOUD_PROJECT", "GOOGLE_ACCESS_TOKEN", "GEMINI_API_KEY", "SYNC_API_KEY"): monkeypatch.setenv(k, "K")
    monkeypatch.setattr(providers, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    async def go():
        for f in providers.VIDEO.values(): assert await f("p", PNG, 6) == b"CLIP"
        assert await providers.gemini_image("p", PNG) == PNG and await providers.sync_lips(b"v", b"a") == b"CLIP"
    asyncio.run(go())
def test_missing_engine_is_refused_with_reason():
    r = TestClient(A.app).post("/api/runs", json={"prompt": "x", "channel": "airtime", "engine": "cloud"}); assert r.status_code == 409 and "KLING_API_KEY" in r.json()["detail"]
def test_worker_needs_token(): assert TestClient(A.app).post("/api/worker/claim", json={}).status_code == 401

def serve(app, port):
    import threading, time, uvicorn
    s = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error")); s.loop = asyncio.new_event_loop(); threading.Thread(target=lambda: s.loop.run_until_complete(s.serve()), daemon=True).start()
    while not s.started: time.sleep(.05)
    return s
def test_mac_worker_end_to_end(clip):
    """A second Mac claims jobs over HTTP and runs its own commands. Stand-in commands replace the real engines."""
    import time
    png = T/"w.png"; png.write_bytes(media._mock_png("w", 640, 360))
    uv = serve(A.app, 8123)
    env = os.environ | {"STUDIO_URL": "http://127.0.0.1:8123", "WORKER_TOKEN": "t", "WORKER_NAME": "mini-2", "MAC_IMAGE_CMD": f"cp {png} {{out}}", "MAC_IMAGE_REF_CMD": "cp {ref} {out}", "MAC_VIDEO_CMD": f"cp {clip} {{out}}", "MAC_TTS_CMD": "missing-tool {text} {voice} {out}"}
    w = subprocess.Popen([sys.executable, str(Path(__file__).parent.parent/"worker/mac_worker.py")], env=env)
    try:
        for _ in range(100):
            if providers.workers_online(): break
            time.sleep(.1)
        async def go():
            a = await asyncio.wait_for(providers.mac("image", prompt="x; touch /tmp/pwned"), 20); b = await asyncio.wait_for(providers.mac("image_ref", {"ref": PNG * 20}, prompt="x"), 20)
            c = await asyncio.wait_for(providers.mac("video", {"image": PNG}, prompt="x", frames=97), 20)
            assert a == png.read_bytes() and b == PNG * 20 and c == clip.read_bytes()
            with pytest.raises(RuntimeError, match="voice"): await providers.mac("voice", text="x", voice="v")
        asyncio.run_coroutine_threadsafe(go(), uv.loop).result(90); assert not Path("/tmp/pwned").exists()
        assert [r["ready"] for r in providers.readiness()["local"]] == [True, True, False]
    finally: w.kill(); uv.should_exit = True; providers.WORKERS.clear()
def wait(c, r):
    import time
    for _ in range(300):
        j = c.get("/api/jobs/" + r["id"]).json()
        if j["status"] != "running": return j
        time.sleep(.1)
def test_live_stream_and_feed_import(clip, monkeypatch):
    from starlette.applications import Starlette; from starlette.staticfiles import StaticFiles; from starlette.routing import Mount
    d = T/"pub"; d.mkdir(exist_ok=True); ff("-i", clip, "-c:v", "libx264", "-g", "25", "-c:a", "aac", "-hls_time", "2", "-hls_list_size", "0", d/"s.m3u8"); ff("-i", clip, "-c", "copy", d/"a.mp4")
    store.DB["assets"].clear(); (d/"f.xml").write_bytes(convert.build_feed([asset("pp", title="Partner One", media_key="a.mp4", thumb_key="a.mp4")], "t", "http://127.0.0.1:8124")); store.DB["assets"].clear()
    s = serve(Starlette(routes=[Mount("/", StaticFiles(directory=d))]), 8124); monkeypatch.setattr(venue, "public_url", lambda u: u); monkeypatch.setattr(ingest, "public_url", lambda u: u, raising=False)
    try:
        with TestClient(A.app) as c:
            for u in ("s.m3u8", "f.xml"):
                r = c.post("/api/ingest/partner", data={"title": "Live", "description": "d", "partner": "P", "rights": "true", "channel": "partner", "lane": "commercial", "url": f"http://127.0.0.1:8124/{u}", "seconds": 10 if u[0] == "s" else 60, "blocks": 1}); assert r.status_code == 200, r.text
                j = wait(c, r.json()); assert j["status"] == "done", j
        assert len(store.DB["assets"]) == 2 and all(a["rights_holder"] == "P" for a in store.DB["assets"].values())
    finally: s.should_exit = True

def test_site_without_https(monkeypatch):
    """Owners type "taproom.com"; it must be read, and scan codes must be full links. PDFs are skipped."""
    seen = []
    def h(req):
        seen.append(str(req.url))
        return httpx.Response(200, headers={"content-type": "text/html"}, text='<a href="/menu">Menu</a><a href="/menu.pdf">Menu PDF</a>Trivia Tuesdays at 7')
    real = httpx.AsyncClient
    monkeypatch.setattr(venue.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(h), **k))
    monkeypatch.setattr(venue.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", ("8.8.8.8", 443))])
    site = asyncio.run(venue.read_site("taproom.com"))
    assert site["url"] == "https://taproom.com" and "Trivia Tuesdays" in site["text"] and not any("pdf" in u for u in seen) and len(seen) == 2
    q = lambda p: venue.merge_profile({"name": "T"}, p)["qr_target"]
    assert q({"qr_target": "taproom.com/beer"}) == "https://taproom.com/beer" and q({"website": "taproom.com"}) == "https://taproom.com" and q({"qr_target": "our menu"}) is None
