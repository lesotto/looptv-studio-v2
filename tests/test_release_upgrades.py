"""Tests for Dec 24, 2026 LoopTV Studio v2 release upgrades."""
import json, os, subprocess, sys, tempfile
from pathlib import Path

T = Path(tempfile.mkdtemp())
os.environ.setdefault("STUDIO_DATA", str(T / "d"))
os.environ.setdefault("STUDIO_LIBRARY", str(T / "l"))
os.environ.setdefault("STUDIO_RUNS", str(T / "r"))
os.environ.setdefault("STUDIO_MEDIA", "mock")
os.environ.setdefault("CONVERT_PRESET", "ultrafast")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from studio import convert, llm, playlist, store, venue
import app as A

ff = lambda *a: subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, a)], check=True)
META = lambda **k: {
    "title": "Test Clip",
    "description": "Clean test description",
    "rights_holder": "Loop Partner",
    "rights_cleared": True,
    "allow_interleave": True,
    "status": "approved",
    "channel": "airtime",
} | k


@pytest.fixture(scope="module")
def sample_clip():
    f = T / "sample_1080.mp4"
    ff("-f", "lavfi", "-i", "testsrc=s=1280x720:d=3", "-f", "lavfi", "-i", "sine=f=440:d=3", "-shortest", f)
    return f


@pytest.fixture(scope="module")
def silent_clip():
    f = T / "silent_720.mp4"
    ff("-f", "lavfi", "-i", "testsrc=s=1280x720:d=3", "-an", f)
    return f


@pytest.fixture(autouse=True)
def clean_db():
    store.DB.update(assets={}, venues={}, channels={}, tracks={})
    store.EVENTS.clear()


def test_silent_audio_fallback_generates_stereo_48k(silent_clip):
    out_lib = T / "lib_silent"
    asset = convert.convert(silent_clip, out_lib, META(title="Silent Clip"))
    mp4 = out_lib / asset["media_key"]
    probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(mp4)]))
    audio = next((s for s in probe["streams"] if s["codec_type"] == "audio"), None)
    assert audio is not None
    assert audio["sample_rate"] == "48000"
    assert audio["channels"] == 2


def test_artwork_square_and_portrait_padding_and_missing_fallback(sample_clip):
    out_lib = T / "lib_art"
    # Square artwork -> 1280x720 JPEG padded onto navy matte (20, 37, 61)
    sq = T / "square.png"
    Image.new("RGB", (500, 500), (240, 80, 60)).save(sq)
    a_sq = convert.convert(sample_clip, out_lib, META(title="Square Art"), artwork=sq)
    with Image.open(out_lib / a_sq["thumb_key"]) as im:
        assert im.size == (1280, 720)
        assert im.format == "JPEG"
        # Top-left corner should be near the navy matte (20, 37, 61)
        r, g, b = im.getpixel((5, 5))
        assert abs(r - 20) < 10 and abs(g - 37) < 10 and abs(b - 61) < 10

    # Portrait artwork -> 1280x720 JPEG
    port = T / "portrait.png"
    Image.new("RGB", (400, 800), (60, 180, 90)).save(port)
    a_pt = convert.convert(sample_clip, out_lib, META(title="Portrait Art"), artwork=port)
    with Image.open(out_lib / a_pt["thumb_key"]) as im:
        assert im.size == (1280, 720)

    # Missing artwork -> snaps frame from video at 1280x720 JPEG
    a_no = convert.convert(sample_clip, out_lib, META(title="No Art"), artwork=None)
    with Image.open(out_lib / a_no["thumb_key"]) as im:
        assert im.size == (1280, 720)
        assert im.format == "JPEG"


def test_expiry_date_validation():
    info = {"has_video": True, "duration": 60, "height": 1080}
    assert convert.preflight(info, META(expires="2030-06-15")) == []
    past = convert.preflight(info, META(expires="2020-01-01"))
    assert any("already passed" in p for p in past)
    bad = convert.preflight(info, META(expires="not-a-date"))
    assert any("not a real date" in p for p in bad)
    short = convert.preflight(info, META(expires="2027-01"))
    assert any("not a real date" in p for p in short)


def test_pbs_clean_guardrails_block_ads_venue_and_qr():
    info = {"has_video": True, "duration": 120, "height": 1080}
    for bad_field in ({"allow_interleave": True}, {"venue_id": "v1"}, {"qr_target": "https://example.com"}):
        meta = META(lane="pbs_clean", allow_interleave=False) | bad_field
        probs = convert.preflight(info, meta)
        assert any("PBS clean lane" in p for p in probs)
    clean_meta = META(lane="pbs_clean", allow_interleave=False)
    assert convert.preflight(info, clean_meta) == []


