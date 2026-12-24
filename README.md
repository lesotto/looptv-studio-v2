# LoopTV Studio v2

One prompt makes a video. One approval makes it available to every venue playlist. A venue answers a few questions and gets its own promos, scan codes and daily programming.

## Start it

| Where | Command |
|---|---|
| Mac mini (Apple Silicon) | `./setup_mac.sh`, then `./run.sh`, then open http://localhost:8000 |
| Extra Mac minis | `./setup_mac.sh --worker`, set `STUDIO_URL` and `WORKER_TOKEN` in `.env`, then `./run.sh worker` |
| Server | copy `.env.example` to `.env`, add keys, then `docker compose up -d --build` |
| Tests | `cd` here, `pip install pytest`, then `python -m pytest tests -q` |

`./run.sh doctor` renders one still, one clip and one voice line on each ready engine. Run it before relying on an engine.

## What is in it

- **Studio:** nine agents turn one line into a finished video. A person approves it.
- **Venue window:** reads the website, asks at most five questions, makes three 30-second promos and a playlist by time of day. After that, one text box. `embed.html` puts the window on any page.
- **Playlists:** JSON recipes, never copied video. Venue promos and sponsor ads are placed between clips on all channels, only where the clip's rights allow it. The PBS lane never carries inserts.
- **Library:** converts once to 1920x1080 H.264 with a permanent ID. Takes studio videos, partner files, links, live streams, partner feeds and songs. Cuts music videos to the beat.
- **Setup:** what is ready, what is missing, and a rehearsal of what would be sent to screens.

## Feeds

- Venue, in play order: `/feeds/venue/{id}.xml?daypart=morning|lunch|evening`
- Shared channel: `/feeds/channel/{id}.xml`
- Loop Open Player 0.4.0: Business channels, paste the venue feed link, Connect venue.

## Status, stated plainly

| Part | Status |
|---|---|
| Hosted preview engine, venue window, playlists, library, conversion, feeds | Run and checked |
| Mac worker queue | Tested over HTTP with stand-in commands, not on a Mac |
| Kokoro voice command | Run on Linux with Python 3.12. Newer Python writes empty files, so setup pins 3.12 |
| FLUX and LTX commands on a Mac | Written from their docs, not run |
| Kling, Veo, MiniMax, LTX, Gemini, Sync adapters | Request shapes tested against stand-in servers, not real accounts |
| ElevenLabs Music adapter | Written from its docs, not tested |
| Cloudflare R2 upload | Rehearsal only, no keys yet |
| Docker image | Written, not built |

## Before real venues use it

1. Add venue sign-in. Anyone with a venue link can edit it today.
2. Confirm TV rights for every song and partner clip.
3. Each shared channel needs one hour of approved clips before it can go live.
4. Set a public address so scans can be counted through `/q/{id}`. Codes now go straight to the venue's page.
