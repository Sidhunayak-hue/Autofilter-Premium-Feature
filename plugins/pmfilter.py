import aiohttp
from database.poster_db import find_poster_record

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
from database.search_query_utils import (
    extract_requested_season,
    extract_requested_release_year,
    extract_requested_language,
    matches_requested_title_year,
)
from database.series_quality_utils import select_episode_quality_fallback
import asyncio
import difflib
import html
import re
import math
import random
import uuid
import pytz
from datetime import datetime, timedelta, timezone

lock = asyncio.Lock()

logger = logging.getLogger(__name__)
logger.setLevel(logging.WARNING)


TIMEZONE = "Asia/Kolkata"
BUTTONS = {}
FRESH = {}
SIMPLIFIED_SEARCH_CACHE = {}
POSTER_CACHE = {}
ACTIVE_RESULT_FILTERS = {}
BASE_SEARCH_POOL_CACHE = {}

MAX_CACHE_ENTRIES = 500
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
    "tamil": {"tamil", "tam", "ta"},
    "tam": {"tamil", "tam", "ta"},
    "ta": {"tamil", "tam", "ta"},
    "english": {"english", "eng", "en"},
    "eng": {"english", "eng", "en"},
    "en": {"english", "eng", "en"},
    "hindi": {"hindi", "hin", "hi"},
    "hin": {"hindi", "hin", "hi"},
    "hi": {"hindi", "hin", "hi"},
    "telugu": {"telugu", "tel", "te"},
    "tel": {"telugu", "tel", "te"},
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
    "ofcl", "official", "full", "movie", "movies", "series", "season", "ep", "episode"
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
    """Persist pagination lookup data so valid Next/Back buttons survive cache loss."""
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
    """Restore a pagination session when its in-memory cache entry is missing."""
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
    """Recover a result query from cache, MongoDB, or the visible result caption."""
    search = BUTTONS.get(key) or FRESH.get(key)
    if search:
        return str(search).strip()

    search = await _load_page_session(key)
    if search:
        return str(search).strip()

    # Older result messages may predate persistent sessions. Their own caption
    # still contains the exact Target File label, so rebuild the session from it.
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
        # Preserve line boundaries while extracting the title. Collapsing
        # whitespace first would make the caption parser consume the footer too.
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
                logger.info("Recovered pagination search from result message: key=%s query=%s", key, recovered)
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
    entry_title = simplify_search_query(entry.get("title") or "")
    file_title = simplify_search_query(info.get("title") or "")
    if entry_title and file_title != entry_title:
        return False

    entry_year = str(entry.get("year") or "").strip()
    file_year = str(info.get("year") or "").strip()
    if entry_year and file_year and entry_year != file_year:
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
    """Prefer the newest Telegram poster upload, then fall back to TMDB."""
    title = _clean_poster_title(query_text)
    if not title:
        return None

    cache_key = title.casefold()

    # Always query MongoDB first so a newly uploaded replacement is not hidden
    # by an older cached TMDB result.
    try:
        poster_record = await find_poster_record(title)
        if poster_record:
            result = {
                "source": "telegram",
                "file_id": poster_record.get("file_id"),
                "media_type": poster_record.get("media_type", "photo"),
            }
            _cache_set(POSTER_CACHE, cache_key, result)
            return result
    except Exception as e:
        logger.warning("Telegram poster DB lookup failed for '%s': %s", title, e)

    cached = POSTER_CACHE.get(cache_key)
    if cached:
        return cached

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



async def send_result_message(message, query_text: str, caption: str, reply_markup):
    poster = await get_search_poster_url(query_text)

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
                return await method(
                    **media_kwargs,
                    caption=caption,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML,
                )
            poster_url = poster.get("url") if isinstance(poster, dict) else poster
            if poster_url:
                return await message.reply_photo(
                    photo=poster_url,
                    caption=caption,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML,
                )
        except Exception as e:
            logger.warning(
                "reply_photo failed for '%s', falling back to text: %s",
                query_text,
                e
            )

    return await message.reply_text(
        text=caption,
        reply_markup=reply_markup,
        parse_mode=enums.ParseMode.HTML,
    )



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
    clean_title = _esc((title or "Unknown").strip())
    raw_langs = languages.split(",") if isinstance(languages, str) else list(languages or [])
    clean_langs = ", ".join(_esc(x.strip()) for x in raw_langs if x and x.strip()) or "N/A"
    filtered_qualities = _esc(format_autopost_qualities(qualities))

    if is_series:
        clean_season = _esc((season or "S01").strip())
        return SERIES_AUTOPOST_TEXT.format(
            title=clean_title,
            season=clean_season,
            languages=clean_langs,
            qualities=filtered_qualities,
        )

    clean_year = _esc((year or "").strip())
    return MOVIE_AUTOPOST_TEXT.format(
        title=clean_title,
        year=clean_year,
        languages=clean_langs,
        qualities=filtered_qualities,
    )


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
    text = re.sub(r"[._\-:/\\()\[\]{}]+", " ", text)
    tokens = [t for t in text.split() if t and t not in SEARCH_NOISE_TOKENS]
    return re.sub(r"\s+", " ", " ".join(tokens)).strip()



