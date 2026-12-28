"""Independent language-based movie update routing.

Configure Render env var LANGUAGE_UPDATE_CHANNELS as JSON, for example:
{"telugu": -1001111111111, "tamil": -1002222222222}
Only configured languages are posted. Unknown languages are skipped.
"""
import asyncio
import html
import json
import logging
import os
import re
from urllib.parse import quote

from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from pyrogram.enums import ParseMode, ButtonStyle
from database.poster_db import find_poster_record
from plugins.Dreamxfutures.Imdbposter import fetch_image, get_movie_details, get_movie_detailsx
from pyrogram.errors import FloodWait, MessageNotModified, MessageIdInvalid

from database.users_chats_db import db
from utils import temp

logger = logging.getLogger(__name__)

_COLLECTION = "language_movie_updates"
_LOCKS = {}
_LANGUAGE_ALIASES = {
    "telugu": "telugu", "tel": "telugu", "te": "telugu",
    "tamil": "tamil", "tam": "tamil", "ta": "tamil",
    "malayalam": "malayalam", "mal": "malayalam", "ml": "malayalam",
    "kannada": "kannada", "kan": "kannada", "kn": "kannada",
    "hindi": "hindi", "hin": "hindi", "hi": "hindi",
    "english": "english", "eng": "english", "en": "english",
    "bengali": "bengali", "ben": "bengali", "bn": "bengali",
    "marathi": "marathi", "mar": "marathi", "mr": "marathi",
    "punjabi": "punjabi", "pun": "punjabi", "pa": "punjabi",
    "gujarati": "gujarati", "guj": "gujarati", "gu": "gujarati",
    "urdu": "urdu", "urd": "urdu",
    "korean": "korean", "kor": "korean", "ko": "korean",
    "japanese": "japanese", "jpn": "japanese", "ja": "japanese",
}
_QUALITY_ORDER = ("480p", "540p", "720p", "1080p", "1440p", "2160p", "4k")


async def _configured_channels():
    """Read persistent Telegram-admin mappings; env var remains a migration fallback."""
    try:
        config = await db.db["language_autopost_config"].find_one({"_id": "settings"}) or {}
        if config.get("enabled") is False:
            return {}
        stored = config.get("channels")
        if isinstance(stored, dict):
            return {
                str(language): int(chat_id)
                for language, chat_id in stored.items()
                if str(language) in _LANGUAGE_ALIASES and str(chat_id).lstrip("-").isdigit()
            }
    except Exception:
        logger.exception("Could not read language autopost configuration")
    raw = os.getenv("LANGUAGE_UPDATE_CHANNELS", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("must be a JSON object")
        return {
            _LANGUAGE_ALIASES[str(language).strip().lower()]: int(chat_id)
            for language, chat_id in data.items()
            if _LANGUAGE_ALIASES.get(str(language).strip().lower())
            and str(chat_id).lstrip("-").isdigit()
        }
    except Exception:
        logger.exception("LANGUAGE_UPDATE_CHANNELS must be a valid JSON object")
        return {}


def _get_languages(*texts):
    # Match complete language names/codes only. Substring matching would
    # incorrectly classify titles such as "Hotel Del Luna" as Telugu.
    import re

    found = set()
    for text in texts:
        source = str(text or "")
        for alias, canonical in _LANGUAGE_ALIASES.items():
            if len(alias) < 3:
                continue
            if re.search(
                rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])",
                source,
                re.IGNORECASE,
            ):
                found.add(canonical)
    return sorted(found)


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
        availability = f"🎞️ <b>Episodes: {html.escape(episode_text)}</b>\\n"
    else:
        heading = f"🎬 <b>{title}</b> <b>{year}</b>"
        availability = ""
    return (
        f"{heading}\\n\\n"
        f"🔊 <b>Audio: {language}</b>\\n"
        f"🎞️ <b>Quality: {html.escape(quality_text)}</b>\\n"
        f"{availability}"
        "📝 <b>Subtitles: English</b>\\n"
        "📤 <b>Uploaded By : @TrollerMawa_Ofcl</b>\\n\\n"
        "<b>_____________________________</b>\\n\\n"
        "⚡️<b>Available Now</b>\\n"
        "▶️<b>Watch It In VLC Player App</b>\\n"
        "👇<b>Get The F!les</b>"
    )

