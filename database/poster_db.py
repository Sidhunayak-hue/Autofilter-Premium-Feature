"""MongoDB-backed index for posters uploaded to the dedicated Telegram channel."""
import logging
import re
import unicodedata
from datetime import datetime, timezone

from database.users_chats_db import db

logger = logging.getLogger(__name__)

POSTERS = db.db["posters"]
_INDEXES_READY = False


async def ensure_poster_indexes():
    global _INDEXES_READY
    if _INDEXES_READY:
        return
    await POSTERS.create_index([("title_key", 1), ("year", 1), ("updated_at", -1)])
    _INDEXES_READY = True


def _normalise_title(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = re.sub(r"\b(?:19|20)\d{2}\b", " ", value)
    value = re.sub(r"[^\w]+", " ", value, flags=re.UNICODE)
    value = re.sub(r"\s+", " ", value).strip()
    # K.G.F / K G F should normalize to the same acronym as KGF.
    value = re.sub(r"\b(?:[a-z]\s+){1,}[a-z]\b", lambda m: re.sub(r"\s+", "", m.group(0)), value)
    return value


def _title_and_year(caption: str):
    text = unicodedata.normalize("NFKC", str(caption or "")).strip()
    year_match = re.search(r"\b((?:19|20)\d{2})\b", text)
    year = int(year_match.group(1)) if year_match else None
    title = re.sub(r"\b((?:19|20)\d{2})\b", " ", text)
    title = re.sub(r"[|•·]+", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" -_\n\t")
    return title, year


def _media_details(message):
    for media_type in ("photo", "document", "animation", "video"):
        media = getattr(message, media_type, None)
        if not media:
            continue
        if media_type == "document":
            mime_type = (getattr(media, "mime_type", "") or "").lower()
            if not mime_type.startswith("image/"):
                continue
        return media_type, media
    return None, None


async def index_poster_message(message):
    await ensure_poster_indexes()
    media_type, media = _media_details(message)
    if not media:
        return False, "unsupported_media"

    caption = (message.caption or "").strip()
    source_name = getattr(media, "file_name", "") or ""
    title_source = caption or source_name
    title, year = _title_and_year(title_source)
    title_key = _normalise_title(title)
    if not title_key:
        return False, "missing_title"

    document = {
        "_id": f"{message.chat.id}:{message.id}",
        "channel_id": int(message.chat.id),
        "message_id": int(message.id),
        "file_id": media.file_id,
        "file_unique_id": getattr(media, "file_unique_id", None),
        "media_type": media_type,
        "mime_type": getattr(media, "mime_type", None),
        "caption": caption,
        "title": title,
        "title_key": title_key,
        "year": year,
        "updated_at": datetime.now(timezone.utc),
    }
    await POSTERS.update_one({"_id": document["_id"]}, {"$set": document}, upsert=True)
    logger.warning(
        "Poster DB indexed: db=%s collection=%s title=%r title_key=%r year=%r channel=%s message=%s",
        POSTERS.database.name, POSTERS.name, title, title_key, year,
        message.chat.id, message.id,
    )
    return True, title


async def find_poster_record(query: str):
    await ensure_poster_indexes()
    title, year = _title_and_year(query)
    title_key = _normalise_title(title)
    if not title_key:
        return None

    filter_query = {"title_key": title_key}
    if year:
        filter_query["year"] = year
    # The newest channel upload must win when several posters share a title.
    # If a year is supplied, the filter already constrains the candidate set;
    # when it is omitted, do not let the numerically newest release year
    # override the actual latest upload.
    sort_order = [("updated_at", -1), ("message_id", -1)]
    record = await POSTERS.find_one(filter_query, sort=sort_order)

    # A short title/acronym such as KGF should also match a longer indexed
    # title such as "K.G.F: Chapter 1", without matching it in the middle
    # of unrelated words.
    if record is None:
        prefix_filter = {
            "title_key": {"$regex": "^" + re.escape(title_key) + r"(?:\s|$)"}
        }
        if year:
            prefix_filter["year"] = year
        record = await POSTERS.find_one(prefix_filter, sort=sort_order)
    logger.warning(
        "Poster DB lookup: db=%s collection=%s query=%r title=%r title_key=%r year=%r matched=%s matched_title=%r matched_year=%r",
        POSTERS.database.name, POSTERS.name, query, title, title_key, year,
        bool(record), record.get("title") if record else None,
        record.get("year") if record else None,
    )
    return record
