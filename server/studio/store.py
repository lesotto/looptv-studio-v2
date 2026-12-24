"""Catalog: assets, venues, recipes, channel switches, playback events. One JSON file, swap for Postgres at scale."""
import json, os, threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("STUDIO_DATA", ROOT / "data")); DATA.mkdir(parents=True, exist_ok=True)
LIB = Path(os.environ.get("STUDIO_LIBRARY", ROOT / "library")); LIB.mkdir(parents=True, exist_ok=True)
_f, _ev, _lock = DATA / "store.json", DATA / "events.jsonl", threading.RLock()
DB = {"assets": {}, "venues": {}, "channels": {}, "tracks": {}, "channel_registry": {}, "intake_items": {}, "audit_log": [], "channel_locks": {}}
if _f.exists(): DB.update(json.loads(_f.read_text()))
EVENTS = [json.loads(l) for l in _ev.read_text().splitlines()] if _ev.exists() else []

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")

def save():
    with _lock:
        t = _f.with_suffix(".tmp"); t.write_text(json.dumps(DB, indent=1)); t.replace(_f)

def put_asset(a):
    with _lock:
        old = DB["assets"].get(a["guid"])
        if old: a["published"] = old["published"]; a["status"] = old["status"] if old["status"] == "approved" else a["status"]
        DB["assets"][a["guid"]] = a; save()
    return a

def log_event(**e):
    e = {"ts": now(), "simulated": False} | e
    with _lock:
        EVENTS.append(e)
        with _ev.open("a") as f: f.write(json.dumps(e) + "\n")

def clear_simulated(vid):
    with _lock:
        EVENTS[:] = [e for e in EVENTS if not (e["simulated"] and e["venue_id"] == vid)]
        _ev.write_text("".join(json.dumps(e) + "\n" for e in EVENTS))
