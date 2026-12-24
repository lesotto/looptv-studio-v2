"""Channels & partner feeds inventory (Dec 24, 2026)."""
import os, sys, tempfile
from pathlib import Path
T = Path(tempfile.mkdtemp())
os.environ.setdefault("STUDIO_DATA", str(T / "d")); os.environ.setdefault("STUDIO_LIBRARY", str(T / "l")); os.environ.setdefault("STUDIO_RUNS", str(T / "r"))
os.environ.setdefault("STUDIO_MEDIA", "mock"); os.environ.setdefault("CONVERT_PRESET", "ultrafast")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import pytest
from fastapi.testclient import TestClient
from studio import channels, playlist, store
import app as A

@pytest.fixture(autouse=True)
def clean():
    store.DB.update(assets={}, venues={}, channels={}, tracks={}); store.EVENTS.clear()

def ven(i="v1", **r):
    v = {"id": i, "sample": False, "status": "live", "profile": {"name": i}, "photos": [], "chat": [], "recipe": playlist.clean_recipe(r)}
    store.DB["venues"][i] = v; return v

def test_seed_has_53_unique_live_channels_and_aliases():
    reg = channels.registry()
    live = [c for c in reg.values() if c["source_origin"] == "loop_live_epg"]
    assert len(live) == 53
    assert len({c["loop_content_id"] for c in live}) == 53
    assert len({c["id"] for c in live}) == 53
    assert not {c["id"] for c in live} & {"skyloop", "airtime", "loopytown", "brainfreeze", "synthstage", "partner", "music", "live"}
    assert sum(1 for c in reg.values() if c["source_origin"] == "studio_ai") == 5
    cs = reg["cinematic-skies"]; assert cs["name"] == "Cinematic Skies" and "Cinematic Sites" in cs["aliases"]
    assert "SoapBox" in reg["soapbox"]["aliases"]
    assert reg["tennis-channel"]["intake_path"] == "vimeo_showcase" and reg["fintech"]["intake_path"] == "mrss"
    assert all(c["feed_url"] == "" for c in live)  # no invented feed URLs
    cats = {}
    for c in live: cats[c["category"]] = cats.get(c["category"], 0) + 1
    assert cats == {"Music": 5, "Action & Adventure": 4, "Travel & Places": 16, "Nature & Wildlife": 11, "Lifestyle & Culture": 13, "News": 1, "Kids & Family": 2, "Featured": 1}

def test_operator_edits_survive_reseed():
    channels.registry()["gopro"]["notes"] = "keep me"
    channels.registry()
    assert channels.registry()["gopro"]["notes"] == "keep me"
    channels.registry()["gopro"]["notes"] = ""

def test_get_channels_filters():
    c = TestClient(A.app)
    d = c.get("/api/channels").json()
    assert d["summary"]["live_epg"] == 53 and d["summary"]["studio_ai"] == 5 and len(d["channels"]) == 58
    assert {p["name"] for p in d["partner_sources"]} >= {"Airvuz", "FINTECH.TV", "USA Today", "AOL", "Tennis Channel"}
    assert len(c.get("/api/channels?category=Music").json()["channels"]) == 5
    vim = c.get("/api/channels?intake_path=vimeo_showcase").json()["channels"]; assert [x["id"] for x in vim] == ["tennis-channel"]
    assert [x["id"] for x in c.get("/api/channels?q=cinematic sites").json()["channels"]] == ["cinematic-skies"]
    assert len(c.get("/api/channels?origin=studio_ai").json()["channels"]) == 5

def test_create_and_patch_enforce_pbs_guardrail():
    c = TestClient(A.app)
    r = c.post("/api/channels", json={"name": "PBS Nature Hour", "lane": "pbs_clean", "allow_interleave": True})
    assert r.status_code == 200 and r.json()["allow_interleave"] is False and r.json()["lane"] == "pbs_clean"
    cid = r.json()["id"]
    assert c.patch(f"/api/channels/{cid}", json={"allow_interleave": True}).status_code == 400
    assert c.patch("/api/channels/gopro", json={"feed_url": "not a url"}).status_code == 400
    ok = c.patch("/api/channels/gopro", json={"feed_url": "https://feeds.example.org/gopro.xml", "provider": "GoPro"})
    assert ok.status_code == 200 and ok.json()["feed_url"] == "https://feeds.example.org/gopro.xml" and ok.json()["name"] == "GoPro"
    c.patch("/api/channels/gopro", json={"feed_url": ""})
    assert c.patch("/api/channels/nope", json={"notes": "x"}).status_code == 404

