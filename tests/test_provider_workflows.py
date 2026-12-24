"""Tests for per-provider upload workflows, XML/MRSS document loader, R2 paths, and operator audit log."""
import os, sys, tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

T = Path(tempfile.mkdtemp())
os.environ.setdefault("STUDIO_DATA", str(T / "d"))
os.environ.setdefault("STUDIO_LIBRARY", str(T / "l"))
os.environ.setdefault("STUDIO_RUNS", str(T / "r"))
os.environ.setdefault("STUDIO_MEDIA", "mock")
os.environ.setdefault("CONVERT_PRESET", "ultrafast")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

import pytest
from fastapi.testclient import TestClient
from studio import channels, storage, store, workflows, xml_loader
import app as A


@pytest.fixture(autouse=True)
def clean():
    store.DB.update(assets={}, venues={}, channels={}, tracks={}, intake_items={}, audit_log=[])
    store.EVENTS.clear()
    channels.registry()


def test_real_fintech_feed_xml_if_present():
    p = Path("/workspace/looptv-audit/fintech_feed.xml")
    if not p.exists():
        pytest.skip("Audit fixture not present in CI")
    parsed = xml_loader.parse_mrss(p.read_text(encoding="utf-8", errors="replace"), "fintech")
    assert parsed["total"] >= 1
    assert parsed["valid"] + parsed["warnings"] >= 1
    first = parsed["items"][0]
    assert first["title"] and first["media_url"] and first["guid"].startswith("loop-commercial-")
    assert first["r2_media_key"].startswith("public/media/commercial/")


def test_xml_security_and_validation_rules():
    # XXE / DOCTYPE blocked
    xxe = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "bad">]><rss><channel><item><title>&xxe;</title></item></channel></rss>'
    with pytest.raises(xml_loader.XMLParseError, match="DOCTYPE|ENTITY"):
        xml_loader.parse_mrss(xxe, "fintech")

    # Malformed XML blocked
    with pytest.raises(xml_loader.XMLParseError):
        xml_loader.parse_mrss("<rss><unclosed>", "fintech")

    # Duration formats, expiry, missing media URL, PBS full-episode exemption, PBS interleave conflict
    xml = """<?xml version="1.0"?>
    <rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" xmlns:loop="https://loop.tv/ns/mrss/1.0">
      <channel><title>Mixed Feed</title>
        <item>
          <guid>item-valid</guid><title>Good Spot</title><description>Clean spot</description>
          <media:content url="https://media.example.com/a.mp4" duration="02:30" />
          <media:thumbnail url="https://media.example.com/a.jpg" />
        </item>
        <item>
          <guid>item-expired</guid><title>Old Spot</title><loop:expires>2020-01-01</loop:expires>
          <media:content url="https://media.example.com/old.mp4" duration="60" />
        </item>
        <item>
          <guid>item-long</guid><title>PBS Episode</title>
          <media:content url="https://media.example.com/ep.mp4" duration="00:26:46" />
        </item>
        <item>
          <guid>item-nomedia</guid><title>Broken Item</title>
        </item>
      </channel>
    </rss>"""

    # Commercial channel: 26:46 fails 900s cap, expired fails, missing media fails
    res = xml_loader.parse_mrss(xml, "fintech", full_episode=False)
    assert res["total"] == 4
    by_title = {i["title"]: i for i in res["items"]}
    assert by_title["Good Spot"]["state"] == "valid" and by_title["Good Spot"]["duration"] == 150.0
    assert by_title["Old Spot"]["state"] == "error" and any("Expired" in e for e in by_title["Old Spot"]["errors"])
    assert by_title["PBS Episode"]["state"] == "error" and by_title["PBS Episode"]["duration"] == 1606.0
    assert by_title["Broken Item"]["state"] == "error"

    # PBS clean channel with full_episode=True: 26:46 passes!
    pbs = channels.create({"name": "RMPBS Clean Test", "lane": "pbs_clean"})
    res_pbs = xml_loader.parse_mrss(xml, pbs["id"], full_episode=True)
    by_t_pbs = {i["title"]: i for i in res_pbs["items"]}
    assert by_t_pbs["PBS Episode"]["state"] in ("valid", "warning")
    assert by_t_pbs["PBS Episode"]["allow_interleave"] is False


def test_xml_import_dedupe_mrss_export_and_audit_log():
    c = TestClient(A.app)
    # Parse via multipart upload
    sample = c.get("/api/xml/sample").json()["xml"]
    r_parse = c.post("/api/xml/parse", files={"file": ("fintech.xml", sample.encode(), "application/xml")}, data={"channel_id": "fintech"})
    assert r_parse.status_code == 200 and r_parse.json()["total"] == 2

    # Import with operator attribution
    r_imp = c.post("/api/xml/import", json={"xml": sample, "channel_id": "fintech", "operator": "Pete MacKenzie"})
    assert r_imp.status_code == 200
    body = r_imp.json()
    assert body["imported"] == 2 and body["duplicates"] == 0

    # Re-importing same XML deduplicates cleanly
    r_dup = c.post("/api/xml/import", json={"xml": sample, "channel_id": "fintech"}, headers={"X-Operator": "Dalibor Franjkic"})
    assert r_dup.status_code == 200 and r_dup.json()["imported"] == 0 and r_dup.json()["duplicates"] == 2

    # Export normalized Loop MRSS v1 XML and verify valid XML round-trip
    r_xml = c.get("/api/channels/fintech/mrss.xml")
    assert r_xml.status_code == 200
    root = ET.fromstring(r_xml.text)
    assert len(root.findall(".//item")) == 2

    # Audit log recorded both operators
    audit = c.get("/api/audit?channel_id=fintech").json()
    assert audit["total"] == 2
    assert {e["actor"] for e in audit["events"]} == {"Pete MacKenzie", "Dalibor Franjkic"}


def test_provider_workflow_and_r2_presign_honest_fallback(monkeypatch):
    for k in ("R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "R2_PUBLIC_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    c = TestClient(A.app)

    # Overview & per-channel workflow
    ov = c.get("/api/workflows").json()
    assert ov["r2"]["configured"] is False and ov["r2"]["mode"] == "staged_local"
    assert "Marko Turkalj" in ov["operators"] and "John Dulay" in ov["operators"]

    wf = c.get("/api/workflows/channel/tennis-channel").json()
    assert wf["workflow"]["code"] == "path_b_drop"
    assert len(wf["stepper"]) == 6
    assert "public/feeds/tennis-channel.xml" in wf["canonical_paths"]["feed_key"]

    # Presign gracefully reports unconfigured R2 + canonical intake key
    ps = c.post("/api/storage/presign", json={"channel_id": "tennis-channel", "filename": "match.mp4"}).json()
    assert ps["configured"] is False and ps["mode"] == "staged_local"
    assert ps["intake_key"].startswith("channels/tennis-channel/intake/")
    assert len(ps["missing"]) == 5
