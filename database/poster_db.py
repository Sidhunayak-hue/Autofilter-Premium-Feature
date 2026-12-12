"""MongoDB-backed index for posters uploaded to the dedicated Telegram channel."""
import re
import unicodedata
from datetime import datetime, timezone

from database.users_chats_db import db

POSTERS = db.db["posters"]


def _normalise_title(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = re.sub(r"\\b(?:19|20)\\d{2}\\b", " ", value)
    value = re.sub(r"[^\\w]+", " ", value, flags=re.UNICODE)
    return re.sub(r"\\s+", " ", value).strip()


def _title_and_year(caption: str):
    text = unicodedata.normalize("NFKC", str(caption or "")).strip()
    year_match = re.search(r"\\b((?:19|20)\\d{2})\\b", text)
    year = int(year_match.group(1)) if year_match else None
    title = re.sub(r"\\b((?:19|20)\\d{2})\\b", " ", text)
    title = re.sub(r"[|•·]+", " ", title)
    title = re.sub(r"\\s+", " ", title).strip(" -_\n\t")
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
    return True, title


async def find_poster_record(query: str):
    title, year = _title_and_year(query)
    title_key = _normalise_title(title)
    if not title_key:
        return None

    if year:
        record = await POSTERS.find_one(
            {"title_key": title_key, "year": year},
            sort=[("updated_at", -1)],
        )
        if record:
            return record
        # A requested release year must not silently receive another edition's poster.
        return None

    return await POSTERS.find_one(
        {"title_key": title_key},
        sort=[("year", -1), ("updated_at", -1)],
    )
