#!/usr/bin/env python3
"""Convert once: every asset (studio, partner, HLS, music, venue promo) becomes one 1920x1080 MP4,
one 16:9 thumbnail, one permanent GUID and one MRSS item.

Built from the converter.py starter worker. Changes from the starter:
  * GUID is derived from the content only, so re-running a file never creates a duplicate item.
  * hls_slice and silent inputs get a silent track instead of an audio filter that has nothing to filter.
  * music_video loops the visuals to the full song instead of cutting the song to the visuals.
  * The feed carries every required v1 field: channel, rights holder, explicit flag, interleave, lane.
  * Problems come back as plain-English sentences.

CLI: python -m studio.convert --input clip.mp4 --title "..." --channel airtime --rights-holder "Partner" [--dry-run]
"""
from __future__ import annotations
import argparse, hashlib, json, os, subprocess, sys, tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from PIL import Image, ImageOps

# TARGET SPEC TO CONFIRM ONCE WITH THE PLAYER ENGINEERS
W, H, FPS = 1920, 1080, 30
V_BITRATE, A_BITRATE, A_RATE, LUFS = "6M", "192k", 48000, -16.0
MAX_SECONDS = 900
THUMB = (1280, 720)
PRESET = os.environ.get("CONVERT_PRESET", "medium")
NS_MEDIA, NS_LOOP = "http://search.yahoo.com/mrss/", "https://loop.tv/ns/mrss/1.0"
NET = ["-protocol_whitelist", "http,https,tcp,tls,crypto"]


class Rejected(ValueError):
    """A plain-English reason a clip cannot go on the network."""


def _is_url(s): return str(s).startswith(("http://", "https://"))


def run_cmd(cmd, timeout=1800):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-900:].strip() or "ffmpeg failed")
    return r


def inspect(source) -> dict:
    try:
        d = json.loads(run_cmd(["ffprobe", "-v", "error", *(NET if _is_url(source) else []), "-print_format", "json",
                                "-show_format", "-show_streams", source], 90).stdout)
    except (RuntimeError, subprocess.TimeoutExpired):
        raise Rejected("This file could not be opened as a video. Send an MP4 or MOV that plays on your computer.")
    st = d.get("streams", [])
    v = next((s for s in st if s.get("codec_type") == "video"), None)
    dur = d.get("format", {}).get("duration")
    return {"has_video": bool(v), "has_audio": any(s.get("codec_type") == "audio" for s in st),
            "duration": float(dur) if dur else None, "width": (v or {}).get("width"), "height": (v or {}).get("height"),
            "video_codec": (v or {}).get("codec_name")}


def preflight(info: dict, meta: dict, live=False) -> list[str]:
    """Every reason to reject, at once, in words a partner can act on."""
    p = []
    if not info["has_video"]: p.append("There is no picture in this file, only sound. Send the video version.")
    if not live and info["duration"] and info["duration"] > MAX_SECONDS:
        p.append(f"This clip runs {info['duration']/60:.1f} minutes. Loop screens take clips up to 15 minutes, so split it into parts.")
    if info["duration"] is not None and info["duration"] < 1: p.append("This clip is under one second long.")
    if info["height"] and info["height"] < 480: p.append(f"The picture is only {info['height']} lines tall and will look soft on a TV. Send 720p or better.")
    if not (meta.get("title") or "").strip(): p.append("Add a title.")
    if not (meta.get("rights_holder") or "").strip(): p.append("Add who owns the rights to this clip.")
    if meta.get("rights_cleared") is False: p.append("Confirm you have the rights to both the picture and the sound.")
    if meta.get("lane") == "pbs_clean" and (meta.get("allow_interleave") or meta.get("venue_id") or meta.get("qr_target")):
        p.append("The PBS clean lane cannot carry ads, venue offers or venue QR codes. Turn those off or use the commercial lane.")
    if meta.get("expires"):
        try:
            if datetime.fromisoformat(meta["expires"][:10]).date() < datetime.now().date(): p.append("The end date has already passed.")
        except ValueError: p.append("The end date is not a real date. Use year-month-day, for example 2027-01-31.")
    return p


def stable_guid(source, lane: str, salt="") -> str:
    """Same bytes, same lane, same slice: same GUID forever."""
    h = hashlib.sha256(f"{lane}|{salt}|".encode())
    if _is_url(source): h.update(str(source).encode())
    else:
        with open(source, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return f"loop-{lane.replace('_','-')}-{h.hexdigest()[:20]}"


def encode(source, out: Path, info: dict, start=None, seconds=None, song=None):
    cmd = ["ffmpeg", "-y"]
    if song: cmd += ["-stream_loop", "-1"]
    if start: cmd += ["-ss", start]
    cmd += [*(NET if _is_url(source) else []), "-i", source]
    af = f"loudnorm=I={LUFS}:TP=-1.5:LRA=11"
    if song:
        dur = inspect(song)["duration"]
        cmd += ["-i", song, "-map", "0:v:0", "-map", "1:a:0", "-t", f"{dur:.3f}", "-af", af]
    elif not info["has_audio"]:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate={A_RATE}", "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a:0", "-af", af]
    if seconds and not song: cmd += ["-t", seconds]
    vf = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={FPS}"
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", PRESET, "-b:v", V_BITRATE, "-maxrate", "9M", "-bufsize", "12M",
            "-g", FPS * 2, "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-c:a", "aac", "-b:a", A_BITRATE, "-ar", A_RATE, "-ac", "2", out]
    run_cmd(cmd)


