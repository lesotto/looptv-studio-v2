"""Safe XML / MRSS document loader, validator, and Loop MRSS v1 normalizer.

Handles RSS 2.0 + Yahoo Media RSS (media:content, media:thumbnail, media:group, media:title,
media:description, media:keyword/keywords, media:category, media:rating), Atom entries,
enclosure fallbacks, dcterms:valid / loop:expires, and duration formats (seconds or HH:MM:SS).

Rejects DTD / ENTITY declarations before parsing to prevent XXE and entity-expansion attacks.
"""
from __future__ import annotations
import hashlib, re, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from . import channels, convert, storage
from .store import DB

NS_MEDIA = "http://search.yahoo.com/mrss/"
NS_LOOP = "https://loop.tv/ns/mrss/1.0"
NS_DCTERMS = "http://purl.org/dc/terms/"
NS_ATOM = "http://www.w3.org/2005/Atom"

SAMPLE_FINTECH_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
  <channel>
    <title>FINTECH.TV Sample Format (Sanitized Reference)</title>
    <link>https://media.example.com/fintech</link>
    <description>Sanitized reference matching the FINTECH.TV MRSS structure (no live signed URLs).</description>
    <item>
      <guid isPermaLink="false">sample-fintech-77248</guid>
      <title>Market Open: Digital Assets &amp; Institutional Flows</title>
      <description>Studio desk breakdown of ETF inflows, custody standards, and institutional positioning.</description>
      <pubDate>Thu, 24 Dec 2026 00:21:38 +0000</pubDate>
      <media:content url="https://media.example.com/fintech/sample-77248.mp4" type="video/mp4" duration="286">
        <media:title>Market Open: Digital Assets &amp; Institutional Flows</media:title>
        <media:description>Studio desk breakdown of ETF inflows, custody standards, and institutional positioning.</media:description>
        <media:thumbnail url="https://media.example.com/fintech/sample-77248.jpg" width="1280" height="720" />
        <media:keyword>Markets, Finance, Video</media:keyword>
        <media:category>Market Commentary</media:category>
      </media:content>
    </item>
    <item>
      <guid isPermaLink="false">sample-fintech-77249</guid>
      <title>The Business of Sports Icons: Next-Gen Sponsorships</title>
      <description>How live venue media and QR engagement drive measurable sponsor attribution.</description>
      <pubDate>Thu, 24 Dec 2026 02:10:00 +0000</pubDate>
      <media:content url="https://media.example.com/fintech/sample-77249.mp4" type="video/mp4" duration="412">
        <media:thumbnail url="https://media.example.com/fintech/sample-77249.jpg" width="1280" height="720" />
        <media:category>The Business Of Sports Icons</media:category>
      </media:content>
    </item>
  </channel>
