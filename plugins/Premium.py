import aiohttp
from utils import (
    get_size, is_subscribed, is_req_subscribed, group_setting_buttons,
    get_poster, get_posterx, get_result_poster, temp, get_settings,
    save_group_settings, get_cap, imdb, is_check_admin,
    extract_request_content, log_error, clean_filename,
    generate_season_variations, clean_search_text,
)
from fuzzywuzzy import process
from dreamxbotz.util.file_properties import get_name, get_hash
from urllib.parse import quote_plus
import logging
from database.ia_filterdb import Media, Media2, get_file_details, get_search_results, get_bad_files
from database.config_db import mdb
from pyrogram.errors import FloodWait, UserIsBlocked, MessageNotModified, PeerIdInvalid, ChatAdminRequired, UserNotParticipant
from pyrogram import Client, filters, enums
from pyrogram.enums import ButtonStyle
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, InputMediaPhoto, WebAppInfo
from info import *
from Script import script
from pyrogram.errors.exceptions.bad_request_400 import MediaEmpty, PhotoInvalidDimensions, WebpageMediaEmpty
from database.refer import referdb
from database.users_chats_db import db
from database.poster_db import find_poster_record
from database.title_corrections import resolve_title_correction, resolve_verified_alias, normalize_title_key, rebuild_search_query
import asyncio
import difflib
from database.search_query_utils import extract_multi_season_request, extract_requested_release_year, extract_requested_language, extract_requested_season, matches_requested_title_year, matches_catalogue_entry_identity, is_plausible_release_year, compact_title_key, normalize_search_title_query, is_exact_numbered_movie_title
from database.series_quality_utils import select_episode_quality_fallback
import html
import hashlib
import re
import math
import random
import time
import textwrap
import uuid
import pytz
from datetime import datetime, timedelta, timezone

lock = asyncio.Lock()

logger = logging.getLogger(__name__)
# Search-stage diagnostics are needed to verify matching accuracy and latency.
logger.setLevel(logging.INFO)


TIMEZONE = "Asia/Kolkata"
BUTTONS = {}
FRESH = {}
SIMPLIFIED_SEARCH_CACHE = {}
POSTER_CACHE = {}
SPELL_SUGGESTIONS = {}
ACTIVE_RESULT_FILTERS = {}
BASE_SEARCH_POOL_CACHE = {}
QUERY_POOL_CACHE = {}

MAX_CACHE_ENTRIES = 500

TRENDING_COLLECTION = "daily_trending_searches"
TRENDING_LIMIT = 10
TRENDING_TZ = pytz.timezone("Asia/Kolkata")


def _trending_day_key():
    return datetime.now(TRENDING_TZ).strftime("%Y-%m-%d")


_BACKGROUND_TASKS = set()


async def _run_background_task(coro, label: str):
    try:
        await coro
    except Exception:
        logger.exception("Background task failed: %s", label)


def _schedule_background(coro, label: str):
    """Run non-critical analytics writes without delaying a user's search reply."""
    task = asyncio.create_task(_run_background_task(coro, label))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


async def record_trending_search(query_text: str):
    """Count every actual search attempt, including searches with zero results."""
    query = re.sub(r"\s+", " ", str(query_text or "")).strip()
    if not query:
        return
    normalized = query.casefold()
    day = _trending_day_key()
    doc_id = f"{day}:{normalized}"
    try:
        collection = db.db[TRENDING_COLLECTION]
        await collection.update_one(
            {"_id": doc_id},
            {
                "$inc": {"count": 1},
                "$setOnInsert": {
                    "day": day,
                    "query": query,
                    "normalized_query": normalized,
                },
                "$set": {"updated_at": datetime.now(timezone.utc)},
            },
            upsert=True,
        )
    except Exception as e:
        logger.warning("Could not record trending search '%s': %s", query, e)


# Poster metadata is optional; it must never hold search results indefinitely.
POSTER_LOOKUP_TIMEOUT_SECONDS = 2.5
MAX_TELEGRAM_TEXT_LEN = 4096
DEFAULT_DELETE_SECONDS = int(globals().get("DELETE_TIME", 90) or 90)
PICKER_COLLECTION_NAME = "simplified_pickers"

EPISODE_PATTERN = re.compile(
    r"(?:S(\d{1,3})\s*[-._ ]?\s*E(?:p(?:isode)?)?\s*(\d{1,3})\b|Season\s*(\d{1,3}).*?Ep(?:isode)?\s*(\d{1,3})\b|\bEp(?:isode)?\s*(\d{1,3})\b|\bE(\d{1,3})\b)",
    re.IGNORECASE,
)

QUALITY_ORDER = ["360p", "480p", "540p", "720p", "1080p", "1440p", "2160p", "4k"]
QUALITY_EXTRACT_RE = re.compile(r"\b(360p|480p|540p|720p|1080p|1440p|2160p|4k)\b", re.IGNORECASE)

SEASON_EXTRACT_RE = re.compile(
    r"(?:"
    r"\bS\s*(0?[1-9]|1[0-9]|20)\s*[-._ ]?\s*E(?:P|pisode)?\s*\d{0,3}\b"
    r"|\bSeason\s*0*(0?[1-9]|1[0-9]|20)\b"
    r"|\bS\s*(0?[1-9]|1[0-9]|20)\b"
    r")",
    re.IGNORECASE,
)


_ROMAN_NUMERALS_RE = re.compile(r"^(?:i{1,3}|iv|v|vi{0,3}|ix|x)$", re.IGNORECASE)
_RIP_COMPOUND_RE = re.compile(
    r"\b(?:br|bd|hd|dvd|web|cam|ts|tc|tv)[\s._-]*(?:rip|dl|scr|mux)\b",
    re.IGNORECASE,
)

LANGUAGE_ALIASES = {
    "malayalam": {"malayalam", "mal", "ml"},
    "mal": {"malayalam", "mal", "ml"},
    "ml": {"malayalam", "mal", "ml"},
    "tamil": {"tamil", "tam", "ta", "thamil"},
    "tam": {"tamil", "tam", "ta", "thamil"},
    "thamil": {"tamil", "tam", "ta", "thamil"},
    "ta": {"tamil", "tam", "ta"},
    "english": {"english", "eng", "en"},
    "eng": {"english", "eng", "en"},
    "en": {"english", "eng", "en"},
    "hindi": {"hindi", "hin", "hi"},
    "hin": {"hindi", "hin", "hi"},
    "hi": {"hindi", "hin", "hi"},
    "telugu": {"telugu", "tel", "te", "thelugu", "telgu", "telegu"},
    "tel": {"telugu", "tel", "te", "thelugu", "telgu", "telegu"},
    "thelugu": {"telugu", "tel", "te", "thelugu", "telgu", "telegu"},
    "telgu": {"telugu", "tel", "te", "thelugu", "telgu", "telegu"},
    "telegu": {"telugu", "tel", "te", "thelugu", "telgu", "telegu"},
    "te": {"telugu", "tel", "te"},
    "kannada": {"kannada", "kan", "kn"},
    "kan": {"kannada", "kan", "kn"},
    "kn": {"kannada", "kan", "kn"},
    "gujarati": {"gujarati", "guj", "gu"},
    "guj": {"gujarati", "guj", "gu"},
    "gu": {"gujarati", "guj", "gu"},
    "marathi": {"marathi", "mar", "mr"},
    "mar": {"marathi", "mar", "mr"},
    "mr": {"marathi", "mar", "mr"},
    "punjabi": {"punjabi", "pun", "pan", "pa"},
    "pun": {"punjabi", "pun", "pan", "pa"},
    "pan": {"punjabi", "pun", "pan", "pa"},
    "pa": {"punjabi", "pun", "pan", "pa"},
    "bengali": {"bengali", "ben", "bn"},
    "ben": {"bengali", "ben", "bn"},
    "bn": {"bengali", "ben", "bn"},
    "korean": {"korean", "kor", "ko"},
    "kor": {"korean", "kor", "ko"},
    "ko": {"korean", "kor", "ko"},
    "japanese": {"japanese", "jpn", "ja"},
    "jpn": {"japanese", "jpn", "ja"},
    "ja": {"japanese", "jpn", "ja"},
}

SEARCH_NOISE_TOKENS = {
    "rarbg", "dub", "dubbed", "sub", "subs", "subtitle", "subtitles", "esub",
    "sample", "mkv", "mp4", "avi", "aac", "ac3", "eac3", "dts", "hevc", "x264", "x265",
    "hdcam", "hdtc", "camrip", "ts", "tc", "telesync", "dvdscr", "dvdrip", "predvd",
    "webrip", "web-dl", "webdl", "tvrip", "hdtv", "bluray", "brrip", "bdrip", "hdrip",
    "360p", "480p", "540p", "720p", "1080p", "1440p", "2160p", "4k",
    "", "", "tam", "tamil", "kan", "kannada", "tel", "telugu",
    "mal", "malayalam", "eng", "english", "pun", "punjabi", "ben", "bengali",
    "mar", "marathi", "guj", "gujarati", "kor", "korean", "jpn", "japanese",
    "nf", "netflix", "sonyliv", "amzn", "prime", "hotstar", "zee5", "jio", "aha",
    "ofcl", "official", "full", "movie", "movies", "series", "season", "ep", "episode",
    "hd", "audio", "thelugu", "telgu", "telegu", "thamil"
}

ALLOWED_AUTOPOST_QUALITIES = ("480p", "720p", "1080p")

NO_RESULTS_IMAGE = "https://yourimageshare.com/ib/MoDCIl3yS9.png"

NO_RESULTS_TEXT = (
    "<blockquote><b>❗ No Results Found</b>\n\n"
    "<b>Please check the spelling,\n"
    "or it might not be available\n"
    "in our database.</b></blockquote>"
)

MOVIE_AUTOPOST_TEXT = (
    "🎬 <b>{title}</b> <b>{year}</b>\n\n"
    "🔊 <b>Audio: {languages}</b>\n"
    "🎞️ <b>Quality: {qualities}</b>\n"
    "📝 <b>Subtitles: English</b>\n"
    "📤 <b>Uploaded By : @TrollerMawa_Ofcl</b>\n\n"
    "<b>_____________________________</b>\n\n"
    "⚡️<b>Available Now</b>\n"
    "▶️<b>Watch It In VLC Player App</b>\n"
    "👇<b>Get The F!les</b>"
)

SERIES_AUTOPOST_TEXT = (
    "🎬 <b>{title}</b> <b>{season}</b>\n\n"
    "🔊 <b>Audio: {languages}</b>\n"
    "🎞️ <b>Quality: {qualities}</b>\n"
    "📝 <b>Subtitles: English</b>\n"
    "📤 <b>Uploaded By : @TrollerMawa_Ofcl</b>\n\n"
    "<b>_____________________________</b>\n\n"
    "⚡️<b>Available Now</b>\n"
    "▶️<b>Watch It In VLC Player App</b>\n"
    "👇<b>Get The F!les</b>"
)

_STYLE_MAP = {
    "primary": ButtonStyle.PRIMARY,
    "success": ButtonStyle.SUCCESS,
    "danger": ButtonStyle.DANGER,
}


def _esc(val) -> str:
    return html.escape(str(val or ""), quote=False)


def _is_admin(user_id: int) -> bool:
    try:
        admins = globals().get("ADMINS") or []
        return int(user_id) in {int(a) for a in admins if str(a).lstrip("-").isdigit()}
    except Exception:
        return False


def _cache_set(cache: dict, key, value):
    if key in cache:
        cache.pop(key, None)
    elif len(cache) >= MAX_CACHE_ENTRIES:
        oldest_key = next(iter(cache))
        cache.pop(oldest_key, None)
    cache[key] = value


def _store_temp_files(key: str, files: list):
    try:
        if isinstance(temp.GETALL, dict):
            _cache_set(temp.GETALL, key, files)
        else:
            temp.GETALL[key] = files
    except Exception:
        temp.GETALL[key] = files


async def _save_page_session(key: str, search: str, state: dict | None = None):
    """Persist Get Files pagination state without importing the legacy plugin."""
    try:
        payload = {
            "_id": str(key),
            "search": str(search or ""),
            "state": dict(state or {}),
            "updated_at": datetime.now(timezone.utc),
        }
        await db.db["filter_page_sessions"].replace_one(
            {"_id": str(key)}, payload, upsert=True
        )
    except Exception as e:
        logger.warning("Could not persist pagination session %s: %s", key, e)


async def _load_page_session(key: str):
    """Restore a persisted pagination session when process-local caches are gone."""
    try:
        doc = await db.db["filter_page_sessions"].find_one({"_id": str(key)})
        if not doc or not doc.get("search"):
            return None
        search = str(doc["search"])
        _cache_set(FRESH, key, search)
        state = doc.get("state")
        if isinstance(state, dict):
            _set_active_filter_state(key, state)
        return search
    except Exception as e:
        logger.warning("Could not restore pagination session %s: %s", key, e)
        return None


async def _recover_callback_search(key: str, message):
    """Recover the query from memory, the persisted session, or its result caption."""
    search = BUTTONS.get(key) or FRESH.get(key)
    if search:
        return str(search).strip()

    search = await _load_page_session(key)
    if search:
        return str(search).strip()

    candidates = [
        getattr(message, "caption", None),
        getattr(message, "text", None),
    ]
    reply = getattr(message, "reply_to_message", None)
    if reply is not None:
        candidates.extend([
            getattr(reply, "text", None),
            getattr(reply, "caption", None),
        ])

    for raw in candidates:
        if not raw:
            continue
        plain = html.unescape(re.sub(r"<[^>]*>", " ", str(raw)))
        match = re.search(
            r"Target\s+File\s*:\s*(.+?)(?:\r?\n|$)",
            plain,
            re.IGNORECASE | re.DOTALL,
        )
        if not match:
            normalized = re.sub(r"\s+", " ", plain).strip()
            match = re.search(
                r"Target\s+File\s*:\s*(.+?)(?:\s+⬇️|$)",
                normalized,
                re.IGNORECASE,
            )
        if match:
            recovered = re.sub(r"\s+", " ", match.group(1)).strip(" \t:|")
            if recovered:
                _cache_set(FRESH, key, recovered)
                await _save_page_session(key, recovered, _get_active_filter_state(key))
                logger.info(
                    "Recovered pagination search from result message: key=%s query=%s",
                    key, recovered,
                )
                return recovered
    return None


def _message_cache_key(msg) -> str | None:
    chat = getattr(msg, "chat", None)
    msg_id = getattr(msg, "id", None)
    if chat is not None and getattr(chat, "id", None) is not None and msg_id is not None:
        return f"{chat.id}-{msg_id}"
    return None


async def _save_picker_to_db(token: str, query_text: str, entries: list[dict], chat_id: int | None):
    payload = {
        "_id": token,
        "query_text": query_text,
        "chat_id": chat_id,
        "entries": [
            {
                "type": e.get("type"),
                "title": e.get("title"),
                "season": e.get("season"),
                "year": e.get("year"),
                "label": e.get("label"),
                "search_query": e.get("search_query"),
                "qualities": list(e.get("qualities") or []),
            }
            for e in entries
        ],
        "updated_at": datetime.now(timezone.utc),
    }
    try:
        if hasattr(db, "db") and db.db is not None:
            await db.db[PICKER_COLLECTION_NAME].replace_one({"_id": token}, payload, upsert=True)
    except Exception as e:
        logger.warning("Failed to persist picker %s to DB: %s", token, e)


async def _get_picker_data(token: str) -> dict | None:
    cached = SIMPLIFIED_SEARCH_CACHE.get(token)
    if cached:
        return cached
    try:
        if hasattr(db, "db") and db.db is not None:
            doc = await db.db[PICKER_COLLECTION_NAME].find_one({"_id": token})
            if doc:
                _cache_set(SIMPLIFIED_SEARCH_CACHE, token, doc)
                return doc
    except Exception as e:
        logger.warning("Failed to fetch picker %s from DB: %s", token, e)
    return None


