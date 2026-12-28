"""Pure helpers for language auto-post series announcements."""
import html
import re

_QUALITY_ORDER = ("480p", "540p", "720p", "1080p", "1440p", "2160p", "4k")


def _post_text(doc):
    qualities = [q for q in _QUALITY_ORDER if q in set(doc.get("qualities") or [])]
    quality_text = " • ".join(qualities) if qualities else "N/A"
    title = html.escape(str(doc.get("title") or "Movie"))
    year = html.escape(str(doc.get("year") or ""))
    language = html.escape(str(doc.get("language") or "").title())
    is_series = doc.get("content_type") == "series"
    if is_series:
        season = int(doc.get("season") or 1)
        episodes = sorted({int(ep) for ep in (doc.get("episodes") or []) if str(ep).isdigit()})
        episode_text = ", ".join(f"E{ep:02d}" for ep in episodes[:20]) or "New episodes"
        if len(episodes) > 20:
            episode_text += f" +{len(episodes) - 20} more"
        heading = f"📺 <b>{title} — Season {season:02d}</b>"
        availability = f"🎞️ <b>Episodes: {html.escape(episode_text)}</b>\n"
    else:
        heading = f"🎬 <b>{title}</b> <b>{year}</b>"
        availability = ""
    return (
        f"{heading}\n\n"
        f"🔊 <b>Audio: {language}</b>\n"
        f"🎞️ <b>Quality: {html.escape(quality_text)}</b>\n"
        f"{availability}"
        "📝 <b>Subtitles: English</b>\n"
        "📤 <b>Uploaded By : @TrollerMawa_Ofcl</b>\n\n"
        "<b>_____________________________</b>\n\n"
        "⚡️<b>Available Now</b>\n"
        "▶️<b>Watch It In VLC Player App</b>\n"
        "👇<b>Get The F!les</b>"
    )


def _extract_episodes(*texts):
    """Extract episode numbers from S01E01 / S01EP01 / Episode 1 filenames."""
    episodes = set()
    pattern = re.compile(
        r"(?<![A-Z0-9])S\s*0*\d{1,2}\s*E(?:P|PISODE)?\s*0*(\d{1,3})(?:\s*[-–]\s*(?:S\s*0*\d{1,2}\s*E(?:P|PISODE)?\s*)?0*(\d{1,3}))?",
        re.IGNORECASE,
    )
    for value in texts:
        source = str(value or "")
        for match in pattern.finditer(source):
            first = int(match.group(1))
            last = int(match.group(2) or first)
            if 1 <= first <= last <= 999 and last - first <= 100:
                episodes.update(str(number) for number in range(first, last + 1))
        if not episodes:
            for match in re.finditer(r"\bEP(?:ISODE)?\s*0*(\d{1,3})\b", source, re.IGNORECASE):
                episodes.add(str(int(match.group(1))))
    return sorted(episodes, key=int)