async def _send_poster_post(bot, chat_id, doc, text, markup):
    query = f"{doc.get('title', '')} {doc.get('year', '')}".strip()

    # Keep the curated Telegram poster database as the first choice. A DB
    # lookup outage must not prevent the independent TMDB/IMDb fallbacks.
    try:
        poster = await find_poster_record(query)
    except Exception:
        poster = None
        logger.exception("AUTOPOST_POSTER_DB_LOOKUP_FAILED title=%r", query)
    if not poster:
        logger.info("AUTOPOST_POSTER_DB_MISS title=%r", query)
    if poster:
        try:
            sent = await bot.copy_message(
                chat_id=chat_id,
                from_chat_id=int(poster["channel_id"]),
                message_id=int(poster["message_id"]),
                caption=text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
            logger.info("AUTOPOST_POSTER_SELECTED source=telegram_db title=%r", query)
            return sent
        except Exception:
            logger.exception("AUTOPOST_POSTER_FAILED source=telegram_db title=%r", query)

    # If the curated DB has no usable poster, try the same metadata providers
    # already used by the Movie Update workflow: TMDB first, then IMDb.
    for source, lookup in (
        ("tmdb", lambda: get_movie_detailsx(query)),
        ("imdb", lambda: get_movie_details(query)),
    ):
        try:
            logger.info("AUTOPOST_POSTER_FALLBACK_ATTEMPT source=%s title=%r", source, query)
            details = await lookup()
            image_url = (details or {}).get("poster_url")
            if not image_url:
                logger.info("AUTOPOST_POSTER_MISS source=%s title=%r", source, query)
                continue

            photo = await fetch_image(image_url)
            if not photo:
                logger.warning("AUTOPOST_POSTER_DOWNLOAD_FAILED source=%s title=%r", source, query)
                continue

            photo.name = f"{re.sub(r'[^A-Za-z0-9_-]+', '_', str(doc.get('title') or 'movie'))}_poster.jpg"
            try:
                sent = await bot.send_photo(
                    chat_id=chat_id,
                    photo=photo,
                    caption=text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=markup,
                )
                logger.info("AUTOPOST_POSTER_SELECTED source=%s title=%r", source, query)
                return sent
            finally:
                photo.close()
        except Exception:
            logger.exception("AUTOPOST_POSTER_FAILED source=%s title=%r", source, query)

    logger.warning("AUTOPOST_POSTER_UNAVAILABLE title=%r; sending text-only post", query)
    return await bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
        disable_web_page_preview=True,
    )


