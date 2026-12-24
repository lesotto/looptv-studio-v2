"""The Editor: deterministic ffmpeg assembly. 1920x1080, 30 fps, H.264 + AAC.

Per shot: hero clips are scaled/trimmed, stills get a slow push (zoompan), cards are
designed in PIL. Every shot gets a muted-venue caption, the LOOPTV STUDIO bug and,
when required, an AI-generated label. Voice lines are placed at shot start times over
a music bed (placeholder pad until the Suno / licensed track is dropped in).
"""
import asyncio, io, subprocess, textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FONT = str(ASSETS / "fonts" / "Montserrat-Regular.ttf")
FONT_BOLD = str(ASSETS / "fonts" / "Montserrat-Bold.ttf")
W, H, FPS = 1920, 1080, 30
CORAL = (255, 94, 77)


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + p.stderr.decode()[-600:])
    return p.stdout


def probe_duration(path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    try:
        return float(out.decode().strip())
    except ValueError:
        return 0.0


def fit_cover(img: Image.Image) -> Image.Image:
    img = img.convert("RGB")
    s = max(W / img.width, H / img.height)
    img = img.resize((int(img.width * s + 1), int(img.height * s + 1)), Image.LANCZOS)
    l, t = (img.width - W) // 2, (img.height - H) // 2
    return img.crop((l, t, l + W, t + H))


def render_card(bg_bytes: bytes | None, text: str, kicker: str, out: Path, choices=None, answer_index=None):
    """Designed text card: blurred darkened background, big type, optional trivia choices."""
    if bg_bytes:
        bg = fit_cover(Image.open(io.BytesIO(bg_bytes))).filter(ImageFilter.GaussianBlur(6))
    else:
        bg = Image.new("RGB", (W, H), (14, 16, 24))
    shade = Image.new("RGB", (W, H), (8, 10, 18))
    img = Image.blend(bg, shade, 0.62)
    d = ImageDraw.Draw(img)
    d.rectangle([120, 150, 132, 230], fill=CORAL)
    d.text((160, 160), kicker.upper(), font=ImageFont.truetype(FONT_BOLD, 40), fill=CORAL)
    big = ImageFont.truetype(FONT_BOLD, 84 if len(text) < 60 else 66)
    y = 280
    for line in textwrap.wrap(text, 30 if len(text) < 60 else 38)[:4]:
        d.text((150, y), line, font=big, fill=(245, 245, 250))
        y += big.size + 18
    if choices:
        f = ImageFont.truetype(FONT_BOLD, 44)
        y += 40
        for i, c in enumerate(choices[:4]):
            x = 150 + (i % 2) * 820
            yy = y + (i // 2) * 130
            correct = answer_index is not None and i == answer_index
            d.rounded_rectangle([x, yy, x + 780, yy + 105], radius=18,
                                fill=CORAL if correct else (32, 36, 52), outline=(70, 76, 100), width=2)
            d.text((x + 30, yy + 26), f"{'ABCD'[i]}  {c}"[:30], font=f, fill=(255, 255, 255))
    img.save(out, "PNG")


def _esc(p: Path) -> str:
    return str(p).replace(":", r"\:").replace("'", r"\'")


def _overlay_filter(caption_file: Path | None, bug: str, ai_label: bool) -> str:
    parts = [
        f"drawbox=x=60:y=50:w=14:h=52:color=0xFF5E4D@1:t=fill",
        f"drawtext=fontfile='{_esc(Path(FONT_BOLD))}':text='{bug}':x=90:y=58:fontsize=34:fontcolor=white@0.95:box=1:boxcolor=black@0.45:boxborderw=10",
    ]
    if ai_label:
        parts.append(f"drawtext=fontfile='{_esc(Path(FONT_BOLD))}':text='AI-GENERATED':x=w-tw-60:y=60:fontsize=26:"
                     "fontcolor=white@0.9:box=1:boxcolor=black@0.45:boxborderw=12")
    if caption_file:
        parts.append(f"drawtext=fontfile='{_esc(Path(FONT_BOLD))}':textfile='{_esc(caption_file)}':"
                     "x=(w-tw)/2:y=h-170:fontsize=58:fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=22:line_spacing=10")
    return ",".join(parts)


def build_segment(kind: str, src: Path, seconds: float, caption: str, bug: str, ai_label: bool, out: Path, idx: int):
    cap_file = None
    if caption:
        cap_file = out.with_suffix(".cap.txt")
        cap_file.write_text("\n".join(textwrap.wrap(caption, 40)[:2]))
    ov = _overlay_filter(cap_file, bug, ai_label)
    frames = int(seconds * FPS)
    if kind == "hero_motion" and src.suffix == ".mp4":
        vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1,{ov}"
        cmd = ["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(src), "-t", f"{seconds}", "-an", "-vf", vf]
    elif kind == "card":
        vf = (f"scale={W}:{H},zoompan=z='1+0.0006*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},"
              f"fade=t=in:st=0:d=0.3,setsar=1,{ov}")
        cmd = ["ffmpeg", "-y", "-loop", "1", "-i", str(src), "-t", f"{seconds}", "-vf", vf]
    else:
        # still_motion: alternate push-in and push-out with slight drift; upscale first to avoid zoompan jitter
        z = "'min(1+0.0012*on,1.25)'" if idx % 2 == 0 else "'max(1.22-0.0012*on,1)'"
        vf = (f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
              f"zoompan=z={z}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},setsar=1,{ov}")
        cmd = ["ffmpeg", "-y", "-loop", "1", "-i", str(src), "-t", f"{seconds}", "-vf", vf]
    cmd += ["-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(out)]
    run(cmd)


def music_bed(seconds: float, bpm: int, out: Path):
    """Placeholder pad + pulse so the cut is watchable. Replace with the Suno or licensed track."""
    bpm = max(70, min(int(bpm or 110), 150))
    beat = bpm / 60
    expr = (f"(0.05*sin(2*PI*220*t)+0.04*sin(2*PI*277.18*t)+0.035*sin(2*PI*329.63*t)+0.03*sin(2*PI*110*t))"
            f"*(0.55+0.45*pow(sin(PI*{beat}*t),8))")
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=44100:d={seconds}",
         "-af", f"lowpass=f=1800,afade=t=in:d=1.5,afade=t=out:st={max(0, seconds-2)}:d=2,volume=1.6",
         "-c:a", "aac", "-b:a", "160k", str(out)])


def song_bed(track: Path, seconds: float, out: Path):
    """A supplied song (Suno, licensed or composed) replaces the placeholder bed."""
    run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(track), "-t", f"{seconds}", "-vn", "-ar", "44100",
         "-af", f"afade=t=out:st={max(0, seconds-2)}:d=2", "-c:a", "aac", "-b:a", "192k", str(out)])


