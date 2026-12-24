"""Smart Search V2 intent parsing and persistent feature switch.

The parser is deliberately local and deterministic: it adds no per-query API
calls and leaves database candidate retrieval to the existing search engine.
"""
import re
import time

from database.users_chats_db import db

COLLECTION = "bot_feature_settings"
FEATURE_ID = "smart_search_v2"
_CACHE = {"value": None, "expires": 0.0}
_CACHE_TTL = 5.0

LANGUAGES = {
    "english": "english", "eng": "english",
    "hindi": "hindi", "hin": "hindi",
    "telugu": "telugu", "tel": "telugu",
    "tamil": "tamil", "tam": "tamil",
    "malayalam": "malayalam", "mal": "malayalam",
    "kannada": "kannada", "kan": "kannada",
    "bengali": "bengali", "ben": "bengali",
    "marathi": "marathi", "mar": "marathi",
    "punjabi": "punjabi", "pun": "punjabi",
    "gujarati": "gujarati", "guj": "gujarati",
    "korean": "korean", "kor": "korean",
    "japanese": "japanese", "jpn": "japanese",
}
QUALITY_RE = re.compile(r"(?<![a-z0-9])(360p|480p|540p|720p|1080p|1440p|2160p|4k)(?![a-z0-9])", re.I)
SEASON_RE = re.compile(r"(?<![a-z0-9])(?:season\\s*0*(\\d{1,2})|s\\s*0*(\\d{1,2})(?:\\s*[-._ ]?\\s*e(?:p|pisode)?\\s*0*(\\d{1,3}))?)(?![a-z0-9])", re.I)
EPISODE_RE = re.compile(r"(?<![a-z0-9])(?:episode|ep)\\s*0*(\\d{1,3})(?![a-z0-9])", re.I)
YEAR_RE = re.compile(r"(?<!\\d)((?:19|20)\\d{2})(?!\\d)")
FILLER_RE = re.compile(r"\\b(?:please|pls|plz|find|search|show|give|send|want|need|movie|movies|film|films|series|webseries|web\\s+series|tv\\s+show|download|files?|link|available|in|with|for|the|a|an)\\b", re.I)


async def get_smart_search_enabled():
    now = time.monotonic()
    if _CACHE["value"] is not None and now < _CACHE["expires"]:
        return bool(_CACHE["value"])
    try:
        doc = await db.db[COLLECTION].find_one({"_id": FEATURE_ID})
        enabled = bool(doc.get("enabled", True)) if doc else True
        _CACHE.update(value=enabled, expires=now + _CACHE_TTL)
        return enabled
    except Exception:
        # Keep the feature usable if MongoDB is momentarily unavailable; default
        # to enabled only before a setting has been explicitly cached.
        return True if _CACHE["value"] is None else bool(_CACHE["value"])


async def set_smart_search_enabled(enabled: bool):
    enabled = bool(enabled)
    await db.db[COLLECTION].update_one(
        {"_id": FEATURE_ID},
        {"$set": {"enabled": enabled}},
        upsert=True,
    )
    _CACHE.update(value=enabled, expires=time.monotonic() + _CACHE_TTL)
    return enabled


def parse_smart_query(raw_query: str) -> dict:
    """Extract title + optional season/episode/year/language/quality/type."""
    text = re.sub(r"@\\w+|https?://\\S+|www\\.\\S+", " ", str(raw_query or "")).strip()
    intent = {
        "title": "",
        "season": None,
        "episode": None,
        "year": None,
        "language": None,
        "quality": None,
        "content_type": None,
    }

    q = QUALITY_RE.search(text)
    if q:
        intent["quality"] = q.group(1).lower()
        text = text[:q.start()] + " " + text[q.end():]

    season = SEASON_RE.search(text)
    if season:
        raw_season = season.group(1) or season.group(2)
        try:
            number = int(raw_season)
            if 1 <= number <= 20:
                intent["season"] = number
        except (TypeError, ValueError):
            pass
        if season.group(3):
            intent["episode"] = int(season.group(3))
        text = text[:season.start()] + " " + text[season.end():]

    episode = EPISODE_RE.search(text)
    if episode and intent["episode"] is None:
        intent["episode"] = int(episode.group(1))
        intent["season"] = intent["season"] or 1
        text = text[:episode.start()] + " " + text[episode.end():]

    year = YEAR_RE.search(text)
    if year:
        intent["year"] = year.group(1)
        text = text[:year.start()] + " " + text[year.end():]

    words = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in LANGUAGES:
            intent["language"] = LANGUAGES[word]
            continue
        if word in {"series", "webseries", "show", "tv"}:
            intent["content_type"] = "series"
            continue
        if word in {"movie", "film"}:
            intent["content_type"] = "movie"
            continue
        words.append(word)

    # Remove request phrasing, but never loosen title matching by inserting
    # arbitrary gaps between title tokens.
    title = FILLER_RE.sub(" ", " ".join(words))
    title = re.sub(r"[^a-z0-9]+", " ", title)
    intent["title"] = re.sub(r"\\s+", " ", title).strip()
    query = intent["title"]
    if intent["year"]:
        query = f"{query} {intent['year']}".strip()
    if intent["season"] is not None:
        query = f"{query} S{intent['season']:02d}".strip()
    if intent["episode"] is not None and intent["season"] is not None:
        query = f"{query} E{intent['episode']:02d}"
    intent["query"] = query
    return intent