def test_add_to_playlist_wires_channel_and_respects_lanes():
    c = TestClient(A.app)
    v = ven("v1")
    assert "pop-feels" not in playlist.all_channels()
    r = c.post("/api/channels/pop-feels/add-to-playlist", json={"venue_id": "v1", "daypart": "evening", "weight": 30})
    assert r.status_code == 200, r.text
    assert v["recipe"]["dayparts"]["evening"]["channels"]["pop-feels"] == 30
    assert "pop-feels" in playlist.all_channels() and playlist.channel_status()["pop-feels"]["name"] == "Pop Feels"
    assert playlist.clean_recipe(v["recipe"])["dayparts"]["evening"]["channels"].get("pop-feels") == 30
    store.DB["assets"]["pf1"] = {"guid": "pf1", "title": "Pop", "description": "d", "channel": "pop-feels", "lane": "commercial", "rights_holder": "x", "rights_cleared": True,
        "explicit": False, "allow_interleave": True, "venue_id": None, "expires": None, "slot_type": "content", "dayparts": [], "status": "approved",
        "published": store.now(), "duration": 60, "bytes": 1, "media_key": "a", "thumb_key": "b", "qr_target": None}
    m = playlist.compile_manifest(v, "evening", 30)
    assert "pf1" in {i["guid"] for i in m["items"]}
    assert "Pop Feels" in c.get("/feeds/channel/pop-feels.xml").text
    # remove with weight 0
    assert c.post("/api/channels/pop-feels/add-to-playlist", json={"venue_id": "v1", "daypart": "evening", "weight": 0}).status_code == 200
    assert "pop-feels" not in v["recipe"]["dayparts"]["evening"]["channels"]
    # PBS guardrail
    ven("pbs", lane="pbs_clean")
    bad = c.post("/api/channels/gopro/add-to-playlist", json={"venue_id": "pbs", "daypart": "lunch", "weight": 20})
    assert bad.status_code == 409 and "PBS clean" in bad.json()["detail"]

def test_sync_handles_missing_url_vimeo_and_real_feed():
    c = TestClient(A.app)
    miss = c.post("/api/channels/soothe/sync").json(); assert miss["ok"] is False and miss["state"] == "missing_url"
    vim = c.post("/api/channels/tennis-channel/sync").json(); assert vim["state"] == "missing_url" and "Vimeo" in vim["message"]
    xml = b'<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel><item><title>a</title><media:content url="https://x/a.mp4"/></item><item><title>b</title></item></channel></rss>'
    res = channels.check_feed("fintech", fetch=lambda u: xml)  # fintech has no URL yet
    assert res["state"] == "missing_url"
    channels.update("fintech", {"feed_url": "https://feeds.example.org/fintech.xml"})
    res = channels.check_feed("fintech", fetch=lambda u: xml)
    assert res["ok"] and res["items"] == 2 and res["items_with_media"] == 1
    bad = channels.check_feed("fintech", fetch=lambda u: b"<html>nope")
    assert bad["ok"] is False and bad["state"] == "not_xml"
    channels.update("fintech", {"feed_url": ""})
    epg = channels.refresh_epg(fetch=lambda u: (_ for _ in ()).throw(OSError("offline")))
    assert epg["ok"] is False and "snapshot" in epg

def test_logo_is_served():
    os.environ["STUDIO_WEB"] = "1"
    from fastapi.staticfiles import StaticFiles
    web = Path(__file__).resolve().parent.parent / "web"
    assert (web / "loop-logo.png").exists()
    mounted = any(getattr(r, "name", "") == "web" for r in A.app.routes)
    if not mounted: A.app.mount("/", StaticFiles(directory=str(web), html=True), name="web")
    c = TestClient(A.app)
    r = c.get("/loop-logo.png"); assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    home = c.get("/").text; assert "loop-logo.png" in home and 'href="#channels"' in home and "channels.js" in home
    assert c.get("/channels.js").status_code == 200