def assemble(segments: list[Path], seg_starts: list[float], total: float, vo: list[tuple[float, Path]],
             bed: Path, out: Path):
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p}'\n" for p in segments))
    silent = out.with_suffix(".silent.mp4")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(silent)])
    inputs = ["-i", str(silent), "-i", str(bed)]
    filt = ["[1:a]volume=0.55[bed]"]
    mix = ["[bed]"]
    for i, (start, path) in enumerate(vo):
        inputs += ["-i", str(path)]
        ms = int(start * 1000)
        filt.append(f"[{i+2}:a]aresample=44100,adelay={ms}|{ms},volume=1.5[v{i}]")
        mix.append(f"[v{i}]")
    if len(vo):
        # duck the bed under voice
        filt.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:dropout_transition=0:normalize=0[a]")
    else:
        filt.append("[bed]anull[a]")
    run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(filt), "-map", "0:v", "-map", "[a]",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total}", "-movflags", "+faststart", str(out)])
    silent.unlink(missing_ok=True)


def thumbnail(src_png: bytes, title: str, channel: str, out: Path):
    img = fit_cover(Image.open(io.BytesIO(src_png)))
    grad = Image.new("L", (1, H))
    for y in range(H):
        grad.putpixel((0, y), int(max(0, (y - H * 0.45) / (H * 0.55)) * 220))
    dark = Image.new("RGB", (W, H), (0, 0, 0))
    img = Image.composite(dark, img, grad.resize((W, H)))
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT_BOLD, 110)
    lines = textwrap.wrap(title.upper(), 24)[:2]
    y = H - 100 - len(lines) * 120
    d.rectangle([80, y - 84, 94, y - 22], fill=CORAL)
    d.text((120, y - 86), channel.upper(), font=ImageFont.truetype(FONT_BOLD, 52), fill=CORAL)
    for line in lines:
        d.text((80, y), line, font=f, fill=(255, 255, 255))
        y += 120
    img.convert("RGB").save(out, "JPEG", quality=88)


def contact_frames(video: Path, times: list[float]) -> list[bytes]:
    frames = []
    for t in times:
        b = run(["ffmpeg", "-v", "error", "-ss", f"{t}", "-i", str(video), "-frames:v", "1",
                 "-vf", "scale=768:-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"])
        frames.append(b)
    return frames