def test_900s_cap_vs_pbs_2646_full_episode_exemption():
    ep_info = {"has_video": True, "duration": 1606.0, "height": 1080}  # 26:46 episode

    # Commercial clip at 26:46 -> rejected by 900s cap
    comm_probs = convert.preflight(ep_info, META(lane="commercial"))
    assert any("15 minutes" in p for p in comm_probs)

    # Commercial trying to set full_episode -> rejected
    comm_fe = convert.preflight(ep_info, META(lane="commercial", full_episode=True))
    assert any("only available on the PBS clean lane" in p for p in comm_fe)

    # PBS clean without full_episode -> rejected with helpful guidance
    pbs_default = convert.preflight(ep_info, META(lane="pbs_clean", allow_interleave=False))
    assert any("full-episode exemption" in p for p in pbs_default)

    # PBS clean WITH full_episode=True -> passes!
    pbs_ok = convert.preflight(ep_info, META(lane="pbs_clean", allow_interleave=False, full_episode=True))
    assert pbs_ok == []

    # feed_problems also allows full_episode on pbs_clean
    ep_asset = {
        "guid": "loop-pbs-clean-ep1", "title": "PBS Ep 1", "channel": "partner", "description": "Full episode",
        "published": store.now(), "duration": 1606.0, "thumb_key": "t.jpg", "rights_holder": "PBS",
        "lane": "pbs_clean", "explicit": False, "allow_interleave": False, "full_episode": True,
    }
    assert convert.feed_problems(ep_asset) == []


def test_pbs_neta_mxf_broadcast_master_export_and_guardrail(sample_clip):
    out_mxf = T / "pbs_master.mxf"
    # Commercial / ad-flagged assets MUST be refused
    with pytest.raises(convert.Rejected):
        convert.export_pbs_neta_master(sample_clip, out_mxf, {"lane": "commercial", "allow_interleave": False})
    with pytest.raises(convert.Rejected):
        convert.export_pbs_neta_master(sample_clip, out_mxf, {"lane": "pbs_clean", "allow_interleave": True})
    with pytest.raises(convert.Rejected):
        convert.export_pbs_neta_master(sample_clip, out_mxf, {"lane": "pbs_clean", "venue_id": "v1"})

    # Valid PBS clean asset renders real 1920x1080 29.97i TFF MXF with PCM 48kHz @ -24 LKFS
    res = convert.export_pbs_neta_master(sample_clip, out_mxf, {"lane": "pbs_clean", "full_episode": True})
    assert out_mxf.exists() and res["bytes"] > 0
    assert res["container"] == "mxf"
    assert (res["width"], res["height"]) == (1920, 1080)
    assert res["frame_rate"] == "30000/1001"
    assert res["field_order"] == "tt"
    assert res["video_codec"] == "mpeg2video"
    assert res["audio_codec"] == "pcm_s24le"
    assert res["loudness_target_lkfs"] == -24.0


def test_readiness_channel_1hr_and_dry_run_endpoint():
    c = TestClient(A.app)
    # Add 600s (<3600s) to airtime -> flagged as not ready
    store.DB["assets"]["g1"] = {
        "guid": "g1", "title": "Short", "description": "d", "channel": "airtime", "lane": "commercial",
        "rights_holder": "P", "rights_cleared": True, "explicit": False, "allow_interleave": True,
        "venue_id": None, "expires": None, "slot_type": "content", "dayparts": [], "status": "approved",
        "published": store.now(), "duration": 600, "bytes": 10, "media_key": "a", "thumb_key": "b",
    }
    r1 = c.get("/api/readiness").json()
    assert r1["channels"]["airtime"]["ready"] is False
    assert r1["channels"]["airtime"]["needs_seconds"] == 3000
    assert "Dalibor" in r1["target_spec"]["confirmation_note"]
    assert r1["pbs_neta_spec"]["loudness_lkfs"] == -24.0
    assert any(p["name"] == "Muvi One" and p["date"] == "2026-12-20" for p in r1["retired_platforms"])

    # Bring airtime to >= 3600s -> ready
    for i in range(5):
        store.DB["assets"][f"g{i+2}"] = store.DB["assets"]["g1"] | {"guid": f"g{i+2}"}
    r2 = c.get("/api/readiness").json()
    assert r2["channels"]["airtime"]["ready"] is True
    assert r2["channel_readiness"]["ready_channels"] >= 1

    # Dry-run preflight endpoint
    dr_bad = c.post("/api/library/dry-run", json={"title": "Ep", "rights_holder": "PBS", "lane": "pbs_clean", "allow_interleave": True, "duration": 1606}).json()
    assert dr_bad["ok"] is False and len(dr_bad["problems"]) >= 2
    dr_ok = c.post("/api/library/dry-run", json={"title": "Ep", "rights_holder": "PBS", "lane": "pbs_clean", "allow_interleave": False, "full_episode": True, "duration": 1606}).json()
    assert dr_ok["ok"] is True and dr_ok["max_seconds"] == convert.MAX_LONG_FORM_SECONDS