def _strip_quality_tokens(text: str) -> str:
    cleaned = re.sub(
        r"\b(?:360p|480p|540p|720p|1080p|1440p|2160p|4k|uhd)\b",
        " ",
        text or "",
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _strip_season_tokens(text: str) -> str:
    cleaned = re.sub(
        r"(?:\bseason\s*\d+\b|\bs\d{1,2}\s*[-._ ]?\s*e(?:p(?:isode)?)?\s*\d{1,3}\b|\bs\d{1,2}\b|\bep(?:isode)?\s*\d{1,3}\b)",
        " ",
        text or "",
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _smart_title_case(text: str) -> str:
    words = []
    for w in (text or "").split():
        if _ROMAN_NUMERALS_RE.fullmatch(w):
            words.append(w.upper())
        elif w.lower() in {"a", "an", "the", "of", "in", "on", "at", "to", "for", "and", "or"} and words:
            words.append(w.lower())
        else:
            words.append(w.capitalize())
    return " ".join(words).strip()


def _resolve_season_query(search: str, season_number: int) -> str:
    base_clean = _strip_season_tokens(search) or (search or "").strip()
    try:
        variations = generate_season_variations(base_clean, season_number)
    except Exception:
        variations = None

    if isinstance(variations, (list, tuple)):
        for item in variations:
            if isinstance(item, str) and item.strip():
                return item.strip()
    elif isinstance(variations, str) and variations.strip():
        return variations.strip()

    return f"{base_clean} S{season_number:02d}".strip()


def _extract_file_season(file) -> int | None:
    episode_info = extract_season_episode(file)

    if episode_info is not None:
        return episode_info[0]

    file_name = getattr(file, "file_name", None) or ""
    caption = getattr(file, "caption", None) or ""

    text = _clean_picker_source_text(
        f"{file_name} {caption}"
    )

    match = re.search(
        r"\bSeason\s*0*(\d{1,2})\b",
        text,
        re.IGNORECASE,
    )

    if not match:
        match = re.search(
            r"(?<![A-Z0-9])S\s*0*(\d{1,2})(?![A-Z0-9])",
            text,
            re.IGNORECASE,
        )

    if match:
        number = int(match.group(1))
        if 1 <= number <= 20:
            return number

    return None


def _file_matches_season(file, season_number: int) -> bool:
    s_num = _extract_file_season(file)
    return s_num == int(season_number)


def _file_matches_entry(file, entry: dict) -> bool:
    info = parse_file_entry(file)
    entry_title_raw = str(entry.get("title") or "")
    file_title_raw = str(info.get("title") or "")
    entry_alias = resolve_verified_alias(entry_title_raw)
    file_alias = resolve_verified_alias(file_title_raw)
    entry_title = simplify_search_query(
        entry_alias.get("title") if entry_alias else entry_title_raw
    )
    file_title = simplify_search_query(
        file_alias.get("title") if file_alias else file_title_raw
    )
    entry_year = str(entry.get("year") or "").strip()
    file_year = str(info.get("year") or "").strip()
    # A series release year identifies the show, not every episode file.
    # Episode filenames commonly omit the original series year, so allow a
    # missing year only for series entries while still rejecting conflicts.
    identity_matches = matches_catalogue_entry_identity(
        entry_title,
        entry_year,
        file_title,
        file_year,
        allow_missing_file_year=(
            entry.get("type") == "series" or entry.get("allow_missing_year", False)
        ),
        # Keep the existing tolerant title comparison for series episode
        # filenames, then enforce the known show year independently below.
        ignore_conflicting_file_year=(entry.get("type") == "series"),
    )
    if not identity_matches:
        return False
    if (
        entry.get("type") == "series"
        and entry_year and file_year
        and entry_year != file_year
    ):
        return False

    entry_season = entry.get("season")
    if entry_season is not None and info.get("season") != int(entry_season):
        return False

    return True


def _resolve_delete_seconds() -> int:
    try:
        val = int(globals().get("DELETE_TIME", DEFAULT_DELETE_SECONDS))
        return val if val > 0 else DEFAULT_DELETE_SECONDS
    except Exception:
        return DEFAULT_DELETE_SECONDS


def _colored_button(
    text: str,
    *,
    style: str,
    callback_data: str | None = None,
    url: str | None = None,
) -> InlineKeyboardButton:
    if style not in _STYLE_MAP:
        raise ValueError(f"Invalid button style: {style!r}")

    kwargs = {"text": text, "style": _STYLE_MAP[style]}
    if url is not None:
        kwargs["url"] = url
    elif callback_data is not None:
        kwargs["callback_data"] = callback_data
    else:
        raise ValueError("Button requires either callback_data or url")

    return InlineKeyboardButton(**kwargs)


def _build_welcome_caption(mention: str) -> str:
    update_url = (
        globals().get("UPDATE_CHNL_LNK")
        or globals().get("GRP_LNK")
        or f"https://t.me/{temp.U_NAME}"
    )
    safe_url = html.escape(str(update_url), quote=True)
    return (
        f"<b>Hello {mention} ✨</b>\n\n"
        f"<b>Looking for something? Send the name with the correct spelling, and I'll send you the files.</b>\n\n"
        f"<b>➤ Managed by : <a href='{safe_url}'>TMOfficial</a></b>"
    )


def _clean_poster_title(raw_query: str) -> str:
    q = re.sub(
        r"\b(s\d{1,2}\s*[-._ ]?\s*e(?:p(?:isode)?)?\s*\d{1,3}|s\d{1,2}|season\s*\d+|ep(?:isode)?\s*\d{1,3}|"
        r"360p|480p|540p|720p|1080p|1440p|2160p|4k|"
        r"web\s*dl|webrip|bluray|brrip|hdrip|esub|hindi|tamil|telugu|malayalam|kannada|english)\b",
        " ",
        raw_query or "",
        flags=re.IGNORECASE,
    )
    q = re.sub(r"\s+", " ", q).strip()
    return q or (raw_query or "").strip()


async def get_search_poster_url(query_text: str):
    """Resolve a poster from Telegram DB first, then existing external providers."""
    title = _clean_poster_title(query_text)
    if not title:
        return None

    cache_key = title.casefold()

    # Always check the Telegram poster DB before using a cached external poster.
    # A Telegram poster may have been uploaded after an earlier TMDB result was cached.
    try:
        poster_record = await find_poster_record(title)
        if poster_record:
            result = {
                "source": "telegram",
                "file_id": poster_record.get("file_id"),
                "media_type": poster_record.get("media_type", "photo"),
                "channel_id": poster_record.get("channel_id"),
                "message_id": poster_record.get("message_id"),
            }
            _cache_set(POSTER_CACHE, cache_key, result)
            return result
    except Exception as e:
        logger.warning("Telegram poster DB lookup failed for '%s': %s", title, e)

    if cache_key in POSTER_CACHE:
        return POSTER_CACHE[cache_key]

    try:
        poster_url = await get_result_poster(title)
        if isinstance(poster_url, str) and poster_url.startswith("/"):
            poster_url = f"https://image.tmdb.org/t/p/w500{poster_url}"
        if poster_url:
            result = {"source": "url", "url": poster_url}
            _cache_set(POSTER_CACHE, cache_key, result)
            return result
    except Exception as e:
        logger.warning("Poster lookup failed for '%s': %s", title, e)

    return None


async def _resolve_poster_for_result(query_text: str, poster_task=None):
    """Resolve optional poster metadata with a hard deadline for result delivery."""
    task = poster_task
    if task is None:
        task = asyncio.create_task(get_search_poster_url(query_text))

    try:
        return await asyncio.wait_for(
            task,
            timeout=POSTER_LOOKUP_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        # wait_for cancels the stalled lookup. The caller can still send the
        # normal text result with its original buttons and pagination state.
        logger.warning(
            "POSTER_LOOKUP_TIMEOUT query=%r timeout_seconds=%.1f",
            query_text,
            POSTER_LOOKUP_TIMEOUT_SECONDS,
        )
        return None
    except Exception:
        logger.exception("POSTER_LOOKUP_FAILED query=%r", query_text)
        return None


async def send_result_message(message, query_text: str, caption: str, reply_markup, poster_task=None):
    send_started = time.perf_counter()
    poster_started = time.perf_counter()
    poster = await _resolve_poster_for_result(query_text, poster_task=poster_task)
    poster_ms = (time.perf_counter() - poster_started) * 1000

    if poster and len(caption) <= 1024:
        try:
            if poster.get("source") == "telegram":
                media_type = poster.get("media_type", "photo")
                method_name = {
                    "photo": "reply_photo",
                    "document": "reply_document",
                    "animation": "reply_animation",
                    "video": "reply_video",
                }.get(media_type, "reply_photo")
                method = getattr(message, method_name)
                media_kwargs = {"photo": poster["file_id"]} if method_name == "reply_photo" else {
                    media_type: poster["file_id"]
                }
                sent = await method(
                    **media_kwargs,
                    caption=caption,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML,
                )
                logger.info("SEARCH_TIMING stage=telegram_send query=%r poster_ms=%.1f send_total_ms=%.1f mode=%s", query_text, poster_ms, (time.perf_counter() - send_started) * 1000, method_name)
                return sent

            poster_url = poster.get("url") if isinstance(poster, dict) else poster
            if poster_url:
                sent = await message.reply_photo(
                    photo=poster_url,
                    caption=caption,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML,
                )
                logger.info("SEARCH_TIMING stage=telegram_send query=%r poster_ms=%.1f send_total_ms=%.1f mode=photo_url", query_text, poster_ms, (time.perf_counter() - send_started) * 1000)
                return sent
        except Exception as e:
            source_chat_id = poster.get("channel_id")
            source_message_id = poster.get("message_id")
            if source_chat_id and source_message_id:
                try:
                    sent = await message._client.copy_message(
                        chat_id=message.chat.id,
                        from_chat_id=int(source_chat_id),
                        message_id=int(source_message_id),
                        caption=caption,
                        reply_markup=reply_markup,
                        parse_mode=enums.ParseMode.HTML,
                    )
                    logger.warning(
                        "POSTER_SOURCE_FALLBACK query=%r source_chat=%s source_message=%s cached_error=%s",
                        query_text, source_chat_id, source_message_id, e,
                    )
                    return sent
                except Exception:
                    logger.exception(
                        "Poster source-message fallback failed for '%s' (%s/%s)",
                        query_text, source_chat_id, source_message_id,
                    )
            logger.warning("Poster send failed for '%s', falling back to text: %s", query_text, e)

    sent = await message.reply_text(
        text=caption,
        reply_markup=reply_markup,
        parse_mode=enums.ParseMode.HTML,
    )
    logger.info("SEARCH_TIMING stage=telegram_send query=%r poster_ms=%.1f send_total_ms=%.1f mode=text", query_text, poster_ms, (time.perf_counter() - send_started) * 1000)
    return sent



def format_autopost_qualities(raw_qualities) -> str:
    if not raw_qualities:
        return "N/A"

    if isinstance(raw_qualities, str):
        items = re.split(r"[,/|+\s]+", raw_qualities)
    else:
        items = list(raw_qualities)

    found = []
    for item in items:
        q = str(item).strip().lower()
        if q in ALLOWED_AUTOPOST_QUALITIES and q not in found:
            found.append(q)

    return " • ".join(found) if found else "N/A"


def build_autopost_caption(
    *,
    is_series: bool = False,
    title: str = "",
    year: str = "",
    season: str = "",
    languages: str = "N/A",
    qualities=None,
) -> str:
    # Group autoposts show only the title and release year; full details stay in PM.
    clean_title_raw = (title or "Unknown").strip()
    if is_series:
        # "Combined" describes the package, not the series title. Also
        # discard a season token accidentally captured as part of the title.
        clean_title_raw = re.sub(
            r"\s+(?:S\s*0*\d{1,2}|Season\s*0*\d{1,2})"
            r"(?:\s+Combined)?\s*$",
            "",
            clean_title_raw,
            flags=re.IGNORECASE,
        ).strip()
    clean_title = _esc(clean_title_raw or "Unknown")
    clean_year = _esc((year or "").strip())
    clean_season = (season or "").strip().upper()
    title_line = f"{clean_title} {clean_year}".strip()
    if is_series and clean_season:
        title_line = f"{title_line} {clean_season}".strip()
    # Add explicit line breaks so long titles do not appear clipped in group cards.
    title_lines = textwrap.wrap(title_line, width=30, break_long_words=False, break_on_hyphens=False)
    wrapped_title = "\n".join(title_lines) if title_lines else "Unknown"
    return f"🍿 <b>{wrapped_title}</b>"


def build_autopost_markup(get_files_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            _colored_button(
                "Get Files",
                style="primary",
                url=get_files_url,
            )
        ]
    ])


def simplify_search_query(raw_text: str) -> str:
    text = (raw_text or "").strip().lower()
    text = re.sub(r"@\S+|https?://\S+|www\.\S+", " ", text)
    text = re.sub(r"\(((?:19|20)\d{2})\)", r" \1 ", text)
    # Treat title punctuation (including ampersands) as separators so
    # equivalent catalogue/file spellings normalize to the same title key.
    text = re.sub(r"[._\-:/\\()\[\]{}&'’!?,]+", " ", text)
    tokens = [t for t in text.split() if t and t not in SEARCH_NOISE_TOKENS]
    return re.sub(r"\s+", " ", " ".join(tokens)).strip()


_SEARCH_METADATA_SEPARATORS_RE = re.compile(r"\s*[·‧•|]\s*")
_SEARCH_GENRE_WORDS = {
    "action", "adventure", "animation", "biography", "comedy", "crime",
    "documentary", "drama", "family", "fantasy", "history", "horror",
    "music", "musical", "mystery", "romance", "sci", "fi", "scifi",
    "science", "fiction", "sport", "sports", "thriller", "war", "western",
}


def strip_search_metadata(raw_query: str) -> str:
    """Remove separated genre/runtime labels while preserving the full title."""
    raw = str(raw_query or "").strip()
    if not raw:
        return ""

    segments = _SEARCH_METADATA_SEPARATORS_RE.split(raw)
    title = segments[0].strip()
    runtime_re = re.compile(
        r"(?i)\b\d+\s*(?:h|hr|hrs|hour|hours)"
        r"(?:\s*\d+\s*(?:m|min|mins|minute|minutes))?\b"
        r"|\b\d+\s*(?:m|min|mins|minute|minutes)\b"
    )

    for segment in segments[1:]:
        without_runtime = runtime_re.sub(" ", segment).strip(" \t,;:/-")
        if not without_runtime:
            continue
        words = re.findall(r"[a-z]+", without_runtime.casefold())
        if words and all(word in _SEARCH_GENRE_WORDS for word in words):
            continue
        title += " " + segment

    # Runtime labels may also be appended to the title without a separator.
    title = runtime_re.sub(" ", title)
    return re.sub(r"\s+", " ", title).strip()


def _extract_quality_from_file(file) -> str | None:
    text = f"{getattr(file, 'file_name', '') or ''} {getattr(file, 'caption', '') or ''}"
    qm = QUALITY_EXTRACT_RE.search(text)
    if qm:
        return qm.group(1).lower()
    if re.search(r"\b(?:4k|uhd|2160p)\b", text, re.IGNORECASE):
        return "4k"
    return None


def _get_language_tokens(lang_code: str) -> set[str]:
    norm = (lang_code or "").strip().lower()
    if not norm:
        return set()
    tokens = set(LANGUAGE_ALIASES.get(norm, {norm}))
    for name, code in (globals().get("LANGUAGES") or {}).items():
        name_l = str(name).strip().lower()
        code_l = str(code).strip().lower()
        if norm in {name_l, code_l}:
            tokens.add(name_l)
            tokens.add(code_l)
            tokens.update(LANGUAGE_ALIASES.get(name_l, set()))
            tokens.update(LANGUAGE_ALIASES.get(code_l, set()))
    return {t for t in tokens if t}


def _file_matches_language(file, lang_code: str) -> bool:
    lang_tokens = _get_language_tokens(lang_code)
    if not lang_tokens:
        return True
    raw_text = f"{getattr(file, 'file_name', '') or ''} {getattr(file, 'caption', '') or ''}".lower()
    tokenized = re.sub(r"[^a-z0-9]+", " ", raw_text)
    words = set(tokenized.split())
    if words & lang_tokens:
        return True
    for tok in lang_tokens:
        if len(tok) >= 3 and re.search(rf"\b{re.escape(tok)}", tokenized):
            return True
    return False




def _clean_picker_source_text(value) -> str:
    """Remove HTML tags and uploader prefixes from a filename/caption."""
    text = str(value or "")

    # Decode HTML entities and remove literal HTML tags.
    text = html.unescape(text)
    text = re.sub(r"<[^>]*>", " ", text)

    # Remove uploader tags such as @TrollerMawa_Ofcl or @trollermawa Ofcl.
    text = re.sub(
        r"^\s*@[\w.]+(?:\s+ofcl)?\s*[-–—:|]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    return re.sub(r"\s+", " ", text).strip()


def _strip_file_container_suffix(value: str) -> str:
    """Remove media/archive container suffixes without touching title tokens."""
    text = str(value or "").strip()
    # Multipart archives and split files: .zip.001, .rar.002, .7z.003,
    # .mkv.001, and .part01.rar.
    text = re.sub(
        r"(?i)(?:\.(?:zip|rar|7z|mkv|mp4|avi|mov|webm)\.\d{3,}|"
        r"\.part\d+\.(?:rar|7z)|\.r\d{2,})$",
        "",
        text,
    )
    # Ordinary media and archive extensions.
    text = re.sub(
        r"(?i)\.(?:mkv|mp4|avi|mov|webm|zip|rar|7z)$",
        "",
        text,
    )
    return text.strip()


def parse_file_entry(file) -> dict:
    file_name = getattr(file, "file_name", None) or ""
    caption = getattr(file, "caption", None) or ""

    # Clean both sources. Use the filename for the displayed title where possible.
    clean_name = _clean_picker_source_text(file_name)
    clean_caption = _clean_picker_source_text(caption)

    # A Telegram filename can be truncated while its caption retains the
    # complete release title (notably for episodic uploads). For series files,
    # prefer the caption only when it contains a longer title prefix before
    # the season/episode marker. Keep the filename preference for movies so
    # unrelated caption text cannot broaden movie identity matching.
    name_stem = _strip_file_container_suffix(clean_name)
    name_tokens = simplify_search_query(name_stem).split()
    caption_tokens = simplify_search_query(clean_caption).split()
    generic_name = (
        not name_tokens
        or (len(name_tokens) == 1 and len(name_tokens[0]) <= 2)
        or name_tokens[0] in {"movie", "video", "file"}
    )

    episode_re = re.compile(
        r"(?<![A-Z0-9])S\s*0*\d{1,2}\s*[-._ ]?\s*E(?:P|PISODE)?\s*0*\d{1,3}",
        re.IGNORECASE,
    )
    name_is_episode = bool(episode_re.search(clean_name))
    caption_is_episode = bool(episode_re.search(clean_caption))
    if generic_name and len(caption_tokens) > len(name_tokens):
        raw = clean_caption
    elif name_is_episode and caption_is_episode:
        name_prefix = episode_re.split(clean_name, maxsplit=1)[0]
        caption_prefix = episode_re.split(clean_caption, maxsplit=1)[0]
        raw = (
            clean_caption
            if len(simplify_search_query(caption_prefix).split())
            > len(simplify_search_query(name_prefix).split())
            else clean_name
        )
    else:
        raw = clean_name or clean_caption

    # Use both filename and caption for season detection.
    season_source = f"{clean_name} {clean_caption}".strip()

    raw = _strip_file_container_suffix(raw)
    raw = re.sub(r"\(((?:19|20)\d{2})\)", r" \1 ", raw)
    raw = re.sub(r"[._\-]+", " ", raw)

    normalized_raw = _RIP_COMPOUND_RE.sub(
        lambda m: re.sub(r"[\s._-]+", "", m.group(0)).lower(),
        raw,
    )

    # ---------------- SEASON DETECTION ----------------

    season = None

    season_text = re.sub(
        r"\(((?:19|20)\d{2})\)",
        r" \1 ",
        season_source,
    )
    season_text = re.sub(r"[._\-]+", " ", season_text)

    season_patterns = [
        # S01E01, S1 EP01, S01 EP 01
        r"(?<![A-Z0-9])S\s*0*(\d{1,2})"
        r"\s*E(?:P|PISODE)?\s*[\[(]?\s*\d{1,3}",

        # Season 1 Episode 1
        r"\bSeason\s*0*(\d{1,2})\b",

        # S01, S1, including combined episode filenames
        r"(?<![A-Z0-9])S\s*0*(\d{1,2})(?![A-Z0-9])",
    ]

    for pattern in season_patterns:
        match = re.search(pattern, season_text, re.IGNORECASE)
        if match:
            try:
                number = int(match.group(1))
                if 1 <= number <= 20:
                    season = number
                    break
            except (ValueError, IndexError):
                pass

    # If only an episode number is present, assume Season 1.
    if season is None and re.search(
        r"\bEP(?:ISODE)?\s*[\[(]?\s*\d{1,3}\b",
        season_text,
        re.IGNORECASE,
    ):
        season = 1

    # ---------------- QUALITY DETECTION ----------------

    quality = _extract_quality_from_file(file)

    # ---------------- TITLE AND YEAR DETECTION ----------------

    cut_pattern = re.compile(
        r"\bS\s*0*(?:[1-9]|1\d|20)\s*[- ]?\s*E(?:P)?\s*\d{0,3}\b|"
        r"\bS\s*0*(?:[1-9]|1\d|20)\b|"
        r"\bSeason\s*0*\d+\b|"
        r"\bEP(?:ISODE)?\s*\d{1,3}\b|"
        r"\b(?:360p|480p|540p|720p|1080p|1440p|2160p|4k)\b|"
        r"\b(?:webdl|webrip|bluray|brrip|bdrip|hdrip|dvdrip|hdcam|hevc|x264|x265|aac|dd5|esub)\b|"
        r"\b(?:hindi|tamil|telugu|malayalam|kannada|english|hin|tam|tel|mal|kan|eng)\b",
        re.IGNORECASE,
    )

    match = cut_pattern.search(normalized_raw)
    head = normalized_raw[:match.start()] if match else normalized_raw

    # Telegram's file_name field can be shorter than the indexed caption.
    # For movie titles, recover only a clear continuation of the filename's
    # final (possibly truncated) title token from the caption; don't replace
    # the title with unrelated caption text.
    if clean_caption and head:
        caption_raw = _strip_file_container_suffix(clean_caption)
        caption_raw = re.sub(r"\(((?:19|20)\d{2})\)", r" \1 ", caption_raw)
        caption_raw = re.sub(r"[._\-]+", " ", caption_raw)
        caption_normalized = _RIP_COMPOUND_RE.sub(
            lambda m: re.sub(r"[\s._-]+", "", m.group(0)).lower(),
            caption_raw,
        )
        caption_cut = cut_pattern.search(caption_normalized)
        caption_head = caption_normalized[:caption_cut.start()] if caption_cut else caption_normalized
        name_words = re.sub(r"\b((?:19|20)\d{2})\b", "", head).split()
        caption_words = re.sub(
            r"\b((?:19|20)\d{2})\b", "", caption_head
        ).split()
        if (
            len(name_words) >= 2
            and len(caption_words) >= len(name_words)
            and caption_words[:len(name_words) - 1] == name_words[:-1]
            and caption_words[len(name_words) - 1].startswith(name_words[-1])
            and len(caption_words[len(name_words) - 1]) > len(name_words[-1])
        ):
            head = caption_head
            normalized_raw = caption_normalized

    year = ""

    year_match = re.search(r"\b((?:19|20)\d{2})\b", head)
    if year_match:
        year = year_match.group(1)
        head = head[:year_match.start()]
    else:
        year_match = re.search(
            r"\b((?:19|20)\d{2})\b",
            normalized_raw,
        )
        if year_match:
            year = year_match.group(1)

    # Telegram may store a shortened file_name while the full release title
    # and year remain in the indexed caption. Keep the filename-derived title,
    # but use the caption as a metadata fallback when the filename has no year.
    if not year and clean_caption:
        caption_raw = _strip_file_container_suffix(clean_caption)
        caption_raw = re.sub(r"\(((?:19|20)\d{2})\)", r" \1 ", caption_raw)
        caption_raw = re.sub(r"[._\-]+", " ", caption_raw)
        caption_normalized = _RIP_COMPOUND_RE.sub(
            lambda m: re.sub(r"[\s._-]+", "", m.group(0)).lower(),
            caption_raw,
        )
        caption_cut = cut_pattern.search(caption_normalized)
        caption_head = caption_normalized[:caption_cut.start()] if caption_cut else caption_normalized
        caption_year = re.search(r"\b((?:19|20)\d{2})\b", caption_head)
        if not caption_year:
            caption_year = re.search(r"\b((?:19|20)\d{2})\b", caption_normalized)
        if caption_year:
            year = caption_year.group(1)

    head = _strip_season_tokens(head)

    noise_plus_rip = SEARCH_NOISE_TOKENS | {
        "br", "bd", "hd", "dvd", "web", "rip", "dl", "scr"
    }

    words = [
        word
        for word in head.split()
        if word.lower() not in noise_plus_rip
    ]

    clean_title = _smart_title_case(" ".join(words))

    return {
        "file": file,
        "title": clean_title,
        "year": year,
        "season": season,
        "quality": quality,
    }




def _extract_multi_season_request(value: str) -> tuple[list[int], str]:
    return extract_multi_season_request(value)


def _requested_episode_from_text(value: str):
    """Return (season, episode) only when the user explicitly requests an episode."""
    text = str(value or "")
    match = re.search(
        r"(?<![A-Z0-9])S\s*0*(\d{1,2})\s*E(?:P|PISODE)?\s*0*(\d{1,3})(?!\d)",
        text,
        re.IGNORECASE,
    )
    if match:
        return int(match.group(1)), int(match.group(2))

    match = re.search(
        r"\bSeason\s*0*(\d{1,2})\s*(?:Episode|Ep)\s*0*(\d{1,3})\b",
        text,
        re.IGNORECASE,
    )
    if not match:
        match = re.search(
            r"(?<![A-Z0-9])S\s*0*(\d{1,2})\s+(?:Episode|Ep)\s*0*(\d{1,3})\b",
            text,
            re.IGNORECASE,
        )
    if match:
        return int(match.group(1)), int(match.group(2))

    # Compact alternative notation: 1x02, 2x10, etc.
    match = re.search(
        r"(?<![A-Z0-9])(\d{1,2})\s*[xX]\s*0*(\d{1,3})(?!\d)",
        text,
    )
    if match:
        season, episode = int(match.group(1)), int(match.group(2))
        if 1 <= season <= 20:
            return season, episode

    # "Episode 2" without a season conventionally means Season 1.
    match = re.search(r"\b(?:Episode|Ep)\s*0*(\d{1,3})\b", text, re.IGNORECASE)
    if match:
        return 1, int(match.group(1))
    return None


def _file_has_requested_episode(file, season: int, episode: int) -> bool:
    """Check the actual filename/caption for the requested season and episode."""
    source = _clean_picker_source_text(
        f"{getattr(file, 'file_name', '') or ''} {getattr(file, 'caption', '') or ''}"
    )
    source = re.sub(r"[._-]+", " ", source)

    # Standard forms: S01E02, S1 EP 2, S01 Episode 02.
    patterns = (
        rf"(?<![A-Z0-9])S\s*0*{season}\s*E(?:P|PISODE)?\s*0*{episode}(?!\d)",
        rf"(?<![A-Z0-9])S\s*0*{season}\s+Episode\s+0*{episode}(?!\d)",
        rf"\bSeason\s+0*{season}\s+Episode\s+0*{episode}(?!\d)",
    )
    if any(re.search(pattern, source, re.IGNORECASE) for pattern in patterns):
        return True

    # Episode-only filenames are accepted only for the conventional Season 1 request.
    if season == 1 and re.search(
        rf"\b(?:EP|Episode)\s*0*{episode}(?!\d)", source, re.IGNORECASE
    ):
        return True
    return False


def collect_entry_qualities(entry: dict) -> list[str]:
    qualities = set(entry.get("qualities") or ())
    for f in entry.get("files") or []:
        q = _extract_quality_from_file(f)
        if q:
            qualities.add(q)
    return sorted(
        qualities,
        key=lambda q: QUALITY_ORDER.index(q) if q in QUALITY_ORDER else 99,
        reverse=True,
    )



def build_search_entries(query: str, files: list, limit: int = 15) -> list[dict]:
    # Keep a supplied release year as a separate constraint. The parsed title
    # intentionally excludes the year, so matching "Title (2025)" against the
    # title alone must not fail and bypass the series quality picker.
    query_text = str(query or "")
    query_year_match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", query_text)
    query_year = query_year_match.group(1) if query_year_match else ""
    title_query = (
        re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", query_text)
        if query_year else query_text
    )
    q = simplify_search_query(title_query)
    if not q or not files:
        return []

    q_tokens = set(q.split())
    buckets = {}

    # Resolve only explicitly verified aliases before grouping. Infer a missing
    # release year only when this candidate pool contains exactly one known
    # year for the same media type/title/season; ambiguous years stay separate.
    parsed_files = []
    known_years = {}
    for candidate in files:
        parsed = parse_file_entry(candidate)
        parsed_title = str(parsed.get("title") or "").strip()
        if not parsed_title:
            continue
        alias = resolve_verified_alias(parsed_title)
        canonical = simplify_search_query(
            alias.get("title") if alias else parsed_title
        )
        media_type = "series" if parsed.get("season") is not None else "movie"
        # Infer series years across all seasons of the same show identity.
        # The season remains part of the final bucket key, not the year scope.
        scope = (media_type, canonical)
        parsed_year = str(parsed.get("year") or "").strip()
        if parsed_year:
            known_years.setdefault(scope, set()).add(parsed_year)
        parsed_files.append((candidate, parsed, canonical, scope))

    for f, info, canon_title, identity_scope in parsed_files:
        title = info["title"]
        if not title:
            continue

        norm_title = simplify_search_query(title)
        if not norm_title:
            continue

        # A year-qualified search is also an identity constraint. Filenames
        # without a year may still match, but only when their parsed title is
        # exactly the requested title (e.g. Dark 2017 must not include Dark Matter).
        file_year = str(info.get("year") or "").strip()
        if not matches_requested_title_year(
            q, query_year, norm_title, file_year,
            allow_missing_file_year=True,
            # A detected series year is part of show identity. Do not let a
            # same-title reboot with a different year enter this result pool.
            ignore_conflicting_file_year=False,
        ):
            continue

        title_tokens = set(norm_title.split())

        if len(q_tokens) > 1:
            # The candidate fetch stage accepts exact compact title identity
            # (e.g. "Vision Quest" -> "VisionQuest"). Apply the same rule
            # while building picker entries, otherwise episodic candidates
            # are found but discarded here and the normal file list is shown.
            compact_exact_match = (
                compact_title_key(q) == compact_title_key(norm_title)
            )
            phrase_match = compact_exact_match or bool(
                re.search(
                    rf"(?<![a-z0-9]){re.escape(q)}(?![a-z0-9])",
                    norm_title,
                    re.IGNORECASE,
                )
            )

            if not phrase_match:
                # The bounded DB fallback can return a close title spelling
                # (for example "akasamlo" vs "aakasamlo"). Accept it only
                # when the complete phrase is highly similar and every query
                # token has a close counterpart in the parsed title.
                title_ratio = difflib.SequenceMatcher(None, q, norm_title).ratio()
                token_scores = [
                    max(
                        (
                            difflib.SequenceMatcher(None, token, title_token).ratio()
                            for title_token in title_tokens
                        ),
                        default=0.0,
                    )
                    for token in q_tokens
                ]
                # Franchise searches may match a full base title plus a sequel
                # subtitle (e.g. "Jurassic Park II The Lost World"). Require every
                # query token to match, but do not require the entire longer sequel
                # title to have near-identical length.
                if not token_scores or min(token_scores) < 0.78 or title_ratio < 0.45:
                    continue

            has_token = True

        else:
            query_token = next(iter(q_tokens))

            if len(query_token) <= 2:
                has_token = query_token in title_tokens
            else:
                # A partial prefix is not proof of a title match:
                # "dark" must not pull in "Darkness Falls". Exact tokens
                # still match sequels such as "Deadpool & Wolverine".
                has_token = query_token in title_tokens

        ratio = difflib.SequenceMatcher(None, q, norm_title).ratio()

        if len(q) <= 2:
            if not has_token:
                continue
        elif not has_token and ratio < 0.55:
            continue

        # Keep the remaining original build_search_entries()
        # grouping, scoring and return logic below this point.


        exact_match = int(
            norm_title == q
            or compact_title_key(norm_title) == compact_title_key(q)
            or norm_title.startswith(q + " ")
        )
        token_overlap = len(q_tokens & title_tokens)
        score = exact_match * 100 + token_overlap * 20 + ratio * 10


        canon_title = re.sub(r"\s+", " ", canon_title).strip()
        known = known_years.get(identity_scope, set())
        inferred_year = next(iter(known)) if len(known) == 1 else ""
        group_year = str(info.get("year") or inferred_year).strip()
        allow_missing_year = bool(
            group_year and not str(info.get("year") or "").strip()
            and len(known) == 1
        )
        alias = resolve_verified_alias(title)
        display_title = alias.get("title") if alias else title
        if info["season"] is not None:
            key = ("series", canon_title, group_year, info["season"])
            year_part = f" {group_year}" if group_year else ""
            label = f"{display_title}{year_part} Season {info['season']}"
            search_query = f"{display_title} S{info['season']:02d}"
        else:
            key = ("movie", canon_title, group_year)
            year_part = f" {group_year}" if group_year else ""
            label = f"{display_title}{year_part}".strip()
            search_query = label

        if key not in buckets:
            buckets[key] = {
                "type": "series" if info["season"] is not None else "movie",
                "title": title,
                "season": info["season"],
                "year": group_year,
                "allow_missing_year": allow_missing_year,
                "label": label,
                "search_query": search_query,
                "qualities": set(),
                "files": [],
                "score": score,
            }
        elif score > buckets[key]["score"]:
            buckets[key]["score"] = score

        buckets[key]["allow_missing_year"] = (
            buckets[key].get("allow_missing_year", False) or allow_missing_year
        )
        buckets[key]["files"].append(f)
        if info["quality"]:
            buckets[key]["qualities"].add(info["quality"])

    entries = list(buckets.values())
    for entry in entries:
        entry["files"] = sort_episode_files(entry["files"])

    entries.sort(
        key=lambda e: (
            -round(e["score"], 2),
            e["season"] if e["season"] is not None else 999,
            e["label"],
        )
    )
    return entries[:limit]


def build_entry_picker_markup(entries: list[dict], token: str, user_id: int) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text=f"📁 {entry['label']}", callback_data=f"pickentry#{token}#{idx}#{user_id}")]
        for idx, entry in enumerate(entries)
    ]
    buttons.append([_colored_button("✕ CLOSE RESULTS", style="danger", callback_data="close_data")])
    return InlineKeyboardMarkup(buttons)


def build_quality_picker_markup(
    entry: dict,
    token: str,
    idx: int,
    user_id: int,
    *,
    show_back: bool = True,
) -> InlineKeyboardMarkup:
    available_quals = collect_entry_qualities(entry)
    entry["qualities"] = set(available_quals)
    all_label = "📁 All Episodes" if entry.get("type") == "series" else "📁 All Files"

    buttons = [
        [InlineKeyboardButton(text=all_label, callback_data=f"pickqual#{token}#{idx}#all#{user_id}")]
    ]
    for q in available_quals:
        buttons.append([
            InlineKeyboardButton(text=f"📁 {q}", callback_data=f"pickqual#{token}#{idx}#{q}#{user_id}")
        ])
    if show_back:
        buttons.append([InlineKeyboardButton(text="⬅️ BACK", callback_data=f"pickback#{token}#{user_id}")])
    buttons.append([_colored_button("✕ CLOSE RESULTS", style="danger", callback_data="close_data")])
    return InlineKeyboardMarkup(buttons)


async def _open_entry_results_directly(
    client,
    query_or_msg,
    entry: dict,
    *,
    quality: str | None = None,
    picker_msg=None,
    cached_data: dict | None = None,
):
    if isinstance(query_or_msg, CallbackQuery):
        cached = cached_data
        if cached is None and picker_msg is not None:
            for item in SIMPLIFIED_SEARCH_CACHE.values():
                if isinstance(item, dict) and item.get("orig_message") and item.get("entries"):
                    if entry in item["entries"]:
                        cached = item
                        break
        target_msg = (
            (cached.get("orig_message") if isinstance(cached, dict) else None)
            or query_or_msg.message.reply_to_message
            or query_or_msg.message
        )
    else:
        target_msg = query_or_msg

    target_chat_id = target_msg.chat.id if getattr(target_msg, "chat", None) else query_or_msg.message.chat.id
    target_key = _message_cache_key(target_msg)

    if entry.get("search_query"):
        search_base = entry["search_query"]
    elif entry.get("season") is not None and entry.get("title"):
        search_base = f"{entry['title']} S{int(entry['season']):02d}"
    else:
        search_base = entry.get("label") or entry.get("title") or ""

    strict_season = entry.get("season")

    if quality and quality.lower().strip() != "all":
        selected_qual = quality.lower().strip()
        final_query = f"{search_base} {selected_qual}".strip()
    else:
        selected_qual = None
        final_query = search_base

    # Picker entries may contain only the first indexed batch of files.
    # Always refresh from the database when a quality is selected (or the
    # entry is opened), bypassing the per-message cached pool so newly indexed
    # episodes and files beyond the initial cap are not silently omitted.
    raw_pool = await _fetch_candidate_files(
        target_chat_id,
        search_base,
        key=None,
        strict_season=strict_season,
    )

    # Merge the original picker snapshot as a fallback, then deduplicate.
    # This keeps already-discovered files if a transient DB search is partial.
    pool_files = []
    seen_ids = set()
    for file in list(raw_pool or []) + list(entry.get("files") or []):
        file_id = getattr(file, "file_id", None)
        identity = str(file_id) if file_id else (
            getattr(file, "file_name", None),
            getattr(file, "caption", None),
            getattr(file, "file_size", None),
        )
        if identity in seen_ids:
            continue
        seen_ids.add(identity)
        pool_files.append(file)

    # The DB query already scopes by title and season. Filename parsing can
    # produce a slightly different title (uploader tags, release metadata, etc.),
    # so an exact parsed-title match must never erase a valid season result.
    # Prefer exact entry matches when available; otherwise retain the DB result
    # pool, while enforcing the requested season independently.
    season_pool = (
        [f for f in pool_files if _file_matches_season(f, strict_season)]
        if strict_season is not None
        else pool_files
    )
    scoped_files = [f for f in season_pool if _file_matches_entry(f, entry)]
    if scoped_files:
        pool_files = scoped_files
    else:
        # Never fall back to the entire broad DB result pool after a user has
        # selected a specific title. The picker snapshot was grouped by this
        # exact title/year/season and is the only safe fallback.
        snapshot_files = list(entry.get("files") or [])
        pool_files = [
            f for f in snapshot_files
            if (
                (strict_season is None or _file_matches_season(f, strict_season))
                and _file_matches_entry(f, entry)
            )
        ]
        logger.warning(
            "SMART_SEARCH strict_title_fallback title=%r year=%r db_candidates=%d snapshot_candidates=%d safe_fallback=%d",
            entry.get("title"), entry.get("year"), len(season_pool),
            len(snapshot_files), len(pool_files),
        )

    logger.info(
        "Picker result filtering: title=%r season=%r quality=%r candidates=%d title_matches=%d",
        entry.get("title"), strict_season, selected_qual,
        len(season_pool), len(scoped_files),
    )

    matched_files = (
        _filter_files_by_quality_and_language(pool_files, quality=selected_qual)
        if selected_qual else pool_files
    )

    logger.info(
        "Picker result filtering complete: title=%r season=%r quality=%r matched=%d",
        entry.get("title"), strict_season, selected_qual, len(matched_files),
    )

    if picker_msg is not None:
        try:
            await picker_msg.delete()
        except Exception:
            pass

    await auto_filter(
        client,
        target_msg,
        skip_picker=True,
        direct_search=final_query,
        direct_files=sort_episode_files(matched_files),
        base_pool_files=pool_files,
        initial_quality=selected_qual,
    )


