"""Channels, characters, model prices and run limits for LoopTV Studio.

Prices are vendor list prices checked December 2026 (see docs/SOURCES.md).
Every cost the system shows is computed from this file, so update it here.
"""

CHANNELS = {
    "skyloop": {
        "name": "SkyLoop",
        "format": "Drone music videos",
        "look": "photoreal cinematic aerial drone and FPV footage, golden-hour light, film color grade, no people in frame",
        "audio": "music bed, no narration unless asked",
        "production_video_model": "veo_3_1_lite",
        "retake_ratio": 2.0,
        "disclosure_required": True,
        "reference": "skyloop-look.jpg",
    },
    "airtime": {
        "name": "Air Time",
        "format": "Stunts: bike flips, ski tricks, acrobatics",
        "look": "photoreal action-sports broadcast look, high shutter speed, low dramatic angles, unbranded gear, faces hidden by goggles or helmets",
        "audio": "driving music bed, short hype narration",
        "production_video_model": "kling_3_0",
        "retake_ratio": 4.0,
        "disclosure_required": True,
        "reference": "air-time-riders.jpg",
    },
    "loopytown": {
        "name": "Loopy Town",
        "format": "Cartoons and crazy characters",
        "look": "high-end 3D animated feature-film style, soft global illumination, vivid tasteful color, original characters only",
        "audio": "character voices plus playful music bed",
        "production_video_model": "minimax_h3_lite",
        "retake_ratio": 2.5,
        "disclosure_required": False,
        "reference": "loopy-town-cast.jpg",
    },
    "brainfreeze": {
        "name": "Brain Freeze",
        "format": "Trivia channel",
        "look": "clean premium broadcast game-show set, teal and magenta LED light, glossy reflections",
        "audio": "host voice reads each question and answer over a light bed",
        "production_video_model": "ltx_2_3_fast",
        "retake_ratio": 2.0,
        "disclosure_required": True,
        "reference": "quinn-calloway.jpg",
    },
    "synthstage": {
        "name": "Synth Stage",
        "format": "Music videos starring synthetic artists",
        "look": "photoreal music-video cinematography, shallow depth of field, neon rim light, rain-slick night city",
        "audio": "original song (Suno lane) with lip-synced performance shots",
        "production_video_model": "kling_3_0",
        "retake_ratio": 3.0,
        "disclosure_required": True,
        "reference": "nova-vale.jpg",
    },
}

# Recurring cast. look text is pasted verbatim into every image prompt for consistency.
CHARACTERS = {
    "Nova Vale": {"channel": "synthstage", "ref": "nova-vale.jpg",
                   "look": "fictional synthetic pop artist, woman in her early 20s, long platinum braids, iridescent holographic jacket, silver rings",
                   "voice_preview": "aoede", "voice_local": "af_heart"},
    "Quinn Calloway": {"channel": "brainfreeze", "ref": "quinn-calloway.jpg",
                        "look": "fictional trivia host, stylized photoreal woman in her 30s, sleek silver bob haircut, tailored navy suit",
                        "voice_preview": "kore", "voice_local": "af_bella"},
    "Chef Inko": {"channel": "loopytown", "ref": "loopy-town-cast.jpg",
                   "look": "lanky purple cartoon octopus with a tiny white chef hat and apron, huge expressive eyes",
                   "voice_preview": "puck", "voice_local": "am_puck"},
    "Bolt": {"channel": "loopytown", "ref": "loopy-town-cast.jpg",
              "look": "round orange cartoon robot with big glowing cyan LED eyes and stubby arms",
              "voice_preview": "fenrir", "voice_local": "am_echo"},
    "Spike": {"channel": "loopytown", "ref": "loopy-town-cast.jpg",
               "look": "grumpy green cartoon cactus wearing black sunglasses, riding a wooden skateboard",
               "voice_preview": "charon", "voice_local": "am_onyx"},
    "Rook": {"channel": "airtime", "ref": "air-time-riders.jpg",
              "look": "fictional mountain biker in a matte-black full-face helmet and plain charcoal riding kit, black bike",
              "voice_preview": "orus", "voice_local": "am_adam"},
    "Juniper": {"channel": "airtime", "ref": "air-time-riders.jpg",
                 "look": "fictional freestyle skier in a plain forest-green jacket, white helmet and mirrored goggles",
                 "voice_preview": "leda", "voice_local": "af_nicole"},
}

# $ per second of finished generated video, 1080p unless noted, audio off.
VIDEO_MODELS = {
    "veo_3_1_lite":   {"label": "Veo 3.1 Lite (Vertex AI)", "usd_per_sec": 0.05,  "where": "cloud"},
    "kling_3_0":      {"label": "Kling 3.0 (Kling API)",    "usd_per_sec": 0.112, "where": "cloud"},
    "minimax_h3_lite":{"label": "MiniMax H3-Lite 768P",     "usd_per_sec": 0.04,  "where": "cloud"},
    "ltx_2_3_fast":   {"label": "LTX-2.3 Fast (LTX API)",   "usd_per_sec": 0.06,  "where": "cloud"},
    "ltx_local":      {"label": "LTX-2.5 Fast on Mac mini", "usd_per_sec": 0.0,   "where": "mac_mini"},
}
OTHER_PRICES = {
    "image_flux_klein_api": 0.009,   # per 1K image (FLUX 3 Klein); local FLUX.2 Klein is free
    "lipsync_2_per_sec": 0.05,       # Sync Labs lipsync-2 (upper bound)
    "sync_3_per_sec": 0.133,         # Sync Labs sync-3 (upper bound)
    "voice_local": 0.0,              # Kokoro / Voicebox on Mac mini
    "music_suno_premier_month": 24.0,
}

# Hosted-preview stack (Perplexity model API) used by the live demo server.
PREVIEW_STACK = {
    "llm": "claude_sonnet_5_5",
    "image": "nano_banana_2",
    "video": "veo_3_1_fast",
    "tts": "gemini_2_5_pro_tts",
}

LIMITS = {
    "max_video_clips_per_run": 2,   # user-approved default cap for the hosted preview
    "max_images_per_run": 8,
    "max_voice_lines_per_run": 10,
    "max_shots": 7,
    "target_seconds_min": 20,
    "target_seconds_max": 45,
    "qa_retake_rounds": 1,          # QA may send back up to N rounds of still retakes
    "slate_max": 5,
}
