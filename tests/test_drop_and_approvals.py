"""Tests for per-channel /drop/{cid} landing zones, partner login locks, approval queue, and visual guide diagrams."""
import json
from pathlib import Path
from fastapi.testclient import TestClient

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
from app import app
from studio import store

client = TestClient(app)

SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
  <channel>
    <title>Partner Test Feed</title>
    <item>
      <guid>partner-drop-guid-001</guid>
      <title>Partner Morning Brief</title>
      <media:content url="https://cdn.example.com/brief.mp4" type="video/mp4" duration="120"/>
      <media:thumbnail url="https://cdn.example.com/brief.jpg"/>
    </item>
  </channel>
</rss>
"""


def test_drop_pages_and_404():
    assert client.get("/drop/fintech").status_code == 200
    assert "Channel Upload Zone" in client.get("/drop/fintech").text
    assert client.get("/drop/tennis-channel").status_code == 200
    assert client.get("/drop/does-not-exist-xyz").status_code == 404


def test_channel_passcode_scrypt_login_and_isolation():
    # Generate random passcode
    r = client.post("/api/channels/fintech/passcode", json={"generate": True}, headers={"X-Operator": "Marko Turkalj"})
    assert r.status_code == 200
    gen = r.json()["generated_passcode"]
    assert gen.startswith("LOOP-")

    # Plaintext passcode MUST NOT be in DB or /info response
    stored = store.DB["channel_locks"]["fintech"]
    assert gen not in json.dumps(stored)
    assert stored["hash"] and stored["salt"]

    info_anon = client.get("/api/drop/fintech/info").json()
    assert info_anon["locked"] is True
    assert info_anon["authenticated"] is False
    assert info_anon["submissions"] == []
    assert gen not in json.dumps(info_anon)

    # Locked XML submission rejected without token
    assert client.post("/api/drop/fintech/xml", json={"xml": SAMPLE_XML}).status_code == 401

    # Wrong passcode rejected
    assert client.post("/api/drop/fintech/login", json={"passcode": "WRONG-CODE"}).status_code == 401

    # Right passcode returns token
    lr = client.post("/api/drop/fintech/login", json={"passcode": gen})
    assert lr.status_code == 200
    tok = lr.json()["token"]
    assert tok

    # Authenticated XML submission succeeds and lands in pending_review (NOT in live MRSS yet!)
    sr = client.post(
        "/api/drop/fintech/xml",
        json={"xml": SAMPLE_XML, "partner": "FINTECH.TV"},
        headers={"X-Channel-Token": tok},
    )
    assert sr.status_code == 200
    assert sr.json()["submitted"] == 1
    guid = sr.json()["items"][0]["guid"]
    assert sr.json()["items"][0]["review_status"] == "pending_review"

    mrss_before = client.get("/api/channels/fintech/mrss.xml").text
    assert "Partner Morning Brief" not in mrss_before

    # Appears in aggregated operator approval queue
    q = client.get("/api/approvals?status=pending_review").json()
    assert any(x["guid"] == guid for x in q["items"])

    # Send Back saves review_note visible on partner's /drop/fintech/info
    sb = client.post(
        f"/api/approvals/{guid}/send-back",
        json={"note": "Please replace intro slate."},
        headers={"X-Operator": "Pete MacKenzie"},
    )
    assert sb.status_code == 200
    info_authed = client.get("/api/drop/fintech/info", headers={"X-Channel-Token": tok}).json()
    assert info_authed["authenticated"] is True
    matched = [x for x in info_authed["submissions"] if x["guid"] == guid]
    assert matched and matched[0]["review_status"] == "needs_fix"
    assert "replace intro slate" in matched[0]["review_note"]

    # Approve moves item to approved, writes audit log, and publishes to normalized Content Hub MRSS
    ap = client.post(
        f"/api/approvals/{guid}/approve",
        json={"note": "Looks great"},
        headers={"X-Operator": "Dalibor Franjkic"},
    )
    assert ap.status_code == 200
    assert ap.json()["item"]["review_status"] == "approved"

    mrss_after = client.get("/api/channels/fintech/mrss.xml").text
    assert "Partner Morning Brief" in mrss_after

    # Clean up lock so subsequent tests see unlocked default
    clr = client.post("/api/channels/fintech/passcode", json={"passcode": ""}, headers={"X-Operator": "Marko Turkalj"})
    assert clr.status_code == 200
    assert clr.json()["locked"] is False


def test_diagrams_api_and_static_assets():
    r = client.get("/api/diagrams")
    assert r.status_code == 200
    diags = r.json()["diagrams"]
    assert len(diags) == 8
    for d in diags:
        img = client.get(d["file"])
        assert img.status_code == 200, f"Missing diagram asset {d['file']}"
        assert img.headers["content-type"].startswith("image/")