async def maybe_show_simplified_picker(client, message, query_text: str, files: list) -> bool:
    # auto_filter has already loaded and cached the full candidate pool for this
    # message. Reuse it instead of issuing the same MongoDB search a second time.
    cache_key = f"{message.chat.id}-{message.id}"
    cached_pool = BASE_SEARCH_POOL_CACHE.get(cache_key)
    pool = list(cached_pool) if cached_pool else list(files or [])
    entries = build_search_entries(query_text, pool, limit=15)
    if not entries:
        return False

    user_id = message.from_user.id if message.from_user else 0
    token = uuid.uuid4().hex[:10]
    _cache_set(
        SIMPLIFIED_SEARCH_CACHE,
        token,
        {
            "query_text": query_text,
            "entries": entries,
            "orig_message": message,
        },
    )
    # Picker callbacks use the in-memory cache immediately; persist the backup
    # asynchronously so a MongoDB write does not delay the user's first reply.
    asyncio.create_task(
        _save_picker_to_db(token, query_text, entries, message.chat.id if message.chat else None)
    )

    if entries:
        # Auto-open a clear best match instead of showing the intermediate
        # "Multiple results" picker. Keep the picker when the top candidates
        # are genuinely ambiguous (similar scores).
        best_entry = entries[0]
        query_tokens = set(simplify_search_query(query_text).split())
        best_identity = simplify_search_query(
            f"{best_entry.get('title') or ''} {best_entry.get('year') or ''}"
        )
        best_title_tokens = set(best_identity.split())
        best_score = float(best_entry.get("score", 0) or 0)
        second_score = float(entries[1].get("score", 0) or 0) if len(entries) > 1 else 0.0
        query_covered = bool(query_tokens) and query_tokens.issubset(best_title_tokens)
        score_lead = best_score - second_score
        clear_best_match = query_covered and (len(entries) == 1 or score_lead >= 8.0)

    # Short searches are ambiguous by nature. If a short query matches
    # a longer title (e.g. "X" -> "X-Men"), show the title picker instead
    # of jumping straight into every file for that title. Exact full-title
    # matches can still open directly.
    query_norm = simplify_search_query(query_text)
    query_word_count = len(query_norm.split())
    best_entry = entries[0]
    best_title = str(best_entry.get("title") or best_entry.get("label") or "")
    best_title_norm = simplify_search_query(best_title)
    best_year = str(best_entry.get("year") or "").strip()
    query_year_match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", str(query_text or ""))
    query_year = query_year_match.group(1) if query_year_match else ""
    query_title_text = (
        re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", str(query_text or ""))
        if query_year else str(query_text or "")
    )
    query_title_norm = simplify_search_query(query_title_text)
    exact_title_match = bool(
        query_title_norm and (
            best_title_norm == query_title_norm
            or compact_title_key(best_title_norm) == compact_title_key(query_title_norm)
        )
    )
    exact_identity_match = bool(
        exact_title_match and query_year and best_year == query_year
    )
    same_title_entries = [
        entry for entry in entries
        if simplify_search_query(entry.get("title") or entry.get("label") or "") == best_title_norm
    ]
    unambiguous_exact_title = bool(
        exact_title_match and not query_year and len(same_title_entries) == 1
    )
    exact_catalogue_match = exact_identity_match or unambiguous_exact_title

    # An exact title+year identity wins over weaker fuzzy alternatives. If
    # the user omitted the year, auto-open only when that exact title has one
    # catalogue identity; multiple releases with the same title stay ambiguous.
    # Preserve the existing conservative best-match rule for non-exact searches.
    if exact_catalogue_match or (
        len(entries) == 1 and query_word_count > 2 and clear_best_match
    ):

        if best_entry.get("type") == "series":
            await message.reply_text(
                text=f"<b>{_esc(best_entry.get('label') or best_entry.get('title') or query_text)} — choose quality</b>",
                reply_markup=build_quality_picker_markup(
                    best_entry, token, 0, user_id, show_back=False
                ),
                parse_mode=enums.ParseMode.HTML,
            )
        else:
            await _open_entry_results_directly(client, message, best_entry)

        return True

    await message.reply_text(
        text=f"<b>Multiple results found for:</b> <code>{_esc(query_text)}</code>",
        reply_markup=build_entry_picker_markup(entries, token, user_id),
        parse_mode=enums.ParseMode.HTML,
    )
    return True


async def build_no_results_keyboard(query_text: str) -> InlineKeyboardMarkup:
    google = quote_plus((query_text or "").strip())
    buttons = [[
        _colored_button(
            "Google Search",
            style="success",
            url=f"https://www.google.com/search?q={google}",
        )
    ]]
    try:
        from plugins.notify_me import is_notify_enabled, create_notify_button
        if await is_notify_enabled():
            notify_btn = await create_notify_button(query_text)
            if notify_btn:
                buttons.append([notify_btn])
    except Exception as exc:
        logger.warning("Could not add Notify Me button: %s", exc)
    admin_url = (
        globals().get("OWNER_LNK")
        or globals().get("SUPPORT_CHAT_LNK")
        or globals().get("GRP_LNK")
    )
    if admin_url:
        buttons[0].append(
            _colored_button(
                "Contact Admin",
                style="danger",
                url=admin_url,
            )
        )
    return InlineKeyboardMarkup(buttons)


async def send_search_issue_log(
    client,
    message,
    query_text: str,
    issue_type: str,
    corrected_query: str | None = None,
):
    """Send search failures and spelling issues in the familiar Database log style."""
    log_chat = globals().get("LOG_CHANNEL")
    if not log_chat or int(log_chat) == -100:
        logger.error(
            "SEARCH_ISSUE_LOG_UNAVAILABLE: LOG_CHANNEL is not configured; type=%s query=%r",
            issue_type, query_text,
        )
        return False

    try:
        user = getattr(message, "from_user", None)
        chat = getattr(message, "chat", None)
        user_id = getattr(user, "id", 0) if user else 0
        first_name = getattr(user, "first_name", None) or ""
        last_name = getattr(user, "last_name", None) or ""
        user_name = (
            getattr(user, "full_name", None)
            or " ".join(part for part in (first_name, last_name) if part)
            or "Unknown"
        )
        username = getattr(user, "username", None) if user else None
        # Always retain exactly what the user sent. Some call sites pass a
        # normalized/corrected search string; log that separately so failed
        # requests never lose the original spelling or requested constraints.
        raw_message = (
            getattr(message, "text", None)
            or getattr(message, "caption", None)
            or ""
        )
        # Do not normalize or trim the user's original request for the log.
        # This keeps language, year, quality, and other requested title details
        # exactly as entered; HTML <code> formatting below preserves the
        # familiar monospace/typewriter appearance.
        processed_query = str(query_text or "").strip()
        safe_query = raw_message if raw_message else (processed_query or "—")
        normalized_type = str(issue_type).upper()

        if normalized_type == "NO_RESULTS":
            heading = "#No Files Found for this request,"
        elif normalized_type == "SPELLING_CORRECTED":
            heading = "#Spelling Corrected"
        elif normalized_type == "SPELLING_SUGGESTION":
            heading = "#Spelling Mistake / Did You Mean"
        elif normalized_type == "FUZZY_MATCH":
            heading = "#Possible Spelling Mistake"
        else:
            heading = "#Search Issue"

        # Keep the familiar Database log layout, but include enough context
        # to identify the user and distinguish the raw request from any
        # normalized query used internally by Smart Search.
        lines = [
            heading,
            "",
            f'id : <a href="tg://user?id={user_id}">{user_id}</a>',
            f"Name : {html.escape(str(user_name))}",
        ]
        if username:
            lines.append(f"Username : @{html.escape(str(username))}")
        if chat is not None:
            chat_id = getattr(chat, "id", None)
            chat_title = getattr(chat, "title", None) or getattr(chat, "username", None)
            if chat_id is not None:
                chat_label = f" ({chat_title})" if chat_title else ""
                lines.append(f"Chat : <code>{chat_id}</code>{html.escape(chat_label)}")
        message_id = getattr(message, "id", None)
        if message_id is not None:
            lines.append(f"Message ID : <code>{message_id}</code>")
        lines.extend(["", f"Message : <code>{html.escape(safe_query)}</code>"])
        if processed_query and processed_query != safe_query:
            lines.append(f"Search query : <code>{html.escape(processed_query)}</code>")
        if corrected_query:
            label = "Corrected title" if normalized_type == "SPELLING_CORRECTED" else "Did you mean"
            lines.append(f"{label} : <code>{html.escape(str(corrected_query).strip())}</code>")
        if normalized_type == "NO_RESULTS":
            lines.extend(["", "ignore if spelling is wrong"])

        await client.send_message(
            chat_id=int(log_chat),
            text="\n".join(lines),
            parse_mode=enums.ParseMode.HTML,
            disable_web_page_preview=True,
        )
        logger.info(
            "SEARCH_ISSUE_LOG_SENT type=%s user_id=%s query=%r corrected=%r chat_id=%s",
            normalized_type, user_id, safe_query, corrected_query,
            getattr(chat, "id", None),
        )
        return True
    except Exception:
        logger.exception(
            "SEARCH_ISSUE_LOG_FAILED type=%s query=%r",
            issue_type, query_text,
        )
        return False


async def send_no_files_log(client, message, query_text: str):
    """Compatibility wrapper for existing no-result call sites."""
    return await send_search_issue_log(
        client, message, query_text, issue_type="NO_RESULTS"
    )



def extract_season_episode(file) -> tuple[int, int] | None:
    file_name = getattr(file, "file_name", None) or ""
    caption = getattr(file, "caption", None) or ""

    text = _clean_picker_source_text(
        f"{file_name} {caption}"
    )

    # S01E01, S01 EP01, S1 Episode 1
    match = re.search(
        r"(?<![A-Z0-9])S\s*0*(\d{1,2})"
        r"\s*[-._ ]?\s*E(?:P|PISODE)?\s*[\[(]?\s*(\d{1,3})",
        text,
        re.IGNORECASE,
    )

    if match:
        return int(match.group(1)), int(match.group(2))

    # Season 1 Episode 1
    match = re.search(
        r"\bSeason\s*0*(\d{1,2}).*?"
        r"\bEP(?:ISODE)?\s*[\[(]?\s*(\d{1,3})",
        text,
        re.IGNORECASE,
    )

    if match:
        return int(match.group(1)), int(match.group(2))

    # Episode-only filename: assume Season 1.
    match = re.search(
        r"\bEP(?:ISODE)?\s*[\[(]?\s*(\d{1,3})",
        text,
        re.IGNORECASE,
    )

    if match:
        return 1, int(match.group(1))

    return None


def _file_size_bytes(file) -> int:
    try:
        return int(getattr(file, "file_size", 0) or 0)
    except Exception:
        return 0


def sort_episode_files(files):
    if not files:
        return []
    files_list = list(files)
    episode_matches = [(extract_season_episode(f), idx, f) for idx, f in enumerate(files_list)]
    ep_count = sum(1 for se, _, _ in episode_matches if se is not None)

    if ep_count >= 2:
        sorted_items = sorted(
            episode_matches,
            key=lambda item: (
                0 if item[0] is not None else 1,
                item[0][0] if item[0] is not None else 999999,
                item[0][1] if item[0] is not None else 999999,
                item[1],
            ),
        )
        return [item[2] for item in sorted_items]

    sorted_movies = sorted(
        enumerate(files_list),
        key=lambda item: (-_file_size_bytes(item[1]), item[0]),
    )
    return [item[1] for item in sorted_movies]


def _get_active_filter_state(key: str) -> dict:
    raw = ACTIVE_RESULT_FILTERS.get(key)
    if isinstance(raw, dict):
        return {
            "quality": raw.get("quality"),
            "language": raw.get("language"),
            "locked_quality": raw.get("locked_quality"),
            "season": raw.get("season"),
        }
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        ftype, fval = raw
        if ftype == "quality":
            return {"quality": fval, "language": None, "locked_quality": None, "season": None}
        if ftype == "language":
            return {"quality": None, "language": fval, "locked_quality": None, "season": None}
    return {"quality": None, "language": None, "locked_quality": None, "season": None}


def _set_active_filter_state(key: str, state: dict):
    _cache_set(ACTIVE_RESULT_FILTERS, key, dict(state))


def _paginate_files(files: list, offset: int, settings: dict):
    settings = settings or {}
    page_size = 10 if (ULTRA_FAST_MODE or settings.get("max_btn", True)) else int(MAX_B_TN)
    offset = max(0, int(offset or 0))
    if not files:
        return [], "", 0
    ordered_files = sort_episode_files(files)
    total = len(ordered_files)
    page_files = ordered_files[offset:offset + page_size]
    next_offset = (offset + page_size) if (offset + page_size) < total else ""
    return page_files, next_offset, total


async def _fetch_candidate_files(
    chat_id,
    search_query: str,
    key: str | None = None,
    *,
    strict_season: int | None = None,
    issue_context: dict | None = None,
) -> list:
    fetch_started = time.perf_counter()
    cached_pool = BASE_SEARCH_POOL_CACHE.get(key) if key else None
    if cached_pool:
        pool_list = list(cached_pool)
        logger.info("SEARCH_TIMING stage=candidate_cache query=%r ms=%.1f files=%d", search_query, (time.perf_counter() - fetch_started) * 1000, len(pool_list))
        if strict_season is not None:
            season_scoped = [f for f in pool_list if _file_matches_season(f, strict_season)]
            if season_scoped:
                return season_scoped
        else:
            return pool_list

    query_cache_key = (
        int(chat_id) if chat_id is not None else 0,
        simplify_search_query(search_query),
        int(strict_season) if strict_season is not None else None,
    )
    loop = asyncio.get_running_loop()
    cached_query = QUERY_POOL_CACHE.get(query_cache_key)
    if cached_query and loop.time() - cached_query[0] < 20:
        if issue_context is not None and len(cached_query) > 2:
            issue_context["fuzzy_title"] = cached_query[2]
        logger.info("SEARCH_TIMING stage=query_cache query=%r ms=%.1f files=%d", search_query, (time.perf_counter() - fetch_started) * 1000, len(cached_query[1]))
        return list(cached_query[1])

    queries_to_try = []
    q_clean = (search_query or "").strip()
    if q_clean:
        queries_to_try.append(q_clean)
        if strict_season is None:
            q_no_qual = _strip_quality_tokens(q_clean)
            if q_no_qual and q_no_qual not in queries_to_try:
                queries_to_try.append(q_no_qual)
            q_title = _clean_poster_title(q_clean)
            if q_title and q_title not in queries_to_try:
                queries_to_try.append(q_title)
        else:
            # Search the title without the season token as a fallback. The
            # database text index may not match "S01" against filenames stored
            # as "S01E08"; fetch the title pool, then enforce the season using
            # the parsed filename metadata below.
            base_no_season = _strip_season_tokens(_strip_quality_tokens(q_clean))
            if base_no_season:
                s_alt = f"{base_no_season} S{int(strict_season):02d}"
                if s_alt not in queries_to_try:
                    queries_to_try.append(s_alt)
                if base_no_season not in queries_to_try:
                    queries_to_try.append(base_no_season)

    logger.info(
        "Picker DB search variants: query=%r season=%r variants=%r",
        search_query, strict_season, queries_to_try,
    )

    for q in queries_to_try:
        db_started = time.perf_counter()
        try:
            all_files, _, _ = await get_search_results(
                chat_id,
                q,
                offset=0,
                max_results=500,
                filter=True,
            )
        except TypeError:
            all_files, _, _ = await get_search_results(
                chat_id,
                q,
                offset=0,
                filter=True,
            )
        except Exception:
            all_files = []

        logger.info("SEARCH_TIMING stage=mongo_query query=%r variant=%r ms=%.1f raw_files=%d", search_query, q, (time.perf_counter() - db_started) * 1000, len(all_files or []))
        if all_files:
            files_list = list(all_files)
            if strict_season is not None:
                season_rows = []
                for candidate in files_list:
                    candidate_season = _extract_file_season(candidate)
                    candidate_name = (
                        getattr(candidate, "file_name", None)
                        or getattr(candidate, "caption", None)
                        or ""
                    )
                    season_rows.append({
                        "name": str(candidate_name)[:180],
                        "parsed_season": candidate_season,
                        "episode": extract_season_episode(candidate),
                        "included": candidate_season == int(strict_season),
                    })
                logger.info(
                    "SEASON_CANDIDATE_DIAGNOSTIC query=%r requested_season=%r raw=%d rows=%r",
                    search_query, strict_season, len(files_list), season_rows,
                )
                files_list = [f for f in files_list if _file_matches_season(f, strict_season)]
            if files_list:
                QUERY_POOL_CACHE[query_cache_key] = (loop.time(), list(files_list))
                if len(QUERY_POOL_CACHE) > 300:
                    QUERY_POOL_CACHE.pop(next(iter(QUERY_POOL_CACHE)))
                if key:
                    _cache_set(BASE_SEARCH_POOL_CACHE, key, files_list)
                return files_list

    # Strict matching is always attempted first. Only when every exact DB
    # variant misses, run a bounded typo-tolerant lookup against likely title
    # tokens. This catches joined/split words and a single extra/missing
    # character without weakening normal Mongo search or its false-positive
    # protections.
    if not strict_season:
        title_query = _strip_season_tokens(_strip_quality_tokens(q_clean)) or q_clean
        normalized_query = simplify_search_query(title_query)
        query_tokens = [w for w in normalized_query.split() if len(w) >= 4]
        compact_query = re.sub(r"[^a-z0-9]", "", normalized_query)
        if len(query_tokens) >= 1 and len(compact_query) >= 6:
            probe_patterns = []
            for word in sorted(query_tokens, key=len, reverse=True)[:3]:
                # Permit one inserted character after the first character;
                # e.g. "akasam" can probe the stored token "aakasamlo".
                head = re.escape(word[0]) + r"[a-z]?" + re.escape(word[1:4])
                probe_patterns.append(re.compile(
                    rf"(?<![a-z0-9]){head}[a-z0-9]*",
                    re.IGNORECASE,
                ))

            async def _fuzzy_probe(model):
                async def _one_probe(rx):
                    query_filter = {"$or": [{"file_name": rx}, {"caption": rx}]}
                    try:
                        return await model.find(query_filter).sort("$natural", -1).limit(120).to_list(length=120)
                    except Exception as exc:
                        logger.debug("Bounded fuzzy probe failed: %s", exc)
                        return []
                batches = await asyncio.gather(*(_one_probe(rx) for rx in probe_patterns))
                merged, seen_ids = [], set()
                for batch in batches:
                    for item in batch:
                        ident = getattr(item, "file_id", None) or getattr(item, "file_name", None)
                        if ident in seen_ids:
                            continue
                        seen_ids.add(ident)
                        merged.append(item)
                return merged

            try:
                probe_tasks = [_fuzzy_probe(Media)]
                if globals().get("MULTIPLE_DB", False):
                    probe_tasks.append(_fuzzy_probe(Media2))
                probe_batches = await asyncio.wait_for(asyncio.gather(*probe_tasks), timeout=1.2)
                fuzzy_files = []
                seen_fuzzy = set()
                for batch in probe_batches:
                    for candidate in batch:
                        info = parse_file_entry(candidate)
                        candidate_title = simplify_search_query(info.get("title") or "")
                        candidate_compact = re.sub(r"[^a-z0-9]", "", candidate_title)
                        if not candidate_compact:
                            continue
                        whole_score = difflib.SequenceMatcher(
                            None, compact_query, candidate_compact
                        ).ratio()
                        token_scores = [
                            max((
                                difflib.SequenceMatcher(None, token, found).ratio()
                                for found in candidate_title.split()
                            ), default=0.0)
                            for token in query_tokens
                        ]
                        # Match every meaningful query token, but allow the
                        # indexed title to carry sequel subtitles. For example,
                        # "jurasic park" must also retrieve "Jurassic Park III
                        # The Lost World", not just the first film.
                        # A query may split a title that is stored as one
                        # joined token (e.g. "Vision Quest" -> "VisionQuest").
                        # Accept only an exact compact-title identity in this
                        # case; all non-exact fuzzy matches retain the existing
                        # per-token and whole-title thresholds.
                        compact_exact_match = compact_title_key(title_query) == candidate_compact
                        if not compact_exact_match:
                            if not token_scores or min(token_scores) < 0.78:
                                continue
                        if whole_score < 0.45:
                            continue
                        year_match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", q_clean)
                        requested_year = year_match.group(1) if year_match else ""
                        candidate_year = str(info.get("year") or "").strip()
                        if requested_year and candidate_year and requested_year != candidate_year:
                            continue
                        ident = getattr(candidate, "file_id", None) or getattr(candidate, "file_name", None)
                        if ident in seen_fuzzy:
                            continue
                        seen_fuzzy.add(ident)
                        match_score = 1.0 if compact_exact_match else min(token_scores)
                        fuzzy_files.append((match_score, candidate))
                if fuzzy_files:
                    fuzzy_files.sort(key=lambda item: item[0], reverse=True)
                    # Keep only candidates close to the best score so a typo
                    # probe cannot mix unrelated titles into the result pool.
                    best_score = fuzzy_files[0][0]
                    accepted = [item for score, item in fuzzy_files if best_score - score <= 0.06]
                    if strict_season is not None:
                        accepted = [f for f in accepted if _file_matches_season(f, strict_season)]
                    if accepted:
                        if issue_context is not None:
                            best_info = parse_file_entry(accepted[0])
                            issue_context["fuzzy_title"] = (
                                str(best_info.get("title") or "").strip()
                            )
                        logger.info(
                            "Bounded fuzzy DB fallback matched query=%r files=%d best_score=%.3f",
                            search_query, len(accepted), best_score,
                        )
                        fuzzy_title = str(parse_file_entry(accepted[0]).get("title") or "").strip()
                        QUERY_POOL_CACHE[query_cache_key] = (
                            loop.time(), list(accepted), fuzzy_title
                        )
                        if len(QUERY_POOL_CACHE) > 300:
                            QUERY_POOL_CACHE.pop(next(iter(QUERY_POOL_CACHE)))
                        if key:
                            _cache_set(BASE_SEARCH_POOL_CACHE, key, accepted)
                        return accepted
            except Exception as exc:
                logger.warning("Bounded fuzzy fallback failed for %r: %s", search_query, exc)

    if key and temp.GETALL.get(key):
        fallback = list(temp.GETALL[key])
        if strict_season is not None:
            return [f for f in fallback if _file_matches_season(f, strict_season)]
        return fallback
    return []


async def get_ordered_page_files(
    chat_id,
    search,
    offset: int,
    settings: dict,
    cache_key: str | None = None,
    *,
    strict_season: int | None = None,
    issue_context: dict | None = None,
):
    key = cache_key.rsplit(":", 1)[0] if (cache_key and ":" in cache_key) else cache_key
    all_files = await _fetch_candidate_files(
        chat_id, search, key=key, strict_season=strict_season,
        issue_context=issue_context,
    )
    if not all_files:
        return [], "", 0
    return _paginate_files(all_files, offset, settings)


def _filter_files_by_quality_and_language(
    files: list,
    quality: str | None = None,
    lang_code: str | None = None,
) -> list:
    matched = list(files or [])
    q_norm = (quality or "").lower().strip()

    # Restrict language before selecting fallback qualities so another audio
    # track can never be introduced to fill a missing episode.
    if lang_code and lang_code != "all":
        matched = [f for f in matched if _file_matches_language(f, lang_code)]

    if not q_norm or q_norm == "all":
        return matched

    episode_entries = []
    has_episode_metadata = False
    for file in matched:
        episode = extract_season_episode(file)
        if episode is not None:
            has_episode_metadata = True
        episode_entries.append({
            "file": file,
            "episode_key": episode,
            "quality": _extract_quality_from_file(file),
            "size": _file_size_bytes(file),
        })

    # Series: retain one best/nearest file per episode, including unknown
    # quality only when no recognized quality exists for that episode.
    # Movies and other non-episodic files remain exact-quality matches.
    if has_episode_metadata:
        selected_files = select_episode_quality_fallback(
            episode_entries,
            selected_quality=q_norm,
            quality_order=QUALITY_ORDER,
        )
        selected_ids = {id(item) for item in selected_files}
        diagnostic_rows = []
        for item in episode_entries:
            source_name = (
                getattr(item["file"], "file_name", None)
                or getattr(item["file"], "caption", None)
                or ""
            )
            diagnostic_rows.append({
                "name": str(source_name)[:180],
                "episode": item["episode_key"],
                "quality": item["quality"] or "<unknown>",
                "size": item["size"],
                "selected": id(item["file"]) in selected_ids,
            })
        logger.info(
            "SERIES_QUALITY_DIAGNOSTIC requested=%r language=%r candidates=%d selected=%d rows=%r",
            q_norm, lang_code, len(episode_entries), len(selected_files), diagnostic_rows,
        )
        return selected_files

    return [f for f in matched if _extract_quality_from_file(f) == q_norm]


async def get_combined_filtered_page_files(
    chat_id,
    base_search: str,
    quality: str | None,
    lang_code: str | None,
    offset: int,
    settings: dict,
    key: str | None = None,
):
    state = _get_active_filter_state(key) if key else {}
    strict_season = state.get("season")
    clean_query = _strip_quality_tokens(base_search) or base_search
    all_files = await _fetch_candidate_files(
        chat_id, clean_query, key=key, strict_season=strict_season
    )
    matched = _filter_files_by_quality_and_language(all_files, quality=quality, lang_code=lang_code)
    if not matched:
        return [], "", 0
    return _paginate_files(matched, offset, settings)


async def get_language_filtered_page_files(
    chat_id,
    base_search: str,
    lang_code: str,
    offset: int,
    settings: dict,
    key: str | None = None,
):
    selected_quality = _get_active_filter_state(key).get("quality") if key else None
    return await get_combined_filtered_page_files(
        chat_id,
        base_search,
        quality=selected_quality,
        lang_code=lang_code,
        offset=offset,
        settings=settings,
        key=key,
    )


async def get_quality_filtered_page_files(
    chat_id,
    base_search: str,
    quality: str,
    offset: int,
    settings: dict,
    key: str | None = None,
):
    selected_lang = _get_active_filter_state(key).get("language") if key else None
    return await get_combined_filtered_page_files(
        chat_id,
        base_search,
        quality=quality,
        lang_code=selected_lang,
        offset=offset,
        settings=settings,
        key=key,
    )


def _get_available_language_codes(files: list) -> set[str]:
    available = set()
    if not files:
        return available
    for _, code in (LANGUAGES or {}).items():
        code_str = str(code)
        if any(_file_matches_language(f, code_str) for f in files):
            available.add(code_str.lower())
    return available


def format_bracket_size(size_bytes: int) -> str:
    size_bytes = int(size_bytes or 0)
    if size_bytes >= 1024 ** 3:
        return f"[{size_bytes / (1024 ** 3):.2f}GB]"
    return f"[{round(size_bytes / (1024 ** 2))}MB]"


def format_file_button(file, index: int | None = None) -> InlineKeyboardButton:
    raw_name = getattr(file, "file_name", None) or getattr(file, "caption", None) or "File"
    title = clean_filename(raw_name)
    title = re.sub(r"^@\S+\s*[-–—:|]?\s*", "", title).strip()
    title = re.sub(r"\s+", " ", title)
    size_tag = format_bracket_size(getattr(file, "file_size", 0))
    return InlineKeyboardButton(
        text=f"{size_tag} {title}".strip(),
        callback_data=f'file#{file.file_id}',
    )



def _filter_buttons_row(key: str) -> list[InlineKeyboardButton]:
    return [
        _colored_button(
            "quality",
            style="success",
            callback_data=f"qualities#{key}",
        ),
        _colored_button(
            "language",
            style="danger",
            callback_data=f"languages#{key}",
        ),
        _colored_button(
            "season",
            style="primary",
            callback_data=f"seasons#{key}",
        ),
    ]


