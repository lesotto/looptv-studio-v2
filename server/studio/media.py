"""Render providers. The pipeline calls image(), video(), voice(); the profile decides who executes.

STUDIO_MEDIA profiles:
  preview - Perplexity-hosted models (used by the live demo)
  mock    - ffmpeg/PIL placeholders, zero cost, for testing the editor
  macmini - FLUX.2 Klein, LTX-2.3 and Kokoro on this Mac or on a connected Mac worker
  cloud   - production APIs, one model per channel (see providers.py)
The engine can also be chosen per run.
"""
import asyncio, os, subprocess, tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

PROFILE = os.environ.get("STUDIO_MEDIA", "preview")
ASSETS = Path(__file__).resolve().parent.parent / "assets"
FONT_BOLD = str(ASSETS / "fonts" / "Montserrat-Bold.ttf")

# --------------------------------------------------------------- preview (hosted)
async def _preview_image(prompt, ref_bytes, model):
    from .generate_image import generate_image
    return await generate_image(prompt, image_bytes=ref_bytes, image_media_type="image/jpeg" if ref_bytes else None,
                                aspect_ratio="16:9", model=model)

async def _preview_video(motion_prompt, still_bytes, seconds, model):
    from .generate_video import generate_video
    return await generate_video(motion_prompt, image_bytes=still_bytes, image_media_type="image/png",
                                duration=seconds, audio=False, model=model)

async def _preview_voice(text, voice):
    from .generate_audio import generate_audio
    return await generate_audio(text, voice=voice)

# --------------------------------------------------------------- mock
def _mock_png(label: str, w=1920, h=1080) -> bytes:
    import hashlib, io
    hue = int(hashlib.md5(label.encode()).hexdigest()[:2], 16)
    img = Image.new("RGB", (w, h), (20 + hue // 4, 24, 40 + hue // 3))
    d = ImageDraw.Draw(img)
    for i in range(0, w, 120):
        d.line([(i, 0), (i - 400, h)], fill=(40 + hue // 3, 50, 80), width=3)
    f = ImageFont.truetype(FONT_BOLD, 54)
    d.text((80, h // 2 - 40), "MOCK RENDER", font=f, fill=(255, 120, 90))
    d.text((80, h // 2 + 40), label[:60], font=ImageFont.truetype(FONT_BOLD, 34), fill=(230, 230, 240))
    b = io.BytesIO(); img.save(b, "PNG"); return b.getvalue()

def _run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

async def _mock_video(still_bytes, seconds):
    with tempfile.TemporaryDirectory() as t:
        src, out = Path(t, "s.png"), Path(t, "o.mp4")
        src.write_bytes(still_bytes)
        await asyncio.to_thread(_run, ["ffmpeg", "-y", "-loop", "1", "-i", str(src), "-t", str(seconds),
                                       "-vf", "scale=1920:1080,zoompan=z='1+0.002*on':d=1:s=1920x1080:fps=30",
                                       "-pix_fmt", "yuv420p", str(out)])
        return out.read_bytes()

async def _mock_voice(text):
    with tempfile.TemporaryDirectory() as t:
        out = Path(t, "v.mp3")
        dur = max(1.5, len(text.split()) * 0.38)
        await asyncio.to_thread(_run, ["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency=330:duration={dur}",
                                       "-af", "volume=0.08", str(out)])
        return out.read_bytes()

# --------------------------------------------------------------- public interface
from contextvars import ContextVar
from . import providers
from .catalog import CHANNELS, PREVIEW_STACK, VIDEO_MODELS

ENGINE: ContextVar[str | None] = ContextVar("engine", default=None)     # set per run by the pipeline
CHANNEL: ContextVar[str] = ContextVar("channel", default="loopytown")
ENGINES = {"preview": "Hosted preview", "macmini": "Mac mini (local)", "cloud": "Production cloud", "mock": "Test pattern"}
def engine(): return ENGINE.get() or PROFILE

def missing(name: str, channel: str | None = None) -> list[str]:
    """What stands between this engine and a render, in plain words."""
    r = providers.readiness()
    if name == "macmini": return [f"{x['name']}: {x['fix']}" for x in r["local"] if not x["ready"]]
    if name == "cloud":
        models = [CHANNELS[channel]["production_video_model"]] if channel in CHANNELS else list(providers.VIDEO)
        out = [f"{x['name']}: {x['fix']}" for x in r["cloud"] if not x["ready"] and x["id"] in models + ["image"]]
        return out + ([] if r["local"][2]["ready"] else ["Kokoro voice: run ./setup_mac.sh --voice-only on the server"])
    return [] if name in ENGINES else [f"Unknown engine {name}"]

def stack() -> dict:
    e = engine()
    if e == "macmini": return {"image": "FLUX.2 Klein on Mac", "video": "LTX-2.3 on Mac", "tts": "Kokoro on Mac"}
    if e == "cloud": return {"image": "Gemini image", "video": VIDEO_MODELS[CHANNELS[CHANNEL.get()]["production_video_model"]]["label"], "tts": "Kokoro"}
    if e == "mock": return {"image": "test pattern", "video": "test pattern", "tts": "test tone"}
    return PREVIEW_STACK

async def image(prompt: str, ref_bytes: bytes | None = None, model: str = "nano_banana_2") -> bytes:
    e = engine()
    if e == "mock": return _mock_png(prompt)
    if e == "macmini":
        return await (providers.mac("image_ref", {"ref": ref_bytes}, prompt=prompt) if ref_bytes else providers.mac("image", prompt=prompt))
    if e == "cloud": return await providers.gemini_image(prompt, ref_bytes)
    return await _preview_image(prompt, ref_bytes, model)

async def video(motion_prompt: str, still_bytes: bytes, seconds: int, model: str = "veo_3_1_fast") -> bytes:
    seconds = min([4, 6, 8], key=lambda s: abs(s - seconds))
    e = engine()
    if e == "mock": return await _mock_video(still_bytes, seconds)
    if e == "macmini":
        return await providers.mac("video", {"image": still_bytes}, prompt=motion_prompt, frames=providers.frames_for(seconds))
    if e == "cloud": return await providers.VIDEO[CHANNELS[CHANNEL.get()]["production_video_model"]](motion_prompt, still_bytes, seconds)
    return await _preview_video(motion_prompt, still_bytes, seconds, model)

async def voice(text: str, voice_name: str, local_voice: str = "af_heart") -> bytes:
    e = engine()
    if e == "mock": return await _mock_voice(text)
    if e in ("macmini", "cloud"): return await providers.mac("voice", text=text, voice=local_voice)
    return await _preview_voice(text, voice_name)