def _extract_episodes(*texts):
    """Extract episode numbers from S01E01 / S01EP01 / Episode 1 filenames."""
    episodes = set()
    pattern = re.compile(
        r"(?<![A-Z0-9])S\\s*0*\\d{1,2}\\s*E(?:P|PISODE)?\\s*0*(\\d{1,3})(?:\\s*[-–]\\s*(?:S\\s*0*\\d{1,2}\\s*E(?:P|PISODE)?\\s*)?0*(\\d{1,3}))?",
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
            for match in re.finditer(r"\\bEP(?:ISODE)?\\s*0*(\\d{1,3})\\b", source, re.IGNORECASE):
                episodes.add(str(int(match.group(1))))
    return sorted(episodes, key=int)


async def post_language_movie_update(bot, media_info, source_chat_id, source_message_id, filename="", caption=""):
    """Post/update one movie card in each configured detected-language channel."""
    if not isinstance(media_info, dict) or media_info.get("tag") not in {"#MOVIE", "#SERIES"}:
        logger.info("AUTOPOST_SKIPPED reason=unsupported_type source=%s:%s media_info=%r", source_chat_id, source_message_id, media_info)
        return
    content_type = "series" if media_info.get("tag") == "#SERIES" else "movie"
    season = int(media_info.get("season") or 1) if content_type == "series" else None
    channels = await _configured_channels()
    if not channels:
        logger.info("AUTOPOST_SKIPPED reason=no_channels_configured source=%s:%s", source_chat_id, source_message_id)
        return
    languages = _get_languages(filename, caption)
    if not languages:
        logger.info("AUTOPOST_SKIPPED reason=no_language_detected source=%s:%s filename=%r caption=%r", source_chat_id, source_message_id, filename, caption)
        return
    base_name = str(media_info.get("base_name") or "").strip()
    if not base_name:
        logger.info("AUTOPOST_SKIPPED reason=empty_title source=%s:%s", source_chat_id, source_message_id)
        return
    logger.info("AUTOPOST_STARTED source=%s:%s title=%r languages=%s configured=%s", source_chat_id, source_message_id, base_name, languages, sorted(channels))

    qualities = [
        q.strip().lower()
        for q in str(media_info.get("quality") or "").split(",")
        if q.strip().lower() in _QUALITY_ORDER
    ]
    year = str(media_info.get("year") or "").strip()
    title = base_name
    # The index parser may already include the release year in base_name.
    # Store/render it separately so the announcement never shows "Tourist 2025 2025".
    if year and re.fullmatch(r"(?:19|20)\d{2}", year):
        title = re.sub(
            rf"\s*[\(\[]?{re.escape(year)}[\)\]]?\s*$",
            "",
            title,
            flags=re.IGNORECASE,
        ).strip()
    collection = db.db[_COLLECTION]
    source_key = f"{source_chat_id}:{source_message_id}"

    for language in languages:
        chat_id = channels.get(language)
        if not chat_id:
            logger.info("AUTOPOST_SKIPPED reason=language_not_configured language=%s title=%r", language, base_name)
            continue

        if content_type == "series":
            lock_key = f"{language}:series:{base_name.casefold()}:s{season:02d}"
        else:
            lock_key = f"{language}:{base_name.casefold()}"
        lock = _LOCKS.setdefault(lock_key, asyncio.Lock())
        async with lock:
            doc_id = lock_key
            doc = await collection.find_one({"_id": doc_id})
            if doc and source_key in (doc.get("source_keys") or []):
                logger.info("AUTOPOST_SKIPPED reason=duplicate language=%s title=%r source=%s", language, base_name, source_key)
                continue

            await collection.update_one(
                {"_id": doc_id},
                {
                    "$setOnInsert": {
                        "language": language,
                        "chat_id": chat_id,
                        "message_id": None,
                        "content_type": content_type,
                        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc),
                    },
                    "$set": {
                        "title": title,
                        "year": year,
                        **({"season": season} if content_type == "series" else {}),
                    },
                    "$addToSet": {
                        "source_keys": source_key,
                        "qualities": {"$each": qualities},
                        **({"episodes": {"$each": _extract_episodes(filename, caption)}} if content_type == "series" else {}),
                    },
                },
                upsert=True,
            )
            doc = await collection.find_one({"_id": doc_id})
            markup = None
            username = str(getattr(temp, "U_NAME", "") or "").lstrip("@")
            if username:
                link_title = f"{base_name} S{season:02d}" if content_type == "series" else base_name
                deep_link = f"https://t.me/{username}?start=getfile-{quote(link_title.replace(' ', '-'))}"
                markup = InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        "Get Files",
                        url=deep_link,
                        style=ButtonStyle.PRIMARY,
                    )
                ]])

            message_id = doc.get("message_id")
            text = _post_text(doc)
            if message_id:
                try:
                    await bot.edit_message_caption(chat_id=chat_id, message_id=message_id,
                        caption=text, reply_markup=markup, parse_mode=ParseMode.HTML)
                    continue
                except MessageNotModified:
                    continue
                except Exception:
                    logger.info(
                        "AUTOPOST_EXISTING_MESSAGE_REPLACE_REQUIRED language=%s chat_id=%s message_id=%s title=%r",
                        language, chat_id, message_id, base_name,
                    )
                    try:
                        await bot.delete_messages(chat_id, message_id)
                    except Exception:
                        logger.exception(
                            "AUTOPOST_EXISTING_MESSAGE_DELETE_FAILED language=%s chat_id=%s message_id=%s",
                            language, chat_id, message_id,
                        )

            try:
                sent = await _send_poster_post(bot, chat_id, doc, text, markup)
                await collection.update_one({"_id": doc_id},
                    {"$set": {"message_id": sent.id, "chat_id": chat_id}})
                logger.info("AUTOPOST_SENT language=%s chat_id=%s message_id=%s title=%r", language, chat_id, sent.id, base_name)
            except FloodWait as exc:
                await asyncio.sleep(int(getattr(exc, "value", 5)) + 1)
                try:
                    sent = await _send_poster_post(bot, chat_id, doc, text, markup)
                    await collection.update_one(
                        {"_id": doc_id},
                        {"$set": {"message_id": sent.id, "chat_id": chat_id}},
                    )
                    logger.info("AUTOPOST_SENT language=%s chat_id=%s message_id=%s title=%r retry=true", language, chat_id, sent.id, base_name)
                except Exception:
                    logger.exception("AUTOPOST_FAILED language=%s chat_id=%s title=%r retry=true", language, chat_id, base_name)
            except Exception:
                logger.exception("AUTOPOST_FAILED language=%s chat_id=%s title=%r", language, chat_id, base_name)