def build_result_buttons(
    page_files, key: str, offset: int, next_offset,
    total: int, req: int, settings: dict
):
    settings = settings or {}
    page_size = 10 if (
        ULTRA_FAST_MODE or settings.get("max_btn", True)
    ) else int(MAX_B_TN)

    top_btn = [
        [
            InlineKeyboardButton(
                "♨️ send all files ♨️",
                callback_data=f"sendfiles#{key}",
            )
        ],
        _filter_buttons_row(key),
        [
            InlineKeyboardButton(
                "⇈ select options here ⇈",
                callback_data="pages",
            )
        ],
    ]

    file_btn = (
        [
            [format_file_button(file)]
            for file in page_files
        ]
        if settings.get("button", True) else []
    )

    bottom_btn = []

    if next_offset != "":
        total_pages = max(1, math.ceil(int(total) / page_size))
        current_page = (offset // page_size) + 1

        if offset == 0:
            bottom_btn.append([
                InlineKeyboardButton("ᴘᴀɢᴇ", callback_data="pages"),
                InlineKeyboardButton(
                    f"{current_page}/{total_pages}",
                    callback_data="pages",
                ),
                InlineKeyboardButton(
                    "ɴᴇxᴛ ⋟",
                    callback_data=f"next_{req}_{key}_{next_offset}",
                ),
            ])
        else:
            prev_offset = max(0, offset - page_size)
            bottom_btn.append([
                InlineKeyboardButton(
                    "⋞ ʙᴀᴄᴋ",
                    callback_data=f"next_{req}_{key}_{prev_offset}",
                ),
                InlineKeyboardButton(
                    f"{current_page}/{total_pages}",
                    callback_data="pages",
                ),
                InlineKeyboardButton(
                    "ɴᴇxᴛ ⋟",
                    callback_data=f"next_{req}_{key}_{next_offset}",
                ),
            ])
    else:
        if offset > 0:
            total_pages = max(1, math.ceil(int(total) / page_size))
            current_page = (offset // page_size) + 1
            prev_offset = max(0, offset - page_size)

            bottom_btn.append([
                InlineKeyboardButton(
                    "⋞ ʙᴀᴄᴋ",
                    callback_data=f"next_{req}_{key}_{prev_offset}",
                ),
                InlineKeyboardButton(
                    f"{current_page}/{total_pages}",
                    callback_data="pages",
                ),
            ])
        else:
            bottom_btn.append([
                InlineKeyboardButton(
                    "↭ no more pages available ↭",
                    callback_data="pages",
                )
            ])

    return top_btn + file_btn + bottom_btn



def build_result_caption(query: str, first_name: str, count: int, files=None, chat_id=None, button_mode: bool = True, start_index: int = 1) -> str:
    safe_query = _esc(query)
    safe_name = _esc(first_name or "Member")
    cap = (
        f"<b>✅ All Done — Search Complete!\n\n"
        f"🌟 Member: {safe_name}\n"
        f"📕 Files: {count}\n"
        f"🧩 Target File: {safe_query}</b>\n"
        f"⬇️Select The Preferred Languages Form Below"
    )
    if not button_mode and files:
        header_addition = "\n\n<b><u>Your Requested Files Are Here</u></b>\n\n"
        if len(cap) + len(header_addition) < MAX_TELEGRAM_TEXT_LEN:
            cap += header_addition
        for idx, file in enumerate(files, start=start_index):
            fname = _esc(clean_filename(getattr(file, "file_name", None) or getattr(file, "caption", None) or "File"))
            line = (
                f"<b>\n{idx}. <a href='https://telegram.me/{temp.U_NAME}"
                f"?start=file_{chat_id}_{file.file_id}'>"
                f"[{_esc(get_size(file.file_size))}] {fname}\n</a></b>"
            )
            if len(cap) + len(line) > MAX_TELEGRAM_TEXT_LEN - 32:
                break
            cap += line
    return cap


async def _render_result_page(
    query: CallbackQuery,
    *,
    search: str,
    key: str,
    files: list,
    offset: int,
    next_offset,
    total: int,
    req: int,
    settings: dict,
):
    _cache_set(BUTTONS, key, search)
    _store_temp_files(key, files)
    if query.from_user:
        temp.SHORT[query.from_user.id] = query.message.chat.id

    btn = build_result_buttons(
        page_files=files,
        key=key,
        offset=offset,
        next_offset=next_offset,
        total=total,
        req=req,
        settings=settings,
    )

    cap = build_result_caption(
        query=search,
        first_name=query.from_user.first_name if query.from_user else "Member",
        count=total,
        files=files,
        chat_id=query.message.chat.id,
        button_mode=bool(settings.get("button", True)),
        start_index=offset + 1,
    )

    try:
        if query.message.photo and len(cap) <= 1024:
            await query.message.edit_caption(
                caption=cap,
                reply_markup=InlineKeyboardMarkup(btn),
                parse_mode=enums.ParseMode.HTML,
            )
        elif query.message.caption:
            try:
                await query.message.edit_caption(
                    caption=cap,
                    reply_markup=InlineKeyboardMarkup(btn),
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                logger.exception(e)
                await query.message.edit_text(
                    text=cap,
                    reply_markup=InlineKeyboardMarkup(btn),
                                parse_mode=enums.ParseMode.HTML,
                )
        else:
            await query.message.edit_text(
                text=cap,
                reply_markup=InlineKeyboardMarkup(btn),
                parse_mode=enums.ParseMode.HTML,
            )
    except MessageNotModified:
        pass
    except Exception as e:
        logger.exception("Failed to update result message: %s", e)


async def _delete_pair(sent_obj, orig_msg, delay):
    try:
        delay = int(delay or 0)
        if delay <= 0:
            return
        await asyncio.sleep(delay)
        if sent_obj is not None:
            try:
                await sent_obj.delete()
            except Exception as e:
                logger.warning("Failed to delete sent message: %s", e)
        if orig_msg is not None:
            try:
                await orig_msg.delete()
            except Exception as e:
                logger.warning("Failed to delete original message: %s", e)
    except Exception as e:
        logger.warning("Auto-delete task error: %s", e)


def _is_owner_of_query(query: CallbackQuery, explicit_user_id: int | None = None) -> bool:
    actor_id = query.from_user.id if query.from_user else 0
    if explicit_user_id is not None:
        return explicit_user_id in (0, actor_id)
    try:
        orig_user = query.message.reply_to_message.from_user.id
        return orig_user in (0, actor_id)
    except Exception:
        return True


@Client.on_callback_query(filters.regex(r"^pickentry#"))
async def pick_entry_callback(client: Client, query: CallbackQuery):
    try:
        _, token, idx_str, req_user = query.data.split("#", 3)
        idx = int(idx_str)
        req_user_id = int(req_user)
    except Exception:
        return await query.answer("Invalid selection.", show_alert=True)

    if not _is_owner_of_query(query, req_user_id):
        return await query.answer("This is not your search request.", show_alert=True)

    cached = await _get_picker_data(token)
    entries = (cached or {}).get("entries") or []
    if idx < 0 or idx >= len(entries):
        return await query.answer("Could not read selection. Please search again.", show_alert=True)

    entry = entries[idx]
    if entry.get("type") == "movie":
        await query.answer(f"Loading: {entry.get('label') or entry.get('title')}")
        await _open_entry_results_directly(
            client,
            query,
            entry,
            picker_msg=query.message,
            cached_data=cached,
        )
        return

    show_back = len(entries) > 1

    await query.message.edit_text(
        text=f"<b>{_esc(entry['label'])} — choose quality</b>",
        reply_markup=build_quality_picker_markup(
            entry,
            token,
            idx,
            req_user_id,
            show_back=show_back,
        ),
        parse_mode=enums.ParseMode.HTML,
    )
    return await query.answer()


@Client.on_callback_query(filters.regex(r"^pickback#"))
async def pick_back_callback(client: Client, query: CallbackQuery):
    try:
        _, token, req_user = query.data.split("#", 2)
        req_user_id = int(req_user)
    except Exception:
        return await query.answer("Invalid action.", show_alert=True)

    if not _is_owner_of_query(query, req_user_id):
        return await query.answer("This is not your search request.", show_alert=True)

    cached = await _get_picker_data(token)
    if not cached or not cached.get("entries"):
        return await query.answer("Could not read selection. Please search again.", show_alert=True)

    await query.message.edit_text(
        text=f"<b>Multiple results found for:</b> <code>{_esc(cached['query_text'])}</code>",
        reply_markup=build_entry_picker_markup(cached["entries"], token, req_user_id),
        parse_mode=enums.ParseMode.HTML,
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^pickqual#"))
async def pick_quality_callback(client: Client, query: CallbackQuery):
    try:
        _, token, idx_str, qual, req_user = query.data.split("#", 4)
        idx = int(idx_str)
        req_user_id = int(req_user)
    except Exception:
        return await query.answer("Invalid selection.", show_alert=True)

    if not _is_owner_of_query(query, req_user_id):
        return await query.answer("This is not your search request.", show_alert=True)

    cached = await _get_picker_data(token)
    target_msg = (
        (cached.get("orig_message") if isinstance(cached, dict) else None)
        or query.message.reply_to_message
        or query.message
    )
    target_chat_id = target_msg.chat.id if getattr(target_msg, "chat", None) else query.message.chat.id
    target_key = _message_cache_key(target_msg)

    entries = (cached or {}).get("entries") or []
    entry = entries[idx] if 0 <= idx < len(entries) else None

    if entry:
        if entry.get("search_query"):
            search_base = entry["search_query"]
        elif entry.get("season") is not None and entry.get("title"):
            search_base = f"{entry['title']} S{int(entry['season']):02d}"
        else:
            search_base = entry.get("label") or entry.get("title") or ""
        strict_season = entry.get("season")
    else:
        picker_header = (query.message.text or query.message.caption or "").strip()
        base_label = re.sub(r"\s*[—–-]\s*choose quality\s*$", "", picker_header, flags=re.IGNORECASE).strip()
        if not base_label and isinstance(cached, dict):
            base_label = (cached.get("query_text") or "").strip()
        if not base_label and query.message.reply_to_message and query.message.reply_to_message.text:
            base_label = query.message.reply_to_message.text.strip()

        if not base_label:
            return await query.answer("Could not read selection. Please search again.", show_alert=True)

        season_match = re.search(r"\bSeason\s*0*(\d+)\b", base_label, flags=re.IGNORECASE)
        if season_match:
            s_num = int(season_match.group(1))
            clean_title = re.sub(r"\bSeason\s*0*\d+\b", "", base_label, flags=re.IGNORECASE).strip()
            search_base = f"{clean_title} S{s_num:02d}".strip()
            strict_season = s_num
        else:
            search_base = base_label
            strict_season = None

    if qual == "all":
        selected_qual = None
        final_query = search_base
    else:
        selected_qual = qual.lower().strip()
        final_query = f"{search_base} {selected_qual}".strip()

    await query.answer(f"Searching: {final_query}")

    # Always refresh the database pool: picker snapshots may be incomplete or stale.
    raw_pool = await _fetch_candidate_files(
        target_chat_id,
        search_base,
        key=None,
        strict_season=strict_season,
    )

    # Merge fresh DB results with the saved picker snapshot and deduplicate.
    pool_files = []
    seen_ids = set()
    snapshot = entry.get("files") or [] if entry else []
    for file in list(raw_pool or []) + list(snapshot):
        file_id = getattr(file, "file_id", None)
        identity = str(file_id) if file_id else (
            getattr(file, "file_name", None),
            getattr(file, "caption", None),
            getattr(file, "file_size", None),
        )
        if identity in seen_ids:
            continue
        seen_ids.add(identity)
        pool_files.append(file)

    # Enforce the selected season, but don't let filename title parsing
    # discard valid files returned by the database title/season search.
    season_pool = (
        [f for f in pool_files if _file_matches_season(f, strict_season)]
        if strict_season is not None else pool_files
    )
    title_matches = (
        [f for f in season_pool if _file_matches_entry(f, entry)]
        if entry else season_pool
    )
    pool_files = title_matches or season_pool

    logger.info(
        "Quality callback pool: title=%r season=%r quality=%r candidates=%d title_matches=%d",
        entry.get("title") if entry else search_base,
        strict_season, selected_qual, len(season_pool), len(title_matches),
    )

    matched_files = (
        _filter_files_by_quality_and_language(pool_files, quality=selected_qual)
        if selected_qual else pool_files
    )

    logger.info(
        "Quality callback results: title=%r season=%r quality=%r matched=%d",
        entry.get("title") if entry else search_base,
        strict_season, selected_qual, len(matched_files),
    )

    try:
        await query.message.delete()
    except Exception:
        pass

    await auto_filter(
        client,
        target_msg,
        skip_picker=True,
        direct_search=final_query,
        direct_files=sort_episode_files(matched_files),
        base_pool_files=pool_files,
        initial_quality=selected_qual,
    )


@Client.on_message(filters.group & filters.text & filters.incoming)
async def give_filter(client, message):
    if EMOJI_MODE:
        try:
            await message.react(emoji=random.choice(REACTIONS), big=True)
        except Exception:
            try:
                await message.react(emoji="⚡️", big=True)
            except Exception:
                pass
    if message.from_user:
        _schedule_background(mdb.update_top_messages(message.from_user.id, message.text), "update_top_messages")
    if message.chat.id != SUPPORT_CHAT_ID:
        settings = await get_settings(message.chat.id)
        try:
            if settings.get('auto_ffilter'):
                if re.search(r'https?://\S+|www\.\S+|t\.me/\S+', message.text):
                    if message.from_user and await is_check_admin(client, message.chat.id, message.from_user.id):
                        return
                    return await message.delete()
                # Count this group search in the shared daily trending collection.
                _schedule_background(record_trending_search(message.text), "record_trending_search")
                await auto_filter(client, message)
        except KeyError:
            pass
    else:
        search = message.text
        _schedule_background(record_trending_search(search), "record_trending_search")
        _, _, total_results = await get_search_results(chat_id=message.chat.id, query=search.lower(), offset=0, filter=True)
        if total_results == 0:
            return
        mention = message.from_user.mention if message.from_user else "Member"
        await message.reply_text(
            f"<b>Hᴇʏ {mention},\n\n"
            f"ʏᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ ᴀʟʀᴇᴀᴅʏ ᴀᴠᴀɪʟᴀʙʟᴇ ✅\n\n"
            f"📂 ꜰɪʟᴇꜱ ꜰᴏᴜɴᴅ : {str(total_results)}\n"
            f"🔍 ꜱᴇᴀʀᴄʜ :</b> <code>{_esc(search)}</code>\n\n"
            f"<b>‼️ ᴛʜɪs ɪs ᴀ <u>sᴜᴘᴘᴏʀᴛ ɢʀᴏᴜᴘ</u> sᴏ ᴛʜᴀᴛ ʏᴏᴜ ᴄᴀɴ'ᴛ ɢᴇᴛ ғɪʟᴇs ғʀᴏᴍ ʜᴇʀᴇ...\n\n"
            f"📝 ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ : 👇</b>",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔍 ᴊᴏɪɴ ᴀɴᴅ ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ 🔎", url=GRP_LNK)]])
        )


@Client.on_message(filters.command("trending"), group=-1)
async def show_trending_searches(client, message):
    day = _trending_day_key()
    try:
        collection = db.db[TRENDING_COLLECTION]
        cursor = collection.find({"day": day}).sort(
            [("count", -1), ("query", 1)]
        ).limit(TRENDING_LIMIT)
        rows = await cursor.to_list(length=TRENDING_LIMIT)
    except Exception as e:
        logger.exception("Failed to load trending searches: %s", e)
        return await message.reply_text("⚠️ Trending searches are temporarily unavailable.")

    if not rows:
        return await message.reply_text("🔥 No searches have been recorded today yet.")

    lines = ["🔥 <b>Today Trending Searches:</b>"]
    link_collection = db.db["trending_search_links"]
    bot_username = str(temp.U_NAME).lstrip("@")
    for index, row in enumerate(rows, 1):
        raw_query = str(row.get("query") or "Unknown").strip()
        title = html.escape(raw_query, quote=True)
        count = int(row.get("count") or 0)
        token = hashlib.sha256(f"{day}:{raw_query.casefold()}".encode("utf-8")).hexdigest()[:16]
        await link_collection.update_one(
            {"_id": token},
            {"$set": {"query": raw_query, "day": day}},
            upsert=True,
        )
        search_url = f"https://t.me/{bot_username}?start=trend_{token}"
        lines.append(f"\n<b>{index}.</b> <a href=\"{search_url}\">{title}</a> ({count} searches)")

    await message.reply_text(
        "\n".join(lines),
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_callback_query(filters.regex(r"^trend:"))
async def run_trending_search(client, query):
    try:
        row_index = int(query.data.split(":", 1)[1])
        day = _trending_day_key()
        cursor = db.db[TRENDING_COLLECTION].find({"day": day}).sort(
            [("count", -1), ("query", 1)]
        ).skip(row_index).limit(1)
        rows = await cursor.to_list(length=1)
        if not rows:
            return await query.answer("This trending item is no longer available.", show_alert=True)
        search_text = str(rows[0].get("query") or "").strip()
        if not search_text:
            return await query.answer("This search is unavailable.", show_alert=True)
        await query.answer("Searching…")
        search_message = await query.message.reply_text(search_text)
        # A trending-button click launches a fresh search event.
        _schedule_background(record_trending_search(search_text), "record_trending_search")
        await auto_filter(client, search_message)
    except Exception as e:
        logger.exception("Trending search callback failed: %s", e)
        try:
            await query.answer("Could not start this search.", show_alert=True)
        except Exception:
            pass


@Client.on_message(filters.private & filters.text & filters.incoming & ~filters.regex(r"^/"))
async def pm_text(bot, message):
    bot_id = bot.me.id
    content = message.text
    user = message.from_user.first_name if message.from_user else "Unknown"
    user_id = message.from_user.id if message.from_user else 0
    if EMOJI_MODE:
        try:
            await message.react(emoji=random.choice(REACTIONS), big=True)
        except Exception:
            try:
                await message.react(emoji="⚡️", big=True)
            except Exception:
                pass
    if content.startswith("#"):
        return
    try:
        if user_id:
            _schedule_background(mdb.update_top_messages(user_id, content), "update_top_messages")
        pm_search = await db.pm_search_status(bot_id)
        if pm_search:
            # Count private-chat searches in the same collection used by every group.
            _schedule_background(record_trending_search(content), "record_trending_search")
            await auto_filter(bot, message)
        else:
            await message.reply_text(
                text=(
                    f"<b>🙋 ʜᴇʏ {_esc(user)} 😍 ,\n\n"
                    "𝒀𝒐𝒖 𝒄𝒂𝒏 𝒔𝒆𝒂𝒓𝒄𝒉 𝒇𝒐𝒓 𝒎𝒐𝒗𝒊𝒆𝒔 𝒐𝒏𝒍𝒚 𝒐𝒖𝒓 𝑴𝒐𝒗𝒊𝒆 𝑮𝒓𝒐𝒖𝒑. 𝒀𝒐𝒖 𝒂𝒓𝒆 𝒏𝒐𝒕 𝒂𝒍𝒍𝒐𝒘𝒆𝒅 𝒕𝒐 𝒔𝒆𝒂𝒓𝒄𝒉 𝒇𝒐𝒓 𝒎𝒐𝒗𝒊𝒆𝒔 𝒐𝒏 𝑫𝒊𝒓𝒆𝒄𝒕 𝑩𝒐𝒕. 𝑷𝒍𝒆𝒂𝒔𝒆 𝒋𝒐𝒊𝒏 𝒐𝒖𝒓 𝒎𝒐𝒗𝒊𝒆 𝒈𝒓𝒐𝒖𝒑 𝒃𝒚 𝒄𝒍𝒊𝒄𝒌𝒊𝒏𝒈 𝒐𝒏 𝒕𝒉𝒆  𝑹𝑬𝑸𝑼𝑬𝑺𝑻 𝑯𝑬𝑹𝑬 𝒃𝒖𝒕𝒕𝒐𝒏 𝒈𝒊𝒗𝒆𝒏 𝒃𝒆𝒍𝒐𝒘 𝒂𝒏𝒅 𝒔𝒆𝒂𝒓𝒄𝒉 𝒚𝒐𝒓 𝒇𝒂𝒗𝒐𝒓𝒊𝒕𝒆 𝒎𝒐𝒗𝒊𝒆 𝒕𝒉𝒆𝒓𝒆 👇\n\n"
                    "<blockquote>"
                    "आप केवल हमारे 𝑴𝒐𝒗𝒊𝒆 𝑮𝒓𝒐𝒖𝒑 पर ही 𝑴𝒐𝒗𝒊𝒆 𝑺𝒆𝒂𝒓𝒄𝒉 कर सकते हो । "
                    "आपको 𝑫𝒊𝒓𝒆𝒄𝒕 𝑩𝒐𝒕 पर 𝑴𝒐𝒗𝒊𝒆 𝑺𝒆𝒂𝒓𝒄𝒉 करने की 𝑷𝒆𝒓𝒎𝒊𝒔𝒔𝒊𝒐𝒏 नहीं है कृपया नीचे दिए गए 𝑹𝑬𝑸𝑼𝑬𝑺𝑻 𝑯𝑬𝑹𝑬 वाले 𝑩𝒖𝒕𝒕𝒐𝒏 पर क्लिक करके हमारे 𝑴𝒐𝒗𝒊𝒆 𝑮𝒓𝒐𝒖𝒑 को 𝑱𝒐𝒊𝒏 करें और वहां पर अपनी मनपसंद 𝑴𝒐𝒗𝒊𝒆 𝑺𝒆𝒂𝒓𝒄𝒉 सर्च करें ।"
                    "</blockquote></b>"
                ), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📝 ʀᴇǫᴜᴇsᴛ ʜᴇʀᴇ ", url=GRP_LNK)]]))
            await bot.send_message(
                chat_id=LOG_CHANNEL,
                text=(
                    f"<b>#𝐏𝐌_𝐌𝐒𝐆\n\n"
                    f"👤 Nᴀᴍᴇ : {_esc(user)}\n"
                    f"🆔 ID : {user_id}\n"
                    f"💬 Mᴇssᴀɢᴇ : {_esc(content)}</b>"
                ),
            )
    except Exception:
        pass


@Client.on_callback_query(filters.regex(r"^reffff"))
async def refercall(bot, query):
    uid = query.from_user.id if query.from_user else 0
    btn = [[
        InlineKeyboardButton(
            'invite link', url=f'https://telegram.me/share/url?url=https://t.me/{bot.me.username}?start=reff_{uid}&text=Hello%21%20Experience%20a%20bot%20that%20offers%20a%20vast%20library%20of%20unlimited%20movies%20and%20series.%20%F0%9F%98%83'),
        InlineKeyboardButton(
            f'⏳ {referdb.get_refer_points(uid)}', callback_data='ref_point'),
        InlineKeyboardButton('Back', callback_data='premium_info')
    ]]
    reply_markup = InlineKeyboardMarkup(btn)
    try:
        await bot.edit_message_media(
            query.message.chat.id,
            query.message.id,
            InputMediaPhoto("https://graph.org/file/1a2e64aee3d4d10edd930.jpg")
        )
    except Exception:
        pass
    try:
        await query.message.edit_text(
            text=f'Hay Your refer link:\n\nhttps://t.me/{bot.me.username}?start=reff_{uid}\n\nShare this link with your friends, Each time they join,  you will get 10 refferal points and after 100 points you will get 1 month premium subscription.',
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )
    except Exception:
        await query.message.edit_caption(
            caption=f'Hay Your refer link:\n\nhttps://t.me/{bot.me.username}?start=reff_{uid}\n\nShare this link with your friends, Each time they join,  you will get 10 refferal points and after 100 points you will get 1 month premium subscription.',
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^next_"), group=-1)
async def next_page(bot, query):
    # Run pagination before broad callback handlers in other plugins.
    logger.info(
        "Pagination callback received: data=%s chat_id=%s message_id=%s",
        query.data,
        getattr(getattr(query, "message", None), "chat", None).id if getattr(query, "message", None) else None,
        getattr(getattr(query, "message", None), "id", None),
    )
    try:
        ident, req, key, offset = query.data.split("_", 3)
    except ValueError:
        logger.warning("Malformed pagination callback: %s", query.data)
        return await query.answer("This page button is invalid. Please search again.", show_alert=True)
    actor_id = query.from_user.id if query.from_user else 0
    first_name = query.from_user.first_name if query.from_user else "Member"
    if int(req) not in [actor_id, 0]:
        return await query.answer(script.ALRT_TXT.format(first_name), show_alert=True)
    try:
        offset = int(offset)
    except Exception:
        offset = 0
    search = await _recover_callback_search(key, query.message)
    if not search:
        logger.warning(
            "Pagination session unavailable in Premium: key=%s chat_id=%s message_id=%s",
            key, query.message.chat.id, query.message.id,
        )
        await query.answer(script.OLD_ALRT_TXT.format(first_name), show_alert=True)
        return

    settings = await get_settings(query.message.chat.id) or {}
    state = _get_active_filter_state(key)
    await _save_page_session(key, search, state)
    strict_season = state.get("season")

    if state.get("quality") or state.get("language"):
        files, n_offset, total = await get_combined_filtered_page_files(
            query.message.chat.id,
            search,
            quality=state.get("quality"),
            lang_code=state.get("language"),
            offset=offset,
            settings=settings,
            key=key,
        )
    else:
        files, n_offset, total = await get_ordered_page_files(
            query.message.chat.id,
            search,
            offset=offset,
            settings=settings,
            cache_key=f"{key}:{search}",
            strict_season=strict_season,
        )

    if not files:
        return await query.answer()

    await _render_result_page(
        query,
        search=search,
        key=key,
        files=files,
        offset=offset,
        next_offset=n_offset,
        total=total,
        req=int(req),
        settings=settings,
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^spol"))
async def advantage_spoll_choker(bot, query):
    _, id, user = query.data.split('#')
    actor_id = query.from_user.id if query.from_user else 0
    first_name = query.from_user.first_name if query.from_user else "Member"
    if int(user) != 0 and actor_id != int(user):
        return await query.answer(script.ALRT_TXT.format(first_name), show_alert=True)
    movies = await get_posterx(id, id=True) if TMDB_ON_SEARCH else await get_poster(id, id=True)
    movie = (movies or {}).get('title') or ""
    movie = re.sub(r"[:-]", " ", movie)
    movie = re.sub(r"\s+", " ", movie).strip()
    await query.answer(script.TOP_ALRT_MSG)
    files, offset, total_results = await get_search_results(query.message.chat.id, movie, offset=0, filter=True)
    if files:
        k = (movie, files, offset, total_results)
        await auto_filter(bot, query, k)
    else:
        reqstr1 = actor_id
        reqstr = await bot.get_users(reqstr1)
        if NO_RESULTS_MSG:
            try:
                await bot.send_message(chat_id=BIN_CHANNEL, text=script.NORSLTS.format(reqstr.id, reqstr.mention, movie))
            except Exception as e:
                print(f"Error In Spol - {e}   Make Sure Bot Admin BIN CHANNEL")
        btn = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔰Cʟɪᴄᴋ ʜᴇʀᴇ & ʀᴇǫᴜᴇsᴛ ᴛᴏ ᴀᴅᴍɪɴ🔰", url=OWNER_LNK)]])
        k = await query.message.edit(script.MVE_NT_FND, reply_markup=btn)
        await asyncio.sleep(10)
        try:
            await k.delete()
        except Exception:
            pass


@Client.on_callback_query(filters.regex(r"^qualities#"))
async def qualities_cb_handler(client: Client, query: CallbackQuery):
    first_name = query.from_user.first_name if query.from_user else "Member"
    if not _is_owner_of_query(query):
        return await query.answer(
            f"⚠️ ʜᴇʟʟᴏ {first_name},\n"
            f"ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\nʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
            show_alert=True,
        )

    _, key = query.data.split("#")
    base_search = (FRESH.get(key) or "").replace(" ", "_")
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(script.OLD_ALRT_TXT.format(first_name), show_alert=True)

    btn = []
    for i in range(0, len(QUALITIES), 2):
        q1 = QUALITIES[i]
        row = [InlineKeyboardButton(
            text=q1, callback_data=f"fq#{q1.lower()}#{key}")]
        if i + 1 < len(QUALITIES):
            q2 = QUALITIES[i + 1]
            row.append(InlineKeyboardButton(
                text=q2, callback_data=f"fq#{q2.lower()}#{key}"))
        btn.append(row)

    btn.insert(0, [
        InlineKeyboardButton(text="⇊ ꜱᴇʟᴇᴄᴛ ǫᴜᴀʟɪᴛʏ ⇊", callback_data="ident")
    ])
    btn.append([
        InlineKeyboardButton(text="↭ ʙᴀᴄᴋ ᴛᴏ ꜰɪʟᴇs ↭",
                             callback_data=f"fq#homepage#{key}")
    ])

    try:
        await query.edit_message_reply_markup(InlineKeyboardMarkup(btn))
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^fq#"))
async def filter_qualities_cb_handler(client: Client, query: CallbackQuery):
    _, qual, key = query.data.split("#")
    first_name = query.from_user.first_name if query.from_user else "Member"

    base_search = (FRESH.get(key) or BUTTONS.get(key) or "").replace("_", " ").strip()
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(
            script.OLD_ALRT_TXT.format(first_name),
            show_alert=True
        )

    req = query.from_user.id if query.from_user else 0
    chat_id = query.message.chat.id

    if not _is_owner_of_query(query):
        return await query.answer(
            f"⚠️ ʜᴇʟʟᴏ {first_name},\n"
            "ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\n"
            "ʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
            show_alert=True
        )

    settings = await get_settings(chat_id) or {}
    state = _get_active_filter_state(key)
    locked_q = state.get("locked_quality")
    strict_season = state.get("season")
    clean_base = _strip_quality_tokens(base_search) or base_search
    if strict_season is not None and not re.search(rf"\b(?:season\s*0*{strict_season}|s0*{strict_season})\b", clean_base, re.IGNORECASE):
        clean_base = f"{clean_base} S{int(strict_season):02d}".strip()

    if qual == "homepage":
        if locked_q:
            _set_active_filter_state(key, {
                "quality": locked_q,
                "language": None,
                "locked_quality": locked_q,
                "season": strict_season,
            })
            search = f"{clean_base} {locked_q}".strip()
            files, n_offset, total_results = await get_combined_filtered_page_files(
                chat_id, clean_base, quality=locked_q, lang_code=None, offset=0, settings=settings, key=key
            )
        else:
            _set_active_filter_state(key, {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": strict_season,
            })
            search = clean_base
            files, n_offset, total_results = await get_ordered_page_files(
                chat_id, search, 0, settings, cache_key=f"{key}:{search}", strict_season=strict_season
            )
        if not files and temp.GETALL.get(key):
            files, n_offset, total_results = _paginate_files(temp.GETALL[key], 0, settings)
    else:
        q_val = qual.lower().strip()
        state["quality"] = q_val
        state["language"] = None
        _set_active_filter_state(key, state)
        search = f"{clean_base} {q_val}".strip()
        files, n_offset, total_results = await get_combined_filtered_page_files(
            chat_id,
            clean_base,
            quality=q_val,
            lang_code=None,
            offset=0,
            settings=settings,
            key=key,
        )

    if not files:
        return await query.answer(
            "🚫 ɴᴏ ꜰɪʟᴇꜱ ᴡᴇʀᴇ ꜰᴏᴜɴᴅ 🚫",
            show_alert=True
        )

    await _render_result_page(
        query,
        search=search,
        key=key,
        files=files,
        offset=0,
        next_offset=n_offset,
        total=total_results,
        req=req,
        settings=settings,
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^languages#"))
async def languages_cb_handler(client: Client, query: CallbackQuery):
    first_name = query.from_user.first_name if query.from_user else "Member"
    if not _is_owner_of_query(query):
        return await query.answer(
            f"⚠️ ʜᴇʟʟᴏ {first_name},\n"
            f"ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\nʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
            show_alert=True,
        )

    _, key = query.data.split("#")
    base_search = (FRESH.get(key) or "").replace(" ", "_")
    pool_files = list(temp.GETALL.get(key) or [])
    if not base_search and not pool_files:
        return await query.answer(script.OLD_ALRT_TXT.format(first_name), show_alert=True)

    chat_id = query.message.chat.id
    search_txt = (BUTTONS.get(key) or FRESH.get(key) or "").replace("_", " ").strip()
    state = _get_active_filter_state(key)
    selected_quality = (state.get("quality") or state.get("locked_quality") or "").lower().strip()
    strict_season = state.get("season")

    all_for_query = await _fetch_candidate_files(
        chat_id,
        _strip_quality_tokens(search_txt) or search_txt,
        key=key,
        strict_season=strict_season,
    )
    if selected_quality or strict_season is not None:
        pool_files = _filter_files_by_quality_and_language(
            all_for_query or pool_files,
            quality=selected_quality or None,
            lang_code=None,
        )
    elif all_for_query:
        pool_files = all_for_query

    avail_codes = _get_available_language_codes(pool_files)
    items = list(LANGUAGES.items())
    btn = []

    for i in range(0, len(items), 2):
        row = []
        for name, code in items[i:i + 2]:
            is_avail = str(code).lower() in avail_codes
            match_count = sum(1 for f in pool_files if _file_matches_language(f, str(code))) if is_avail else 0
            label = f"✅ {name} ({match_count})" if is_avail else f"❌ {name}"
            cb = f"fl#{code}#{key}" if is_avail else f"fl_unavail#{code}#{key}"
            row.append(InlineKeyboardButton(text=label, callback_data=cb))
        btn.append(row)

    btn.insert(0, [InlineKeyboardButton(
        text="⇊ ꜱᴇʟᴇᴄᴛ ʟᴀɴɢᴜᴀɢᴇ ⇊", callback_data="ident")])
    btn.append([InlineKeyboardButton(text="↭ ʙᴀᴄᴋ ᴛᴏ ꜰɪʟᴇs ↭",
               callback_data=f"fl#homepage#{key}")])

    try:
        await query.edit_message_reply_markup(InlineKeyboardMarkup(btn))
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^fl_unavail#"))
async def unavailable_language_cb_handler(client: Client, query: CallbackQuery):
    _, lang_code, _ = query.data.split("#", 2)
    lang_name = next((k for k, v in (LANGUAGES or {}).items() if str(v) == lang_code), lang_code.upper())
    await query.answer(f"❌ {lang_name} is not available for this selection.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^fl#"))
async def filter_languages_cb_handler(client: Client, query: CallbackQuery):
    _, lang, key = query.data.split("#")
    first_name = query.from_user.first_name if query.from_user else "Member"

    base_search = (FRESH.get(key) or BUTTONS.get(key) or "").replace("_", " ").strip()
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(
            script.OLD_ALRT_TXT.format(first_name),
            show_alert=True
        )

    req = query.from_user.id if query.from_user else 0
    chat_id = query.message.chat.id

    if not _is_owner_of_query(query):
        return await query.answer(
            f"⚠️ ʜᴇʟʟᴏ {first_name},\n"
            "ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\n"
            "ʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
            show_alert=True
        )

    settings = await get_settings(chat_id) or {}
    state = _get_active_filter_state(key)
    selected_quality = state.get("quality") or state.get("locked_quality")
    strict_season = state.get("season")
    clean_base = _strip_quality_tokens(base_search) or base_search
    if strict_season is not None and not re.search(rf"\b(?:season\s*0*{strict_season}|s0*{strict_season})\b", clean_base, re.IGNORECASE):
        clean_base = f"{clean_base} S{int(strict_season):02d}".strip()

    if lang == "homepage":
        if selected_quality:
            _set_active_filter_state(key, {
                "quality": selected_quality,
                "language": None,
                "locked_quality": state.get("locked_quality"),
                "season": strict_season,
            })
            search = f"{clean_base} {selected_quality}".strip()
            files, n_offset, total_results = await get_combined_filtered_page_files(
                chat_id,
                clean_base,
                quality=selected_quality,
                lang_code=None,
                offset=0,
                settings=settings,
                key=key,
            )
        else:
            _set_active_filter_state(key, {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": strict_season,
            })
            search = clean_base
            files, n_offset, total_results = await get_ordered_page_files(
                chat_id, search, 0, settings, cache_key=f"{key}:{search}", strict_season=strict_season
            )
        if not files and temp.GETALL.get(key):
            files, n_offset, total_results = _paginate_files(temp.GETALL[key], 0, settings)
    else:
        state["quality"] = selected_quality
        state["language"] = lang
        _set_active_filter_state(key, state)
        search = f"{clean_base} {selected_quality}".strip() if selected_quality else clean_base
        files, n_offset, total_results = await get_combined_filtered_page_files(
            chat_id,
            clean_base,
            quality=selected_quality,
            lang_code=lang,
            offset=0,
            settings=settings,
            key=key,
        )

    if not files:
        return await query.answer(
            "🚫 ɴᴏ ꜰɪʟᴇꜱ ᴡᴇʀᴇ ꜰᴏᴜɴᴅ 🚫",
            show_alert=True
        )

    await _render_result_page(
        query,
        search=search,
        key=key,
        files=files,
        offset=0,
        next_offset=n_offset,
        total=total_results,
        req=req,
        settings=settings,
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^seasons#"))
async def seasons_cb_handler(client: Client, query: CallbackQuery):
    first_name = query.from_user.first_name if query.from_user else "Member"
    if not _is_owner_of_query(query):
        return await query.answer(
            f"⚠️ ʜᴇʟʟᴏ {first_name},\nᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\nʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ…",
            show_alert=True,
        )
    _, key = query.data.split("#")
    base_search = (FRESH.get(key) or "").replace(" ", "_")
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(script.OLD_ALRT_TXT.format(first_name), show_alert=True)

    btn: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(SEASONS) - 1, 2):
        btn.append([
            InlineKeyboardButton(
                f"Sᴇᴀꜱᴏɴ {SEASONS[i][1:]}", callback_data=f"fs#{SEASONS[i].lower()}#{key}"),
            InlineKeyboardButton(
                f"Sᴇᴀꜱᴏɴ {SEASONS[i+1][1:]}", callback_data=f"fs#{SEASONS[i+1].lower()}#{key}")
        ])

    btn.insert(
        0,
        [InlineKeyboardButton("⇊ ꜱᴇʟᴇᴄᴛ ꜱᴇᴀꜱᴏɴ ⇊", callback_data="ident")],
    )
    btn.append([InlineKeyboardButton(text="↭ ʙᴀᴄᴋ ᴛᴏ ꜰɪʟᴇs ↭",
               callback_data=f"fs#homepage#{key}")])
    try:
        await query.edit_message_reply_markup(InlineKeyboardMarkup(btn))
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^fs#"))
async def filter_seasons_cb_handler(client: Client, query: CallbackQuery):
    _, season_tag, key = query.data.split("#")
    first_name = query.from_user.first_name if query.from_user else "Member"
    base_search = (FRESH.get(key) or BUTTONS.get(key) or "").replace("_", " ").strip()
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(script.OLD_ALRT_TXT.format(first_name), show_alert=True)

    if not _is_owner_of_query(query):
        return await query.answer("⚠️ Not your request", show_alert=True)

    chat_id = query.message.chat.id
    req = query.from_user.id if query.from_user else 0
    settings = await get_settings(chat_id) or {}
    season_tag = season_tag.lower()
    state = _get_active_filter_state(key)
    locked_q = state.get("locked_quality")
    current_season = state.get("season")

    if season_tag == "homepage":
        clean_base = _strip_quality_tokens(base_search) or base_search
        if locked_q:
            _set_active_filter_state(key, {
                "quality": locked_q,
                "language": None,
                "locked_quality": locked_q,
                "season": current_season,
            })
            search_final = f"{clean_base} {locked_q}".strip()
            files, n_offset, total_results = await get_combined_filtered_page_files(
                chat_id, clean_base, quality=locked_q, lang_code=None, offset=0, settings=settings, key=key
            )
        else:
            _set_active_filter_state(key, {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": current_season,
            })
            search_final = clean_base
            files, n_offset, total_results = await get_ordered_page_files(
                chat_id,
                search_final,
                offset=0,
                settings=settings,
                cache_key=f"{key}:{search_final}",
                strict_season=current_season,
            )
        if not files and temp.GETALL.get(key):
            files, n_offset, total_results = _paginate_files(temp.GETALL[key], 0, settings)
    else:
        season_number = int(re.sub(r"\D+", "", season_tag) or "1")
        search_final = _resolve_season_query(_strip_quality_tokens(base_search), season_number)
        BASE_SEARCH_POOL_CACHE.pop(key, None)
        files, n_offset, total_results = await get_ordered_page_files(
            chat_id,
            search_final,
            offset=0,
            settings=settings,
            cache_key=f"{key}:{search_final}",
            strict_season=season_number,
        )
        if not files:
            return await query.answer(
                f"🚫 Sᴇᴀꜱᴏɴ {season_number:02d} ɴᴏᴛ ꜰᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀꜱᴇ 🚫",
                show_alert=True,
            )
        _set_active_filter_state(key, {
            "quality": None,
            "language": None,
            "locked_quality": None,
            "season": season_number,
        })

    await _render_result_page(
        query,
        search=search_final,
        key=key,
        files=files,
        offset=0,
        next_offset=n_offset,
        total=total_results,
        req=req,
        settings=settings,
    )
    await query.answer()


async def _get_reqst_invite_link(client: Client) -> str | None:
    try:
        if REQST_CHANNEL:
            invite = await client.create_chat_invite_link(int(REQST_CHANNEL))
            return getattr(invite, "invite_link", None)
    except Exception:
        pass
    return globals().get("GRP_LNK") or globals().get("UPDATE_CHNL_LNK")




# =========================================================
# ADMIN BULK DATABASE DELETION
# Usage: /delete <movie or series title>
# =========================================================
DELETE_PICKERS = {}
DELETE_PICKER_PAGE_SIZE = 8
DELETE_PICKER_TTL = 30 * 60


def _delete_picker_markup(token: str, state: dict):
    files = state["files"]
    selected = state["selected"]
    page = state["page"]
    total_pages = max(1, math.ceil(len(files) / DELETE_PICKER_PAGE_SIZE))
    start = page * DELETE_PICKER_PAGE_SIZE
    end = min(start + DELETE_PICKER_PAGE_SIZE, len(files))
    buttons = []

    for index in range(start, end):
        name = files[index]["file_name"]
        label = re.sub(r"\s+", " ", str(name or "Unnamed file")).strip()
        if len(label) > 48:
            label = label[:45] + "..."
        prefix = "☑" if index in selected else "▫️"
        buttons.append([
            InlineKeyboardButton(
                f"{prefix} {label}",
                callback_data=f"mdtoggle#{token}#{index}"
            )
        ])

    all_selected = len(selected) == len(files)
    buttons.append([
        InlineKeyboardButton(
            "☐ Clear Selection" if all_selected else "☑ Select All",
            callback_data=f"mdall#{token}"
        )
    ])

    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton("⬅️ Previous", callback_data=f"mdpage#{token}#{page-1}"))
    navigation.append(InlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="mdnoop"))
    if page + 1 < total_pages:
        navigation.append(InlineKeyboardButton("Next ➡️", callback_data=f"mdpage#{token}#{page+1}"))
    if navigation:
        buttons.append(navigation)

    buttons.append([
        InlineKeyboardButton(
            f"🗑️ Delete Selected ({len(selected)})",
            callback_data=f"mdreview#{token}"
        ),
        InlineKeyboardButton("✖️ Cancel", callback_data=f"mdcancel#{token}")
    ])
    return InlineKeyboardMarkup(buttons)


def _delete_picker_text(query_text: str, state: dict) -> str:
    total = len(state["files"])
    selected = len(state["selected"])
    page = state["page"] + 1
    pages = max(1, math.ceil(total / DELETE_PICKER_PAGE_SIZE))
    return (
        "🗑️ <b>Database File Manager</b>\\n\\n"
        f"🔎 Search: <b>{_esc(query_text)}</b>\\n"
        f"📁 Matching files: <b>{total}</b>\\n"
        f"☑️ Selected: <b>{selected}</b>\\n"
        f"📄 Page: <b>{page}/{pages}</b>\\n\\n"
        "Tap each file to select or unselect it, then press <b>Delete Selected</b>."
    )


def _get_delete_picker(token: str, user_id: int):
    state = DELETE_PICKERS.get(token)
    if not state or state.get("user_id") != int(user_id):
        return None
    created = state.get("created_at")
    if created and (datetime.now(timezone.utc) - created).total_seconds() > DELETE_PICKER_TTL:
        DELETE_PICKERS.pop(token, None)
        return None
    return state


@Client.on_message(filters.command("delete"), group=-1)
async def start_bulk_delete(client: Client, message):
    user = message.from_user
    if not user or not _is_admin(user.id):
        return await message.reply_text("⛔ You are not authorized to use this command.")

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        return await message.reply_text(
            "Usage: <code>/delete Movie Name</code>\\n"
            "Example: <code>/delete Avatar</code>",
            parse_mode=enums.ParseMode.HTML
        )

    keyword = parts[1].strip()
    status = await message.reply_text(
        f"🔎 Searching the database for <b>{_esc(keyword)}</b>...",
        parse_mode=enums.ParseMode.HTML
    )
    try:
        matches, _ = await get_bad_files(keyword)
        unique = {}
        for file in matches:
            file_id = getattr(file, "file_id", None)
            if not file_id:
                file_id = getattr(file, "pk", None)
            if not file_id:
                continue
            unique[str(file_id)] = {
                "file_id": str(file_id),
                "file_name": getattr(file, "file_name", None) or "Unnamed file"
            }

        files = list(unique.values())
        if not files:
            return await status.edit_text(
                f"❗ No database files found for <b>{_esc(keyword)}</b>.",
                parse_mode=enums.ParseMode.HTML
            )

        token = uuid.uuid4().hex[:10]
        state = {
            "user_id": int(user.id),
            "query": keyword,
            "files": files,
            "selected": set(),
            "page": 0,
            "created_at": datetime.now(timezone.utc)
        }
        DELETE_PICKERS[token] = state
        await status.edit_text(
            _delete_picker_text(keyword, state),
            reply_markup=_delete_picker_markup(token, state),
            parse_mode=enums.ParseMode.HTML
        )
    except Exception as e:
        logger.exception("Bulk delete search failed")
        await status.edit_text(f"❌ Could not search database: <code>{_esc(e)}</code>",
                               parse_mode=enums.ParseMode.HTML)


@Client.on_callback_query(filters.regex(r"^mdtoggle#"), group=-1)
async def bulk_delete_toggle(client: Client, query: CallbackQuery):
    try:
        _, token, index_text = query.data.split("#", 2)
        state = _get_delete_picker(token, query.from_user.id)
        if not state:
            return await query.answer("This deletion session expired or belongs to another admin.", show_alert=True)
        index = int(index_text)
        if index < 0 or index >= len(state["files"]):
            return await query.answer("Invalid file selection.", show_alert=True)
        if index in state["selected"]:
            state["selected"].remove(index)
        else:
            state["selected"].add(index)
        await query.message.edit_text(
            _delete_picker_text(state["query"], state),
            reply_markup=_delete_picker_markup(token, state),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()
    except Exception:
        logger.exception("Bulk delete selection toggle failed")
        await query.answer("Could not update selection.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^mdall#"), group=-1)
async def bulk_delete_select_all(client: Client, query: CallbackQuery):
    token = query.data.split("#", 1)[1]
    state = _get_delete_picker(token, query.from_user.id)
    if not state:
        return await query.answer("This deletion session expired or belongs to another admin.", show_alert=True)
    if len(state["selected"]) == len(state["files"]):
        state["selected"].clear()
    else:
        state["selected"] = set(range(len(state["files"])))
    await query.message.edit_text(
        _delete_picker_text(state["query"], state),
        reply_markup=_delete_picker_markup(token, state),
        parse_mode=enums.ParseMode.HTML
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^mdpage#"), group=-1)
async def bulk_delete_page(client: Client, query: CallbackQuery):
    try:
        _, token, page_text = query.data.split("#", 2)
        state = _get_delete_picker(token, query.from_user.id)
        if not state:
            return await query.answer("This deletion session expired or belongs to another admin.", show_alert=True)
        total_pages = max(1, math.ceil(len(state["files"]) / DELETE_PICKER_PAGE_SIZE))
        state["page"] = max(0, min(int(page_text), total_pages - 1))
        await query.message.edit_text(
            _delete_picker_text(state["query"], state),
            reply_markup=_delete_picker_markup(token, state),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()
    except Exception:
        logger.exception("Bulk delete pagination failed")
        await query.answer("Could not change page.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^mdreview#"), group=-1)
async def bulk_delete_review(client: Client, query: CallbackQuery):
    token = query.data.split("#", 1)[1]
    state = _get_delete_picker(token, query.from_user.id)
    if not state:
        return await query.answer("This deletion session expired or belongs to another admin.", show_alert=True)
    if not state["selected"]:
        return await query.answer("Select at least one file first.", show_alert=True)

    selected_files = [state["files"][i] for i in sorted(state["selected"])]
    preview = "\n".join(f"• {_esc(item['file_name'])}" for item in selected_files[:15])
    if len(selected_files) > 15:
        preview += f"\n• ...and {len(selected_files) - 15} more"
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Confirm Delete", callback_data=f"mdconfirm#{token}"),
            InlineKeyboardButton("↩️ Back", callback_data=f"mdback#{token}")
        ],
        [InlineKeyboardButton("✖️ Cancel", callback_data=f"mdcancel#{token}")]
    ])
    await query.message.edit_text(
        "⚠️ <b>Confirm Database Deletion</b>\n\n"
        f"You are about to delete <b>{len(selected_files)}</b> selected file record(s):\n\n"
        f"{preview}\n\n"
        "<i>This removes database entries only. It does not delete the original Telegram channel messages.</i>",
        reply_markup=keyboard,
        parse_mode=enums.ParseMode.HTML
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^mdback#"), group=-1)
async def bulk_delete_back(client: Client, query: CallbackQuery):
    token = query.data.split("#", 1)[1]
    state = _get_delete_picker(token, query.from_user.id)
    if not state:
        return await query.answer("This deletion session expired or belongs to another admin.", show_alert=True)
    await query.message.edit_text(
        _delete_picker_text(state["query"], state),
        reply_markup=_delete_picker_markup(token, state),
        parse_mode=enums.ParseMode.HTML
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^mdconfirm#"), group=-1)
async def bulk_delete_confirm(client: Client, query: CallbackQuery):
    token = query.data.split("#", 1)[1]
    state = _get_delete_picker(token, query.from_user.id)
    if not state:
        return await query.answer("This deletion session expired or belongs to another admin.", show_alert=True)
    if not state["selected"]:
        return await query.answer("No files are selected.", show_alert=True)

    chosen = [state["files"][i] for i in sorted(state["selected"])]
    await query.answer("Deleting selected database entries...")
    await query.message.edit_text(
        f"⏳ Deleting <b>{len(chosen)}</b> selected file record(s)...",
        parse_mode=enums.ParseMode.HTML
    )
    deleted = 0
    failed = 0
    async with lock:
        for item in chosen:
            file_id = item["file_id"]
            try:
                result = await Media.collection.delete_one({"_id": file_id})
                removed = result.deleted_count
                if MULTIPLE_DB:
                    result2 = await Media2.collection.delete_one({"_id": file_id})
                    removed += result2.deleted_count
                if removed:
                    deleted += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
                logger.exception("Bulk deletion failed for file id %s", file_id)

    DELETE_PICKERS.pop(token, None)
    await query.message.edit_text(
        "✅ <b>Deletion Completed</b>\n\n"
        f"🗑️ Selected: <b>{len(chosen)}</b>\n"
        f"✅ Removed: <b>{deleted}</b>\n"
        f"⚠️ Not removed / errors: <b>{failed}</b>\n\n"
        "<i>Only database records were removed; Telegram channel messages remain untouched.</i>",
        parse_mode=enums.ParseMode.HTML
    )


@Client.on_callback_query(filters.regex(r"^mdcancel#"), group=-1)
async def bulk_delete_cancel(client: Client, query: CallbackQuery):
    token = query.data.split("#", 1)[1]
    state = _get_delete_picker(token, query.from_user.id)
    if not state:
        return await query.answer("This deletion session expired or belongs to another admin.", show_alert=True)
    DELETE_PICKERS.pop(token, None)
    await query.message.edit_text("❎ <b>Deletion cancelled. No database files were removed.</b>",
                                  parse_mode=enums.ParseMode.HTML)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^mdnoop$"), group=-1)
async def bulk_delete_noop(client: Client, query: CallbackQuery):
    await query.answer()


@Client.on_callback_query(filters.regex(r"^(?!index#)"))
async def cb_handler(client: Client, query: CallbackQuery):
    DreamxData = query.data
    actor_id = query.from_user.id if query.from_user else 0
    first_name = query.from_user.first_name if query.from_user else "Member"
    mention = query.from_user.mention if query.from_user else "Member"

    if query.data == "close_data":
        try:
            user = query.message.reply_to_message.from_user.id
        except Exception:
            user = actor_id
        if int(user) != 0 and actor_id != int(user):
            return await query.answer(script.NT_ALRT_TXT, show_alert=True)
        await query.answer("ᴛʜᴀɴᴋs ꜰᴏʀ ᴄʟᴏsᴇ 🙈")
        try:
            await query.message.delete()
        except Exception:
            pass
        try:
            await query.message.reply_to_message.delete()
        except Exception:
            pass
        return

    elif query.data == "pages":
        return await query.answer("ᴛʜɪs ɪs ᴘᴀɢᴇs ʙᴜᴛᴛᴏɴ 😅")

    elif query.data == "hiding":
        return await query.answer("ʙᴇᴄᴀᴜsᴇ ᴏғ ʟᴀɢᴛᴇ ғɪʟᴇs ɪɴ ᴅᴀᴛᴀʙᴀsᴇ,🙏\nɪᴛ ᴛᴀᴋᴇꜱ ʟɪᴛᴛʟᴇ ʙɪᴛ ᴛɪᴍᴇ", show_alert=True)

    elif query.data == "delallcancel":
        chat_type = query.message.chat.type
        if chat_type == enums.ChatType.PRIVATE:
            try:
                await query.message.reply_to_message.delete()
            except Exception:
                pass
            try:
                await query.message.delete()
            except Exception:
                pass
        elif chat_type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
            grp_id = query.message.chat.id
            st = await client.get_chat_member(grp_id, actor_id)
            if (st.status == enums.ChatMemberStatus.OWNER) or _is_admin(actor_id):
                try:
                    await query.message.delete()
                except Exception:
                    pass
                try:
                    await query.message.reply_to_message.delete()
                except Exception:
                    pass
            else:
                return await query.answer("Tʜᴀᴛ's ɴᴏᴛ ғᴏʀ ʏᴏᴜ!!", show_alert=True)
        return

    
    if query.data.startswith("stream#"):
        _, file_id = query.data.split("#", 1)

        user = (
            query.message.reply_to_message.from_user.id
            if (
                query.message.reply_to_message
                and query.message.reply_to_message.from_user
            )
            else actor_id
        )

        if int(user) != 0 and actor_id != int(user):
            return await query.answer(
                script.ALRT_TXT.format(first_name),
                show_alert=True
            )

        if not THUNDER_API_KEY:
            return await query.answer(
                "Streaming connection is not configured.",
                show_alert=True
            )

        files_ = await get_file_details(file_id)

        if not files_:
            return await query.answer(
                "File not found.",
                show_alert=True
            )

        file = files_[0]

        source_chat_id = getattr(file, "source_chat_id", None)
        source_message_id = getattr(file, "source_message_id", None)

        if not source_chat_id or not source_message_id:
            return await query.answer(
                "Streaming reference unavailable. Please re-index this file.",
                show_alert=True
            )

        try:
            timeout = aiohttp.ClientTimeout(total=60)

            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{THUNDER_API_URL}/api/v1/stream-link",
                    headers={"X-API-Key": THUNDER_API_KEY},
                    json={
                        "source_chat_id": source_chat_id,
                        "source_message_id": source_message_id
                    }
                ) as response:

                    result = await response.json(content_type=None)

                    if response.status != 200 or not result.get("success"):
                        logger.error("Thunder API error: %s", result)
                        return await query.answer(
                            "Unable to generate stream link. Try again later.",
                            show_alert=True
                        )

                    stream_link = result.get("stream_link")

                    
                    if not stream_link:
                        return await query.answer(
                            "Thunder did not return a streaming link.",
                            show_alert=True
                        )

                    rows = []
                    updated = False

                    for row in query.message.reply_markup.inline_keyboard:
                        new_row = []

                        for button in row:
                            if button.callback_data == f"stream#{file_id}":
                                new_row.append(
                                    InlineKeyboardButton(
                                        "▶️ Watch Online",
                                        url=stream_link
                                    )
                                )
                                updated = True
                            else:
                                new_row.append(button)

                        rows.append(new_row)


                    if updated:
                        await query.message.edit_reply_markup(
                            reply_markup=InlineKeyboardMarkup(rows)
                        )
                        return await query.answer(
                            "Streaming link is ready! Tap Watch Online."
                        )

                    return await query.answer(url=stream_link)

        except Exception as e:
            logger.exception("Thunder streaming error: %s", e)
            return await query.answer(
                "Streaming service temporarily unavailable.",
                show_alert=True
            )


   
    if query.data.startswith("file#"):
        ident, file_id = query.data.split("#", 1)
        user = query.message.reply_to_message.from_user.id if (query.message.reply_to_message and query.message.reply_to_message.from_user) else actor_id
        if int(user) != 0 and actor_id != int(user):
            return await query.answer(script.ALRT_TXT.format(first_name), show_alert=True)
        return await query.answer(url=f"https://t.me/{temp.U_NAME}?start=file_{query.message.chat.id}_{file_id}")

    elif query.data.startswith("sendfiles"):
        ident, key = query.data.split("#", 1)
        try:
            return await query.answer(url=f"https://telegram.me/{temp.U_NAME}?start=allfiles_{query.message.chat.id}_{key}")
        except UserIsBlocked:
            return await query.answer('Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴍᴀʜɴ !', show_alert=True)
        except PeerIdInvalid:
            return await query.answer(url=f"https://telegram.me/{temp.U_NAME}?start=sendfiles3_{key}")
        except Exception as e:
            logger.exception(e)
            return await query.answer(url=f"https://telegram.me/{temp.U_NAME}?start=sendfiles4_{key}")

    elif query.data.startswith("del#"):
        ident, file_id = query.data.split("#", 1)
        files_ = await get_file_details(file_id)
        if not files_:
            return await query.answer('Nᴏ sᴜᴄʜ ғɪʟᴇ ᴇxɪsᴛ.')
        files = files_[0]
        return await query.answer(url=f"https://t.me/{temp.U_NAME}?start=file_{query.message.chat.id}_{files.file_id}")

    elif query.data.startswith("autofilter_delete"):
        await Media.collection.drop()
        if MULTIPLE_DB:
            await Media2.collection.drop()
        await query.answer("Eᴠᴇʀʏᴛʜɪɴɢ's Gᴏɴᴇ")
        await query.message.edit('ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ ᴀʟʟ ɪɴᴅᴇxᴇᴅ ꜰɪʟᴇꜱ ✅')
        return

    elif query.data.startswith("checksub"):
        try:
            callback_parts = query.data.split("#", 2)
            if (
                len(callback_parts) != 3
                or callback_parts[0] != "checksub"
                or not callback_parts[1]
                or not callback_parts[2]
            ):
                # Old/stale buttons can outlive the callback-data schema.
                # Reject them safely instead of raising during tuple unpacking.
                logger.warning(
                    "CHECKSUB_INVALID_CALLBACK_DATA user_id=%s data=%r",
                    actor_id, query.data[:128]
                )
                return await query.answer(
                    "This button has expired. Please request the file again.",
                    show_alert=True
                )
            ident, kk, file_id = callback_parts
            btn = []
            if kk == "getfile":
                # Get Files links carry a title slug, not a group ID.
                settings = {}
                fsub_channels = list(dict.fromkeys(AUTH_CHANNELS or []))
            else:
                chat = file_id.split("_")[0]
                settings = await get_settings(chat) or {}
                fsub_channels = list(dict.fromkeys((settings.get('fsub', []) if settings else []) + AUTH_CHANNELS))
            btn += await is_subscribed(client, actor_id, fsub_channels)
            btn += await is_req_subscribed(client, actor_id, AUTH_REQ_CHANNELS)
            if btn:
                btn.append([InlineKeyboardButton("♻️ ᴛʀʏ ᴀɢᴀɪɴ ♻️", callback_data=f"checksub#{kk}#{file_id}")])
                try:
                    await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(btn))
                except MessageNotModified:
                    pass
                return await query.answer(
                    f"👋 Hello {first_name},\n\n"
                    "🛑 Yᴏᴜ ʜᴀᴠᴇ ɴᴏᴛ ᴊᴏɪɴᴇᴅ ᴀʟʟ ʀᴇǫᴜɪʀᴇᴅ ᴜᴘᴅᴀᴛᴇ Cʜᴀɴɴᴇʟs.\n"
                    "👉 Pʟᴇᴀsᴇ ᴊᴏɪɴ ᴇᴀᴄʜ ᴏɴᴇ ᴀɴᴅ ᴛʀʏ ᴀɢᴀɪɴ.\n",
                    show_alert=True
                )
            if kk == "getfile":
                retry_url = f"https://t.me/{temp.U_NAME}?start=getfile-{file_id}"
            else:
                retry_url = f"https://t.me/{temp.U_NAME}?start={kk}_{file_id}"
            await query.answer(url=retry_url)
            try:
                await query.message.delete()
            except Exception:
                pass
            return
        except Exception as e:
            await log_error(client, f"❌ Error in checksub callback:\n\n{repr(e)}")
            logger.error(f"❌ Error in checksub callback:\n\n{repr(e)}")
            return

    elif query.data.startswith("killfilesdq"):
        ident, keyword = query.data.split("#", 1)
        await query.message.edit_text(f"<b>Fetching Files for your query {_esc(keyword)} on DB... Please wait...</b>")
        files, total = await get_bad_files(keyword)
        await query.message.edit_text("<b>ꜰɪʟᴇ ᴅᴇʟᴇᴛɪᴏɴ ᴘʀᴏᴄᴇꜱꜱ ᴡɪʟʟ ꜱᴛᴀʀᴛ ɪɴ 5 ꜱᴇᴄᴏɴᴅꜱ !</b>")
        await asyncio.sleep(5)
        deleted = 0
        async with lock:
            try:
                for file in files:
                    file_ids = file.file_id
                    file_name = file.file_name
                    try:
                        result = await Media.collection.delete_one({'_id': file_ids})
                        if not result.deleted_count and MULTIPLE_DB:
                            result = await Media2.collection.delete_one({'_id': file_ids})
                    except FloodWait as fw:
                        await asyncio.sleep(fw.value + 1)
                        result = await Media.collection.delete_one({'_id': file_ids})
                        if not result.deleted_count and MULTIPLE_DB:
                            result = await Media2.collection.delete_one({'_id': file_ids})
                    if result.deleted_count:
                        logger.info(f'Deleted {file_name} for query {keyword} from DB.')
                    deleted += 1
                    if deleted % 20 == 0:
                        try:
                            await query.message.edit_text(
                                f"<b>ᴘʀᴏᴄᴇꜱꜱ ꜱᴛᴀʀᴛᴇᴅ ꜰᴏʀ ᴅᴇʟᴇᴛɪɴɢ ꜰɪʟᴇꜱ ꜰʀᴏᴍ ᴅʙ. "
                                f"ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ {deleted} ꜰɪʟᴇꜱ ꜰʀᴏᴍ ᴅʙ ꜰᴏʀ ʏᴏᴜʀ ǫᴜᴇʀʏ {_esc(keyword)} !\n\n"
                                f"ᴘʟᴇᴀꜱᴇ ᴡᴀɪᴛ...</b>"
                            )
                        except FloodWait as fw:
                            await asyncio.sleep(fw.value + 1)
                        except Exception:
                            pass
            except Exception as e:
                print(f"Error In killfiledq -{e}")
                await query.message.edit_text(f'Error: {_esc(e)}')
            else:
                await query.message.edit_text(
                    f"<b>ᴘʀᴏᴄᴇꜱꜱ ᴄᴏᴍᴘʟᴇᴛᴇᴅ ꜰᴏʀ ꜰɪʟᴇ ᴅᴇʟᴇᴛɪᴏɴ !\n\n"
                    f"ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ {deleted} ꜰɪʟᴇꜱ ꜰʀᴏᴍ ᴅʙ ꜰᴏʀ ʏᴏᴜʀ ǫᴜᴇʀʏ {_esc(keyword)}.</b>"
                )
        return

    elif query.data.startswith("opnsetgrp"):
        ident, grp_id = query.data.split("#", 1)
        st = await client.get_chat_member(grp_id, actor_id)
        if (
                st.status != enums.ChatMemberStatus.ADMINISTRATOR
                and st.status != enums.ChatMemberStatus.OWNER
                and not _is_admin(actor_id)
        ):
            return await query.answer("ʏᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ ʀɪɢʜᴛꜱ ᴛᴏ ᴅᴏ ᴛʜɪꜱ !", show_alert=True)
        title = _esc(query.message.chat.title)
        settings = await get_settings(grp_id)
        if settings is not None:
            btn = await group_setting_buttons(int(grp_id))
            reply_markup = InlineKeyboardMarkup(btn)
            await query.message.edit_text(
                text=f"<b>ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ꜱᴇᴛᴛɪɴɢꜱ ꜰᴏʀ {title} ᴀꜱ ʏᴏᴜ ᴡɪꜱʜ ⚙</b>",
                parse_mode=enums.ParseMode.HTML
            )
            await query.message.edit_reply_markup(reply_markup)
        return await query.answer()

    elif query.data.startswith("opnsetpm"):
        ident, grp_id = query.data.split("#", 1)
        st = await client.get_chat_member(grp_id, actor_id)
        if (
                st.status != enums.ChatMemberStatus.ADMINISTRATOR
                and st.status != enums.ChatMemberStatus.OWNER
                and not _is_admin(actor_id)
        ):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        title = _esc(query.message.chat.title)
        settings = await get_settings(grp_id)
        btn2 = [[
            InlineKeyboardButton(
                "ᴄʜᴇᴄᴋ ᴍʏ ᴅᴍ 🗳️", url=f"telegram.me/{temp.U_NAME}")
        ]]
        reply_markup = InlineKeyboardMarkup(btn2)
        await query.message.edit_text(f"<b>ʏᴏᴜʀ sᴇᴛᴛɪɴɢs ᴍᴇɴᴜ ғᴏʀ {title} ʜᴀs ʙᴇᴇɴ sᴇɴᴛ ᴛᴏ ʏᴏᴜ ʙʏ ᴅᴍ.</b>")
        await query.message.edit_reply_markup(reply_markup)
        if settings is not None:
            btn = await group_setting_buttons(int(grp_id))
            reply_markup = InlineKeyboardMarkup(btn)
            await client.send_message(
                chat_id=actor_id,
                text=f"<b>ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ꜱᴇᴛᴛɪɴɢꜱ ꜰᴏʀ {title} ᴀꜱ ʏᴏᴜ ᴡɪꜱʜ ⚙</b>",
                reply_markup=reply_markup,
                disable_web_page_preview=True,
                parse_mode=enums.ParseMode.HTML,
                reply_to_message_id=query.message.id
            )
        return await query.answer()

    elif query.data.startswith("show_option"):
        ident, from_user = query.data.split("#", 1)
        if not _is_admin(actor_id):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        btn = [[
            InlineKeyboardButton("⚠️ ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️",
                                 callback_data=f"unavailable#{from_user}"),
            InlineKeyboardButton(
                "🟢 ᴜᴘʟᴏᴀᴅᴇᴅ 🟢", callback_data=f"uploaded#{from_user}")
        ], [
            InlineKeyboardButton("♻️ ᴀʟʀᴇᴀᴅʏ ᴀᴠᴀɪʟᴀʙʟᴇ ♻️",
                                 callback_data=f"already_available#{from_user}")
        ], [
            InlineKeyboardButton("📌 Not Released 📌",
                                 callback_data=f"Not_Released#{from_user}"),
            InlineKeyboardButton("♨️Type Correct Spelling♨️",
                                 callback_data=f"Type_Correct_Spelling#{from_user}")
        ], [
            InlineKeyboardButton("⚜️ Not Available In The Hindi ⚜️",
                                 callback_data=f"Not_Available_In_The_Hindi#{from_user}")
        ]]
        await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
        return await query.answer("Hᴇʀᴇ ᴀʀᴇ ᴛʜᴇ ᴏᴘᴛɪᴏɴs !")

    elif query.data.startswith("unavailable"):
        ident, from_user = query.data.split("#", 1)
        if not _is_admin(actor_id):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        invite_url = await _get_reqst_invite_link(client)
        btn = [
            [InlineKeyboardButton("⚠️ ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️",
                                  callback_data=f"unalert#{from_user}")]
        ]
        btn2_row = []
        if invite_url:
            btn2_row.append(InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=invite_url))
        btn2_row.append(InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}"))
        btn2 = [btn2_row]

        user = await client.get_users(int(from_user))
        raw_text = query.message.text or ""
        await query.message.edit_text(f"<b><s>{_esc(raw_text)}</s></b>")
        await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
        await query.answer("Sᴇᴛ ᴛᴏ Uɴᴀᴠᴀɪʟᴀʙʟᴇ !")
        content = _esc(extract_request_content(raw_text))
        try:
            await client.send_message(
                chat_id=int(from_user),
                text=f"<b>Hᴇʏ {user.mention},</b>\n\n<u>{content}</u> Hᴀs Bᴇᴇɴ Mᴀʀᴋᴇᴅ ᴀs ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ...💔\n\n#Uɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️",
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        except UserIsBlocked:
            await client.send_message(
                chat_id=int(SUPPORT_CHAT_ID),
                text=f"<b>Hᴇʏ {user.mention},</b>\n\n<u>{content}</u> Hᴀs Bᴇᴇɴ Mᴀʀᴋᴇᴅ ᴀs ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ...💔\n\n#Uɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️\n\n<i>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</i></b>",
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        return

    elif query.data.startswith("Not_Released"):
        ident, from_user = query.data.split("#", 1)
        if not _is_admin(actor_id):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        invite_url = await _get_reqst_invite_link(client)
        btn = [[InlineKeyboardButton("📌 Not Released 📌", callback_data=f"nralert#{from_user}")]]
        btn2_row = []
        if invite_url:
            btn2_row.append(InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=invite_url))
        btn2_row.append(InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}"))
        btn2 = [btn2_row]

        user = await client.get_users(int(from_user))
        raw_text = query.message.text or ""
        await query.message.edit_text(f"<b><s>{_esc(raw_text)}</s></b>")
        await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
        await query.answer("Sᴇᴛ ᴛᴏ Nᴏᴛ Rᴇʟᴇᴀꜱᴇᴅ !")
        content = _esc(extract_request_content(raw_text))
        try:
            await client.send_message(
                chat_id=int(from_user),
                text=(
                    f"<b>Hᴇʏ {user.mention}\n\n"
                    f"<code>{content}</code>, ʏᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ʜᴀꜱ ɴᴏᴛ ʙᴇᴇɴ ʀᴇʟᴇᴀꜱᴇᴅ ʏᴇᴛ\n\n"
                    f"#CᴏᴍɪɴɢSᴏᴏɴ...🕊️✌️</b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        except UserIsBlocked:
            await client.send_message(
                chat_id=int(SUPPORT_CHAT_ID),
                text=(
                    f"<u>Hᴇʏ {user.mention}</u>\n\n"
                    f"<b><code>{content}</code>, ʏᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ʜᴀꜱ ɴᴏᴛ ʙᴇᴇɴ ʀᴇʟᴇᴀꜱᴇᴅ ʏᴇᴛ\n\n"
                    f"#CᴏᴍɪɴɢSᴏᴏɴ...🕊️✌️\n\n"
                    f"<i>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</i></b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        return

    elif query.data.startswith("Type_Correct_Spelling"):
        ident, from_user = query.data.split("#", 1)
        if not _is_admin(actor_id):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        invite_url = await _get_reqst_invite_link(client)
        btn = [[
            InlineKeyboardButton("♨️ Type Correct Spelling ♨️",
                                 callback_data=f"wsalert#{from_user}")
        ]]
        btn2_row = []
        if invite_url:
            btn2_row.append(InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=invite_url))
        btn2_row.append(InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}"))
        btn2 = [btn2_row]

        user = await client.get_users(int(from_user))
        raw_text = query.message.text or ""
        await query.message.edit_text(f"<b><s>{_esc(raw_text)}</s></b>")
        await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
        await query.answer("Sᴇᴛ ᴛᴏ Cᴏʀʀᴇᴄᴛ Sᴘᴇʟʟɪɴɢ !")
        content = _esc(extract_request_content(raw_text))
        try:
            await client.send_message(
                chat_id=int(from_user),
                text=(
                    f"<b>Hᴇʏ {user.mention}\n\n"
                    f"Wᴇ Dᴇᴄʟɪɴᴇᴅ Yᴏᴜʀ Rᴇǫᴜᴇsᴛ <code>{content}</code>, Bᴇᴄᴀᴜsᴇ Yᴏᴜʀ Sᴘᴇʟʟɪɴɢ Wᴀs Wʀᴏɴɢ 😢\n\n"
                    f"#Wʀᴏɴɢ_Sᴘᴇʟʟɪɴɢ 😑</b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        except UserIsBlocked:
            await client.send_message(
                chat_id=int(SUPPORT_CHAT_ID),
                text=(
                    f"<u>Hᴇʏ {user.mention}</u>\n\n"
                    f"<b><code>{content}</code>, Bᴇᴄᴀᴜsᴇ Yᴏᴜʀ Sᴘᴇʟʟɪɴɢ Wᴀs Wʀᴏɴɢ 😢\n\n"
                    f"#Wʀᴏɴɢ_Sᴘᴇʟʟɪɴɢ 😑\n\n"
                    f"<i>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</i></b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        return

    elif query.data.startswith("Not_Available_In_The_Hindi"):
        ident, from_user = query.data.split("#", 1)
        if not _is_admin(actor_id):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        invite_url = await _get_reqst_invite_link(client)
        btn = [[
            InlineKeyboardButton(
                "⚜️ Not Available In The Hindi ⚜️", callback_data=f"hnalert#{from_user}")
        ]]
        btn2_row = []
        if invite_url:
            btn2_row.append(InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=invite_url))
        btn2_row.append(InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}"))
        btn2 = [btn2_row]

        user = await client.get_users(int(from_user))
        raw_text = query.message.text or ""
        await query.message.edit_text(f"<b><s>{_esc(raw_text)}</s></b>")
        await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
        await query.answer("Sᴇᴛ ᴛᴏ Nᴏᴛ Aᴠᴀɪʟᴀʙʟᴇ Iɴ Hɪɴᴅɪ !")
        content = _esc(extract_request_content(raw_text))
        try:
            await client.send_message(
                chat_id=int(from_user),
                text=(
                    f"<b>Hᴇʏ {user.mention}\n\n"
                    f"Yᴏᴜʀ Rᴇǫᴜᴇsᴛ <code>{content}</code> ɪs Nᴏᴛ Aᴠᴀɪʟᴀʙʟᴇ ɪɴ Hɪɴᴅɪ ʀɪɢʜᴛ ɴᴏᴡ. Sᴏ ᴏᴜʀ ᴍᴏᴅᴇʀᴀᴛᴏʀs ᴄᴀɴ'ᴛ ᴜᴘʟᴏᴀᴅ ɪᴛ\n\n"
                    f"#Hɪɴᴅɪ_ɴᴏᴛ_ᴀᴠᴀɪʟᴀʙʟᴇ ❌</b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        except UserIsBlocked:
            await client.send_message(
                chat_id=int(SUPPORT_CHAT_ID),
                text=(
                    f"<u>Hᴇʏ {user.mention}</u>\n\n"
                    f"<b><code>{content}</code> ɪs Nᴏᴛ Aᴠᴀɪʟᴀʙʟᴇ ɪɴ Hɪɴᴅɪ ʀɪɢʜᴛ ɴᴏᴡ. Sᴏ ᴏᴜʀ ᴍᴏᴅᴇʀᴀᴛᴏʀs ᴄᴀɴ'ᴛ ᴜᴘʟᴏᴀᴅ ɪᴛ\n\n"
                    f"#Hɪɴᴅɪ_ɴᴏᴛ_ᴀᴠᴀɪʟᴀʙʟᴇ ❌\n\n"
                    f"<i>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</i></b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        return

    elif query.data.startswith("uploaded"):
        ident, from_user = query.data.split("#", 1)
        if not _is_admin(actor_id):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        invite_url = await _get_reqst_invite_link(client)
        btn = [[
            InlineKeyboardButton(
                "🟢 ᴜᴘʟᴏᴀᴅᴇᴅ 🟢", callback_data=f"upalert#{from_user}")
        ]]
        btn2_row = []
        if invite_url:
            btn2_row.append(InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=invite_url))
        btn2_row.append(InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}"))
        btn2 = [btn2_row, [InlineKeyboardButton("🔍 ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ 🔎", url=GRP_LNK)]]

        user = await client.get_users(int(from_user))
        raw_text = query.message.text or ""
        await query.message.edit_text(f"<b><s>{_esc(raw_text)}</s></b>")
        await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
        await query.answer("Sᴇᴛ ᴛᴏ Uᴘʟᴏᴀᴅᴇᴅ !")
        content = _esc(extract_request_content(raw_text))
        try:
            await client.send_message(
                chat_id=int(from_user),
                text=(
                    f"<b>Hᴇʏ {user.mention},\n\n"
                    f"<u>{content}</u> Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ʜᴀꜱ ʙᴇᴇɴ ᴜᴘʟᴏᴀᴅᴇᴅ ʙʏ ᴏᴜʀ ᴍᴏᴅᴇʀᴀᴛᴏʀs.\n"
                    f"Kɪɴᴅʟʏ sᴇᴀʀᴄʜ ɪɴ ᴏᴜʀ Gʀᴏᴜᴘ.</b>\n\n"
                    f"#Uᴘʟᴏᴀᴅᴇᴅ✅"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        except UserIsBlocked:
            await client.send_message(
                chat_id=int(SUPPORT_CHAT_ID),
                text=(
                    f"<u>{content}</u>\n\n"
                    f"<b>Hᴇʏ {user.mention}, Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ʜᴀꜱ ʙᴇᴇɴ ᴜᴘʟᴏᴀᴅᴇᴅ ʙʏ ᴏᴜʀ ᴍᴏᴅᴇʀᴀᴛᴏʀs."
                    f"Kɪɴᴅʟʏ sᴇᴀʀᴄʜ ɪɴ ᴏᴜʀ Gʀᴏᴜᴘ.</b>\n\n"
                    f"#Uᴘʟᴏᴀᴅᴇᴅ✅\n\n"
                    f"<i>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</i></b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        return

    elif query.data.startswith("already_available"):
        ident, from_user = query.data.split("#", 1)
        if not _is_admin(actor_id):
            return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
        invite_url = await _get_reqst_invite_link(client)
        btn = [[
            InlineKeyboardButton("♻️ ᴀʟʀᴇᴀᴅʏ ᴀᴠᴀɪʟᴀʙʟᴇ ♻️",
                                 callback_data=f"alalert#{from_user}")
        ]]
        btn2_row = []
        if invite_url:
            btn2_row.append(InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=invite_url))
        btn2_row.append(InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}"))
        btn2 = [btn2_row, [InlineKeyboardButton("🔍 ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ 🔎", url=GRP_LNK)]]

        user = await client.get_users(int(from_user))
        raw_text = query.message.text or ""
        await query.message.edit_text(f"<b><s>{_esc(raw_text)}</s></b>")
        await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
        await query.answer("Sᴇᴛ ᴛᴏ Aʟʀᴇᴀᴅʏ Aᴠᴀɪʟᴀʙʟᴇ !")
        content = _esc(extract_request_content(raw_text))
        try:
            await client.send_message(
                chat_id=int(from_user),
                text=(
                    f"<b>Hᴇʏ {user.mention},\n\n"
                    f"<u>{content}</u> Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ ᴀʟʀᴇᴀᴅʏ ᴀᴠᴀɪʟᴀʙʟᴇ ɪɴ ᴏᴜʀ ʙᴏᴛ'ꜱ ᴅᴀᴛᴀʙᴀꜱᴇ.\n"
                    f"Kɪɴᴅʟʏ sᴇᴀʀᴄʜ ɪɴ ᴏᴜʀ Gʀᴏᴜᴘ.</b>\n\n"
                    f"#Aᴠᴀɪʟᴀʙʟᴇ 💗"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        except UserIsBlocked:
            await client.send_message(
                chat_id=int(SUPPORT_CHAT_ID),
                text=(
                    f"<b>Hᴇʏ {user.mention},\n\n"
                    f"<u>{content}</u> Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ ᴀʟʀᴇᴀᴅʏ ᴀᴠᴀɪʟᴀʙʟᴇ ɪɴ ᴏᴜʀ ʙᴏᴛ'ꜱ ᴅᴀᴛᴀʙᴀꜱᴇ.\n"
                    f"Kɪɴᴅʟʏ sᴇᴀʀᴄʜ ɪɴ ᴏᴜʀ Gʀᴏᴜᴘ.</b>\n\n"
                    f"#Aᴠᴀɪʟᴀʙʟᴇ 💗\n"
                    f"<i>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</i></b>"
                ),
                reply_markup=InlineKeyboardMarkup(btn2)
            )
        return

    elif query.data.startswith("alalert"):
        ident, from_user = query.data.split("#", 1)
        if int(actor_id) == int(from_user):
            user = await client.get_users(int(from_user))
            return await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ Aʟʀᴇᴀᴅʏ Aᴠᴀɪʟᴀʙʟᴇ ✅",
                show_alert=True
            )
        return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs ❌", show_alert=True)

    elif query.data.startswith("upalert"):
        ident, from_user = query.data.split("#", 1)
        if int(actor_id) == int(from_user):
            user = await client.get_users(int(from_user))
            return await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ Uᴘʟᴏᴀᴅᴇᴅ 🔼",
                show_alert=True
            )
        return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs ❌", show_alert=True)

    elif query.data.startswith("unalert"):
        ident, from_user = query.data.split("#", 1)
        if int(actor_id) == int(from_user):
            user = await client.get_users(int(from_user))
            return await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ Uɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️",
                show_alert=True
            )
        return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs ❌", show_alert=True)

    elif query.data.startswith("hnalert"):
        ident, from_user = query.data.split("#", 1)
        if int(actor_id) == int(from_user):
            user = await client.get_users(int(from_user))
            return await query.answer(
                f"Hᴇʏ {user.first_name}, Tʜɪꜱ ɪꜱ Nᴏᴛ Aᴠᴀɪʟᴀʙʟᴇ ɪɴ Hɪɴᴅɪ ❌",
                show_alert=True
            )
        return await query.answer("Nᴏᴛ ᴀʟʟᴏᴡᴇᴅ — ʏᴏᴜ ᴀʀᴇ ɴᴏᴛ ᴛʜᴇ ʀᴇǫᴜᴇꜱᴛᴇʀ ❌", show_alert=True)

    elif query.data.startswith("nralert"):
        ident, from_user = query.data.split("#", 1)
        if int(actor_id) == int(from_user):
            user = await client.get_users(int(from_user))
            return await query.answer(
                f"Hᴇʏ {user.first_name}, Tʜᴇ Mᴏᴠɪᴇ/ꜱʜᴏᴡ ɪꜱ Nᴏᴛ Rᴇʟᴇᴀꜱᴇᴅ Yᴇᴛ 🆕",
                show_alert=True
            )
        return await query.answer("Yᴏᴜ ᴄᴀɴ'ᴛ ᴅᴏ ᴛʜɪꜱ ᴀꜱ ʏᴏᴜ ᴀʀᴇ ɴᴏᴛ ᴛʜᴇ ᴏʀɪɢɪɴᴀʟ ʀᴇǫᴜᴇꜱᴛᴇʀ ❌", show_alert=True)

    elif query.data.startswith("wsalert"):
        ident, from_user = query.data.split("#", 1)
        if int(actor_id) == int(from_user):
            user = await client.get_users(int(from_user))
            return await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ Rᴇǫᴜᴇꜱᴛ ᴡᴀꜱ ʀᴇᴊᴇᴄᴛᴇᴅ ᴅᴜᴇ ᴛᴏ ᴡʀᴏɴɢ sᴘᴇʟʟɪɴɢ ❗",
                show_alert=True
            )
        return await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ ᴘᴇʀᴍɪssɪᴏɴ ᴛᴏ sᴇᴇ ᴛʜɪꜱ ❌", show_alert=True)

    elif DreamxData.startswith("generate_stream_link"):
        _, file_id = DreamxData.split(":", 1)
        try:
            log_msg = await client.send_cached_media(chat_id=BIN_CHANNEL, file_id=file_id)
            fileName = quote_plus(get_name(log_msg))
            dreamx_stream = f"{URL}watch/{str(log_msg.id)}/{fileName}?hash={get_hash(log_msg)}"
            dreamx_download = f"{URL}{str(log_msg.id)}/{fileName}?hash={get_hash(log_msg)}"
            await query.answer(MSG_ALRT)
            await asyncio.sleep(1)
            await log_msg.reply_text(
                text=f"•• ʟɪɴᴋ ɢᴇɴᴇʀᴀᴛᴇᴅ ꜰᴏʀ ɪᴅ #{actor_id} \n•• ᴜꜱᴇʀɴᴀᴍᴇ : {mention} \n\n•• ᖴᎥᒪᗴ Nᗩᗰᗴ : {_esc(fileName)}",
                quote=True,
                disable_web_page_preview=True,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🚀 Fast Download 🚀", url=dreamx_download),
                                                    InlineKeyboardButton('🖥️ Watch online 🖥️', url=dreamx_stream)]])
            )
            dreamcinezone = await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("🚀 Download ", url=dreamx_download),
                        InlineKeyboardButton('🖥️ Watch ', url=dreamx_stream)
                    ],
                    [
                        InlineKeyboardButton('📌 ᴊᴏɪɴ ᴜᴘᴅᴀᴛᴇꜱ ᴄʜᴀɴɴᴇʟ 📌', url=UPDATE_CHNL_LNK)
                    ]
                ])
            )
            await asyncio.sleep(_resolve_delete_seconds())
            try:
                await dreamcinezone.delete()
            except Exception:
                pass
            return
        except Exception as e:
            print(e)
            return await query.answer(f"⚠️ SOMETHING WENT WRONG STREAM LINK  \n\n{e}", show_alert=True)

    elif query.data == "prestream":
        await query.answer(text=script.PRE_STREAM_ALERT, show_alert=True)
        dreamcinezone = await client.send_photo(
            chat_id=query.message.chat.id,
            photo="https://i.ibb.co/whf8xF7j/photo-2025-07-26-10-42-46-7531339305176793100.jpg",
            caption=script.PRE_STREAM,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🚀 Buy Premium 🚀", callback_data="premium_info")]
            ])
        )
        await asyncio.sleep(_resolve_delete_seconds())
        try:
            await dreamcinezone.delete()
        except Exception:
            pass
        return

    elif query.data == "pagesn1":
        return await query.answer(text=script.PAGE_TXT, show_alert=True)

    elif query.data == "sinfo":
        return await query.answer(text=script.SINFO, show_alert=True)

    elif query.data == "start":
        buttons = [[
            _colored_button("About", style="success", callback_data="about"),
            _colored_button("Close", style="danger", callback_data="close_data"),
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        welcome_caption = _build_welcome_caption(mention)

        try:
            await client.edit_message_media(
                query.message.chat.id,
                query.message.id,
                InputMediaPhoto(random.choice(PICS))
            )
        except Exception:
            pass

        try:
            await query.message.edit_caption(
                caption=welcome_caption,
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML
            )
        except Exception:
            await query.message.edit_text(
                text=welcome_caption,
                reply_markup=reply_markup,

                parse_mode=enums.ParseMode.HTML
            )
        return await query.answer(MSG_ALRT)

    elif query.data == "donation":
        buttons = [[
            InlineKeyboardButton('🌲 Sᴇɴᴅ Dᴏɴᴀᴛᴇ Sᴄʀᴇᴇɴsʜᴏᴛ Hᴇʀᴇ', url=OWNER_LNK)
        ], [
            InlineKeyboardButton('⇍ ʙᴀᴄᴋ ⇏', callback_data='about')
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        donation_text = script.DREAMXBOTZ_DONATION.format(mention, QR_CODE, OWNER_UPI_ID)
        try:
            await client.edit_message_media(
                query.message.chat.id,
                query.message.id,
                InputMediaPhoto(media='https://graph.org/file/99eebf5dbe8a134f548e0.jpg', caption=donation_text, parse_mode=enums.ParseMode.HTML),
                reply_markup=reply_markup,
            )
        except Exception:
            try:
                await query.message.edit_caption(
                    caption=donation_text,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML
                )
            except Exception:
                await query.message.edit_text(
                    text=donation_text,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML
                )
        return await query.answer()

    elif query.data == "help":
        buttons = [[
            InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ʜᴏᴍᴇ ⇋', callback_data='start')
        ]]
        try:
            await query.message.edit_text(
                text=script.HELP_TXT,
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML
            )
        except Exception:
            await query.message.edit_caption(
                caption=script.HELP_TXT,
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML
            )
        return await query.answer()

    elif query.data == "about":
        buttons = [[
            InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ʜᴏᴍᴇ ⇋', callback_data='start')
        ]]
        about_text = script.ABOUT_TXT.format(temp.U_NAME, temp.B_NAME, OWNER_LNK)
        try:
            await query.message.edit_text(
                text=about_text,
                reply_markup=InlineKeyboardMarkup(buttons),

                parse_mode=enums.ParseMode.HTML
            )
        except Exception:
            await query.message.edit_caption(
                caption=about_text,
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML
            )
        return await query.answer()

    elif query.data == "give_trial":
        try:
            has_free_trial = await db.check_trial_status(actor_id)
            if has_free_trial:
                return await query.answer(
                    "🚸 ʏᴏᴜ'ᴠᴇ ᴀʟʀᴇᴀᴅʏ ᴄʟᴀɪᴍᴇᴅ ʏᴏᴜʀ ꜰʀᴇᴇ ᴛʀɪᴀʟ ᴏɴᴄᴇ !\n\n📌 ᴄʜᴇᴄᴋᴏᴜᴛ ᴏᴜʀ ᴘʟᴀɴꜱ ʙʏ : /plan",
                    show_alert=True
                )
            await db.give_free_trial(actor_id)
            await query.answer("✅ Trial activated!", show_alert=True)

            msg = await client.send_photo(
                chat_id=query.message.chat.id,
                photo="https://i.ibb.co/0jC8MSDZ/photo-2025-07-26-10-42-36-7531339283701956616.jpg",
                caption=(
                    "<b>🥳 ᴄᴏɴɢʀᴀᴛᴜʟᴀᴛɪᴏɴꜱ\n\n"
                    "🎉 ʏᴏᴜ ᴄᴀɴ ᴜsᴇ ꜰʀᴇᴇ ᴛʀᴀɪʟ ꜰᴏʀ <u>5 ᴍɪɴᴜᴛᴇs</u> ꜰʀᴏᴍ ɴᴏᴡ !\n\n"
                    "ɴᴇᴇᴅ ᴘʀᴇᴍɪᴜᴍ 👉🏻 /plan</b>"
                ),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("🚀 Buy Premium 🚀", callback_data="premium_info")
                ]])
            )
            await asyncio.sleep(_resolve_delete_seconds())
            try:
                await msg.delete()
            except Exception:
                pass
            return
        except Exception:
            logging.exception("Error in give_trial callback")
            return

    elif query.data == "source":
        buttons = [[
            InlineKeyboardButton('Source Code 📜', url='https://t.me/royalkrrishna'),
            InlineKeyboardButton('⇋ ʙᴀᴄᴋ ⇋', callback_data='about')
        ]]
        try:
            await query.message.edit_text(
                text=script.SOURCE_TXT,
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML
            )
        except Exception:
            await query.message.edit_caption(
                caption=script.SOURCE_TXT,
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML
            )
        return await query.answer()

    elif query.data == "ref_point":
        return await query.answer(f'You Have: {referdb.get_refer_points(actor_id)} Refferal points.', show_alert=True)

    elif query.data == "disclaimer":
        btn = [[
            InlineKeyboardButton("⇋ ʙᴀᴄᴋ ⇋", callback_data="about")
        ]]
        try:
            await query.message.edit_text(
                text=(script.DISCLAIMER_TXT),
                reply_markup=InlineKeyboardMarkup(btn),
                parse_mode=enums.ParseMode.HTML
            )
        except Exception:
            await query.message.edit_caption(
                caption=(script.DISCLAIMER_TXT),
                reply_markup=InlineKeyboardMarkup(btn),
                parse_mode=enums.ParseMode.HTML
            )
        return await query.answer()

    elif query.data == "premium_info":
        try:
            btn = [[
                InlineKeyboardButton('• ʙᴜʏ ᴘʀᴇᴍɪᴜᴍ •', callback_data='buy_info'),
            ], [
                InlineKeyboardButton('• ʀᴇꜰᴇʀ ꜰʀɪᴇɴᴅꜱ', callback_data='reffff'),
                InlineKeyboardButton('ꜰʀᴇᴇ ᴛʀɪᴀʟ •', callback_data='give_trial')
            ], [
                InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ʜᴏᴍᴇ ⇋', callback_data='start')
            ]]
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.BPREMIUM_TXT, parse_mode=enums.ParseMode.HTML),
                reply_markup=InlineKeyboardMarkup(btn)
            )
        except Exception:
            logging.exception("Exception in 'premium_info' callback")
        return await query.answer()

    elif query.data == "buy_info":
        try:
            btn = [[
                InlineKeyboardButton('ꜱᴛᴀʀ', callback_data='star_info'),
                InlineKeyboardButton('ᴜᴘɪ', callback_data='upi_info')
            ], [
                InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ᴘʀᴇᴍɪᴜᴍ ⇋', callback_data='premium_info')
            ]]
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.PREMIUM_TEXT, parse_mode=enums.ParseMode.HTML),
                reply_markup=InlineKeyboardMarkup(btn)
            )
        except Exception:
            logging.exception("Exception in 'buy_info' callback")
        return await query.answer()

    elif query.data == "upi_info":
        try:
            btn = [[
                InlineKeyboardButton('• ꜱᴇɴᴅ  ᴘᴀʏᴍᴇɴᴛ ꜱᴄʀᴇᴇɴꜱʜᴏᴛ •', url=OWNER_LNK),
            ], [
                InlineKeyboardButton('⇋ ʙᴀᴄᴋ ⇋', callback_data='buy_info')
            ]]
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.PREMIUM_UPI_TEXT.format(OWNER_UPI_ID), parse_mode=enums.ParseMode.HTML),
                reply_markup=InlineKeyboardMarkup(btn)
            )
        except Exception:
            logging.exception("Exception in 'upi_info' callback")
        return await query.answer()

    elif query.data == "star_info":
        try:
            btn = [
                InlineKeyboardButton(f"{stars}⭐", callback_data=f"buy_{stars}")
                for stars, days in STAR_PREMIUM_PLANS.items()
            ]
            buttons = [btn[i:i + 2] for i in range(0, len(btn), 2)]
            buttons.append([InlineKeyboardButton("⋞ ʙᴀᴄᴋ", callback_data="buy_info")])
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.PREMIUM_STAR_TEXT, parse_mode=enums.ParseMode.HTML),
                reply_markup=InlineKeyboardMarkup(buttons)
            )
        except Exception:
            logging.exception("Exception in 'star' callback")
        return await query.answer()

    elif query.data.startswith("grp_pm"):
        _, grp_id = query.data.split("#", 1)
        if not await is_check_admin(client, int(grp_id), actor_id):
            return await query.answer(script.NT_ADMIN_ALRT_TXT, show_alert=True)

        btn = await group_setting_buttons(int(grp_id))
        dreamx = await client.get_chat(int(grp_id))
        await query.message.edit(text=f"ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ɢʀᴏᴜᴘ ꜱᴇᴛᴛɪɴɢꜱ ✅\nɢʀᴏᴜᴘ ɴᴀᴍᴇ - '{_esc(dreamx.title)}'</b>⚙", reply_markup=InlineKeyboardMarkup(btn))
        return await query.answer()

    elif query.data.startswith("removegrp"):
        grp_id = int(query.data.split("#", 1)[1])
        if not await is_check_admin(client, grp_id, actor_id):
            return await query.answer(script.NT_ADMIN_ALRT_TXT, show_alert=True)
        await db.remove_group_connection(grp_id, actor_id)
        await query.answer("Group removed from your connections.", show_alert=True)
        connected_groups = await db.get_connected_grps(actor_id)
        if not connected_groups:
            await query.edit_message_text("Nᴏ Cᴏɴɴᴇᴄᴛᴇᴅ Gʀᴏᴜᴘs Fᴏᴜɴᴅ .")
            return
        group_list = []
        for group in connected_groups:
            try:
                Chat = await client.get_chat(group)
                group_list.append([
                    InlineKeyboardButton(
                        text=Chat.title, callback_data=f"grp_pm#{Chat.id}")
                ])
            except Exception as e:
                print(f"Error In PM Settings Button - {e}")
                pass
        await query.edit_message_text(
            "⚠️ ꜱᴇʟᴇᴄᴛ ᴛʜᴇ ɢʀᴏᴜᴘ ᴡʜᴏꜱᴇ ꜱᴇᴛᴛɪɴɢꜱ ʏᴏᴜ ᴡᴀɴᴛ ᴛᴏ ᴄʜᴀɴɢᴇ.\n\n"
            "ɪꜰ ʏᴏᴜʀ ɢʀᴏᴜᴘ ɪꜱ ɴᴏᴛ ꜱʜᴏᴡɪɴɢ ʜᴇʀᴇ,\n"
            "ᴜꜱᴇ /reload ɪɴ ᴛʜᴀᴛ ɢʀᴏᴜᴘ ᴀɴᴅ ɪᴛ ᴡɪʟʟ ᴀᴘᴘᴇᴀʀ ʜᴇʀᴇ.",
            reply_markup=InlineKeyboardMarkup(group_list)
        )
        return

    elif query.data.startswith("setgs"):
        ident, set_type, status, grp_id = query.data.split("#")
        if not await is_check_admin(client, int(grp_id), actor_id):
            return await query.answer(script.NT_ADMIN_ALRT_TXT, show_alert=True)
        if status == "True":
            await save_group_settings(int(grp_id), set_type, False)
            await query.answer("ᴏꜰꜰ ✗")
        else:
            await save_group_settings(int(grp_id), set_type, True)
            await query.answer("ᴏɴ ✓")
        settings = await get_settings(int(grp_id))
        if settings is not None:
            btn = await group_setting_buttons(int(grp_id))
            try:
                await query.message.edit_reply_markup(InlineKeyboardMarkup(btn))
            except MessageNotModified:
                pass
        return

    try:
        await query.answer(MSG_ALRT)
    except Exception:
        pass


