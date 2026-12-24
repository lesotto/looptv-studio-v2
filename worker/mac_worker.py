#!/usr/bin/env python3
"""Turns any Mac mini into a render node for LoopTV Studio. It only makes outbound calls.
  STUDIO_URL=http://studio-mac.local:8000 WORKER_TOKEN=... python worker/mac_worker.py"""
import asyncio, base64, os, socket, sys
from pathlib import Path
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
from studio import providers

URL, NAME = os.environ.get("STUDIO_URL", "http://localhost:8000").rstrip("/"), os.environ.get("WORKER_NAME", socket.gethostname())
H = {"X-Worker-Token": os.environ["WORKER_TOKEN"]}

async def main():
    tools = [k for k, v in providers.local_tools().items() if v]
    print(f"{NAME} ready for: {', '.join(tools) or 'nothing yet, run ./setup_mac.sh'}"); busy = False
    async with httpx.AsyncClient(timeout=120, headers=H) as c:
        async def beat(j):
            while True:
                await asyncio.sleep(15); await c.post(f"{URL}/api/worker/claim", json={"name": NAME, "tools": tools, "beat": True})
        while True:
            try:
                j = (await c.post(f"{URL}/api/worker/claim", json={"name": NAME, "tools": tools})).raise_for_status().json().get("job")
                if not j: await asyncio.sleep(2); continue
                print("rendering", j["kind"], j["id"]); hb = asyncio.create_task(beat(j))
                try: body = {"ok": True, "data": base64.b64encode(await providers.run_local(j["kind"], {k: base64.b64decode(v) for k, v in j["files"].items()}, **j["args"])).decode()}
                except Exception as e: body = {"ok": False, "error": str(e)[:300]}
                finally: hb.cancel()
                await c.post(f"{URL}/api/worker/{j['id']}/done", json=body)
            except (httpx.HTTPError, OSError) as e: print("studio unreachable, retrying:", e); await asyncio.sleep(5)
asyncio.run(main())
