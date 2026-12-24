"""python -m studio.doctor            what is ready on this machine
python -m studio.doctor --clip      also render ONE test still, one 4 s clip and one voice line per ready engine"""
import asyncio, sys, time
from pathlib import Path
from . import media, providers

async def main():
    r = providers.readiness()
    for g in ("local", "cloud", "delivery"):
        print(f"\n{g.upper()}")
        for x in r[g]: print(f"  [{'ready' if x['ready'] else ' --- '}] {x['name']:<24} {x['does']:<36} {'' if x['ready'] else x['fix']}")
    if "--clip" not in sys.argv: return
    out = Path("doctor_out"); out.mkdir(exist_ok=True)
    still = media._mock_png("doctor")
    async def go(name, fn, ext):
        t = time.time()
        try:
            b = await fn; (out / (name + ext)).write_bytes(b); print(f"  PASS {name}: {len(b)//1024} KB in {time.time()-t:.0f}s")
        except Exception as e: print(f"  FAIL {name}: {e}")
    lt = providers.local_tools(); print("\nTEST RENDERS")
    if lt["image"]: await go("mac_image", providers.run_local("image", prompt="red mountain bike on desert rock at sunrise, photoreal"), ".png")
    if lt["video"]: await go("mac_video", providers.run_local("video", {"image": still}, prompt="slow push in", frames=97), ".mp4")
    if lt["voice"]: await go("mac_voice", providers.run_local("voice", text="Loop TV is on the air.", voice="af_heart"), ".wav")
    for m, fn in providers.VIDEO.items():
        if not providers.video_missing(m): await go(m, fn("slow cinematic push in", still, 4), ".mp4")
    if providers.E("GEMINI_API_KEY"): await go("gemini_image", providers.gemini_image("red mountain bike, photoreal"), ".png")

asyncio.run(main())