def _parse_deep_link_request(raw_text: str) -> dict | None:
    """Parse an exact series episode request embedded in a Get Files deep link."""
    text = re.sub(r"[-_]+", " ", str(raw_text or "")).strip()
    ep_match = re.search(
        r"(?<![A-Z0-9])S\s*0*(\d{1,2})\s*[-._ ]?\s*E(?:P|PISODE)?\s*0*(\d{1,3})\b",
        text, re.IGNORECASE,
    )
    if not ep_match:
        ep_match = re.search(
            r"\bSeason\s*0*(\d{1,2})\s+Episode\s*0*(\d{1,3})\b",
            text, re.IGNORECASE,
        )
    if not ep_match:
        ep_match = re.search(
            r"(?<![A-Z0-9])S\s*0*(\d{1,2})\s+Episode\s*0*(\d{1,3})\b",
            text, re.IGNORECASE,
        )
    if not ep_match:
        return None

    season, episode = int(ep_match.group(1)), int(ep_match.group(2))
    year_match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", text)
    year = year_match.group(1) if year_match else ""
    language = extract_requested_language(text)

    title = text[:ep_match.start()] + " " + text[ep_match.end():]
    title = re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", title)
    if language:
        for language_token in LANGUAGE_ALIASES.get(language, {language}):
            title = re.sub(
                rf"\b{re.escape(language_token)}\b", " ", title,
                flags=re.IGNORECASE,
            )
    title = QUALITY_EXTRACT_RE.sub(" ", title)
    title = re.sub(
        r"\b(?:need|please|send|give|want|movie|series|files?|download|link)\b",
        " ", title, flags=re.IGNORECASE,
    )
    title = re.sub(r"\s+", " ", title).strip(" -_")
    if not title:
        return None
    return {
        "title": title,
        "year": year,
        "season": season,
        "episode": episode,
        "language": language,
    }