def make_thumb(video: Path, out: Path, artwork=None):
    if artwork:
        try:
            with Image.open(artwork) as im: im.verify()
            with Image.open(artwork) as im: rgb = im.convert("RGB")
        except Exception:
            raise Rejected("The artwork could not be opened. Send a JPG or PNG.")
        if abs(rgb.width / rgb.height - 16 / 9) < 0.05: canvas = ImageOps.fit(rgb, THUMB, Image.Resampling.LANCZOS)
        else:
            canvas = Image.new("RGB", THUMB, (20, 37, 61))
            f = ImageOps.contain(rgb, THUMB, Image.Resampling.LANCZOS)
            canvas.paste(f, ((THUMB[0] - f.width) // 2, (THUMB[1] - f.height) // 2))
        canvas.save(out, "JPEG", quality=90, optimize=True); return
    at = min(2.0, (inspect(video)["duration"] or 2) / 2)
    run_cmd(["ffmpeg", "-y", "-ss", at, "-i", video, "-frames:v", "1", "-vf", f"scale={THUMB[0]}:{THUMB[1]}", "-q:v", "3", out])


def convert(source, lib: Path, meta: dict, artwork=None, song=None, start=None, seconds=None, salt="") -> dict:
    """Returns a finished catalog asset. meta: title, description, channel, lane, rights_holder, allow_interleave..."""
    lane = meta.setdefault("lane", "commercial")
    if lane not in ("commercial", "pbs_clean"): raise Rejected("Lane must be commercial or pbs_clean.")
    info = inspect(source)
    problems = preflight(info if not seconds else info | {"duration": float(seconds)}, meta)
    if song and (inspect(song)["duration"] or 0) > MAX_SECONDS: problems.append("The song runs over 15 minutes.")
    if problems: raise Rejected(" ".join(problems))
    guid = stable_guid(source, lane, f"{salt}|{start}|{seconds}" + (stable_guid(song, lane) if song else ""))
    base = f"venues/{meta['venue_id']}" if meta.get("venue_id") else "public"
    mp4_key, jpg_key = f"{base}/media/{lane}/{guid}.mp4", f"{base}/thumbs/{lane}/{guid}.jpg"
    mp4, jpg = lib / mp4_key, lib / jpg_key
    mp4.parent.mkdir(parents=True, exist_ok=True); jpg.parent.mkdir(parents=True, exist_ok=True)
    if not mp4.exists():
        part = mp4.with_suffix(".part.mp4")
        encode(source, part, info, start, seconds, song); part.replace(mp4)
    make_thumb(mp4, jpg, artwork)
    out = inspect(mp4)
    return {"guid": guid, "title": meta["title"].strip(), "description": (meta.get("description") or "").strip(),
            "channel": meta.get("channel") or "partner", "lane": lane, "rights_holder": meta["rights_holder"],
            "rights_cleared": bool(meta.get("rights_cleared")), "rights_note": meta.get("rights_note", ""),
            "explicit": bool(meta.get("explicit")), "allow_interleave": bool(meta.get("allow_interleave")) and lane != "pbs_clean",
            "ai_generated": bool(meta.get("ai_generated")), "venue_id": meta.get("venue_id"), "expires": meta.get("expires") or None,
            "slot_type": meta.get("slot_type", "content"), "qr_target": meta.get("qr_target"), "dayparts": meta.get("dayparts") or [],
            "source": meta.get("source", "upload"), "published": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "duration": round(out["duration"] or 0, 2), "width": W, "height": H, "bytes": mp4.stat().st_size,
            "media_key": mp4_key, "thumb_key": jpg_key, "status": meta.get("status", "draft")}


REQUIRED = {"guid": "a permanent ID", "title": "a title", "channel": "a channel", "description": "a description",
            "published": "a publish date", "duration": "a length", "thumb_key": "a thumbnail", "rights_holder": "a rights holder", "lane": "a lane"}


def feed_problems(a: dict) -> list[str]:
    p = [f"\"{a.get('title') or a.get('guid')}\" is missing {label}." for k, label in REQUIRED.items() if not a.get(k)]
    if a.get("explicit") is None or a.get("allow_interleave") is None: p.append(f"\"{a.get('title')}\" is missing its content rating or ad setting.")
    if (a.get("duration") or 0) > MAX_SECONDS: p.append(f"\"{a.get('title')}\" is over 15 minutes.")
    return p


def build_feed(items: list[dict], title: str, base_url: str, link="") -> bytes:
    """Section 2.C style MRSS. Items that miss a required field are left out, never sent with blanks."""
    ET.register_namespace("media", NS_MEDIA); ET.register_namespace("loop", NS_LOOP)
    m, l = f"{{{NS_MEDIA}}}", f"{{{NS_LOOP}}}"
    rss = ET.Element("rss", version="2.0"); ch = ET.SubElement(rss, "channel")
    for k, v in (("title", title), ("link", link or base_url), ("description", "Loop TV convert-once feed")): ET.SubElement(ch, k).text = v
    for a in items:
        if feed_problems(a): continue
        e = ET.SubElement(ch, "item")
        ET.SubElement(e, "title").text = a["title"]; ET.SubElement(e, "description").text = a["description"]
        ET.SubElement(e, "guid", isPermaLink="false").text = a["guid"]
        ET.SubElement(e, "pubDate").text = format_datetime(datetime.fromisoformat(a["published"]))
        ET.SubElement(e, "category").text = a["channel"]
        ET.SubElement(e, m + "content", url=f"{base_url}/{a['media_key']}", type="video/mp4", medium="video", fileSize=str(a["bytes"]),
                      duration=str(round(a["duration"])), width=str(W), height=str(H))
        ET.SubElement(e, m + "thumbnail", url=f"{base_url}/{a['thumb_key']}", width=str(THUMB[0]), height=str(THUMB[1]))
        ET.SubElement(e, m + "rating", scheme="urn:simple").text = "adult" if a["explicit"] else "nonadult"
        ET.SubElement(e, m + "copyright").text = a["rights_holder"]
        for k, v in (("channel", a["channel"]), ("rights_holder", a["rights_holder"]), ("explicit", str(a["explicit"]).lower()),
                     ("lane", a["lane"]), ("allow_interleave", str(a["allow_interleave"]).lower()),
                     ("ai_generated", str(a["ai_generated"]).lower()), ("slot_type", a.get("slot_type")), ("venue_id", a.get("venue_id")),
                     ("qr_target", a.get("qr_target")), ("expires", a.get("expires"))):
            if v: ET.SubElement(e, l + k).text = str(v)
    ET.indent(rss, "  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


R2_VARS = ["R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "R2_PUBLIC_BASE_URL"]
def r2_missing(): return [k for k in R2_VARS if not os.environ.get(k)]


def push_r2(files: list[tuple[Path | bytes, str, str]], force=False) -> list[str]:
    """Upload (path or bytes, key, content type). Media already in the bucket is skipped."""
    import boto3
    from botocore.exceptions import ClientError
    s3 = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT_URL"], region_name="auto",
                      aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"])
    b, done = os.environ["R2_BUCKET"], []
    for src, key, ct in files:
        if isinstance(src, bytes):
            s3.put_object(Bucket=b, Key=key, Body=src, ContentType=ct, CacheControl="public, max-age=60"); done.append(key); continue
        try:
            if not force and s3.head_object(Bucket=b, Key=key)["ContentLength"] == src.stat().st_size: continue
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in ("404", "NoSuchKey", "NotFound"): raise
        s3.upload_file(str(src), b, key, ExtraArgs={"ContentType": ct}); done.append(key)
    return done


def main():
    p = argparse.ArgumentParser(description="Loop TV convert-once worker")
    p.add_argument("--input", required=True); p.add_argument("--title", required=True); p.add_argument("--description", default="")
    p.add_argument("--channel", default="partner"); p.add_argument("--rights-holder", required=True)
    p.add_argument("--lane", default="commercial", choices=["commercial", "pbs_clean"])
    p.add_argument("--artwork"); p.add_argument("--merge-audio"); p.add_argument("--segment-seconds", type=int)
    p.add_argument("--start", type=float); p.add_argument("--venue-id"); p.add_argument("--allow-interleave", action="store_true")
    p.add_argument("--expires"); p.add_argument("--out", default=None); p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(); lib = Path(a.out or tempfile.mkdtemp(prefix="loop_convert_"))
    try:
        asset = convert(a.input, lib, {"title": a.title, "description": a.description or a.title, "channel": a.channel, "lane": a.lane,
                        "rights_holder": a.rights_holder, "rights_cleared": True, "venue_id": a.venue_id,
                        "allow_interleave": a.allow_interleave, "expires": a.expires}, a.artwork, a.merge_audio, a.start, a.segment_seconds)
    except Rejected as e:
        print(f"Rejected: {e}", file=sys.stderr); return 2
    miss = r2_missing(); base = os.environ.get("R2_PUBLIC_BASE_URL", "https://media.example.com").rstrip("/")
    xml = build_feed([asset], a.channel, base); (lib / "feed.xml").write_bytes(xml)
    if a.dry_run or miss:
        print(json.dumps({"dry_run": True, "missing": miss, "folder": str(lib), "asset": asset}, indent=1)); return 0
    print(json.dumps(push_r2([(lib / asset["media_key"], asset["media_key"], "video/mp4"), (lib / asset["thumb_key"], asset["thumb_key"], "image/jpeg")]))); return 0


if __name__ == "__main__":
    raise SystemExit(main())
