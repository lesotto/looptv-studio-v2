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
| Docker image | Built and running on Vercel container runtime (with FFmpeg) |
| PBS / NETA broadcast master export | Tested end-to-end with FFmpeg (29.97 fps interlaced TFF MXF, PCM 48 kHz, -24 LKFS) |
| Per-venue edit passcode lock | Built and tested (opt-in per venue via `POST /api/venues/{id}/lock`, scrypt-hashed) |

## Before real venues use it

1. Set a venue edit passcode in each live venue window (per-venue scrypt passcode protection is built in; full SSO/user accounts remain optional for multi-tenant scale).
2. Confirm TV rights for every song and partner clip.
3. Each shared channel needs one hour of approved clips before it can go live.
4. Set `PUBLIC_BASE_URL` so QR codes route through `/q/{id}` and count scans (when unset, codes gracefully point directly to the venue's page).

## Release notes (December 24, 2026)

- **Convert-once hardening & dry-run preflight:** `POST /api/library/dry-run` validates metadata, ISO expiry dates, and PBS lane rules before encoding; silent video clips get silent stereo (`anullsrc`); partner artwork pads cleanly onto a 1280x720 16:9 navy matte JPEG.
- **Separate PBS / NETA broadcast master export:** `convert.export_pbs_neta_master()` and CLI `--neta-mxf` render a separate 1920x1080 29.97 fps interlaced top-field-first MXF (`mpeg2video` 50M, `pcm_s24le` 48 kHz at `-24 LKFS`) directly from the original source file and refuse commercial/ad-flagged assets.
- **PBS full-episode exemption:** Standard commercial clips keep the 900s (15-min) cap (pending confirmation with Dalibor Franjkic & Marko Turkalj), while `pbs_clean` supports `full_episode=true` / `--full-episode` (up to `MAX_LONG_FORM_SECONDS`, default 3600s) so 26:46 broadcast episodes pass cleanly.
- **Public QR scan tracking & analytics:** Setting `PUBLIC_BASE_URL` routes promo QR codes through `{PUBLIC_BASE_URL}/q/{id}`, logs scans on redirect, and exposes aggregated stats at `GET /api/analytics/scans`.
- **Per-venue edit passcode protection:** Venues can enable/change/remove an edit passcode (`POST /api/venues/{id}/lock`, verified via `X-Venue-Token`) while keeping public views, embeds, and screen feeds open.
- **Setup & readiness upgrades:** `GET /api/readiness` and the Setup UI surface the Loop commercial target spec (with Dalibor/Marko confirmation reminder), PBS/NETA broadcast spec, 1-hour channel launch meters, `PUBLIC_BASE_URL` status, venue protection counts, and note that Muvi One was cancelled Dec 20, 2026.
- **Graceful unconfigured-LLM errors:** `POST /api/venues` and `POST /api/autopilot` return a clear HTTP 503 with setup guidance when `ANTHROPIC_API_KEY` / Ollama are not configured, rather than a raw HTTP 500.

## Channels & partner feeds (December 24, 2026)

- The **Channels** tab lists all 53 unique channels live on loop.tv (from the program guide snapshot "FinTech 07122026", updated Dec 7, 2026 MT), the five Studio AI channels, and any channel or partner feed added by hand.
- Each channel records how its content arrives: direct MRSS feed (Path A), the legacy Vimeo Showcase path (Path B), the Loop EPG, or made in the Studio. Feed URLs stay empty until someone pastes the real one. **Check feed** reads the MRSS feed and counts its items without downloading video.
- **In playlists** makes a Loop channel available in venue playlist recipes. **Add to playlist** places it in a venue's morning, lunch, evening or all-day mix. A commercial channel cannot be added to a PBS clean venue playlist, and PBS clean channels never allow inserts.
- API: `GET /api/channels` (filters `category`, `intake_path`, `q`, `origin`), `POST /api/channels`, `PATCH /api/channels/{id}`, `POST /api/channels/{id}/add-to-playlist`, `POST /api/channels/{id}/sync`, `POST /api/channels/sync-epg-preview`.
- The look matches loop.tv: midnight navy, pink-to-purple gradient and the official Loop TV logo.