async def _run_exact_deep_link_search(
    client, message, raw_text: str, deep_link_quality: str | None = None
) -> bool:
    request = _parse_deep_link_request(raw_text)
    if not request:
        return False

    title = request["title"]
    candidates = await _fetch_candidate_files(
        message.chat.id, title, strict_season=request["season"]
    )
    exact = []
    wanted_title = simplify_search_query(title)
    for file in candidates:
        if extract_season_episode(file) != (request["season"], request["episode"]):
            continue
        info = parse_file_entry(file)
        file_title = simplify_search_query(info.get("title") or "")
        if file_title != wanted_title:
            continue
        file_year = str(info.get("year") or "").strip()
        if request["year"] and file_year and file_year != request["year"]:
            continue
        if request["language"] and not _file_matches_language(file, request["language"]):
            continue
        exact.append(file)

    if deep_link_quality:
        exact = _filter_files_by_quality_and_language(
            exact,
            quality=str(deep_link_quality).lower().strip(),
            lang_code=request["language"],
        )

    if not exact:
        detail = f"{title} ({request['year']})" if request["year"] else title
        await send_no_files_log(client, message, raw_text)
        await message.reply_photo(
            photo=NO_RESULTS_IMAGE,
            caption=(
                f"<blockquote><b>❗ No Exact Episode Found</b>\n\n"
                f"<b>{_esc(detail)}</b>\n"
                f"Season {request['season']} • Episode {request['episode']}\n"
                f"Language: {_esc(request['language'].title() if request['language'] else 'Any')}\n\n"
                f"No matching files are currently available.</blockquote>"
            ),
            reply_markup=await build_no_results_keyboard(raw_text),
            parse_mode=enums.ParseMode.HTML,
        )
        return True

    query = f"{title} S{request['season']:02d}E{request['episode']:02d}"
    if request["language"]:
        query += f" {request['language'].title()}"
    await auto_filter(
        client,
        message,
        skip_picker=True,
        direct_search=query,
        direct_files=sort_episode_files(exact),
        base_pool_files=exact,
        initial_quality=deep_link_quality,
        initial_language=request["language"],
    )
    return True