def _extract_multi_season_request(value: str) -> tuple[list[int], str]:
    """Extract explicit multi-season requests and return the clean title."""
    text = str(value or "")
    patterns = (
        re.compile(
            r"\bseasons?\s*0*(\d{1,2})"
            r"(?P<tail>(?:(?:\s*(?:,|&|\+|and|or)\s*|\s+)(?:seasons?\s*)?0*\d{1,2})+)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?<![A-Z0-9])S\s*0*(\d{1,2})"
            r"(?P<tail>(?:(?:\s*(?:,|&|\+|and|or)\s*|\s+)(?:S\s*)?0*\d{1,2})+)",
            re.IGNORECASE,
        ),
    )
    for pattern in patterns:
        match = pattern.search(text)
        if not match:
            continue
        numbers = [int(n) for n in re.findall(r"\d{1,2}", match.group(0))]
        seasons = sorted({n for n in numbers if 1 <= n <= 20})
        if len(seasons) < 2:
            continue
        title = re.sub(r"\s+", " ", text[:match.start()] + " " + text[match.end():]).strip(" ,&+.-_")
        if title:
            return seasons, title
    return [], text


def normalize_user_search_query(raw_text: str) -> str:
    """Reduce a natural-language request to its searchable title.

    Release years, content-type labels and language preferences are metadata,
    not mandatory filename words. Keep season/episode markers intact so the
    existing season-picker and strict-season flows continue to work.
    """
    text = str(raw_text or "").strip()
    text = re.sub(r"\bweb\s*series\b|\bwebseries\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", text)
    return simplify_search_query(text)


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

    # Prefer the caption when it carries the actual episode/title metadata
    # but the Telegram file_name is generic (for example video_123.mkv).
    episode_marker = re.compile(
        r"(?<![A-Z0-9])S\s*0*\d{1,2}\s*[-._ ]?\s*E(?:P|PISODE)?\s*\d{1,3}\b|"
        r"\bSeason\s*0*\d{1,2}\b",
        re.IGNORECASE,
    )
    name_has_episode = bool(episode_marker.search(clean_name))
    caption_has_episode = bool(episode_marker.search(clean_caption))
    raw = (
        clean_caption
        if caption_has_episode and not name_has_episode
        else (clean_name or clean_caption)
    )

    # Use both sources for season detection even when one supplies the title.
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

    # If Telegram's filename ends with a truncated final title token, recover
    # the complete token from the indexed caption. This also applies to series
    # episodes; season detection must not disable title completion.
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




def collect_entry_qualities(entry: dict) -> list[str]:
    entry_files = entry.get("files") or []
    # When the real candidate files are present, derive the picker strictly
    # from those files so stale/persisted quality labels can never be shown.
    qualities = set() if entry_files else set(entry.get("qualities") or ())
    for f in entry_files:
        q = _extract_quality_from_file(f)
        if q:
            qualities.add(q)
    return sorted(
        qualities,
        key=lambda q: QUALITY_ORDER.index(q) if q in QUALITY_ORDER else 99,
        reverse=True,
    )



