"""Cloudflare R2 cloud storage paths, direct pre-signed browser upload URLs, and honest staging status.

Never fakes a cloud upload: when the five R2 environment variables are unset, every helper reports
staged_local along with the exact canonical R2 key and missing variables.
"""
from __future__ import annotations
import os, re
from pathlib import Path
from . import convert

VERCEL_UPLOAD_LIMIT_MB = 4.5


def slug(s: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (s or "partner").lower())).strip("-") or "partner"


def is_configured() -> bool:
    return len(convert.r2_missing()) == 0


def canonical_paths(channel_id: str, guid: str, lane: str = "commercial", venue_id: str | None = None) -> dict:
    ch = slug(channel_id)
    ln = "pbs_clean" if lane == "pbs_clean" else "commercial"
    base = f"venues/{slug(venue_id)}" if venue_id else "public"
    bucket = os.environ.get("R2_BUCKET", "<R2_BUCKET>")
    pub = os.environ.get("R2_PUBLIC_BASE_URL", "").strip().rstrip("/")
    media_key = f"{base}/media/{ln}/{guid}.mp4"
    thumb_key = f"{base}/thumbs/{ln}/{guid}.jpg"
    intake_key = f"channels/{ch}/intake/{guid}.mp4"
    feed_key = f"public/feeds/{ch}.xml"
    return {
        "bucket": bucket,
        "media_key": media_key,
        "thumb_key": thumb_key,
        "intake_key": intake_key,
        "feed_key": feed_key,
        "r2_media_uri": f"r2://{bucket}/{media_key}",
        "r2_feed_uri": f"r2://{bucket}/{feed_key}",
        "public_media_url": f"{pub}/{media_key}" if pub else None,
        "public_feed_url": f"{pub}/{feed_key}" if pub else None,
    }


def status() -> dict:
    miss = convert.r2_missing()
    bucket = os.environ.get("R2_BUCKET") or None
    pub = os.environ.get("R2_PUBLIC_BASE_URL", "").strip().rstrip("/") or None
    return {
        "configured": not miss,
        "provider": "Cloudflare R2 (S3-compatible, zero egress)",
        "mode": "r2_live" if not miss else "staged_local",
        "bucket": bucket,
        "public_base_url": pub,
        "missing": miss,
        "vercel_body_limit_mb": VERCEL_UPLOAD_LIMIT_MB,
        "note": (
            f"Connected to Cloudflare R2 bucket {bucket}. Direct browser uploads bypass the {VERCEL_UPLOAD_LIMIT_MB} MB serverless limit."
            if not miss
            else f"Staged locally (Cloudflare R2 not configured yet). Add {', '.join(miss)} to enable direct R2 uploads and screen delivery."
        ),
    }


def presign_upload(channel_id: str, filename: str, content_type: str = "video/mp4", lane: str = "commercial", guid: str | None = None) -> dict:
    import hashlib, time
    clean_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename or "upload.mp4").name)[:120]
    ext = Path(clean_name).suffix.lower() or ".mp4"
    g = guid or f"loop-{lane.replace('_', '-')}-{hashlib.sha256(f'{channel_id}|{clean_name}|{time.time()}'.encode()).hexdigest()[:16]}"
    paths = canonical_paths(channel_id, g, lane)
    intake_key = f"channels/{slug(channel_id)}/intake/{g}{ext}"
    miss = convert.r2_missing()
    if miss:
        return {
            "configured": False,
            "mode": "staged_local",
            "upload_url": None,
            "method": "PUT",
            "intake_key": intake_key,
            "canonical": paths,
            "missing": miss,
            "message": f"Cloudflare R2 is not configured yet. Set {', '.join(miss)} to mint direct pre-signed upload URLs; small clips (under {VERCEL_UPLOAD_LIMIT_MB} MB on Vercel) can still stage locally.",
        }
    import boto3
    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["R2_ENDPOINT_URL"],
        region_name="auto",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
    )
    url = s3.generate_presigned_url(
        "put_object",
        Params={"Bucket": os.environ["R2_BUCKET"], "Key": intake_key, "ContentType": content_type},
        ExpiresIn=3600,
    )
    return {
        "configured": True,
        "mode": "r2_presigned",
        "upload_url": url,
        "method": "PUT",
        "expires_in": 3600,
        "intake_key": intake_key,
        "canonical": paths,
        "missing": [],
        "message": f"Direct Cloudflare R2 upload URL ready for {intake_key} (valid for 60 minutes).",
    }