async def auto_filter(
    client,
    msg,
    spoll=False,
    skip_picker=False,
    direct_search=None,
    direct_files=None,
    base_pool_files=None,
    initial_quality=None,
    deep_link=False,
    deep_link_quality=None,
    deep_link_language=None,
    initial_language=None,
):
    poster_task = None
    request_started = time.perf_counter()
    # Defaults are required for picker callbacks, which enter through the
    # direct_search/direct_files path and skip the normal query parser.
    requested_seasons = []
    requested_season = None
    canonical_search_for_no_results = None
    deep_requested_year = None
    deep_requested_language = None
    try:
        if deep_link and await _run_exact_deep_link_search(
            client, msg, msg.text or "", deep_link_quality=deep_link_quality
        ):
            return
        if not spoll:
            message = msg
            key = f"{message.chat.id}-{message.id}"
            if direct_search is not None and direct_files is not None:
                search = direct_search
                # Picker callbacks bypass the normal text parser. Preserve the
                # selected season so the group Get Files link cannot widen to
                # every season when its series entry has no season field.
                requested_seasons, _ = _extract_multi_season_request(str(search))
                if not requested_seasons:
                    requested_season = extract_requested_season(search)
                # Picker callbacks arrive through this direct-result path. Start
                # poster resolution here too, otherwise selected movie/quality
                # results bypass the Telegram Poster DB entirely.
                poster_task = asyncio.create_task(get_search_poster_url(search))
                logger.warning("Poster lookup started for picker result: query=%r", search)
                settings = await get_settings(message.chat.id) or {}
                page_size = 10 if (ULTRA_FAST_MODE or settings.get("max_btn", True)) else int(MAX_B_TN)
                ordered = sort_episode_files(direct_files)
                total_results = len(ordered)
                if total_results == 0:
                    await send_no_files_log(client, message, direct_search or message.text)
                    return await advantage_spell_chok(client, message)
                files = ordered[:page_size]
                offset = page_size if total_results > page_size else ""
            else:
                if not message.text or message.text.startswith("/"):
                    return
                if re.findall(r"((^\/|^,|^!|^\.|^[\U0001F600-\U000E007F]).*)", message.text):
                    return
                if len(message.text) < 100:
                    message_text = message.text or ""
                    deep_requested_year = (
                        extract_requested_release_year(message_text) if deep_link else None
                    )
                    deep_requested_language = (
                        deep_link_language
                        or (extract_requested_language(message_text) if deep_link else None)
                    )
                    search = message_text.lower()

                    # Interpret common request wording before querying MongoDB.
                    # "web series" describes the content type, not part of the
                    # title; language words are preferences, not title tokens.
                    search = re.sub(
                        r"\b(?:web\s+series|tv\s+series)\b",
                        " ",
                        search,
                        flags=re.IGNORECASE,
                    )

                    find = search.split(" ")
                    search = ""
                    removes = [
                        "upload", "series", "full", "web", "tv",
                        "horror", "thriller", "mystery", "print", "file",
                        "telugu", "tel", "tamil", "tam", "malayalam", "mal",
                        "kannada", "kan", "english", "eng", "hindi", "hin",
                        "punjabi", "pun", "bengali", "ben", "marathi", "mar",
                        "gujarati", "guj", "korean", "kor", "japanese", "jpn",
                    ]
                    for x in find:
                        if x in removes:
                            continue
                        search = search + x + " "
                    search = re.sub(r"\b(pl(i|e)*?(s|z+|ease|se|ese|(e+)s(e)?)|((send|snd|giv(e)?|gib)(\sme)?)|movie(s)?|new|latest|helo|that|find\b|dubbed|link|venum|iruka|pannunga|pannungga|anuppunga|anupunga|anuppungga|anupungga|film|undo|kitti|kitty|tharu|kittumo|kittum|movie|any(one)|with\ssubtitle(s)?)", "", search, flags=re.IGNORECASE)
                    search = re.sub(r"\s+", " ", search).strip()
                    search = search.replace("-", " ")
                    search = search.replace(":", "")

                    # Remove only clearly separated genre/runtime metadata.
                    # Keep the title and year intact for title/year matching.
                    search = strip_search_metadata(search)

                    # Multi-season requests must search by title first, then
                    # filter the complete candidate pool to every requested season.
                    # Example: "Loki Season 1 & 2" must search "Loki", not "Loki & 2".
                    requested_seasons, multi_season_title = _extract_multi_season_request(search)
                    requested_season = None
                    if requested_seasons:
                        search = multi_season_title
                        logger.info(
                            "Explicit multi-season request detected: seasons=%s title_query=%r",
                            requested_seasons, search,
                        )
                    else:
                        # Preserve strict season handling, but disambiguate the
                        # legacy bare-number shorthand against the indexed files.
                        # A sequel such as "Jailer 2" must remain a movie title
                        # when the DB contains an exact non-episodic title match.
                        requested_season = extract_requested_season(search)
                        if requested_season is not None:
                            bare_number_match = re.search(
                                r"\s+(?:0*[1-9]|1[0-9]|20)$", search
                            )
                            explicit_season_marker = re.search(
                                r"(?<![A-Z0-9])(?:S\s*0*(?:1[0-9]|20|[1-9])|Season\s*0*(?:1[0-9]|20|[1-9]))(?![A-Z0-9])",
                                search, re.IGNORECASE,
                            )
                            numbered_movie_candidates = []
                            if bare_number_match and not explicit_season_marker:
                                numbered_title = search
                                base_title = search[:bare_number_match.start()].strip()
                                if base_title:
                                    numbered_movie_candidates = await _fetch_candidate_files(
                                        message.chat.id,
                                        base_title,
                                        strict_season=None,
                                    )
                                    exact_numbered_movie = any(
                                        is_exact_numbered_movie_title(
                                            numbered_title,
                                            parse_file_entry(candidate).get("title"),
                                            _extract_file_season(candidate),
                                        )
                                        for candidate in numbered_movie_candidates
                                    )
                                    if exact_numbered_movie:
                                        requested_season = None
                                        _cache_set(
                                            BASE_SEARCH_POOL_CACHE,
                                            key,
                                            numbered_movie_candidates,
                                        )
                                        logger.info(
                                            "NUMBERED_MOVIE_SEASON_DISAMBIGUATION query=%r base_query=%r candidates=%d action=preserve_movie_title",
                                            numbered_title, base_title,
                                            len(numbered_movie_candidates),
                                        )
                            if requested_season is not None:
                                # Explicit S02/Season 2 markers are removed by
                                # the normal stripper. Keep the historical bare
                                # trailing-number shorthand when no exact movie
                                # title exists in the candidate pool.
                                season_stripped = _strip_season_tokens(search)
                                if season_stripped == search:
                                    season_stripped = re.sub(
                                        r"\s+(?:0*[1-9]|1[0-9]|20)$", "", search,
                                        flags=re.IGNORECASE,
                                    ).strip()
                                search = season_stripped or search
                                logger.info(
                                    "Explicit season request detected: season=%d title_query=%r",
                                    requested_season, search,
                                )

                    try:
                        settings = await get_settings(message.chat.id) or {}
                    except Exception:
                        settings = {}

                    # Verified user-confirmed aliases must win before the
                    # broad filename search. Otherwise a typo such as
                    # "philospher stone" can accidentally match an unrelated
                    # file and prevent the canonical title retry from running.
                    # Fuzzy catalogue corrections remain miss-only below.
                    correction_query = _strip_season_tokens(_strip_quality_tokens(normalize_search_title_query(search)))
                    correction_query = re.sub(
                        r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", correction_query
                    )
                    correction_query = re.sub(r"\s+", " ", correction_query).strip()
                    verified_alias = (
                        resolve_verified_alias(correction_query)
                        if settings.get("spell_check", True) and correction_query
                        else None
                    )
                    if verified_alias:
                        canonical_title = str(verified_alias.get("title") or "").strip()
                        if canonical_title and normalize_title_key(canonical_title) != normalize_title_key(correction_query):
                            quality_tokens = list(dict.fromkeys(
                                match.group(1).lower()
                                for match in QUALITY_EXTRACT_RE.finditer(search)
                            ))
                            requested_episode_for_alias = _requested_episode_from_text(
                                getattr(message, "text", "") or search
                            )
                            search = rebuild_search_query(
                                search,
                                canonical_title,
                                quality_tokens=quality_tokens,
                                episode=requested_episode_for_alias,
                            )
                            logger.info(
                                "SMART_SEARCH_VERIFIED_ALIAS query=%r canonical=%r",
                                correction_query, canonical_title,
                            )
                            await send_search_issue_log(
                                client, message, correction_query,
                                issue_type="SPELLING_CORRECTED",
                                corrected_query=canonical_title,
                            )

                    # Reject impossible far-future release years before the title-only DB
                    # query can return older files with the same words. Keep a small
                    # future window for announced/upcoming releases.
                    requested_year = extract_requested_release_year(search) or deep_requested_year
                    if requested_year and not is_plausible_release_year(requested_year):
                        logger.info(
                            "SMART_SEARCH_YEAR_REJECT query=%r requested_year=%s",
                            search, requested_year,
                        )
                        if poster_task and not poster_task.done():
                            poster_task.cancel()
                        await send_no_files_log(client, message, search)
                        return await advantage_spell_chok(
                            client, message, search_override=search, skip_suggestions=True
                        )

                    # Release years are metadata, not reliable filename tokens.
                    # Many indexed episode files omit the year even though the
                    # poster/title catalogue knows it (for example Dark 2017).
                    # Search the DB by title, but preserve the original query for
                    # build_search_entries() so it can still apply the year check.
                    # Keep the original request intact for logs/posters, but query
                    # MongoDB using title-only text with release/quality/audio/
                    # language/episode metadata removed.
                    db_search = normalize_search_title_query(search)
                    db_search = re.sub(r"\s+", " ", db_search).strip() or search

                    cache_key = f"{key}:{db_search}"
                    # Overlap poster lookup with the MongoDB search.
                    poster_task = asyncio.create_task(get_search_poster_url(search))
                    candidate_started = time.perf_counter()
                    search_issue_context = {}
                    files, offset, total_results = await get_ordered_page_files(
                        message.chat.id,
                        db_search,
                        offset=0,
                        settings=settings,
                        cache_key=cache_key,
                        strict_season=requested_season,
                        issue_context=search_issue_context,
                    )
                    # Keep the complete DB candidate pool for title grouping. The
                    # paginated first page can contain only one franchise entry (e.g.
                    # Jurassic Park 1993) while later pages contain its sequels.
                    candidate_pool = await _fetch_candidate_files(
                        message.chat.id, db_search, key=key,
                        strict_season=requested_season,
                        issue_context=search_issue_context,
                    )
                    fuzzy_title = str(search_issue_context.get("fuzzy_title") or "").strip()
                    if fuzzy_title and normalize_title_key(fuzzy_title) != normalize_title_key(correction_query):
                        await send_search_issue_log(
                            client, message, correction_query,
                            issue_type="FUZZY_MATCH",
                            corrected_query=fuzzy_title,
                        )
                    if requested_year:
                        year_query_title = simplify_search_query(_strip_season_tokens(normalize_search_title_query(db_search)))
                        year_candidate_rows = []
                        year_matches = []
                        year_counts = {}
                        for candidate in candidate_pool:
                            parsed_candidate = parse_file_entry(candidate)
                            parsed_title = simplify_search_query(parsed_candidate.get("title") or "")
                            parsed_year = str(parsed_candidate.get("year") or "")
                            year_counts[parsed_year or "<missing>"] = year_counts.get(parsed_year or "<missing>", 0) + 1
                            is_year_match = matches_requested_title_year(
                                year_query_title,
                                requested_year,
                                parsed_title,
                                parsed_year,
                                # For series episodes, the show title is the
                                # identity; release-year metadata is optional and
                                # must not block a title match.
                                allow_missing_file_year=True,
                                ignore_conflicting_file_year=(
                                    _extract_file_season(candidate) is not None
                                ),
                            )
                            if is_year_match:
                                year_matches.append(candidate)
                            elif len(year_candidate_rows) < 8:
                                raw_name = str(getattr(candidate, "file_name", "") or getattr(candidate, "caption", "") or "")
                                year_candidate_rows.append({
                                    "type": type(candidate).__name__,
                                    "file_name": raw_name[:180],
                                    "parsed_title": parsed_title[:140],
                                    "parsed_year": parsed_year or "<missing>",
                                })
                        candidate_pool = year_matches
                        if not candidate_pool:
                            logger.info(
                                "SMART_SEARCH_YEAR_DIAGNOSTIC query=%r requested_year=%s normalized_query=%r candidate_count=%d parsed_year_counts=%r rejected_samples=%r",
                                search, requested_year, year_query_title,
                                sum(year_counts.values()), year_counts, year_candidate_rows,
                            )
                            logger.info(
                                "SMART_SEARCH_YEAR_NO_MATCH query=%r requested_year=%s",
                                search, requested_year,
                            )
                            # A metadata or fuzzy-title query can retrieve real
                            # candidates whose parsed titles differ slightly.
                            # Treat this as a miss and continue into the existing
                            # year-aware catalogue correction path below.
                            files, offset, total_results = [], "", 0
                            logger.info(
                                "SMART_SEARCH_YEAR_CORRECTION_FALLBACK query=%r year=%s",
                                year_query_title, requested_year,
                            )
                        else:
                            files, offset, total_results = _paginate_files(candidate_pool, 0, settings)
                    if requested_seasons:
                        season_files = [
                            candidate for candidate in candidate_pool
                            if any(_file_matches_season(candidate, season) for season in requested_seasons)
                        ]
                        base_pool_files = season_files
                        _cache_set(BASE_SEARCH_POOL_CACHE, key, season_files)
                        files, offset, total_results = _paginate_files(season_files, 0, settings)
                        candidate_pool = season_files
                        logger.info(
                            "MULTI_SEASON_FILTER query=%r seasons=%s candidates=%d matched=%d",
                            search, requested_seasons, len(candidate_pool), total_results,
                        )
                    else:
                        base_pool_files = candidate_pool
                        _cache_set(BASE_SEARCH_POOL_CACHE, key, candidate_pool)

                    if deep_link and (deep_requested_language or deep_link_quality):
                        deep_pool = list(candidate_pool or [])
                        if deep_requested_language:
                            deep_pool = [
                                candidate for candidate in deep_pool
                                if _file_matches_language(candidate, deep_requested_language)
                            ]
                        base_pool_files = deep_pool
                        _cache_set(BASE_SEARCH_POOL_CACHE, key, deep_pool)
                        current_state = _get_active_filter_state(key)
                        current_state["language"] = deep_requested_language
                        current_state["quality"] = (
                            str(deep_link_quality).lower().strip()
                            if deep_link_quality else None
                        )
                        current_state["locked_quality"] = current_state["quality"]
                        current_state["season"] = requested_season
                        _set_active_filter_state(key, current_state)
                        visible_pool = _filter_files_by_quality_and_language(
                            deep_pool,
                            quality=deep_link_quality,
                            lang_code=deep_requested_language,
                        )
                        files, offset, total_results = _paginate_files(
                            visible_pool, 0, settings
                        )
                        if deep_link_quality:
                            initial_quality = deep_link_quality
                        logger.info(
                            "GETFILE_FILTER query=%r year=%r language=%r quality=%r candidates=%d matched=%d",
                            search, deep_requested_year, deep_requested_language,
                            deep_link_quality, len(deep_pool), total_results,
                        )

                    logger.info("SEARCH_TIMING stage=candidate_complete query=%r ms=%.1f files=%d total=%d", search, (time.perf_counter() - candidate_started) * 1000, len(files or []), total_results)

                    if not files:
                        if deep_link:
                            if poster_task and not poster_task.done():
                                poster_task.cancel()
                            await send_no_files_log(client, message, search or message.text)
                            return await advantage_spell_chok(
                                client, message, search_override=search, skip_suggestions=True
                            )
                        # Only after the normal indexed search misses, resolve the
                        # title against verified aliases and the bounded poster catalogue.
                        # This keeps the existing fast path and all file filters intact.
                        correction_query = _strip_season_tokens(_strip_quality_tokens(normalize_search_title_query(search)))
                        correction_query = re.sub(
                            r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", correction_query
                        )
                        correction_query = re.sub(r"\s+", " ", correction_query).strip()
                        correction = None
                        if settings.get("spell_check", True) and correction_query:
                            correction_lookup_query = (
                                f"{correction_query} {requested_year}"
                                if requested_year else correction_query
                            )
                            correction = await resolve_title_correction(correction_lookup_query)

                        if correction:
                            corrected_title = str(correction.get("title") or "").strip()
                            if corrected_title:
                                quality_tokens = list(dict.fromkeys(
                                    match.group(1).lower()
                                    for match in QUALITY_EXTRACT_RE.finditer(search)
                                ))
                                requested_episode_for_correction = _requested_episode_from_text(
                                    getattr(message, "text", "") or search
                                )
                                corrected_search = rebuild_search_query(
                                    search,
                                    corrected_title,
                                    quality_tokens=quality_tokens,
                                    episode=requested_episode_for_correction,
                                )
                                canonical_search_for_no_results = corrected_search

                                if normalize_title_key(corrected_title) != normalize_title_key(correction_query):
                                    logger.info(
                                        "SMART_SEARCH_CORRECTION query=%r canonical=%r source=%s score=%s",
                                        correction_query, corrected_title,
                                        correction.get("source"), correction.get("score"),
                                    )
                                    # The pool cache is message-scoped. Clear the
                                    # failed query's pool before retrying the canonical title.
                                    BASE_SEARCH_POOL_CACHE.pop(key, None)
                                    corrected_db_search = (
                                        normalize_search_title_query(corrected_search)
                                        or corrected_search
                                    )
                                    corrected_pool = await _fetch_candidate_files(
                                        message.chat.id,
                                        corrected_db_search,
                                        key=key,
                                        strict_season=requested_season,
                                    )
                                    if requested_year:
                                        corrected_year_title = simplify_search_query(
                                            _strip_season_tokens(normalize_search_title_query(corrected_search))
                                        )
                                        corrected_pool = [
                                            candidate for candidate in corrected_pool
                                            if matches_requested_title_year(
                                                corrected_year_title,
                                                requested_year,
                                                simplify_search_query(
                                                    parse_file_entry(candidate).get("title") or ""
                                                ),
                                                str(parse_file_entry(candidate).get("year") or ""),
                                                allow_missing_file_year=True,
                                                ignore_conflicting_file_year=(
                                                    _extract_file_season(candidate) is not None
                                                ),
                                            )
                                        ]
                                    if requested_seasons:
                                        corrected_pool = [
                                            candidate for candidate in corrected_pool
                                            if any(
                                                _file_matches_season(candidate, season)
                                                for season in requested_seasons
                                            )
                                        ]
                                    base_pool_files = list(corrected_pool)
                                    _cache_set(BASE_SEARCH_POOL_CACHE, key, corrected_pool)
                                    files, offset, total_results = _paginate_files(
                                        corrected_pool, 0, settings
                                    )

                                    if files:
                                        search = corrected_search
                                        db_search = corrected_db_search
                                        cache_key = f"{key}:{db_search}"
                                        if poster_task and not poster_task.done():
                                            poster_task.cancel()
                                        poster_task = asyncio.create_task(
                                            get_search_poster_url(search)
                                        )
                                        logger.info(
                                            "SMART_SEARCH_CORRECTION_RESULT query=%r canonical=%r files=%d total=%d",
                                            correction_query, corrected_title,
                                            len(files), total_results,
                                        )
                                        await send_search_issue_log(
                                            client, message, correction_query,
                                            issue_type="SPELLING_CORRECTED",
                                            corrected_query=corrected_title,
                                        )

                        if not files:
                            if poster_task and not poster_task.done():
                                poster_task.cancel()
                            await send_no_files_log(
                                client, message, search or message.text
                            )
                            # A known title that is not uploaded should go straight
                            # to the normal no-results/Notify Me flow, not unrelated
                            # external title suggestions.
                            if canonical_search_for_no_results:
                                return await advantage_spell_chok(
                                    client,
                                    message,
                                    search_override=canonical_search_for_no_results,
                                    skip_suggestions=True,
                                )
                            if settings.get("spell_check", True):
                                corrected = await ai_spell_check(chat_id=message.chat.id, wrong_name=search)
                                if corrected and simplify_search_query(corrected) != simplify_search_query(search):
                                    token = uuid.uuid4().hex[:12]
                                    SPELL_SUGGESTIONS[token] = {
                                        "corrected": corrected,
                                        "original": search,
                                        "user_id": message.from_user.id if message.from_user else 0,
                                        "created_at": datetime.now(timezone.utc),
                                    }
                                    while len(SPELL_SUGGESTIONS) > 200:
                                        SPELL_SUGGESTIONS.pop(next(iter(SPELL_SUGGESTIONS)))
                                    suggestion_markup = InlineKeyboardMarkup([
                                        [InlineKeyboardButton(
                                            f"✅ Search {corrected[:40]}",
                                            callback_data=f"spellfix#{token}",
                                        )],
                                        [InlineKeyboardButton(
                                            "🔎 Search Original Text",
                                            callback_data=f"spellorig#{token}",
                                        )],
                                    ])
                                    await send_search_issue_log(
                                        client, message, search,
                                        issue_type="SPELLING_SUGGESTION",
                                        corrected_query=corrected,
                                    )
                                    suggestion = await message.reply_text(
                                        f"🔎 <b>Did you mean:</b> <code>{_esc(corrected)}</code>?",
                                        reply_markup=suggestion_markup,
                                        parse_mode=enums.ParseMode.HTML,
                                    )
                                    asyncio.create_task(_delete_pair(suggestion, message, 90))
                                    return
                            return await advantage_spell_chok(client, message)

                    if not skip_picker and not deep_link_quality and not requested_seasons:
                        picker_started = time.perf_counter()
                        shown_picker = await maybe_show_simplified_picker(client, message, search, files)
                        logger.info("SEARCH_TIMING stage=picker query=%r ms=%.1f shown=%s", search, (time.perf_counter() - picker_started) * 1000, shown_picker)
                        if shown_picker:
                            if poster_task and not poster_task.done():
                                poster_task.cancel()
                            return
                else:
                    return
        else:
            message = msg.message.reply_to_message
            key = f"{message.chat.id}-{message.id}"
            search, files, offset, total_results = spoll
            # IMDb/spell-correction selections also use this result path.
            poster_task = asyncio.create_task(get_search_poster_url(search))
            logger.warning("Poster lookup started for spoll result: query=%r", search)
            settings = await get_settings(message.chat.id) or {}
            files = sort_episode_files(files)
            try:
                await msg.message.delete()
            except Exception:
                pass

        # ACTIVE FILTER PLUGIN: group searches must show only the Get Files
        # deep-link card. bot.py skips pmfilter.py and loads Premium.py instead.
        chat_type = getattr(getattr(message, "chat", None), "type", None)
        if chat_type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
            # A quality/season picker callback supplies direct_files already
            # filtered exactly like the private picker. Prefer it over the
            # broader base pool; use the base pool only for an initial group search.
            source_files = list(direct_files or base_pool_files or files or [])
            original_query = str(getattr(message, "text", "") or "")
            requested_group_language = extract_requested_language(original_query)
            if requested_group_language:
                source_files = [
                    candidate for candidate in source_files
                    if _file_matches_language(candidate, requested_group_language)
                ]
                if not source_files:
                    if poster_task and not poster_task.done():
                        poster_task.cancel()
                    await send_no_files_log(client, message, search or original_query)
                    no_result_message = await message.reply_photo(
                        photo=NO_RESULTS_IMAGE,
                        caption=NO_RESULTS_TEXT,
                        reply_markup=await build_no_results_keyboard(search or original_query),
                        parse_mode=enums.ParseMode.HTML,
                    )
                    asyncio.create_task(_delete_pair(no_result_message, message, 60))
                    logger.info(
                        "GROUP_LANGUAGE_REJECT query=%r language=%r candidates=0",
                        original_query, requested_group_language,
                    )
                    return
            # Enforce an explicitly requested episode before title grouping.
            # The previous code only checked that the episode existed, then kept
            # every other season/episode candidate in the group result pool.
            requested_episode = _requested_episode_from_text(getattr(message, "text", "") or "")
            if requested_episode:
                requested_ep_season, requested_ep_number = requested_episode
                source_files = [
                    f for f in source_files
                    if _file_has_requested_episode(f, requested_ep_season, requested_ep_number)
                ]
                if not source_files:
                    if poster_task and not poster_task.done():
                        poster_task.cancel()
                    await send_no_files_log(client, message, search or message.text)
                    no_result_message = await message.reply_photo(
                        photo=NO_RESULTS_IMAGE,
                        caption=NO_RESULTS_TEXT,
                        reply_markup=await build_no_results_keyboard(search or message.text),
                        parse_mode=enums.ParseMode.HTML,
                    )
                    asyncio.create_task(_delete_pair(no_result_message, message, 60))
                    logger.info(
                        "Group episode request rejected: query=%r requested=S%02dE%02d candidates=0",
                        message.text, requested_ep_season, requested_ep_number,
                    )
                    return

            # Build title entries only from the narrowed episode pool.
            group_search = _strip_season_tokens(normalize_search_title_query(search)) or search
            group_entries = build_search_entries(group_search, source_files, limit=15)
            # Never fall back to the first broad MongoDB result.
            if not group_entries:
                if poster_task and not poster_task.done():
                    poster_task.cancel()
                await send_no_files_log(client, message, search or message.text)
                no_result_message = await message.reply_photo(
                    photo=NO_RESULTS_IMAGE,
                    caption=NO_RESULTS_TEXT,
                    reply_markup=await build_no_results_keyboard(search or message.text),
                    parse_mode=enums.ParseMode.HTML,
                )
                asyncio.create_task(_delete_pair(no_result_message, message, 60))
                logger.info(
                    "Group search rejected broad candidate fallback and showed standard no-results card: query=%r candidates=%d",
                    search, len(source_files),
                )
                return
            best_entry = group_entries[0]
            title = best_entry.get("title") or best_entry.get("label") or search
            year = str(best_entry.get("year") or "")
            season_number = best_entry.get("season")
            is_series = best_entry.get("type") == "series" or season_number is not None
            season_label = f"S{int(season_number):02d}" if season_number is not None else "S01"
            # The deep link must identify the selected catalogue entry, not
            # message.text (which is still the user's broad query, e.g. "Deadpool").
            # Rebuild the payload from the chosen title/year, then carry forward
            # only meaningful request constraints such as season, episode, language
            # and the quality selected in the group callback.
            payload_parts = [str(title).strip()]
            if year:
                payload_parts.append(year)

            requested_episode = _requested_episode_from_text(
                getattr(message, "text", "") or ""
            )
            if requested_episode:
                ep_season, ep_number = requested_episode
                payload_parts.append(f"S{ep_season:02d}E{ep_number:02d}")
            elif requested_seasons:
                season_text = " & ".join(str(s) for s in requested_seasons)
                payload_parts.append(f"Seasons {season_text}")
            elif season_number is not None:
                payload_parts.append(f"S{int(season_number):02d}")
            elif requested_season is not None:
                payload_parts.append(f"S{int(requested_season):02d}")

            language_tokens = re.findall(
                r"(?i)\b(?:telugu|tel|tamil|tam|malayalam|mal|kannada|kan|english|eng|hindi|hin|punjabi|pun|bengali|ben|marathi|mar|gujarati|guj|korean|kor|japanese|jpn)\b",
                original_query,
            )
            payload_parts.extend(token.lower() for token in language_tokens)

            selected_quality_match = QUALITY_EXTRACT_RE.search(str(search or ""))
            if not selected_quality_match:
                selected_quality_match = QUALITY_EXTRACT_RE.search(original_query)
            selected_quality = selected_quality_match.group(1).lower() if selected_quality_match else ""
            if selected_quality:
                payload_parts.append(selected_quality)

            payload_source = " ".join(part for part in payload_parts if part)
            payload_query = re.sub(r"[^A-Za-z0-9_-]+", "-", payload_source)
            payload_query = re.sub(r"-{2,}", "-", payload_query).strip("-_")[:50]
            if not payload_query:
                payload_query = "search"
            logger.info(
                "GROUP_GETFILE_DEEP_LINK selected_title=%r year=%r season=%r quality=%r language=%r source_files=%d payload=%r original_query=%r",
                title, year, season_number, selected_quality or None,
                requested_group_language, len(source_files), payload_query, original_query,
            )
            bot_username = str(temp.U_NAME or "").strip().lstrip("@")
            get_files_url = f"https://t.me/{bot_username}?start=getfile-{payload_query}"
            qualities = [
                quality for quality in (_extract_quality_from_file(f) for f in source_files)
                if quality
            ]
            poster_caption = build_autopost_caption(
                is_series=is_series,
                title=title,
                year=year,
                season=season_label,
                qualities=qualities,
            )
            await send_result_message(
                message,
                str(title),
                poster_caption,
                build_autopost_markup(get_files_url),
                poster_task=poster_task,
            )
            return

        _cache_set(FRESH, key, search)
        _store_temp_files(key, files)
        req_user_id = message.from_user.id if message.from_user else 0
        if req_user_id:
            temp.SHORT[req_user_id] = message.chat.id

        if base_pool_files:
            _cache_set(BASE_SEARCH_POOL_CACHE, key, list(base_pool_files))
        elif direct_files:
            _cache_set(BASE_SEARCH_POOL_CACHE, key, list(direct_files))

        detected_season = None
        # Keep combined multi-season results unscoped for quality/language filters
        # and pagination; the full filtered pool already contains only requested seasons.
        if not locals().get("requested_seasons"):
            for f in (base_pool_files or direct_files or files or []):
                s_val = _extract_file_season(f)
                if s_val is not None:
                    detected_season = s_val
                    break

        q_init = str(initial_quality or deep_link_quality or "").lower().strip()
        language_state = deep_requested_language if deep_link else initial_language
        _set_active_filter_state(key, {
            "quality": q_init or None,
            "language": language_state,
            "locked_quality": q_init or None,
            "season": detected_season,
        })
        await _save_page_session(
            key, search, _get_active_filter_state(key)
        )

        btn = build_result_buttons(
            page_files=files,
            key=key,
            offset=0,
            next_offset=offset,
            total=total_results,
            req=req_user_id,
            settings=settings,
        )

        cap = build_result_caption(
            query=search,
            first_name=message.from_user.first_name if message.from_user else "Member",
            count=total_results,
            files=files,
            chat_id=message.chat.id,
            button_mode=bool(settings.get('button', True)),
            start_index=1,
        )
        if req_user_id:
            temp.IMDB_CAP[req_user_id] = cap

        markup = InlineKeyboardMarkup(btn)
        sent = None
        try:
            sent = await send_result_message(message, search, cap, markup, poster_task=poster_task)
            logger.info("SEARCH_TIMING stage=request_complete query=%r total_ms=%.1f results=%d", search, (time.perf_counter() - request_started) * 1000, total_results)
        except Exception as e:
            logger.exception("Failed to send result: %s", e)
            return

        if settings.get('auto_delete', True):
            asyncio.create_task(_delete_pair(sent, message, _resolve_delete_seconds()))
        return

    except Exception as e:
        logger.exception(e)
        return