def test_public_base_url_qr_routing_and_scan_analytics(monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert convert.qr_scan_url("g-1", "https://taproom.example/menu") == "https://taproom.example/menu"

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://studio.looptv.example/")
    assert convert.qr_scan_url("g-1", "https://taproom.example/menu") == "https://studio.looptv.example/q/g-1"
    assert convert.qr_scan_url("g-1", "https://taproom.example/menu", scan_id="abc123") == "https://studio.looptv.example/q/abc123"

    store.DB["assets"]["promo-1"] = {
        "guid": "promo-1", "scan_id": "sc999", "title": "Happy Hour", "description": "d", "channel": "venue",
        "lane": "commercial", "rights_holder": "Taproom", "rights_cleared": True, "explicit": False,
        "allow_interleave": False, "venue_id": "v1", "expires": None, "slot_type": "venue_promo",
        "qr_target": "https://taproom.example/menu", "dayparts": [], "status": "approved",
        "published": store.now(), "duration": 30, "bytes": 10, "media_key": "a", "thumb_key": "b",
    }
    c = TestClient(A.app)
    # Scan via guid AND via scan_id both redirect 302 and log scans
    res1 = c.get("/q/promo-1", follow_redirects=False)
    res2 = c.get("/q/sc999", follow_redirects=False)
    assert res1.status_code == 302 and res1.headers["location"] == "https://taproom.example/menu"
    assert res2.status_code == 302 and res2.headers["location"] == "https://taproom.example/menu"

    stats = c.get("/api/analytics/scans").json()
    assert stats["scan_tracking_enabled"] is True
    assert stats["public_base_url"] == "https://studio.looptv.example"
    assert stats["real"]["scans"] == 2
    assert stats["real"]["rows"][0]["scans"] == 2


def test_per_venue_edit_passcode_protection():
    v = {"id": "v-lock", "sample": False, "status": "live", "profile": {"name": "Locked Bar"}, "photos": [], "chat": [], "recipe": playlist.clean_recipe({})}
    store.DB["venues"]["v-lock"] = v
    c = TestClient(A.app)

    # Unlocked by default: edits succeed
    r_open = c.patch("/api/venues/v-lock", json={"profile": {"city": "Denver"}})
    assert r_open.status_code == 200
    assert r_open.json()["edit_protected"] is False

    # Set passcode -> edit_lock never exposed in response
    r_set = c.post("/api/venues/v-lock/lock", json={"passcode": "secret123"})
    assert r_set.status_code == 200
    body = r_set.json()
    assert body["edit_protected"] is True
    assert "edit_lock" not in body

    # Public reads stay open without any token
    assert c.get("/api/venues/v-lock").status_code == 200
    assert c.get("/api/venues/v-lock/manifest?daypart=lunch").status_code == 200
    assert c.get("/feeds/venue/v-lock.xml").status_code == 200

    # Mutations without token or with wrong token -> 401
    assert c.patch("/api/venues/v-lock", json={"profile": {"city": "Austin"}}).status_code == 401
    assert c.patch("/api/venues/v-lock", json={"profile": {"city": "Austin"}}, headers={"X-Venue-Token": "wrong"}).status_code == 401
    assert c.post("/api/venues/v-lock/skip").status_code == 401

    # Mutation with valid token -> 200
    r_ok = c.patch("/api/venues/v-lock", json={"profile": {"city": "Austin"}}, headers={"X-Venue-Token": "secret123"})
    assert r_ok.status_code == 200 and r_ok.json()["profile"]["city"] == "Austin"

    # Unlock with valid current passcode -> edits open again
    r_un = c.post("/api/venues/v-lock/lock", json={"passcode": "", "current_passcode": "secret123"})
    assert r_un.status_code == 200 and r_un.json()["edit_protected"] is False
    assert c.patch("/api/venues/v-lock", json={"profile": {"city": "Boulder"}}).status_code == 200


def test_unconfigured_llm_returns_clean_503_not_500(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("STUDIO_LLM", "preview")
    c = TestClient(A.app)
    r_venue = c.post("/api/venues", json={"name": "Test Taproom"})
    assert r_venue.status_code == 503
    assert "ANTHROPIC_API_KEY" in r_venue.json()["detail"]

    r_auto = c.post("/api/autopilot", json={"count": 1, "run": False})
    assert r_auto.status_code == 503
    assert "ANTHROPIC_API_KEY" in r_auto.json()["detail"]