def build_search_entries(query: str, files: list, limit: int = 15) -> list[dict]:
    # A year may be included in a deep-link/search query (e.g. "Parampara 2021"),
    # but the parsed file title intentionally excludes the release year. Keep the
    # year as a separate constraint and compare the remaining title text.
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

    for f in files:
        info = parse_file_entry(f)
        # When the requester supplied a year, prefer files for that year.
        # Unknown file years remain eligible rather than being discarded.
        file_year = str(info.get("year") or "").strip()
        if query_year and file_year and file_year != query_year:
            continue
        title = info["title"]
        if not title:
            continue

        norm_title = simplify_search_query(title)
        if not norm_title:
            continue

        title_tokens = set(norm_title.split())

        if len(q_tokens) > 1:
            phrase_match = bool(
                re.search(
                    rf"(?<![a-z0-9]){re.escape(q)}(?![a-z0-9])",
                    norm_title,
                    re.IGNORECASE,
                )
            )

            if not phrase_match:
                continue

            has_token = True

        else:
            query_token = next(iter(q_tokens))

            if len(query_token) <= 2:
                has_token = query_token in title_tokens
            else:
                has_token = (
                    query_token in title_tokens
                    or any(t.startswith(query_token) for t in title_tokens)
                )

        ratio = difflib.SequenceMatcher(None, q, norm_title).ratio()

        if len(q) <= 2:
            if not has_token:
                continue
        elif not has_token and ratio < 0.55:
            continue

        # Keep the remaining original build_search_entries()
        # grouping, scoring and return logic below this point.


        exact_match = int(
            norm_title == q or norm_title.startswith(q + " ")
        )
        token_overlap = len(q_tokens & title_tokens)
        score = exact_match * 100 + token_overlap * 20 + ratio * 10


        canon_title = re.sub(r"\s+", " ", norm_title).strip()
        if info["season"] is not None:
            key = ("series", canon_title, info["season"])
            year_part = f" {info['year']}" if info["year"] else ""
            label = f"{title}{year_part} Season {info['season']}"
            search_query = f"{title} S{info['season']:02d}"
        else:
            year_part = f" {info['year']}" if info["year"] else ""
            key = ("movie", canon_title, info["year"])
            label = f"{title}{year_part}".strip()
            search_query = label


        if key not in buckets:
            buckets[key] = {
                "type": "series" if info["season"] is not None else "movie",
                "title": title,
                "season": info["season"],
                "year": info["year"],
                "label": label,
                "search_query": search_query,
                "qualities": set(),
                "files": [],
                "score": score,
            }
        elif score > buckets[key]["score"]:
            buckets[key]["score"] = score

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

    if entry.get("files"):
        pool_files = list(entry["files"])
    else:
        raw_pool = await _fetch_candidate_files(
            target_chat_id,
            search_base,
            key=target_key,
            strict_season=strict_season,
        )
        pool_files = [f for f in raw_pool if _file_matches_entry(f, entry)] or raw_pool

    # Route quality-picker selections through the same per-episode fallback
    # used by filter callbacks. Exact-filtering here would discard every
    # alternate-quality episode before auto_filter can build the final list.
    matched_files = (
        _filter_files_by_quality_and_language(pool_files, quality=selected_qual)
        if selected_qual
        else pool_files
    )
    logger.info(
        "PICK_QUALITY_FALLBACK title=%r season=%s selected=%s candidates=%d results=%d",
        search_base, strict_season, selected_qual or "all",
        len(pool_files), len(matched_files),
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
    # auto_filter has already fetched the full candidate pool (up to 500 files)
    # and cached it under the message key. Reuse it instead of querying MongoDB
    # a second time for the same search.
    message_key = _message_cache_key(message)
    cached_pool = BASE_SEARCH_POOL_CACHE.get(message_key) if message_key else None

    if cached_pool is not None:
        pool = cached_pool
    else:
        try:
            all_files, _, _ = await get_search_results(
                message.chat.id,
                query_text,
                offset=0,
                max_results=500,
                filter=True,
            )
            pool = all_files or files
        except Exception:
            pool = files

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
    # A single movie result opens directly and never needs a persisted picker.
    # Series quality pickers and multi-result pickers still retain DB fallback.
    if len(entries) > 1 or entries[0].get("type") == "series":
        await _save_picker_to_db(
            token, query_text, entries, message.chat.id if message.chat else None
        )

    if entries:
        # Auto-open a clear best match instead of showing the intermediate
        # "Multiple results" picker. Keep the picker when the top candidates
        # are genuinely ambiguous (similar scores).
        best_entry = entries[0]
        query_tokens = set(simplify_search_query(query_text).split())
        best_title_tokens = set(simplify_search_query(best_entry.get("title") or "").split())
        best_score = float(best_entry.get("score", 0) or 0)
        second_score = float(entries[1].get("score", 0) or 0) if len(entries) > 1 else 0.0
        query_covered = bool(query_tokens) and query_tokens.issubset(best_title_tokens)
        score_lead = best_score - second_score
        clear_best_match = query_covered and (len(entries) == 1 or score_lead >= 8.0)

    # In groups, keep the chat clean: show a poster card with a deep link
    # that opens the existing private /start getfile flow for this search.
    chat_type = getattr(getattr(message, "chat", None), "type", None)
    if chat_type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        # Never publish a group result unless the requested title is actually
        # represented in the parsed file title. This prevents subtitle matches
        # (for example "Red Signal") from being mistaken for a series named
        # "Signal".
        if not (query_covered and clear_best_match):
            return False

        best_entry = entries[0]
        title = best_entry.get("title") or best_entry.get("label") or query_text
        is_series = best_entry.get("type") == "series"
        # The private Get Files flow must receive the series title without a season suffix,
        # so it can present the available seasons instead of jumping straight into one season.
        year_suffix = f" {best_entry.get('year')}" if best_entry.get("year") else ""
        file_query = f"{title}{year_suffix}"
        # Store the complete matched title server-side. Telegram start payloads
        # are limited to 64 bytes, so never truncate or slugify movie titles.
        payload_token = uuid.uuid4().hex[:12]
        try:
            if getattr(db, "db", None) is not None:
                await db.db["group_getfile_links"].replace_one(
                    {"_id": payload_token},
                    {
                        "_id": payload_token,
                        "query": file_query,
                        "created_at": datetime.now(timezone.utc),
                    },
                    upsert=True,
                )
        except Exception:
            logger.exception("Failed to persist Get Files deep-link query")
            return False
        get_files_url = f"https://t.me/{temp.U_NAME}?start=getfile-{payload_token}"
        poster_caption = build_autopost_caption(
            is_series=is_series,
            title=title,
            year=str(best_entry.get("year") or ""),
            season=(
                f"S{int(best_entry.get('season')):02d}"
                if best_entry.get("season") is not None else "S01"
            ),
        )
        await send_result_message(
            message, str(title), poster_caption, build_autopost_markup(get_files_url)
        )
        return True

    # Only open directly when exactly one distinct title exists.
    # Multiple movies/years must always be shown for user selection.
    if len(entries) == 1:
        best_entry = entries[0]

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
    try:
        from plugins.notify_me import is_notify_enabled, create_notify_button
        if await is_notify_enabled():
            notify_btn = await create_notify_button(query_text)
            if notify_btn:
                buttons.append([notify_btn])
    except Exception as exc:
        logger.warning("Could not build Notify Me button: %s", exc)
    return InlineKeyboardMarkup(buttons)


async def send_no_files_log(client, message, query_text: str):
    log_chat = globals().get("LOG_CHANNEL") or globals().get("BIN_CHANNEL")
    if not log_chat:
        return
    try:
        user_id = message.from_user.id if message.from_user else 0
        user_name = message.from_user.first_name if message.from_user else "Unknown"
        safe_query = (query_text or message.text or "").strip()
        text = (
            f"#No Files Found for this request,\n\n"
            f"id : {user_id}\n"
            f"Name : {user_name}\n\n"
            f"Message : <code>{html.escape(safe_query)}</code>\n\n"
            f"ignore if spelling is wrong"
        )
        await client.send_message(
            chat_id=int(log_chat),
            text=text,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        logger.exception("Failed to send no-files log: %s", e)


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
) -> list:
    # Search results are intentionally capped for speed, but a series season
    # can contain more than that cap or be split across multiple DB collections.
    # Keep the cached/indexed hits and merge them with the full filename/caption
    # fallback so quality selection never silently drops the remaining files.
    pool_files = list(BASE_SEARCH_POOL_CACHE.get(key) or []) if key else []

    if not pool_files:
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
                base_no_season = _strip_season_tokens(_strip_quality_tokens(q_clean))
                if base_no_season and base_no_season not in queries_to_try:
                    queries_to_try.append(base_no_season)
                if base_no_season:
                    s_alt = f"{base_no_season} S{int(strict_season):02d}"
                    if s_alt not in queries_to_try:
                        queries_to_try.append(s_alt)

        for q in queries_to_try:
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
            except Exception as e:
                logger.warning("Picker indexed search failed for '%s': %s", q, e)
                all_files = []

            if all_files:
                pool_files.extend(list(all_files))
                # The broad title fallback below fills gaps in this capped pool.
                break

    # Always run the broad fallback, even when indexed search returned files.
    # Previously it ran only on an empty result, which hid files beyond the
    # first indexed batch and files missed by tokenized search.
    base_title = _strip_season_tokens(_strip_quality_tokens(search_query or ""))
    if base_title:
        try:
            fallback_files, _ = await get_bad_files(base_title)
            pool_files.extend(list(fallback_files or []))
        except Exception as e:
            logger.warning("Picker broad fallback failed for '%s': %s", base_title, e)

    # Deduplicate across indexed and fallback results, then enforce season.
    unique_files = []
    seen_file_ids = set()
    for file in pool_files:
        file_id = getattr(file, "file_id", None)
        if file_id:
            dedupe_key = str(file_id)
        else:
            dedupe_key = (
                getattr(file, "file_name", None),
                getattr(file, "caption", None),
                _file_size_bytes(file),
            )
        if dedupe_key in seen_file_ids:
            continue
        seen_file_ids.add(dedupe_key)
        unique_files.append(file)

    if strict_season is not None:
        unique_files = [
            f for f in unique_files
            if _file_matches_season(f, strict_season)
        ]

    if key and unique_files:
        _cache_set(BASE_SEARCH_POOL_CACHE, key, unique_files)

    logger.info(
        "Picker candidate pool complete: query='%s' season=%s files=%s indexed_or_cached=%s",
        search_query, strict_season, len(unique_files), len(pool_files)
    )
    return unique_files


async def get_ordered_page_files(
    chat_id,
    search,
    offset: int,
    settings: dict,
    cache_key: str | None = None,
    *,
    strict_season: int | None = None,
):
    key = cache_key.rsplit(":", 1)[0] if (cache_key and ":" in cache_key) else cache_key
    all_files = await _fetch_candidate_files(chat_id, search, key=key, strict_season=strict_season)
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

    # Apply language first so fallback can never introduce another audio track.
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

    # Movies and non-episodic files retain exact quality matching. For series,
    # keep the requested quality per episode and fill only gaps with the best
    # available lower quality. The episode key includes season number.
    if has_episode_metadata:
        return select_episode_quality_fallback(
            episode_entries,
            selected_quality=q_norm,
            quality_order=QUALITY_ORDER,
        )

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
    await _save_page_session(key, search, _get_active_filter_state(key))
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
                    disable_web_page_preview=True,
                    parse_mode=enums.ParseMode.HTML,
                )
        else:
            await query.message.edit_text(
                text=cap,
                reply_markup=InlineKeyboardMarkup(btn),
                disable_web_page_preview=True,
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

    # Picker documents persisted in MongoDB intentionally omit Telegram file
    # objects. Rebuild the real file pool before showing quality choices; otherwise
    # stale quality labels can be displayed with no files behind them.
    if not entry.get("files"):
        source_message = (
            (cached.get("orig_message") if isinstance(cached, dict) else None)
            or query.message.reply_to_message
        )
        chat_id = (
            source_message.chat.id
            if source_message is not None and getattr(source_message, "chat", None)
            else query.message.chat.id
        )
        source_key = _message_cache_key(source_message) if source_message is not None else None
        search_base = (
            entry.get("search_query")
            or (
                f"{entry.get('title')} S{int(entry.get('season')):02d}"
                if entry.get("season") is not None and entry.get("title")
                else entry.get("label") or entry.get("title") or cached.get("query_text", "")
            )
        )
        try:
            raw_pool = await _fetch_candidate_files(
                chat_id,
                search_base,
                key=source_key,
                strict_season=entry.get("season"),
            )
            scoped = [
                f for f in raw_pool
                if _file_matches_entry(f, entry)
            ]
            entry["files"] = scoped or raw_pool
            entry["qualities"] = {
                q for q in (_extract_quality_from_file(f) for f in entry["files"]) if q
            }
            _cache_set(SIMPLIFIED_SEARCH_CACHE, token, cached)
            logger.warning(
                "Series picker hydrated: title=%s season=%s files=%s qualities=%s",
                entry.get("title"), entry.get("season"), len(entry["files"]),
                sorted(entry["qualities"]),
            )
        except Exception:
            logger.exception(
                "Failed to hydrate series picker: title=%s season=%s",
                entry.get("title"), entry.get("season"),
            )
            entry["files"] = []
            entry["qualities"] = set()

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

    # Refresh the candidate pool at quality-selection time. Picker entries
    # may hold only the first indexed batch, so trusting entry["files"] here
    # can omit episodes even when the database contains them.
    raw_pool = await _fetch_candidate_files(
        target_chat_id,
        search_base,
        key=target_key,
        strict_season=strict_season,
    )
    if entry:
        combined_pool = list(entry.get("files") or []) + list(raw_pool or [])
        pool_files = [
            f for f in combined_pool if _file_matches_entry(f, entry)
        ]
        if not pool_files:
            pool_files = raw_pool or list(entry.get("files") or [])
    else:
        pool_files = raw_pool

    matched_files = (
        _filter_files_by_quality_and_language(pool_files, quality=selected_qual)
        if selected_qual else pool_files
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
        await mdb.update_top_messages(message.from_user.id, message.text)
    if message.chat.id != SUPPORT_CHAT_ID:
        settings = await get_settings(message.chat.id)
        try:
            if settings.get('auto_ffilter'):
                if re.search(r'https?://\S+|www\.\S+|t\.me/\S+', message.text):
                    if message.from_user and await is_check_admin(client, message.chat.id, message.from_user.id):
                        return
                    return await message.delete()
                await auto_filter(client, message)
        except KeyError:
            pass
    else:
        search = message.text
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
            await mdb.update_top_messages(user_id, content)
        pm_search = await db.pm_search_status(bot_id)
        if pm_search:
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


@Client.on_callback_query(filters.regex(r"^next"))
async def next_page(bot, query):
    logger.warning(
        "NEXT_PAGE callback received: data=%s chat_id=%s message_id=%s",
        query.data, query.message.chat.id, query.message.id,
    )
    ident, req, key, offset = query.data.split("_", 3)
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
            "Pagination session unavailable: key=%s chat_id=%s message_id=%s callback=%s",
            key, query.message.chat.id, query.message.id, query.data,
        )
        await query.answer(script.OLD_ALRT_TXT.format(first_name), show_alert=True)
        return

    settings = await get_settings(query.message.chat.id) or {}
    state = _get_active_filter_state(key)
    # Refresh persisted filter state after restoring the search session.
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

    # Keep the Send All Files delivery pool in sync with the active picker.
    # The /start=allfiles handler reads temp.GETALL, not the visible page.
    delivery_state = _get_active_filter_state(key)
    delivery_pool = await _fetch_candidate_files(
        chat_id,
        clean_base,
        key=key,
        strict_season=delivery_state.get("season"),
    )
    delivery_pool = _filter_files_by_quality_and_language(
        delivery_pool,
        quality=delivery_state.get("quality") or delivery_state.get("locked_quality"),
        lang_code=delivery_state.get("language"),
    )
    _store_temp_files(key, delivery_pool)

    # Keep bulk delivery aligned with the selected language and quality.
    delivery_state = _get_active_filter_state(key)
    delivery_pool = await _fetch_candidate_files(
        chat_id,
        clean_base,
        key=key,
        strict_season=delivery_state.get("season"),
    )
    delivery_pool = _filter_files_by_quality_and_language(
        delivery_pool,
        quality=delivery_state.get("quality") or delivery_state.get("locked_quality"),
        lang_code=delivery_state.get("language"),
    )
    _store_temp_files(key, delivery_pool)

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

    # Keep bulk delivery aligned with the selected language and quality.
    delivery_state = _get_active_filter_state(key)
    delivery_pool = await _fetch_candidate_files(
        chat_id,
        clean_base,
        key=key,
        strict_season=delivery_state.get("season"),
    )
    delivery_pool = _filter_files_by_quality_and_language(
        delivery_pool,
        quality=delivery_state.get("quality") or delivery_state.get("locked_quality"),
        lang_code=delivery_state.get("language"),
    )
    _store_temp_files(key, delivery_pool)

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

    # Update the bulk-send pool to the chosen season and any locked quality.
    delivery_state = _get_active_filter_state(key)
    delivery_pool = await _fetch_candidate_files(
        chat_id,
        _strip_quality_tokens(base_search) or base_search,
        key=key,
        strict_season=delivery_state.get("season"),
    )
    delivery_pool = _filter_files_by_quality_and_language(
        delivery_pool,
        quality=delivery_state.get("quality") or delivery_state.get("locked_quality"),
        lang_code=delivery_state.get("language"),
    )
    _store_temp_files(key, delivery_pool)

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
            ident, kk, file_id = query.data.split("#", 2)
            btn = []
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
            await query.answer(url=f"https://t.me/{temp.U_NAME}?start={kk}_{file_id}")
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
                disable_web_page_preview=True,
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
                disable_web_page_preview=True,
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
                disable_web_page_preview=True,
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
    """Parse an exact series request embedded in a Get Files deep link."""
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

    language = None
    for canonical in ("telugu", "tamil", "hindi", "english", "malayalam", "kannada",
                      "bengali", "marathi", "punjabi", "gujarati", "korean", "japanese"):
        if re.search(rf"\b{canonical}\b", text, re.IGNORECASE):
            language = canonical
            break

    title = text[:ep_match.start()] + " " + text[ep_match.end():]
    title = re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", title)
    if language:
        title = re.sub(rf"\b{re.escape(language)}\b", " ", title, flags=re.IGNORECASE)
    title = QUALITY_EXTRACT_RE.sub(" ", title)
    title = re.sub(r"\b(?:need|please|send|give|want|movie|series|files?|download|link)\b", " ", title, flags=re.IGNORECASE)
    title = re.sub(r"\s+", " ", title).strip(" -_")
    if not title:
        return None
    return {"title": title, "year": year, "season": season, "episode": episode, "language": language}


async def _run_exact_deep_link_search(client, message, raw_text: str) -> bool:
    request = _parse_deep_link_request(raw_text)
    if not request:
        return False

    title = request["title"]
    candidates = await _fetch_candidate_files(
        message.chat.id, title, strict_season=request["season"]
    )
    exact = []
    for file in candidates:
        if extract_season_episode(file) != (request["season"], request["episode"]):
            continue
        info = parse_file_entry(file)
        file_title = simplify_search_query(info.get("title") or "")
        wanted_title = simplify_search_query(title)
        if file_title != wanted_title:
            continue
        file_year = str(info.get("year") or "").strip()
        if request["year"] and file_year and file_year != request["year"]:
            continue
        if request["language"] and not _file_matches_language(file, request["language"]):
            continue
        exact.append(file)

    if not exact:
        detail = f"{title} ({request['year']})" if request["year"] else title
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
        client, message, skip_picker=True, direct_search=query,
        direct_files=sort_episode_files(exact), base_pool_files=exact,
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
):
    try:
        if deep_link and await _run_exact_deep_link_search(client, msg, msg.text or ""):
            return
        if not spoll:
            message = msg
            key = f"{message.chat.id}-{message.id}"
            if direct_search is not None and direct_files is not None:
                search = direct_search
                settings = await get_settings(message.chat.id) or {}
                page_size = 10 if (ULTRA_FAST_MODE or settings.get("max_btn", True)) else int(MAX_B_TN)
                ordered = sort_episode_files(direct_files)
                total_results = len(ordered)
                if total_results == 0:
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
                    # Get Files deep links encode selected movie metadata in the
                    # original payload. Capture it before normalization removes
                    # release years and language words from the title query.
                    deep_requested_year = (
                        extract_requested_release_year(message_text) if deep_link else None
                    )
                    deep_requested_language = (
                        extract_requested_language(message_text) if deep_link else None
                    )
                    search = message_text.lower()

                    find = search.split(" ")
                    search = ""
                    removes = ["in", "upload", "series", "full",
                               "horror", "thriller", "mystery", "print", "file"]
                    for x in find:
                        if x in removes:
                            continue
                        search = search + x + " "
                    search = re.sub(r"\b(pl(i|e)*?(s|z+|ease|se|ese|(e+)s(e)?)|((send|snd|giv(e)?|gib)(\sme)?)|movie(s)?|latest|bro|bruh|broh|helo|that|find|dubbed|link|venum|iruka|pannunga|pannungga|anuppunga|anupunga|anuppungga|anupungga|film|undo|kitti|kitty|tharu|kittumo|kittum|movie|any(one)|with\ssubtitle(s)?)", "", search, flags=re.IGNORECASE)
                    search = re.sub(r"\s+", " ", search).strip()
                    search = search.replace("-", " ")
                    search = search.replace(":", "")

                    # Treat year, language and content-type words as optional
                    # metadata rather than mandatory filename search terms.
                    # Keep season/episode markers for the existing picker flow.
                    # Parse season numbers before normalization: season is a
                    # search-noise token, and Get Files URLs flatten "&" into spaces.
                    requested_seasons, multi_season_title = _extract_multi_season_request(search)
                    if requested_seasons:
                        search = normalize_user_search_query(multi_season_title)
                        logger.info(
                            "Get Files multi-season request: seasons=%s title_query=%r",
                            requested_seasons, search,
                        )
                    else:
                        search = normalize_user_search_query(search)
                    if not search:
                        return

                    try:
                        settings = await get_settings(message.chat.id) or {}
                    except Exception:
                        settings = {}

                    cache_key = f"{key}:{search}"

                    if deep_link_quality:
                        # The Get Files deep link carries the selected quality.
                        # Restore season + quality BEFORE fetching the filtered pool;
                        # otherwise the first filtered fetch runs with an empty state
                        # and can mix seasons or lose the selected filter on pagination.
                        selected_deep_quality = str(deep_link_quality).lower().strip()
                        # Search normalization strips S04, so parse the original
                        # /start payload before building the filtered candidate pool.
                        # Otherwise the selected quality is applied with season=None.
                        deep_season = (
                            extract_requested_season(message.text or "")
                            if not requested_seasons else None
                        )
                        if deep_season is None and not requested_seasons:
                            deep_season = extract_requested_season(search)
                        _set_active_filter_state(key, {
                            "quality": selected_deep_quality,
                            "language": None,
                            "locked_quality": selected_deep_quality,
                            "season": deep_season,
                        })

                        # Prime the full candidate cache, then apply strict season
                        # and exact quality filtering before the first page is built.
                        await get_ordered_page_files(
                            message.chat.id, search, offset=0, settings=settings,
                            cache_key=cache_key, strict_season=deep_season,
                        )
                        if requested_seasons:
                            candidate_pool = await _fetch_candidate_files(message.chat.id, search, key=key)
                            season_files = [
                                candidate for candidate in candidate_pool
                                if any(_file_matches_season(candidate, season) for season in requested_seasons)
                            ]
                            base_pool_files = season_files
                            _cache_set(BASE_SEARCH_POOL_CACHE, key, season_files)
                            logger.info(
                                "GETFILE_MULTI_SEASON_FILTER query=%r seasons=%s candidates=%d matched=%d",
                                search, requested_seasons, len(candidate_pool), len(season_files),
                            )
                        files, offset, total_results = await get_combined_filtered_page_files(
                            message.chat.id, search, quality=selected_deep_quality,
                            lang_code=None, offset=0, settings=settings, key=key,
                        )
                        logger.warning(
                            "GETFILE quality result: chat=%s query=%r season=%s quality=%s matched=%s",
                            message.chat.id, search, deep_season,
                            selected_deep_quality, total_results,
                        )
                        initial_quality = selected_deep_quality
                    else:
                        files, offset, total_results = await get_ordered_page_files(
                            message.chat.id, search, offset=0, settings=settings,
                            cache_key=cache_key,
                        )
                        if requested_seasons:
                            candidate_pool = await _fetch_candidate_files(message.chat.id, search, key=key)
                            season_files = [
                                candidate for candidate in candidate_pool
                                if any(_file_matches_season(candidate, season) for season in requested_seasons)
                            ]
                            base_pool_files = season_files
                            _cache_set(BASE_SEARCH_POOL_CACHE, key, season_files)
                            files, offset, total_results = _paginate_files(season_files, 0, settings)
                            logger.info(
                                "MULTI_SEASON_FILTER query=%r seasons=%s candidates=%d matched=%d",
                                search, requested_seasons, len(candidate_pool), total_results,
                            )

                    if deep_link and (deep_requested_year or deep_requested_language):
                        # The title query is intentionally normalized for MongoDB,
                        # but the selected year/language must still constrain the
                        # complete candidate pool before pagination and callbacks.
                        deep_pool = await _fetch_candidate_files(
                            message.chat.id, search, key=key
                        )
                        deep_candidate_count = len(deep_pool)
                        if deep_requested_year:
                            wanted_title = simplify_search_query(
                                _strip_season_tokens(_strip_quality_tokens(search))
                            )
                            year_matched_pool = []
                            for candidate in deep_pool:
                                info = parse_file_entry(candidate)
                                if matches_requested_title_year(
                                    wanted_title,
                                    deep_requested_year,
                                    simplify_search_query(info.get("title") or ""),
                                    str(info.get("year") or "").strip(),
                                ):
                                    year_matched_pool.append(candidate)
                            deep_pool = year_matched_pool
                        if deep_requested_language:
                            deep_pool = [
                                candidate for candidate in deep_pool
                                if _file_matches_language(candidate, deep_requested_language)
                            ]

                        _cache_set(BASE_SEARCH_POOL_CACHE, key, deep_pool)
                        base_pool_files = deep_pool
                        current_state = _get_active_filter_state(key)
                        current_state["language"] = deep_requested_language
                        if deep_link_quality:
                            current_state["quality"] = str(deep_link_quality).lower().strip()
                            current_state["locked_quality"] = current_state["quality"]
                        _set_active_filter_state(key, current_state)

                        visible_pool = _filter_files_by_quality_and_language(
                            deep_pool,
                            quality=deep_link_quality,
                            lang_code=deep_requested_language,
                        )
                        files, offset, total_results = _paginate_files(
                            visible_pool, 0, settings
                        )
                        logger.info(
                            "GETFILE_METADATA_FILTER title_query=%r year=%r language=%r candidates=%d matched=%d quality=%r",
                            search, deep_requested_year, deep_requested_language,
                            deep_candidate_count,
                            total_results, deep_link_quality,
                        )

                    if not files:
                        await send_no_files_log(client, message, search or message.text)
                        # A deep link is already an explicit title/year/language
                        # selection; never broaden it through typo suggestions.
                        if not deep_link and settings.get("spell_check", True):
                            is_misspelled = await ai_spell_check(chat_id=message.chat.id, wrong_name=search)
                            if is_misspelled and is_misspelled.lower() != (message.text or "").lower():
                                message.text = is_misspelled
                                return await auto_filter(client, message)
                        return await advantage_spell_chok(client, message)

                    if not skip_picker and not deep_link_quality and not requested_seasons:
                        shown_picker = await maybe_show_simplified_picker(client, message, search, files)
                        if shown_picker:
                            return
                else:
                    return
        else:
            message = msg.message.reply_to_message
            key = f"{message.chat.id}-{message.id}"
            search, files, offset, total_results = spoll
            settings = await get_settings(message.chat.id) or {}
            files = sort_episode_files(files)
            try:
                await msg.message.delete()
            except Exception:
                pass

        # Final group-only guard: intercept every result path (including callbacks/
        # direct-search paths) before the normal file list and filter keyboard render.
        chat_type = getattr(getattr(message, "chat", None), "type", None)
        chat_type_value = str(getattr(chat_type, "value", chat_type)).lower()
        if chat_type_value in {"group", "supergroup", "chattype.group", "chattype.supergroup"}:
            group_source_files = base_pool_files or files
            group_entries = build_search_entries(search, group_source_files, limit=15)
            query_tokens = set(simplify_search_query(search).split())
            best_entry = group_entries[0] if group_entries else None
            best_title_tokens = (
                set(simplify_search_query(best_entry.get("title") or "").split())
                if best_entry else set()
            )

            # A broad database hit is not enough to publish a result. Require
            # every meaningful query token to occur in the parsed title.
            if not best_entry or not query_tokens or not query_tokens.issubset(best_title_tokens):
                await message.reply_photo(
                    photo=NO_RESULTS_IMAGE,
                    caption=NO_RESULTS_TEXT,
                    reply_markup=await build_no_results_keyboard(search),
                    parse_mode=enums.ParseMode.HTML,
                )
                return

            title = best_entry.get("title") or best_entry.get("label") or search
            year = str(best_entry.get("year") or "")
            season_number = best_entry.get("season")
            is_series = best_entry.get("type") == "series" or season_number is not None
            season_label = f"S{int(season_number):02d}" if season_number is not None else "S01"
            payload_source = str(message.text or search).strip()
            payload_slug = re.sub(r"[^A-Za-z0-9]+", "-", payload_source).strip("-")
            payload_query = payload_slug[:50].rstrip("-") + (f"-q{str(initial_quality).lower().strip()}" if initial_quality else "")
            get_files_url = f"https://t.me/{temp.U_NAME}?start=getfile-{payload_query}"
            source_files = base_pool_files or files
            qualities = [_extract_quality_from_file(f) for f in source_files]
            poster_caption = build_autopost_caption(
                is_series=is_series, title=title, year=year,
                season=season_label, qualities=[q for q in qualities if q],
            )
            await send_result_message(
                message, str(title), poster_caption, build_autopost_markup(get_files_url)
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
        if not locals().get("requested_seasons"):
            for f in (base_pool_files or direct_files or files or []):
                s_val = _extract_file_season(f)
                if s_val is not None:
                    detected_season = s_val
                    break

        if initial_quality:
            q_init = str(initial_quality).lower().strip()
            _set_active_filter_state(key, {
                "quality": q_init,
                "language": None,
                "locked_quality": q_init,
                "season": detected_season,
            })
        else:
            _set_active_filter_state(key, {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": detected_season,
            })

        await _save_page_session(key, search, _get_active_filter_state(key))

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
            sent = await send_result_message(message, search, cap, markup)
        except Exception as e:
            logger.exception("Failed to send result: %s", e)
            return

        # Get Files deep links are launched from a /start message. Bind their
        # pagination session to the actual result message so callbacks always
        # reference the message the user is interacting with.
        if deep_link and sent is not None and getattr(sent, "id", None):
            result_key = f"{message.chat.id}-{sent.id}"
            result_state = dict(_get_active_filter_state(key) or {})
            _cache_set(FRESH, result_key, search)
            _cache_set(BUTTONS, result_key, search)
            _store_temp_files(result_key, files)
            if base_pool_files:
                _cache_set(BASE_SEARCH_POOL_CACHE, result_key, list(base_pool_files))
            elif direct_files:
                _cache_set(BASE_SEARCH_POOL_CACHE, result_key, list(direct_files))
            _set_active_filter_state(result_key, result_state)
            await _save_page_session(result_key, search, result_state)

            result_buttons = build_result_buttons(
                page_files=files,
                key=result_key,
                offset=0,
                next_offset=offset,
                total=total_results,
                req=req_user_id,
                settings=settings,
            )
            try:
                await sent.edit_reply_markup(
                    reply_markup=InlineKeyboardMarkup(result_buttons)
                )
                logger.warning(
                    "GETFILE pagination session rebound: old_key=%s result_key=%s result_message_id=%s",
                    key, result_key, sent.id,
                )
            except Exception:
                logger.exception(
                    "Failed to bind Get Files pagination buttons to result message: key=%s",
                    result_key,
                )

        if settings.get('auto_delete', True):
            asyncio.create_task(_delete_pair(sent, message, _resolve_delete_seconds()))
        return

    except Exception as e:
        logger.exception(e)
        return


async def ai_spell_check(chat_id, wrong_name):
    if not wrong_name:
        return None

    def _search_sync(name):
        search_results = imdb.search_movie(name)
        return [movie['title'] for movie in search_results if movie.get('title')]

    try:
        movie_list = await asyncio.wait_for(
            asyncio.to_thread(_search_sync, wrong_name),
            timeout=5.0,
        )
    except Exception as e:
        logger.warning("Spell check IMDb lookup failed/timed out for '%s': %s", wrong_name, e)
        return None

    if not movie_list:
        return None
    for _ in range(5):
        closest_match = process.extractOne(wrong_name, movie_list)
        if not closest_match or closest_match[1] <= 80:
            return None
        movie = closest_match[0]
        files, _, _ = await get_search_results(chat_id=chat_id, query=movie)
        if files:
            return movie
        movie_list.remove(movie)
    return None


async def advantage_spell_chok(client, message):
    search = message.text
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