async def ai_spell_check(chat_id, wrong_name):
    """Fast, database-local typo suggestion. Never calls external IMDb APIs."""
    query = str(wrong_name or "").strip()
    if not query:
        return None

    year_match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", query)
    query_year = year_match.group(1) if year_match else ""
    title_query = re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", query) if query_year else query
    title_query = _strip_season_tokens(_strip_quality_tokens(title_query))
    normalized_query = simplify_search_query(title_query)
    query_words = [w for w in normalized_query.split() if len(w) >= 3]
    if not query_words:
        return None

    # Probe only a few short prefixes against MongoDB, capped per probe.
    # This avoids a full collection scan and keeps typo checks bounded.
    probes = []
    for word in sorted(query_words, key=len, reverse=True)[:4]:
        prefix = re.escape(word[:3] if len(word) >= 5 else word[:2])
        probes.append(re.compile(rf"(?<![a-z0-9]){prefix}[a-z]{{1,14}}(?![a-z0-9])", re.IGNORECASE))

    async def fetch_candidates(model):
        async def one(regex):
            query_filter = {"$or": [{"file_name": regex}, {"caption": regex}]}
            try:
                return await model.find(query_filter).sort("$natural", -1).limit(80).to_list(length=80)
            except Exception as exc:
                logger.debug("Typo candidate probe failed: %s", exc)
                return []
        batches = await asyncio.gather(*(one(rx) for rx in probes))
        merged, seen = [], set()
        for batch in batches:
            for item in batch:
                ident = getattr(item, "file_id", None) or getattr(item, "file_name", None)
                if ident in seen:
                    continue
                seen.add(ident)
                merged.append(item)
        return merged

    tasks = [fetch_candidates(Media)]
    if globals().get("MULTIPLE_DB", False):
        tasks.append(fetch_candidates(Media2))
    try:
        batches = await asyncio.wait_for(asyncio.gather(*tasks), timeout=0.9)
    except Exception as exc:
        logger.warning("Fast typo lookup failed for %r: %s", query, exc)
        return None

    candidates = []
    seen_titles = set()
    for batch in batches:
        for file in batch:
            info = parse_file_entry(file)
            title = str(info.get("title") or "").strip()
            if not title:
                continue
            file_year = str(info.get("year") or "").strip()
            if query_year and file_year and file_year != query_year:
                continue
            candidate_norm = simplify_search_query(title)
            if not candidate_norm or candidate_norm == normalized_query:
                continue
            # Compare whole title and individual words so one typo in a
            # multi-word title doesn't require a perfect match in every token.
            whole_score = difflib.SequenceMatcher(None, normalized_query, candidate_norm).ratio()
            q_tokens = normalized_query.split()
            c_tokens = candidate_norm.split()
            token_scores = [
                max((difflib.SequenceMatcher(None, q, t).ratio() for t in c_tokens), default=0)
                for q in q_tokens
            ]
            token_score = sum(token_scores) / max(1, len(token_scores))
            score = max(whole_score, token_score * 0.96)
            threshold = 0.80 if len(q_tokens) == 1 else 0.70
            if score < threshold:
                continue
            if len(q_tokens) > 1 and sum(s >= 0.70 for s in token_scores) < len(q_tokens):
                continue
            key = (candidate_norm, file_year)
            if key in seen_titles:
                continue
            seen_titles.add(key)
            corrected = title + (f" {file_year}" if file_year else "")
            candidates.append((score, corrected, candidate_norm))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    best_score, best_title, _ = candidates[0]
    if len(candidates) > 1 and best_score - candidates[1][0] < 0.035:
        return None
    logger.info("Local typo suggestion: query=%r suggestion=%r confidence=%.3f", query, best_title, best_score)
    return best_title


@Client.on_callback_query(filters.regex(r"^(spellfix|spellorig)#[a-f0-9]{12}$"), group=-1000)
async def spelling_suggestion_callback(client, query):
    action, token = query.data.split("#", 1)
    payload = SPELL_SUGGESTIONS.get(token)
    if not payload:
        return await query.answer("This suggestion has expired. Please search again.", show_alert=True)
    user_id = int(payload.get("user_id") or 0)
    if user_id and query.from_user and query.from_user.id != user_id:
        return await query.answer("This spelling suggestion belongs to another user.", show_alert=True)

    original_message = getattr(query.message, "reply_to_message", None)
    if original_message is None:
        return await query.answer("Original search message is unavailable. Please search again.", show_alert=True)

    search_text = payload["corrected"] if action == "spellfix" else payload["original"]
    if action == "spellorig":
        await query.answer("Keeping your original search.")
        try:
            await query.message.delete()
        except Exception:
            pass
        return await auto_filter(client, original_message, direct_search=search_text, direct_files=[], base_pool_files=[])

    await query.answer("Searching the corrected title…")
    try:
        settings = await get_settings(original_message.chat.id) or {}
        files, _, _ = await get_ordered_page_files(
            original_message.chat.id,
            search_text,
            offset=0,
            settings=settings,
            cache_key=None,
        )
        if not files:
            try:
                await query.message.edit_text("❗ No files found for the suggested title. Please try another spelling.")
            except Exception:
                pass
            SPELL_SUGGESTIONS.pop(token, None)
            return
        try:
            await query.message.delete()
        except Exception:
            pass
        SPELL_SUGGESTIONS.pop(token, None)
        # Re-enter the same title/season/quality picker flow as a normally
        # typed corrected title. Directly passing files bypassed that picker.
        if await maybe_show_simplified_picker(client, original_message, search_text, files):
            return
        return await auto_filter(
            client,
            original_message,
            direct_search=search_text,
            direct_files=files,
            base_pool_files=files,
        )
    except Exception as exc:
        logger.exception("Spelling suggestion search failed: %s", exc)
        return await query.answer("Search failed. Please try again.", show_alert=True)

async def advantage_spell_chok(
    client, message, search_override=None, skip_suggestions=False
):
    search = str(search_override or message.text or "")
    if skip_suggestions:
        no_result = await message.reply_photo(
            photo=NO_RESULTS_IMAGE,
            caption=NO_RESULTS_TEXT,
            reply_markup=await build_no_results_keyboard(search),
            parse_mode=enums.ParseMode.HTML,
        )
        asyncio.create_task(_delete_pair(no_result, message, 60))
        return
    try:
        movies = await get_poster(search, bulk=True)
    except Exception:
        k = await message.reply_photo(
            photo=NO_RESULTS_IMAGE,
            caption=NO_RESULTS_TEXT,
            reply_markup=await build_no_results_keyboard(search),
            parse_mode=enums.ParseMode.HTML,
        )
        asyncio.create_task(_delete_pair(k, message, 60))
        return
    if not movies:
        k = await message.reply_photo(
            photo=NO_RESULTS_IMAGE,
            caption=NO_RESULTS_TEXT,
            reply_markup=await build_no_results_keyboard(search),
            parse_mode=enums.ParseMode.HTML,
        )
        asyncio.create_task(_delete_pair(k, message, 60))
        return
    user = message.from_user.id if message.from_user else 0
    mention = message.from_user.mention if message.from_user else "Member"
    buttons = [
        [InlineKeyboardButton(text=movie.get('title'), callback_data=f"spol#{movie.movieID}#{user}")
         ] for movie in movies]

    buttons.append([InlineKeyboardButton(
        text="🚫 ᴄʟᴏsᴇ 🚫", callback_data='close_data')])
    d = await message.reply_text(text=script.CUDNT_FND.format(mention), reply_markup=InlineKeyboardMarkup(buttons))
    asyncio.create_task(_delete_pair(d, message, 60))