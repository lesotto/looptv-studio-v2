"""python seed.py [folder of finished v1 runs]   loads finished videos and one sample sponsor ad."""
import sys, shutil, json, tempfile
from pathlib import Path
from studio import convert, pipeline, store, venue, editor
from studio.store import DB, LIB

if len(sys.argv) > 1:
    for d in Path(sys.argv[1]).iterdir():
        if (d / "final.mp4").exists() and not (pipeline.RUNS_DIR / d.name).exists(): shutil.copytree(d, pipeline.RUNS_DIR / d.name)
pipeline.load_runs()
for r in pipeline.RUNS.values():
    d = pipeline.RUNS_DIR / r["id"]
    if r["status"] in ("awaiting_approval", "approved") and not r.get("asset_guid") and not r.get("venue_id"):
        a = store.put_asset(convert.convert(d / "final.mp4", LIB, pipeline.asset_meta(r), artwork=d / "thumbnail.jpg"))
        r["asset_guid"] = a["guid"]; r["status"] = "approved"; r["approved"] = True; pipeline.Run(r).save(); print("asset", a["title"])
if not any(a["slot_type"] == "network_ad" for a in DB["assets"].values()):
    prof = {"name": "Loop TV Advertising", "brand": {"primary": "#10233f", "accent": "#ff7a5c"}}
    p = venue._clean_promo({"title": "Sample sponsor ad", "kicker": "Sample sponsor slot", "headline": "Your brand on this screen", "lines": ["Seen while people wait, eat and watch", "Booked by daypart and venue type"], "cta": "Advertise with Loop TV"}, prof)
    still = next((pipeline.RUNS_DIR / r["id"] / "s1.png" for r in pipeline.RUNS.values() if (pipeline.RUNS_DIR / r["id"] / "s1.png").exists()), None)
    with tempfile.TemporaryDirectory() as t:
        t = Path(t); photo = still.read_bytes() if still else __import__("studio.media", fromlist=["x"])._mock_png("sponsor")
        venue._render(p, prof, photo, None, True, t)
        a = convert.convert(t / "promo.mp4", LIB, {"title": "Sample sponsor ad", "description": "House sample that shows where a sponsor ad plays.", "channel": "network_ads", "rights_holder": "Loop TV", "rights_cleared": True, "slot_type": "network_ad", "qr_target": "https://loop.tv", "ai_generated": True, "status": "approved", "source": "house"})
        a["sample"] = True; store.put_asset(a); print("sample ad ready")
