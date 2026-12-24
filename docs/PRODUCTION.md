# Production stack and cost math

Producer math in the UI prices each piece as if every non-card shot were real motion on the channel's production model, times that channel's retake ratio. Prices are December 2026 list prices.

| Channel | Production video model | $/sec | Retake ratio |
|---------|-----------------------|-------|--------------|
| SkyLoop | Veo 3.1 Lite (Vertex AI) | 0.05 | 2.0 |
| Air Time | Kling 3.0 | 0.112 | 4.0 |
| Loopy Town | MiniMax H3-Lite 768P (+ lipsync-2 $0.05/s) | 0.04 | 2.5 |
| Brain Freeze | LTX-2.3 Fast | 0.06 | 2.0 |
| Synth Stage | Kling 3.0 (+ sync-3 $0.133/s) | 0.112 | 3.0 |

Other inputs: FLUX Klein API images $0.009 each ($0 on Mac mini), Kokoro voices $0 locally, Suno Premier $24/month for 60 downloads (about $0.40 per song).

## Production adapters (STUDIO_MEDIA=cloud)

Code is in `server/studio/providers.py`. Each needs a key in `.env` and one paid test clip (`./run.sh doctor`) before use.

| Engine | Key | API docs |
|---|---|---|
| Kling 3.0 | KLING_API_KEY | https://kling.ai/document-api/api/video/3-0-omni/image-to-video.md |
| Veo 3.1 Lite | GOOGLE_CLOUD_PROJECT | https://ai.google.dev/gemini-api/docs/veo |
| MiniMax H3-Lite | MINIMAX_API_KEY | https://platform.minimax.io/docs/guides/video-generation |
| LTX-2.3 Fast | LTX_API_KEY | https://docs.ltx.io/api-documentation/api-reference/async-video-generation/get-job-status |
| Gemini image | GEMINI_API_KEY | https://ai.google.dev/gemini-api/docs/image-generation |
| Sync lip-sync | SYNC_API_KEY | https://docs.sync.so/api-reference/api/generate-api/get |
| ElevenLabs Music | ELEVENLABS_API_KEY and ELEVENLABS_TV_LICENSE | https://elevenlabs.io/eleven-music-api (self-serve plans exclude film, TV and radio) |

Mac engines: https://github.com/mflux-community/mflux , https://github.com/dgrauet/ltx-2-mlx , https://github.com/hexgrad/kokoro

## Storage layout sent to R2

`public/media/{lane}/{id}.mp4`, `public/thumbs/{lane}/{id}.jpg`, `public/feeds/{channel}.xml`, `venues/{id}/{morning|lunch|evening}.xml`, `venues/{id}/manifest-*.json`, `venues/{id}/agentready_profile.json`, `venues/{id}/recipe.json`

## Sources

- Video API pricing: https://ltx.io/blog/video-generation-api-pricing
- Kling 3.0 API: https://dev.runway.com/learn/kling-3-0-api
- MiniMax H3: https://www.minimax.io/news/minimax-h3-open-source
- Sync Labs models: https://sync.so/docs/models/lipsync
- Image API pricing: https://metaprompt.ai/posts/cheapest-image-generation-apis-per-image
- LTX on Mac: https://ltx.io/blog/how-to-run-ltx-on-a-mac
- M4 Pro benchmarks: https://phosphene.video/benchmarks/m4-pro/
- Local image generation on Apple Silicon: https://blog.akshayworks.com/posts/running-image-gen-locally-apple-silicon
- Suno pricing: https://suno.com/pricing
- Suno API status: https://www.musicbusinessworldwide.com/suno-explores-developer-api-seeking-apps-that-unlock-experiences-generative-music-makes-possible-for-the-first-time/
- YouTube AI disclosure: https://support.google.com/youtube/blog/424874071/updates-to-ai-content-disclosure-and-labels

## Broadcast & delivery profiles

- **Loop TV commercial master (confirm once with Dalibor Franjkic & Marko Turkalj):** 1920x1080 progressive H.264 MP4, 30 fps, 6M video bitrate, AAC 192k / 48 kHz stereo leveled to -16 LUFS, `+faststart`, 1280x720 16:9 JPEG thumbnail, 900s cap (`EXTERNAL_VIDEO_DURATION`). Matching the Loop box profile lets finished FFmpeg clips skip re-encoding in MediaConvert.
- **PBS / NETA broadcast master (separate source render):** 1920x1080 interlaced top-field-first (TFF) 29.97 fps (`30000/1001`) MXF (`mpeg2video` 50M `yuv422p`, `pcm_s24le` 48 kHz stereo leveled to `-24 LKFS`, TP `-2.0`). Rendered directly from the original source file via `python -m studio.convert --lane pbs_clean --full-episode --neta-mxf ...` (never re-encoded from the Loop MP4). Commercial/ad-flagged assets are refused.
- **PBS full-episode exemption:** `pbs_clean` accepts `full_episode=true` (up to `MAX_LONG_FORM_SECONDS`, default 3600s) so 26:46 (1,606s) public-TV episodes are not rejected by the 15-minute commercial cap.
- **Retired platforms:** Muvi One was cancelled December 20, 2026 and is not part of the Loop TV stack.