</rss>
"""


class XMLParseError(ValueError):
    """Plain-English XML/MRSS validation error."""


def _guard_xml(raw: str) -> str:
    if not raw or not raw.strip():
        raise XMLParseError("Paste an XML document, upload a .xml/.mrss file, or enter a feed URL.")
    if len(raw) > 8_000_000:
        raise XMLParseError("XML document is over 8 MB. Split large feeds before loading.")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", raw, re.I):
        raise XMLParseError("XML files with DOCTYPE or ENTITY declarations are blocked for security.")
    return raw.strip()


def _parse_duration(val: str | None) -> float | None:
    if not val:
        return None
    s = str(val).strip()
    try:
        return float(s)
    except ValueError:
        pass
    parts = s.split(":")
    if len(parts) in (2, 3) and all(re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
        nums = [float(p) for p in parts]
        return nums[0] * 60 + nums[1] if len(nums) == 2 else nums[0] * 3600 + nums[1] * 60 + nums[2]
    return None


def _extract_expiry(elem: ET.Element) -> str | None:
    for tag in (f"{{{NS_LOOP}}}expires", "expires"):
        v = elem.findtext(tag)
        if v and v.strip():
            return v.strip()[:10]
    valid = elem.findtext(f"{{{NS_DCTERMS}}}valid") or ""
    m = re.search(r"end=(\d{4}-\d{2}-\d{2})", valid)
    return m.group(1) if m else None


def _stable_item_guid(raw_guid: str, media_url: str, title: str, lane: str) -> str:
    seed = f"{lane}|{raw_guid or media_url or title}".encode("utf-8")
    return f"loop-{lane.replace('_', '-')}-{hashlib.sha256(seed).hexdigest()[:20]}"


def fetch_xml_url(url: str) -> str:
    from .venue import public_url
    clean = public_url(url)
    req = urllib.request.Request(clean, headers={"User-Agent": "LoopTV-Studio/2.0 (XML Loader)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read(6_000_000)
    return data.decode("utf-8", "replace")


def parse_mrss(raw_xml: str, channel_id: str | None = None, full_episode: bool = False) -> dict:
    text = _guard_xml(raw_xml)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise XMLParseError(f"Could not parse XML: {e}")

    reg = channels.registry()
    ch = reg.get(channel_id) if channel_id else None
    lane = (ch or {}).get("lane", "commercial")
    ch_slug = channel_id or "partner"
    ch_name = (ch or {}).get("name") or ch_slug
    cap = convert.MAX_LONG_FORM_SECONDS if (lane == "pbs_clean" and full_episode) else convert.MAX_SECONDS

    feed_title = (
        root.findtext("./channel/title")
        or root.findtext(f"./{{{NS_ATOM}}}title")
        or "Uploaded XML Feed"
    ).strip()

    raw_items = root.findall(".//item") or root.findall(f".//{{{NS_ATOM}}}entry")
    if not raw_items:
        raise XMLParseError("The XML is valid, but it contains no <item> or <entry> video elements.")

    existing_guids = set(DB["assets"].keys()) | set(DB.get("intake_items", {}).keys())
    today = datetime.now(timezone.utc).date()

    items = []
    valid_n = warn_n = err_n = dup_n = 0

    for idx, el in enumerate(raw_items, 1):
        m_group = el.find(f"{{{NS_MEDIA}}}group")
        m_content = el.find(f"{{{NS_MEDIA}}}content")
        if m_content is None and m_group is not None:
            m_content = m_group.find(f"{{{NS_MEDIA}}}content")
        enclosure = el.find("enclosure")

        # Title & description (prefer item tag, fall back to media:content nested tags like FINTECH.TV)
        title = (
            el.findtext("title")
            or (m_content.findtext(f"{{{NS_MEDIA}}}title") if m_content is not None else None)
            or el.findtext(f"{{{NS_MEDIA}}}title")
            or el.findtext(f"{{{NS_ATOM}}}title")
            or ""
        ).strip()
        desc = (
            el.findtext("description")
            or (m_content.findtext(f"{{{NS_MEDIA}}}description") if m_content is not None else None)
            or el.findtext(f"{{{NS_MEDIA}}}description")
            or el.findtext(f"{{{NS_ATOM}}}summary")
            or ""
        ).strip()

        raw_guid = (el.findtext("guid") or el.findtext(f"{{{NS_ATOM}}}id") or "").strip()
        pub_date = (el.findtext("pubDate") or el.findtext(f"{{{NS_ATOM}}}updated") or "").strip()
        media_url = ""
        media_type = ""
        dur_raw = None
        if m_content is not None:
            media_url = (m_content.attrib.get("url") or "").strip()
            media_type = (m_content.attrib.get("type") or "").strip()
            dur_raw = m_content.attrib.get("duration")
        elif enclosure is not None:
            media_url = (enclosure.attrib.get("url") or "").strip()
            media_type = (enclosure.attrib.get("type") or "").strip()
        if not dur_raw:
            dur_raw = el.findtext("{http://www.itunes.com/dtds/podcast-1.0.dtd}duration")

        duration = _parse_duration(dur_raw)

        thumb_el = m_content.find(f"{{{NS_MEDIA}}}thumbnail") if m_content is not None else None
        if thumb_el is None and m_group is not None:
            thumb_el = m_group.find(f"{{{NS_MEDIA}}}thumbnail")
        if thumb_el is None:
            thumb_el = el.find(f"{{{NS_MEDIA}}}thumbnail")
        thumb_url = (thumb_el.attrib.get("url") or "").strip() if thumb_el is not None else ""

        rating = (
            el.findtext(f"{{{NS_MEDIA}}}rating")
            or (m_content.findtext(f"{{{NS_MEDIA}}}rating") if m_content is not None else None)
            or "nonadult"
        ).strip().lower()
        explicit = rating in ("adult", "explicit", "yes", "true")

        item_interleave_raw = (el.findtext(f"{{{NS_LOOP}}}allow_interleave") or "").strip().lower()
        allow_interleave = False if lane == "pbs_clean" else (item_interleave_raw != "false")
        expires = _extract_expiry(el)

        rights_holder = (
            el.findtext(f"{{{NS_LOOP}}}rights_holder")
            or (ch or {}).get("provider")
            or feed_title
        ).strip()[:80]

        categories = [c.text.strip() for c in el.findall("category") if c.text and c.text.strip()]
        if m_content is not None:
            for mc in m_content.findall(f"{{{NS_MEDIA}}}category"):
                if mc.text and mc.text.strip() and mc.text.strip() not in categories:
                    categories.append(mc.text.strip())

        keywords = []
        for kw_tag in (f"{{{NS_MEDIA}}}keywords", f"{{{NS_MEDIA}}}keyword"):
            for parent in (el, m_content):
                if parent is not None:
                    for k in parent.findall(kw_tag):
                        if k.text:
                            keywords += [x.strip() for x in k.text.split(",") if x.strip()]

        guid = raw_guid if raw_guid.startswith("loop-") else _stable_item_guid(raw_guid, media_url, title, lane)
        is_dup = guid in existing_guids

        errors = []
        warnings = []
        if not title:
            errors.append("Missing title.")
        if not media_url:
            errors.append("Missing video URL (media:content or enclosure).")
        elif media_url.startswith("http://"):
            warnings.append("Video URL uses http:// instead of https://.")
        if duration is None:
            warnings.append("Missing duration attribute (will be probed by FFmpeg on ingest).")
        elif duration > cap:
            if lane == "pbs_clean" and not full_episode:
                errors.append(f"Duration {duration/60:.1f}m exceeds 15m cap. Enable PBS full-episode exemption for 26:46 episodes.")
            else:
                errors.append(f"Duration {duration/60:.1f}m exceeds {cap // 60}m cap.")
        if not thumb_url:
            warnings.append("No media:thumbnail; Convert-once will snap a 16:9 frame.")
        if expires:
            try:
                if datetime.fromisoformat(expires[:10]).date() < today:
                    errors.append(f"Expired on {expires[:10]}.")
            except ValueError:
                errors.append(f"Invalid expiry date ({expires}).")
        if lane == "pbs_clean" and item_interleave_raw == "true":
            errors.append("PBS clean channel cannot accept items marked allow_interleave=true.")

        state = "error" if errors else ("warning" if warnings else "valid")
        if errors:
            err_n += 1
        elif warnings:
            warn_n += 1
        else:
            valid_n += 1
        if is_dup:
            dup_n += 1

        r2 = storage.canonical_paths(ch_slug, guid, lane)
        items.append({
            "index": idx,
            "guid": guid,
            "source_guid": raw_guid or None,
            "title": title or f"Untitled item #{idx}",
            "description": desc[:500],
            "media_url": media_url,
            "media_type": media_type or "video/mp4",
            "thumb_url": thumb_url,
            "pub_date": pub_date or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "duration": round(duration, 1) if duration is not None else None,
            "rights_holder": rights_holder,
            "explicit": explicit,
            "lane": lane,
            "allow_interleave": allow_interleave,
            "full_episode": bool(full_episode) and lane == "pbs_clean",
            "expires": expires,
            "categories": categories[:5],
            "keywords": keywords[:10],
            "duplicate": is_dup,
            "state": state,
            "errors": errors,
            "warnings": warnings,
            "r2_media_key": r2["media_key"],
            "r2_media_uri": r2["r2_media_uri"],
        })

    return {
        "ok": err_n < len(items),
        "feed_title": feed_title,
        "channel_id": ch_slug,
        "channel_name": ch_name,
        "lane": lane,
        "total": len(items),
        "valid": valid_n,
        "warnings": warn_n,
        "errors": err_n,
        "duplicates": dup_n,
        "r2_feed_key": f"public/feeds/{storage.slug(ch_slug)}.xml",
        "items": items,
    }


def export_channel_mrss(channel_id: str, base_url: str) -> bytes:
    """Export normalized Loop MRSS v1 XML for Content Hub (approved library assets + validated intake items)."""
    reg = channels.registry()
    ch = reg.get(channel_id)
    title = (ch or {}).get("name") or channel_id.replace("-", " ").title()
    ET.register_namespace("media", NS_MEDIA)
    ET.register_namespace("loop", NS_LOOP)
    m, l = f"{{{NS_MEDIA}}}", f"{{{NS_LOOP}}}"

    rss = ET.Element("rss", version="2.0")
    ch_el = ET.SubElement(rss, "channel")
    ET.SubElement(ch_el, "title").text = f"Loop TV · {title}"
    ET.SubElement(ch_el, "link").text = base_url
    ET.SubElement(ch_el, "description").text = f"Normalized Loop MRSS v1 feed for {title} (Content Hub ready)"

    seen = set()
    # 1. Approved converted assets in Library
    for a in DB["assets"].values():
        if a.get("channel") != channel_id or a.get("venue_id") or a.get("status") != "approved":
            continue
        if convert.feed_problems(a):
            continue
        seen.add(a["guid"])
        e = ET.SubElement(ch_el, "item")
        ET.SubElement(e, "title").text = a["title"]
        ET.SubElement(e, "description").text = a["description"]
        ET.SubElement(e, "guid", isPermaLink="false").text = a["guid"]
        ET.SubElement(e, "pubDate").text = format_datetime(datetime.fromisoformat(a["published"]))
        ET.SubElement(e, "category").text = channel_id
        ET.SubElement(
            e, m + "content",
            url=f"{base_url}/{a['media_key']}",
            type="video/mp4", medium="video",
            fileSize=str(a.get("bytes", 0)),
            duration=str(round(a.get("duration") or 0)),
            width=str(a.get("width", convert.W)), height=str(a.get("height", convert.H)),
        )
        ET.SubElement(e, m + "thumbnail", url=f"{base_url}/{a['thumb_key']}", width=str(convert.THUMB[0]), height=str(convert.THUMB[1]))
        ET.SubElement(e, m + "rating", scheme="urn:simple").text = "adult" if a.get("explicit") else "nonadult"
        for k, v in (
            ("channel", channel_id), ("lane", a["lane"]), ("rights_holder", a["rights_holder"]),
            ("explicit", str(bool(a.get("explicit"))).lower()),
            ("allow_interleave", str(bool(a.get("allow_interleave"))).lower()),
            ("full_episode", str(bool(a.get("full_episode"))).lower()),
            ("stage", "published_mrss"),
        ):
            ET.SubElement(e, l + k).text = str(v)

    # 2. Validated intake items queued for this channel (not yet in assets)
    for it in DB.get("intake_items", {}).values():
        rs = it.get("review_status") or "approved"
        if it.get("channel_id") != channel_id or it["guid"] in seen or it.get("state") == "error" or rs != "approved":
            continue
        seen.add(it["guid"])
        e = ET.SubElement(ch_el, "item")
        ET.SubElement(e, "title").text = it["title"]
        ET.SubElement(e, "description").text = it.get("description") or it["title"]
        ET.SubElement(e, "guid", isPermaLink="false").text = it["guid"]
        ET.SubElement(e, "pubDate").text = it.get("pub_date") or format_datetime(datetime.now(timezone.utc))
        ET.SubElement(e, "category").text = channel_id
        attrs = {"url": it.get("media_url") or f"{base_url}/{it.get('r2_media_key', '')}", "type": it.get("media_type", "video/mp4"), "medium": "video"}
        if it.get("duration"):
            attrs["duration"] = str(round(it["duration"]))
        ET.SubElement(e, m + "content", **attrs)
        if it.get("thumb_url"):
            ET.SubElement(e, m + "thumbnail", url=it["thumb_url"])
        ET.SubElement(e, m + "rating", scheme="urn:simple").text = "adult" if it.get("explicit") else "nonadult"
        for k, v in (
            ("channel", channel_id), ("lane", it.get("lane", "commercial")),
            ("rights_holder", it.get("rights_holder") or title),
            ("explicit", str(bool(it.get("explicit"))).lower()),
            ("allow_interleave", str(bool(it.get("allow_interleave"))).lower()),
            ("stage", it.get("stage", "validated")),
        ):
            ET.SubElement(e, l + k).text = str(v)

    ET.indent(rss, "  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)
