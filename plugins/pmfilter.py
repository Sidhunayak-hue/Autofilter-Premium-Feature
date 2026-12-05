from utils import (
    get_size, is_subscribed, is_req_subscribed, group_setting_buttons,
    get_poster, get_posterx, get_result_poster, temp, get_settings,
    save_group_settings, get_cap, imdb, is_check_admin,
    extract_request_content, log_error, clean_filename,
    generate_season_variations, clean_search_text,
)
import tracemalloc
from fuzzywuzzy import process
from dreamxbotz.util.file_properties import get_name, get_hash
from urllib.parse import quote_plus
import logging
from database.ia_filterdb import Media, Media2, get_file_details, get_search_results, get_bad_files
from database.config_db import mdb
from database.picker_cache import SIMPLIFIED_SEARCH_CACHE
from pyrogram.errors import FloodWait, UserIsBlocked, MessageNotModified, PeerIdInvalid, ChatAdminRequired, UserNotParticipant
from pyrogram import Client, filters, enums
from pyrogram.enums import ButtonStyle
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, InputMediaPhoto, WebAppInfo
from info import *
from Script import script
from pyrogram.errors.exceptions.bad_request_400 import MediaEmpty, PhotoInvalidDimensions, WebpageMediaEmpty
from database.refer import referdb
from database.users_chats_db import db
import asyncio
import difflib
import re
import math
import random
import pytz
from datetime import datetime, timedelta

lock = asyncio.Lock()

logger = logging.getLogger(__name__)
logger.setLevel(logging.WARNING)

tracemalloc.start()


TIMEZONE = "Asia/Kolkata"
BUTTON = {}
BUTTONS = {}
FRESH = {}
BUTTONS0 = {}
BUTTONS1 = {}
BUTTONS2 = {}
SPELL_CHECK = {}
POSTER_CACHE = {}
ORDERED_CACHE = {}

MAX_CACHE_ENTRIES = 500
DEFAULT_DELETE_SECONDS = int(globals().get("DELETE_TIME", 90) or 90)

EPISODE_PATTERN = re.compile(
    r"(?:S(\d{1,3})\s*[-._ ]?\s*E(\d{1,3})|Season\s*(\d{1,3}).*?Ep(?:isode)?\s*(\d{1,3})|\bEp(?:isode)?\s*(\d{1,3})\b|\bE(\d{1,3})\b)",
    re.IGNORECASE,
)

QUALITY_ORDER = ["360p", "480p", "540p", "720p", "1080p", "1440p", "2160p", "4k"]
QUALITY_EXTRACT_RE = re.compile(r"\b(360p|480p|540p|720p|1080p|1440p|2160p|4k)\b", re.IGNORECASE)
SEASON_EXTRACT_RE = re.compile(
    r"(?:\bS0*(\d{1,2})\s*[-._ ]*(?:Ep(?:isode)?|E)\s*\d{1,3}\b|\bSeason\s*0*(\d{1,2})\b|\bS0*(\d{1,2})\b)",
    re.IGNORECASE,
)
EPISODE_TAG_STRIP_RE = re.compile(
    r"(?:\bS\d{1,2}\s*[-._ ]*(?:Ep(?:isode)?|E)\s*\d{1,3}\b|\b(?:Ep(?:isode)?|E)\s*\d{1,3}\b)",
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
    "hin", "hindi", "tam", "tamil", "kan", "kannada", "tel", "telugu",
    "mal", "malayalam", "eng", "english", "pun", "punjabi", "ben", "bengali",
    "mar", "marathi", "guj", "gujarati", "kor", "korean", "jpn", "japanese",
    "nf", "netflix", "sonyliv", "amzn", "prime", "hotstar", "zee5", "jio", "aha",
    "ofcl", "official", "full", "movie", "movies", "series", "season", "ep", "episode"
}

ALLOWED_AUTOPOST_QUALITIES = ("480p", "720p", "1080p")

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


def _cache_set(cache: dict, key, value):
    if key not in cache and len(cache) >= MAX_CACHE_ENTRIES:
        oldest_key = next(iter(cache))
        cache.pop(oldest_key, None)
    cache[key] = value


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
        r"(?:\bseason\s*\d+\b|\bs\d{1,2}\b)",
        " ",
        text or "",
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip()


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


def extract_season_episode(file) -> tuple[int, int] | None:
    text = f"{getattr(file, 'file_name', '') or ''} {getattr(file, 'caption', '') or ''}"
    match = EPISODE_PATTERN.search(text)
    if not match:
        return None
    if match.group(1) and match.group(2):
        return (int(match.group(1)), int(match.group(2)))
    if match.group(3) and match.group(4):
        return (int(match.group(3)), int(match.group(4)))
    if match.group(5):
        return (1, int(match.group(5)))
    if match.group(6):
        return (1, int(match.group(6)))
    return None


def _extract_file_season(file) -> int | None:
    se = extract_season_episode(file)
    if se is not None:
        return se[0]
    text = f"{getattr(file, 'file_name', '') or ''} {getattr(file, 'caption', '') or ''}"
    sm = SEASON_EXTRACT_RE.search(text)
    if sm:
        s_val = sm.group(1) or sm.group(2) or sm.group(3)
        if s_val:
            return int(s_val)
    return None


def _file_matches_season(file, season_number: int) -> bool:
    s_num = _extract_file_season(file)
    return s_num == int(season_number)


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
    return (
        f"<b>Hello {mention} ✨</b>\n\n"
        f"<b>Looking for something? Send the name with the correct spelling, and I'll send you the files.</b>\n\n"
        f"<b>➤ Managed by : <a href='{update_url}'>TMOfficial</a></b>"
    )


def _clean_poster_title(raw_query: str) -> str:
    q = re.sub(
        r"\b(s\d{1,2}\s*e\d{1,3}|s\d{1,2}|season\s*\d+|360p|480p|540p|720p|1080p|1440p|2160p|4k|"
        r"web\s*dl|webrip|bluray|brrip|hdrip|esub|hindi|tamil|telugu|malayalam|kannada|english)\b",
        " ",
        raw_query or "",
        flags=re.IGNORECASE,
    )
    q = re.sub(r"\s+", " ", q).strip()
    return q or (raw_query or "").strip()


async def get_search_poster_url(query_text: str) -> str | None:
    title = _clean_poster_title(query_text)
    if not title:
        return None

    cache_key = title.lower()
    if cache_key in POSTER_CACHE:
        return POSTER_CACHE[cache_key]

    poster_url = None
    try:
        poster_url = await get_result_poster(title)
        if isinstance(poster_url, str) and poster_url.startswith("/"):
            poster_url = f"https://image.tmdb.org/t/p/w500{poster_url}"
    except Exception as e:
        logger.warning("Poster lookup failed for '%s': %s", title, e)

    if poster_url:
        _cache_set(POSTER_CACHE, cache_key, poster_url)
    return poster_url


async def send_result_message(message, query_text: str, caption: str, reply_markup):
    poster_url = await get_search_poster_url(query_text)
    if poster_url and len(caption) <= 1024:
        try:
            return await message.reply_photo(
                photo=poster_url,
                caption=caption,
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            logger.warning("reply_photo failed for '%s', falling back to text: %s", query_text, e)

    return await message.reply_text(
        text=caption,
        reply_markup=reply_markup,
        disable_web_page_preview=True,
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
    clean_title = (title or "Unknown").strip()
    clean_langs = ", ".join(
        [x.strip() for x in (languages.split(",") if isinstance(languages, str) else list(languages or [])) if x.strip()]
    ) or "N/A"
    filtered_qualities = format_autopost_qualities(qualities)

    if is_series:
        clean_season = (season or "S01").strip()
        return SERIES_AUTOPOST_TEXT.format(
            title=clean_title,
            season=clean_season,
            languages=clean_langs,
            qualities=filtered_qualities,
        )

    clean_year = (year or "").strip()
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


def parse_file_entry(file) -> dict:
    raw = getattr(file, "file_name", None) or getattr(file, "caption", None) or ""
    raw = re.sub(r"^@\S+\s*[-–—:|]?\s*", "", raw)
    raw = re.sub(r"\.(mkv|mp4|avi|mov|webm)$", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\(((?:19|20)\d{2})\)", r" \1 ", raw)
    raw = re.sub(r"[._\-]+", " ", raw)

    season = None
    if sm := SEASON_EXTRACT_RE.search(raw):
        s_val = sm.group(1) or sm.group(2) or sm.group(3)
        if s_val:
            season = int(s_val)
    elif extract_season_episode(file) is not None:
        season = extract_season_episode(file)[0] or 1

    quality = _extract_quality_from_file(file)

    year = ""
    if ym := re.search(r"\b((?:19|20)\d{2})\b", raw):
        year = ym.group(1)

    no_ep_raw = EPISODE_TAG_STRIP_RE.sub(" ", raw)

    cut_pattern = re.compile(
        r"\b(?:s\d{1,2}\b|season\s*\d+|"
        r"360p|480p|540p|720p|1080p|1440p|2160p|4k|"
        r"web\s*dl|webrip|bluray|brrip|hdrip|hdcam|hevc|x264|x265|aac|dd5|esub|"
        r"hindi|tamil|telugu|malayalam|kannada|english|hin|tam|tel|mal|kan|eng)\b",
        re.IGNORECASE,
    )
    m = cut_pattern.search(no_ep_raw)
    head = no_ep_raw[:m.start()] if m else no_ep_raw
    if year and head.strip().endswith(year):
        head = head.strip()[: -len(year)]

    extra_noise = SEARCH_NOISE_TOKENS | {
        "ep", "episode",
        "s01", "s02", "s03", "s04", "s05", "s06", "s07", "s08", "s09", "s10",
    }
    words = [
        w for w in head.split()
        if w.lower() not in extra_noise
        and not re.fullmatch(r"(?:s\d{1,2}|e\d{1,3}|ep\d{1,3})", w, re.IGNORECASE)
    ]
    clean_title = re.sub(r"\s+", " ", " ".join(words)).strip().title()

    return {
        "file": file,
        "title": clean_title,
        "year": year,
        "season": season,
        "quality": quality,
    }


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
    q = simplify_search_query(query)
    if not q or not files:
        return []

    q_tokens = set(q.split())
    buckets = {}

    for f in files:
        info = parse_file_entry(f)
        title = info["title"]
        if not title:
            continue

        norm_title = simplify_search_query(title)
        if not norm_title:
            continue

        title_tokens = set(norm_title.split())
        has_token = bool(q_tokens & title_tokens) or (q in norm_title) or any(
            t.startswith(q) for t in title_tokens
        )
        ratio = difflib.SequenceMatcher(None, q, norm_title).ratio()
        if not has_token and ratio < 0.55:
            continue

        exact_match = int(norm_title == q or norm_title.startswith(q + " "))
        token_overlap = len(q_tokens & title_tokens)
        score = exact_match * 100 + token_overlap * 20 + ratio * 10

        if info["season"] is not None:
            key = ("series", norm_title, info["season"])
            label = f"{title} Season {info['season']}"
            search_query = f"{title} S{info['season']:02d}"
        else:
            year_part = f" {info['year']}" if info["year"] else ""
            key = ("movie", norm_title, info["year"])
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


def _build_series_quality_markup(
    entry: dict,
    cache_key: str,
    idx: int,
    user_id: int,
    *,
    show_back: bool = True,
) -> InlineKeyboardMarkup:
    available_quals = collect_entry_qualities(entry)
    entry["qualities"] = set(available_quals)
    buttons = [
        [InlineKeyboardButton(text="📁 All Episodes", callback_data=f"pickqual#{cache_key}#{idx}#all#{user_id}")]
    ]
    for q in available_quals:
        buttons.append([
            InlineKeyboardButton(text=f"📁 {q}", callback_data=f"pickqual#{cache_key}#{idx}#{q}#{user_id}")
        ])
    if show_back:
        buttons.append([InlineKeyboardButton(text="⬅️ BACK", callback_data=f"pickback#{cache_key}#{user_id}")])
    buttons.append([_colored_button("✕ CLOSE RESULTS", style="danger", callback_data="close_data")])
    return InlineKeyboardMarkup(buttons)


def build_entry_picker_markup(entries: list[dict], cache_key: str, user_id: int) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text=f"📁 {entry['label']}", callback_data=f"pickentry#{cache_key}#{idx}#{user_id}")]
        for idx, entry in enumerate(entries)
    ]
    buttons.append([_colored_button("✕ CLOSE RESULTS", style="danger", callback_data="close_data")])
    return InlineKeyboardMarkup(buttons)


async def maybe_show_simplified_picker(client, message, query_text: str, files: list) -> bool:
    try:
        all_files, _, _ = await get_search_results(
            message.chat.id,
            query_text,
            offset=0,
            max_results=500,
            filter=True,
        )
    except Exception:
        all_files = files

    pool = all_files or files
    entries = build_search_entries(query_text, pool, limit=15)
    if not entries:
        return False

    user_id = message.from_user.id if message.from_user else 0
    cache_key = f"{message.chat.id}:{message.id}:{user_id}"

    if len(entries) == 1:
        only_entry = entries[0]
        if only_entry["type"] == "movie":
            return False

        _cache_set(
            SIMPLIFIED_SEARCH_CACHE,
            cache_key,
            {
                "query_text": query_text,
                "entries": entries,
                "orig_message": message,
                "single_series": True,
            },
        )
        await message.reply_text(
            text=f"<b>{only_entry['label']} — choose quality</b>",
            reply_markup=_build_series_quality_markup(only_entry, cache_key, 0, user_id, show_back=False),
            parse_mode=enums.ParseMode.HTML,
        )
        return True

    _cache_set(
        SIMPLIFIED_SEARCH_CACHE,
        cache_key,
        {
            "query_text": query_text,
            "entries": entries,
            "orig_message": message,
            "single_series": False,
        },
    )

    await message.reply_text(
        text=f"<b>Multiple results found for:</b> <code>{query_text}</code>",
        reply_markup=build_entry_picker_markup(entries, cache_key, user_id),
        parse_mode=enums.ParseMode.HTML,
    )
    return True


async def _rebuild_picker_cache_from_query(client: Client, query: CallbackQuery, cache_key: str):
    orig_msg = query.message.reply_to_message
    raw_query = (orig_msg.text if orig_msg and orig_msg.text else "") or ""
    if not raw_query:
        m = re.search(r"Multiple results found for:\s*(.+)", query.message.text or "")
        if m:
            raw_query = m.group(1).strip()
    if not raw_query:
        return None

    try:
        all_files, _, _ = await get_search_results(
            query.message.chat.id,
            raw_query,
            offset=0,
            max_results=500,
            filter=True,
        )
    except Exception:
        all_files = []

    entries = build_search_entries(raw_query, all_files or [], limit=15)
    if not entries:
        return None

    cached = {
        "query_text": raw_query,
        "entries": entries,
        "orig_message": orig_msg or query.message,
        "single_series": len(entries) == 1 and entries[0]["type"] == "series",
    }
    _cache_set(SIMPLIFIED_SEARCH_CACHE, cache_key, cached)
    return cached


def build_no_results_keyboard(query_text: str) -> InlineKeyboardMarkup:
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
            f"Message : {safe_query}\n\n"
            f"ignore if spelling is wrong"
        )
        await client.send_message(chat_id=int(log_chat), text=text)
    except Exception as e:
        logger.exception("Failed to send no-files log: %s", e)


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


ACTIVE_RESULT_FILTERS = {}
BASE_SEARCH_POOL_CACHE = {}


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
    if strict_season is None and key and BASE_SEARCH_POOL_CACHE.get(key):
        return list(BASE_SEARCH_POOL_CACHE[key])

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
        except Exception:
            all_files = []

        if all_files:
            files_list = list(all_files)
            if strict_season is not None:
                files_list = [f for f in files_list if _file_matches_season(f, strict_season)]
            if files_list:
                if strict_season is None and key:
                    _cache_set(BASE_SEARCH_POOL_CACHE, key, files_list)
                return files_list

    if strict_season is None and key and temp.GETALL.get(key):
        return list(temp.GETALL[key])
    return []


async def get_ordered_page_files(
    chat_id,
    search,
    offset: int,
    settings: dict,
    cache_key: str | None = None,
    *,
    strict_season: int | None = None,
):
    key = cache_key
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
    if q_norm and q_norm != "all":
        matched = [f for f in matched if _extract_quality_from_file(f) == q_norm]
    if lang_code and lang_code != "all":
        matched = [f for f in matched if _file_matches_language(f, lang_code)]
    return matched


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
        _colored_button("Qᴜᴀʟɪᴛʏ", style="success", callback_data=f"qualities#{key}"),
        _colored_button("Lᴀɴɢᴜᴀɢᴇ", style="danger", callback_data=f"languages#{key}"),
        _colored_button("Sᴇᴀsᴏɴ", style="primary", callback_data=f"seasons#{key}"),
    ]


def build_result_buttons(page_files, key: str, offset: int, next_offset, total: int, req: int, settings: dict):
    settings = settings or {}
    page_size = 10 if (ULTRA_FAST_MODE or settings.get("max_btn", True)) else int(MAX_B_TN)

    if settings.get('button', True):
        btn = [[format_file_button(file)] for file in page_files]
        btn.insert(0, _filter_buttons_row(key))
        btn.insert(0,
                   [
                       InlineKeyboardButton(
                           "Sᴇɴᴅ Aʟʟ", callback_data=f"sendfiles#{key}")
                   ])
    else:
        btn = []
        btn.insert(0, _filter_buttons_row(key))
        btn.insert(0,
                   [
                       InlineKeyboardButton(
                           "Sᴇɴᴅ Aʟʟ", callback_data=f"sendfiles#{key}")
                   ])

    if next_offset != "":
        if ULTRA_FAST_MODE:
            if 0 < offset <= page_size:
                off_set = 0
            elif offset == 0:
                off_set = None
            else:
                off_set = offset - page_size

            if next_offset == 0:
                btn.append([
                    InlineKeyboardButton("⋞ ʙᴀᴄᴋ", callback_data=f"next_{req}_{key}_{off_set}"),
                    InlineKeyboardButton(f"{math.ceil(offset / page_size) + 1}", callback_data="pages"),
                ])
            elif off_set is None:
                btn.append([
                    InlineKeyboardButton("ᴘᴀɢᴇ", callback_data="pages"),
                    InlineKeyboardButton(f"{math.ceil(offset / page_size) + 1}", callback_data="pages"),
                    InlineKeyboardButton("ɴᴇxᴛ ⋟", callback_data=f"next_{req}_{key}_{next_offset}"),
                ])
            else:
                btn.append([
                    InlineKeyboardButton("⋞ ʙᴀᴄᴋ", callback_data=f"next_{req}_{key}_{off_set}"),
                    InlineKeyboardButton(f"{math.ceil(offset / page_size) + 1}", callback_data="pages"),
                    InlineKeyboardButton("ɴᴇxᴛ ⋟", callback_data=f"next_{req}_{key}_{next_offset}"),
                ])
        else:
            total_pages = max(1, math.ceil(int(total) / page_size))
            current_page = (offset // page_size) + 1
            if offset == 0:
                btn.append([
                    InlineKeyboardButton("ᴘᴀɢᴇ", callback_data="pages"),
                    InlineKeyboardButton(f"{current_page}/{total_pages}", callback_data="pages"),
                    InlineKeyboardButton("ɴᴇxᴛ ⋟", callback_data=f"next_{req}_{key}_{next_offset}"),
                ])
            else:
                prev_offset = max(0, offset - page_size)
                btn.append([
                    InlineKeyboardButton("⋞ ʙᴀᴄᴋ", callback_data=f"next_{req}_{key}_{prev_offset}"),
                    InlineKeyboardButton(f"{current_page}/{total_pages}", callback_data="pages"),
                    InlineKeyboardButton("ɴᴇxᴛ ⋟", callback_data=f"next_{req}_{key}_{next_offset}"),
                ])
    else:
        if offset > 0:
            total_pages = max(1, math.ceil(int(total) / page_size))
            current_page = (offset // page_size) + 1
            prev_offset = max(0, offset - page_size)
            btn.append([
                InlineKeyboardButton("⋞ ʙᴀᴄᴋ", callback_data=f"next_{req}_{key}_{prev_offset}"),
                InlineKeyboardButton(f"{current_page}/{total_pages}", callback_data="pages"),
            ])
        else:
            btn.append([InlineKeyboardButton(
                text="↭ ɴᴏ ᴍᴏʀᴇ ᴘᴀɢᴇꜱ ᴀᴠᴀɪʟᴀʙʟᴇ ↭", callback_data="pages")])

    return btn


def build_result_caption(query: str, first_name: str, count: int, files=None, chat_id=None, button_mode: bool = True, start_index: int = 1) -> str:
    safe_query = query
    safe_name = first_name or "Member"
    cap = (
        f"<b>\n{safe_query}\n\n\n"
        f"✅ All Done — Search Complete!\n\n"
        f"🌟 Member: {safe_name}\n"
        f"📕 Files: {count}\n"
        f"🧩 Target File: {safe_query}</b>\n"
        f"⬇️Select The Preferred Languages Form Below"
    )
    if not button_mode and files:
        cap += "\n\n<b><u>Your Requested Files Are Here</u></b>\n\n"
        for idx, file in enumerate(files, start=start_index):
            cap += (
                f"<b>\n{idx}. <a href='https://telegram.me/{temp.U_NAME}"
                f"?start=file_{chat_id}_{file.file_id}'>"
                f"[{get_size(file.file_size)}] {clean_filename(file.file_name)}\n</a></b>"
            )
    return cap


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


@Client.on_callback_query(filters.regex(r"^pickentry#"))
async def pick_entry_callback(client: Client, query: CallbackQuery):
    try:
        _, cache_key, idx_str, req_user = query.data.split("#", 3)
        idx = int(idx_str)
        req_user_id = int(req_user)
    except Exception:
        return await query.answer("Invalid selection.", show_alert=True)

    caller_id = query.from_user.id if query.from_user else 0
    if req_user_id != 0 and caller_id != req_user_id:
        return await query.answer("This is not your search request.", show_alert=True)

    cached = SIMPLIFIED_SEARCH_CACHE.get(cache_key)
    if not cached:
        cached = await _rebuild_picker_cache_from_query(client, query, cache_key)
    if not cached or idx < 0 or idx >= len(cached["entries"]):
        return await query.answer("Could not load results. Please search again.", show_alert=True)

    entry = cached["entries"][idx]

    if entry["type"] == "series":
        show_back = not bool(cached.get("single_series"))
        await query.message.edit_text(
            text=f"<b>{entry['label']} — choose quality</b>",
            reply_markup=_build_series_quality_markup(entry, cache_key, idx, req_user_id, show_back=show_back),
            parse_mode=enums.ParseMode.HTML,
        )
        return await query.answer()

    await query.answer(f"Searching: {entry['label']}")
    target_msg = cached.get("orig_message") or query.message.reply_to_message or query.message
    try:
        await query.message.delete()
    except Exception:
        pass
    await auto_filter(
        client,
        target_msg,
        skip_picker=True,
        direct_search=entry["search_query"],
        direct_files=entry.get("files") or [],
    )


@Client.on_callback_query(filters.regex(r"^pickback#"))
async def pick_back_callback(client: Client, query: CallbackQuery):
    try:
        _, cache_key, req_user = query.data.split("#", 2)
        req_user_id = int(req_user)
    except Exception:
        return await query.answer("Invalid action.", show_alert=True)

    caller_id = query.from_user.id if query.from_user else 0
    if req_user_id != 0 and caller_id != req_user_id:
        return await query.answer("This is not your search request.", show_alert=True)

    cached = SIMPLIFIED_SEARCH_CACHE.get(cache_key)
    if not cached:
        cached = await _rebuild_picker_cache_from_query(client, query, cache_key)
    if not cached:
        return await query.answer("Could not load results. Please search again.", show_alert=True)

    await query.message.edit_text(
        text=f"<b>Multiple results found for:</b> <code>{cached['query_text']}</code>",
        reply_markup=build_entry_picker_markup(cached["entries"], cache_key, req_user_id),
        parse_mode=enums.ParseMode.HTML,
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^pickqual#"))
async def pick_quality_callback(client: Client, query: CallbackQuery):
    try:
        _, cache_key, idx_str, qual, req_user = query.data.split("#", 4)
        idx = int(idx_str)
        req_user_id = int(req_user)
    except Exception:
        return await query.answer("Invalid selection.", show_alert=True)

    caller_id = query.from_user.id if query.from_user else 0
    if req_user_id != 0 and caller_id != req_user_id:
        return await query.answer("This is not your search request.", show_alert=True)

    cached = SIMPLIFIED_SEARCH_CACHE.get(cache_key)
    if not cached:
        cached = await _rebuild_picker_cache_from_query(client, query, cache_key)
    if not cached or idx < 0 or idx >= len(cached["entries"]):
        return await query.answer("Could not load results. Please search again.", show_alert=True)

    entry = cached["entries"][idx]
    season_files = list(entry.get("files") or [])

    if qual == "all":
        filtered_files = season_files
        final_query = entry["search_query"]
        selected_qual = None
    else:
        selected_qual = qual.lower().strip()
        filtered_files = [
            f for f in season_files
            if (_extract_quality_from_file(f) or "").lower() == selected_qual
            or re.search(
                rf"\b{re.escape(qual)}\b",
                f"{getattr(f, 'file_name', '') or ''} {getattr(f, 'caption', '') or ''}",
                re.IGNORECASE,
            )
        ]
        final_query = f"{entry['search_query']} {selected_qual}"

    await query.answer(f"Searching: {final_query}")
    target_msg = cached.get("orig_message") or query.message.reply_to_message or query.message
    try:
        await query.message.delete()
    except Exception:
        pass
    await auto_filter(
        client,
        target_msg,
        skip_picker=True,
        direct_search=final_query,
        direct_files=sort_episode_files(filtered_files),
        base_pool_files=season_files,
        initial_quality=selected_qual,
    )


@Client.on_message(filters.group & filters.text & filters.incoming)
async def give_filter(client, message):
    if EMOJI_MODE:
        try:
            await message.react(emoji=random.choice(REACTIONS), big=True)
        except Exception:
            await message.react(emoji="⚡️", big=True)
    if message.from_user:
        await mdb.update_top_messages(message.from_user.id, message.text)
    if message.chat.id != SUPPORT_CHAT_ID:
        settings = await get_settings(message.chat.id)
        try:
            if settings['auto_ffilter']:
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
        await message.reply_text(
            f"<b>Hᴇʏ {message.from_user.mention},\n\n"
            f"ʏᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ ᴀʟʀᴇᴀᴅʏ ᴀᴠᴀɪʟᴀʙʟᴇ ✅\n\n"
            f"📂 ꜰɪʟᴇꜱ ꜰᴏᴜɴᴅ : {str(total_results)}\n"
            f"🔍 ꜱᴇᴀʀᴄʜ :</b> <code>{search}</code>\n\n"
            f"<b>‼️ ᴛʜɪs ɪs ᴀ <u>sᴜᴘᴘᴏʀᴛ ɢʀᴏᴜᴘ</u> sᴏ ᴛʜᴀᴛ ʏᴏᴜ ᴄᴀɴ'ᴛ ɢᴇᴛ ғɪʟᴇs ғʀᴏᴍ ʜᴇʀᴇ...\n\n"
            f"📝 ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ : 👇</b>",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔍 ᴊᴏɪɴ ᴀɴᴅ ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ 🔎", url=GRP_LNK)]])
        )


@Client.on_message(filters.private & filters.text & filters.incoming & ~filters.regex(r"^/"))
async def pm_text(bot, message):
    bot_id = bot.me.id
    content = message.text
    user = message.from_user.first_name if message.from_user else "Member"
    user_id = message.from_user.id if message.from_user else 0
    if EMOJI_MODE:
        try:
            await message.react(emoji=random.choice(REACTIONS), big=True)
        except Exception:
            await message.react(emoji="⚡️", big=True)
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
                    f"<b>🙋 ʜᴇʏ {user} 😍 ,\n\n"
                    "𝒀𝒐𝒖 𝒄𝒂𝒏 𝒔𝒆𝒂𝒓𝒄𝒉 𝒇𝒐𝒓 𝒎𝒐𝒗𝒊𝒆𝒔 𝒐𝒏𝒍𝒚 𝒐𝒖𝒓 𝑴𝒐𝒗𝒊𝒆 𝑮𝒓𝒐𝒖𝒑. 𝒀𝒐𝒖 𝒂𝒓𝒆 𝒏𝒐𝒕 𝒂𝒍𝒍𝒐𝒘𝒆𝒅 𝒕𝒐 𝒔𝒆𝒂𝒓𝒄𝒉 𝒇𝒐𝒓 𝒎𝒐𝒗𝒊𝒆𝒔 𝒐𝒏 𝑫𝒊𝒓𝒆𝒄𝒕 𝑩𝒐𝒕. 𝑷𝒍𝒆𝒂𝒔𝒆 𝒋𝒐𝒊𝒏 𝒐𝒖𝒓 𝒎𝒐𝒗𝒊𝒆 𝒈𝒓𝒐𝒖𝒑 𝒃𝒚 𝒄𝒍𝒊𝒄𝒌𝒊𝒏𝒈 𝒐𝒏 𝒕𝒉𝒆  𝑹𝑬𝑸𝑼𝑬𝑺𝑻 𝑯𝑬𝑹𝑬 𝒃𝒖𝒕𝒕𝒐𝒏 𝒈𝒊𝒗𝒆𝒏 𝒃𝒆𝒍𝒐𝒘 𝒂𝒏𝒅 𝒔𝒆𝒂𝒓𝒄𝒉 𝒚𝒐𝒖𝒓 𝒇𝒂𝒗𝒐𝒓𝒊𝒕𝒆 𝒎𝒐𝒗𝒊𝒆 𝒕𝒉𝒆𝒓𝒆 👇\n\n"
                    "<blockquote>"
                    "आप केवल हमारे 𝑴𝒐𝒗𝒊𝒆 𝑮𝒓𝒐𝒖𝒑 पर ही 𝑴𝒐𝒗𝒊𝒆 𝑺𝒆𝒂𝒓𝒄𝒉 कर सकते हो । "
                    "आपको 𝑫𝒊𝒓𝒆𝒄𝒕 𝑩𝒐𝒕 पर 𝑴𝒐𝒗𝒊𝒆 𝑺𝒆𝒂𝒓𝒄𝒉 करने की 𝑷𝒆𝒓𝒎𝒊𝒔𝒔𝒊𝒐𝒏 नहीं है कृपया नीचे दिए गए 𝑹𝑬𝑸𝑼𝑬𝑺𝑻 𝑯𝑬𝑹𝑬 वाले 𝑩𝒖𝒕𝒕𝒐𝒏 पर क्लिक करके हमारे 𝑴𝒐𝒗𝒊𝒆 𝑮𝒓𝒐𝒖𝒑 को 𝑱𝒐𝒊𝒏 करें और वहां पर अपनी मनपसंद 𝑴𝒐𝒗𝒊𝒆 𝑺𝒆𝒂𝒓𝒄𝒉 सर्च करें ।"
                    "</blockquote></b>"
                ), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📝 ʀᴇǫᴜᴇsᴛ ʜᴇʀᴇ ", url=GRP_LNK)]]))
            await bot.send_message(chat_id=LOG_CHANNEL,
                                   text=(
                                       f"<b>#𝐏𝐌_𝐌𝐒𝐆\n\n"
                                       f"👤 Nᴀᴍᴇ : {user}\n"
                                       f"🆔 ID : {user_id}\n"
                                       f"💬 Mᴇssᴀɢᴇ : {content}</b>"
                                   )
                                   )
    except Exception:
        pass


@Client.on_callback_query(filters.regex(r"^reffff"))
async def refercall(bot, query):
    btn = [[
        InlineKeyboardButton(
            'invite link', url=f'https://telegram.me/share/url?url=https://t.me/{bot.me.username}?start=reff_{query.from_user.id}&text=Hello%21%20Experience%20a%20bot%20that%20offers%20a%20vast%20library%20of%20unlimited%20movies%20and%20series.%20%F0%9F%98%83'),
        InlineKeyboardButton(
            f'⏳ {referdb.get_refer_points(query.from_user.id)}', callback_data='ref_point'),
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
    await query.message.edit_text(
        text=f'Hay Your refer link:\n\nhttps://t.me/{bot.me.username}?start=reff_{query.from_user.id}\n\nShare this link with your friends, Each time they join,  you will get 10 refferal points and after 100 points you will get 1 month premium subscription.',
        reply_markup=reply_markup,
        parse_mode=enums.ParseMode.HTML
    )
    await query.answer()


@Client.on_callback_query(filters.regex(r"^next"))
async def next_page(bot, query):
    ident, req, key, offset = query.data.split("_")
    caller_id = query.from_user.id if query.from_user else 0
    if int(req) not in [caller_id, 0]:
        return await query.answer(script.ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)
    try:
        offset = int(offset)
    except Exception:
        offset = 0
    if BUTTONS.get(key) is not None:
        search = BUTTONS.get(key)
    else:
        search = FRESH.get(key)
    if not search:
        await query.answer(script.OLD_ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)
        return

    settings = await get_settings(query.message.chat.id) or {}
    state = _get_active_filter_state(key)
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
            cache_key=key,
            strict_season=strict_season,
        )

    if not files:
        return

    temp.GETALL[key] = files
    if caller_id:
        temp.SHORT[caller_id] = query.message.chat.id
    btn = build_result_buttons(
        page_files=files,
        key=key,
        offset=offset,
        next_offset=n_offset,
        total=total,
        req=int(req),
        settings=settings,
    )

    if not settings.get("button", True):
        cap = build_result_caption(
            query=search,
            first_name=query.from_user.first_name if query.from_user else "Member",
            count=total,
            files=files,
            chat_id=query.message.chat.id,
            button_mode=False,
            start_index=offset + 1,
        )
        try:
            if query.message.photo and len(cap) <= 1024:
                await query.message.edit_caption(caption=cap, reply_markup=InlineKeyboardMarkup(btn), parse_mode=enums.ParseMode.HTML)
            elif query.message.caption:
                try:
                    await query.message.edit_caption(caption=cap, reply_markup=InlineKeyboardMarkup(btn), parse_mode=enums.ParseMode.HTML)
                except Exception as e:
                    logger.exception(e)
                    await query.message.edit_text(text=cap, reply_markup=InlineKeyboardMarkup(btn), disable_web_page_preview=True, parse_mode=enums.ParseMode.HTML)
            else:
                await query.message.edit_text(text=cap, reply_markup=InlineKeyboardMarkup(btn), disable_web_page_preview=True, parse_mode=enums.ParseMode.HTML)
        except MessageNotModified:
            pass
        except Exception as e:
            logger.exception("Failed to send result: %s", e)
    else:
        try:
            await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(btn))
        except MessageNotModified:
            pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^spol"))
async def advantage_spoll_choker(bot, query):
    _, id, user = query.data.split('#')
    caller_id = query.from_user.id if query.from_user else 0
    if int(user) != 0 and caller_id != int(user):
        return await query.answer(script.ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)
    movies = await get_posterx(id, id=True) if TMDB_ON_SEARCH else await get_poster(id, id=True)
    movie = movies.get('title')
    movie = re.sub(r"[:-]", " ", movie)
    movie = re.sub(r"\s+", " ", movie).strip()
    await query.answer(script.TOP_ALRT_MSG)
    files, offset, total_results = await get_search_results(query.message.chat.id, movie, offset=0, filter=True)
    if files:
        k = (movie, files, offset, total_results)
        await auto_filter(bot, query, k)
    else:
        reqstr1 = query.from_user.id if query.from_user else 0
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
        await k.delete()


@Client.on_callback_query(filters.regex(r"^qualities#"))
async def qualities_cb_handler(client: Client, query: CallbackQuery):
    try:
        if int(query.from_user.id) not in [query.message.reply_to_message.from_user.id, 0]:
            return await query.answer(
                f"⚠️ ʜᴇʟʟᴏ {query.from_user.first_name},\n"
                f"ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\nʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
                show_alert=True,
            )
    except Exception:
        pass

    _, key = query.data.split("#")
    base_search = (FRESH.get(key) or "").replace(" ", "_")
    if not base_search:
        return await query.answer(script.OLD_ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)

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

    await query.edit_message_reply_markup(InlineKeyboardMarkup(btn))
    await query.answer()


@Client.on_callback_query(filters.regex(r"^fq#"))
async def filter_qualities_cb_handler(client: Client, query: CallbackQuery):
    _, qual, key = query.data.split("#")

    base_search = (FRESH.get(key) or BUTTONS.get(key) or "").replace("_", " ").strip()
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(
            script.OLD_ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"),
            show_alert=True
        )

    req = query.from_user.id if query.from_user else 0
    chat_id = query.message.chat.id

    try:
        if int(query.from_user.id) not in [
            query.message.reply_to_message.from_user.id, 0
        ]:
            return await query.answer(
                f"⚠️ ʜᴇʟʟᴏ {query.from_user.first_name},\n"
                "ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\n"
                "ʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
                show_alert=True
            )
    except Exception:
        pass

    settings = await get_settings(chat_id) or {}
    state = _get_active_filter_state(key)
    locked_q = state.get("locked_quality")
    strict_season = state.get("season")

    if qual == "homepage":
        clean_base = _strip_quality_tokens(base_search) or base_search
        if locked_q:
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": locked_q,
                "language": None,
                "locked_quality": locked_q,
                "season": strict_season,
            }
            search = f"{clean_base} {locked_q}".strip()
            files, n_offset, total_results = await get_combined_filtered_page_files(
                chat_id, clean_base, quality=locked_q, lang_code=None, offset=0, settings=settings, key=key
            )
        else:
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": strict_season,
            }
            search = clean_base
            files, n_offset, total_results = await get_ordered_page_files(
                chat_id, search, 0, settings, cache_key=key, strict_season=strict_season
            )
        if not files and temp.GETALL.get(key):
            files, n_offset, total_results = _paginate_files(temp.GETALL[key], 0, settings)
    else:
        q_val = qual.lower().strip()
        state["quality"] = q_val
        state["language"] = None
        ACTIVE_RESULT_FILTERS[key] = state
        search = f"{_strip_quality_tokens(base_search)} {q_val}".strip()
        files, n_offset, total_results = await get_combined_filtered_page_files(
            chat_id,
            base_search,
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

    _cache_set(BUTTONS, key, search)
    temp.GETALL[key] = files

    btn = build_result_buttons(
        page_files=files,
        key=key,
        offset=0,
        next_offset=n_offset,
        total=total_results,
        req=req,
        settings=settings,
    )

    if not settings.get("button", True):
        cap = build_result_caption(
            query=search,
            first_name=query.from_user.first_name if query.from_user else "Member",
            count=total_results,
            files=files,
            chat_id=chat_id,
            button_mode=False,
            start_index=1,
        )
        try:
            if query.message.photo and len(cap) <= 1024:
                await query.message.edit_caption(
                    caption=cap,
                    reply_markup=InlineKeyboardMarkup(btn),
                    parse_mode=enums.ParseMode.HTML
                )
            else:
                await query.message.edit_text(
                    text=cap,
                    reply_markup=InlineKeyboardMarkup(btn),
                    disable_web_page_preview=True,
                    parse_mode=enums.ParseMode.HTML
                )
        except MessageNotModified:
            pass
    else:
        try:
            await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(btn)
            )
        except MessageNotModified:
            pass

    await query.answer()


@Client.on_callback_query(filters.regex(r"^languages#"))
async def languages_cb_handler(client: Client, query: CallbackQuery):
    try:
        if int(query.from_user.id) not in [query.message.reply_to_message.from_user.id, 0]:
            return await query.answer(
                f"⚠️ ʜᴇʟʟᴏ {query.from_user.first_name},\n"
                f"ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\nʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
                show_alert=True,
            )
    except Exception:
        pass

    _, key = query.data.split("#")
    base_search = (FRESH.get(key) or "").replace(" ", "_")
    pool_files = list(temp.GETALL.get(key) or [])
    if not base_search and not pool_files:
        return await query.answer(script.OLD_ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)

    chat_id = query.message.chat.id
    search_txt = (BUTTONS.get(key) or FRESH.get(key) or "").replace("_", " ").strip()
    state = _get_active_filter_state(key)
    selected_quality = (state.get("quality") or state.get("locked_quality") or "").lower().strip()
    strict_season = state.get("season")

    if selected_quality:
        all_for_query = await _fetch_candidate_files(
            chat_id,
            _strip_quality_tokens(search_txt) or search_txt,
            key=key,
            strict_season=strict_season,
        )
        qual_matched = _filter_files_by_quality_and_language(
            all_for_query or pool_files,
            quality=selected_quality,
            lang_code=None,
        )
        pool_files = qual_matched
    elif not pool_files and search_txt:
        pool_files = await _fetch_candidate_files(
            chat_id, search_txt, key=key, strict_season=strict_season
        )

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

    await query.edit_message_reply_markup(InlineKeyboardMarkup(btn))
    await query.answer()


@Client.on_callback_query(filters.regex(r"^fl_unavail#"))
async def unavailable_language_cb_handler(client: Client, query: CallbackQuery):
    _, lang_code, _ = query.data.split("#", 2)
    lang_name = next((k for k, v in (LANGUAGES or {}).items() if str(v) == lang_code), lang_code.upper())
    await query.answer(f"❌ {lang_name} is not available for this selection.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^fl#"))
async def filter_languages_cb_handler(client: Client, query: CallbackQuery):
    _, lang, key = query.data.split("#")

    base_search = (FRESH.get(key) or BUTTONS.get(key) or "").replace("_", " ").strip()
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(
            script.OLD_ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"),
            show_alert=True
        )

    req = query.from_user.id if query.from_user else 0
    chat_id = query.message.chat.id

    try:
        if int(query.from_user.id) not in [
            query.message.reply_to_message.from_user.id, 0
        ]:
            return await query.answer(
                f"⚠️ ʜᴇʟʟᴏ {query.from_user.first_name},\n"
                "ᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\n"
                "ʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ...",
                show_alert=True
            )
    except Exception:
        pass

    settings = await get_settings(chat_id) or {}
    state = _get_active_filter_state(key)
    selected_quality = state.get("quality") or state.get("locked_quality")
    strict_season = state.get("season")
    clean_base = _strip_quality_tokens(base_search) or base_search

    if lang == "homepage":
        if selected_quality:
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": selected_quality,
                "language": None,
                "locked_quality": state.get("locked_quality"),
                "season": strict_season,
            }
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
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": strict_season,
            }
            search = clean_base
            files, n_offset, total_results = await get_ordered_page_files(
                chat_id, search, 0, settings, cache_key=key, strict_season=strict_season
            )
        if not files and temp.GETALL.get(key):
            files, n_offset, total_results = _paginate_files(temp.GETALL[key], 0, settings)
    else:
        state["quality"] = selected_quality
        state["language"] = lang
        ACTIVE_RESULT_FILTERS[key] = state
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

    _cache_set(BUTTONS, key, search)
    temp.GETALL[key] = files

    btn = build_result_buttons(
        page_files=files,
        key=key,
        offset=0,
        next_offset=n_offset,
        total=total_results,
        req=req,
        settings=settings,
    )

    if not settings.get("button", True):
        cap = build_result_caption(
            query=search,
            first_name=query.from_user.first_name if query.from_user else "Member",
            count=total_results,
            files=files,
            chat_id=chat_id,
            button_mode=False,
            start_index=1,
        )
        try:
            if query.message.photo and len(cap) <= 1024:
                await query.message.edit_caption(
                    caption=cap,
                    reply_markup=InlineKeyboardMarkup(btn),
                    parse_mode=enums.ParseMode.HTML
                )
            else:
                await query.message.edit_text(
                    text=cap,
                    reply_markup=InlineKeyboardMarkup(btn),
                    disable_web_page_preview=True,
                    parse_mode=enums.ParseMode.HTML
                )
        except MessageNotModified:
            pass
    else:
        try:
            await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(btn)
            )
        except MessageNotModified:
            pass

    await query.answer()


@Client.on_callback_query(filters.regex(r"^seasons#"))
async def seasons_cb_handler(client: Client, query: CallbackQuery):
    try:
        if int(query.from_user.id) not in [query.message.reply_to_message.from_user.id, 0]:
            return await query.answer(
                f"⚠️ ʜᴇʟʟᴏ {query.from_user.first_name},\nᴛʜɪꜱ ɪꜱ ɴᴏᴛ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ʀᴇǫᴜᴇꜱᴛ,\nʀᴇǫᴜᴇꜱᴛ ʏᴏᴜʀ'ꜱ…",
                show_alert=True,
            )
    except Exception:
        pass
    _, key = query.data.split("#")
    base_search = (FRESH.get(key) or "").replace(" ", "_")
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(script.OLD_ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)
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
    await query.edit_message_reply_markup(InlineKeyboardMarkup(btn))
    await query.answer()


@Client.on_callback_query(filters.regex(r"^fs#"))
async def filter_seasons_cb_handler(client: Client, query: CallbackQuery):
    _, season_tag, key = query.data.split("#")
    base_search = (FRESH.get(key) or BUTTONS.get(key) or "").replace("_", " ").strip()
    if not base_search and not temp.GETALL.get(key):
        return await query.answer(script.OLD_ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)

    try:
        if int(query.from_user.id) not in [query.message.reply_to_message.from_user.id, 0]:
            return await query.answer("⚠️ Not your request", show_alert=True)
    except Exception:
        pass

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
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": locked_q,
                "language": None,
                "locked_quality": locked_q,
                "season": current_season,
            }
            search_final = f"{clean_base} {locked_q}".strip()
            files, n_offset, total_results = await get_combined_filtered_page_files(
                chat_id, clean_base, quality=locked_q, lang_code=None, offset=0, settings=settings, key=key
            )
        else:
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": current_season,
            }
            search_final = clean_base
            files, n_offset, total_results = await get_ordered_page_files(
                chat_id,
                search_final,
                offset=0,
                settings=settings,
                cache_key=key,
                strict_season=current_season,
            )
        if not files and temp.GETALL.get(key):
            files, n_offset, total_results = _paginate_files(temp.GETALL[key], 0, settings)
    else:
        season_number = int(re.sub(r"\D+", "", season_tag) or "1")
        search_final = _resolve_season_query(_strip_quality_tokens(base_search), season_number)
        files, n_offset, total_results = await get_ordered_page_files(
            chat_id,
            search_final,
            offset=0,
            settings=settings,
            cache_key=key,
            strict_season=season_number,
        )
        if not files:
            return await query.answer(
                f"🚫 Sᴇᴀꜱᴏɴ {season_number:02d} ɴᴏᴛ ꜰᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀꜱᴇ 🚫",
                show_alert=True,
            )
        ACTIVE_RESULT_FILTERS[key] = {
            "quality": None,
            "language": None,
            "locked_quality": None,
            "season": season_number,
        }
        BASE_SEARCH_POOL_CACHE.pop(key, None)

    _cache_set(BUTTONS, key, search_final)
    temp.GETALL[key] = files
    btn = build_result_buttons(
        page_files=files,
        key=key,
        offset=0,
        next_offset=n_offset,
        total=total_results,
        req=req,
        settings=settings,
    )
    if not settings.get("button", True):
        cap = build_result_caption(
            query=search_final,
            first_name=query.from_user.first_name if query.from_user else "Member",
            count=total_results,
            files=files,
            chat_id=chat_id,
            button_mode=False,
            start_index=1,
        )
        try:
            if query.message.photo and len(cap) <= 1024:
                await query.message.edit_caption(
                    caption=cap,
                    reply_markup=InlineKeyboardMarkup(btn),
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
    else:
        try:
            await query.edit_message_reply_markup(InlineKeyboardMarkup(btn))
        except MessageNotModified:
            pass
    await query.answer()


@Client.on_callback_query()
async def cb_handler(client: Client, query: CallbackQuery):
    DreamxData = query.data
    try:
        link = await client.create_chat_invite_link(int(REQST_CHANNEL))
    except Exception:
        pass
    if query.data == "close_data":
        try:
            user = query.message.reply_to_message.from_user.id
        except Exception:
            user = query.from_user.id if query.from_user else 0
        caller_id = query.from_user.id if query.from_user else 0
        if int(user) != 0 and caller_id != int(user):
            return await query.answer(script.NT_ALRT_TXT, show_alert=True)
        await query.answer("ᴛʜᴀɴᴋs ꜰᴏʀ ᴄʟᴏsᴇ 🙈")
        await query.message.delete()
        try:
            await query.message.reply_to_message.delete()
        except Exception:
            pass

    elif query.data == "pages":
        await query.answer("ᴛʜɪs ɪs ᴘᴀɢᴇs ʙᴜᴛᴛᴏɴ 😅")

    elif query.data == "hiding":
        await query.answer("ʙᴇᴄᴀᴜsᴇ ᴏғ ʟᴀɢᴛᴇ ғɪʟᴇs ɪɴ ᴅᴀᴛᴀʙᴀsᴇ,🙏\nɪᴛ ᴛᴀᴋᴇꜱ ʟɪᴛᴛʟᴇ ʙɪᴛ ᴛɪᴍᴇ", show_alert=True)

    elif query.data == "delallcancel":
        userid = query.from_user.id if query.from_user else 0
        chat_type = query.message.chat.type
        if chat_type == enums.ChatType.PRIVATE:
            await query.message.reply_to_message.delete()
            await query.message.delete()
        elif chat_type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
            grp_id = query.message.chat.id
            st = await client.get_chat_member(grp_id, userid)
            if (st.status == enums.ChatMemberStatus.OWNER) or (str(userid) in ADMINS):
                await query.message.delete()
                try:
                    await query.message.reply_to_message.delete()
                except Exception:
                    pass
            else:
                await query.answer("Tʜᴀᴛ's ɴᴏᴛ ғᴏʀ ʏᴏᴜ!!", show_alert=True)

    if query.data.startswith("file"):
        ident, file_id = query.data.split("#")
        user = query.message.reply_to_message.from_user.id if query.message.reply_to_message and query.message.reply_to_message.from_user else (query.from_user.id if query.from_user else 0)
        caller_id = query.from_user.id if query.from_user else 0
        if int(user) != 0 and caller_id != int(user):
            return await query.answer(script.ALRT_TXT.format(query.from_user.first_name if query.from_user else "Member"), show_alert=True)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start=file_{query.message.chat.id}_{file_id}")

    elif query.data.startswith("sendfiles"):
        ident, key = query.data.split("#")
        try:
            await query.answer(url=f"https://telegram.me/{temp.U_NAME}?start=allfiles_{query.message.chat.id}_{key}")
            return
        except UserIsBlocked:
            await query.answer('Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴍᴀʜɴ !', show_alert=True)
        except PeerIdInvalid:
            await query.answer(url=f"https://telegram.me/{temp.U_NAME}?start=sendfiles3_{key}")
        except Exception as e:
            logger.exception(e)
            await query.answer(url=f"https://telegram.me/{temp.U_NAME}?start=sendfiles4_{key}")

    elif query.data.startswith("del"):
        ident, file_id = query.data.split("#")
        files_ = await get_file_details(file_id)
        if not files_:
            return await query.answer('Nᴏ sᴜᴄʜ ғɪʟᴇ ᴇxɪsᴛ.')
        files = files_[0]
        title = files.file_name
        size = get_size(files.file_size)
        f_caption = files.caption
        if CUSTOM_FILE_CAPTION:
            try:
                f_caption = CUSTOM_FILE_CAPTION.format(
                    file_name='' if title is None else title,
                    file_size='' if size is None else size,
                    file_caption='' if f_caption is None else f_caption,
                )
            except Exception as e:
                logger.exception(e)
        if f_caption is None:
            f_caption = f"{files.file_name}"
        await query.answer(url=f"https://telegram.me/{temp.U_NAME}?start=file_{query.message.chat.id}_{files.file_id}")

    elif query.data.startswith("autofilter_delete"):
        await Media.collection.drop()
        if MULTIPLE_DB:
            await Media2.collection.drop()
        await query.answer("Eᴠᴇʀʏᴛʜɪɴɢ's Gᴏɴᴇ")
        await query.message.edit('ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ ᴀʟʟ ɪɴᴅᴇxᴇᴅ ꜰɪʟᴇꜱ ✅')

    elif query.data.startswith("checksub"):
        try:
            ident, kk, file_id = query.data.split("#")
            btn = []
            chat = file_id.split("_")[0]
            settings = await get_settings(chat) or {}
            fsub_channels = list(dict.fromkeys((settings.get('fsub', []) if settings else []) + AUTH_CHANNELS))
            btn += await is_subscribed(client, query.from_user.id, fsub_channels)
            btn += await is_req_subscribed(client, query.from_user.id, AUTH_REQ_CHANNELS)
            if btn:
                btn.append([InlineKeyboardButton("♻️ ᴛʀʏ ᴀɢᴀɪɴ ♻️", callback_data=f"checksub#{kk}#{file_id}")])
                try:
                    await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(btn))
                except MessageNotModified:
                    pass
                await query.answer(
                    f"👋 Hello {query.from_user.first_name},\n\n"
                    "🛑 Yᴏᴜ ʜᴀᴠᴇ ɴᴏᴛ ᴊᴏɪɴᴇᴅ ᴀʟʟ ʀᴇǫᴜɪʀᴇᴅ ᴜᴘᴅᴀᴛᴇ Cʜᴀɴɴᴇʟs.\n"
                    "👉 Pʟᴇᴀsᴇ ᴊᴏɪɴ ᴇᴀᴄʜ ᴏɴᴇ ᴀɴᴅ ᴛʀʏ ᴀɢᴀɪɴ.\n",
                    show_alert=True
                )
                return
            await query.answer(url=f"https://t.me/{temp.U_NAME}?start={kk}_{file_id}")
            await query.message.delete()
        except Exception as e:
            await log_error(client, f"❌ Error in checksub callback:\n\n{repr(e)}")
            logger.error(f"❌ Error in checksub callback:\n\n{repr(e)}")

    elif query.data.startswith("killfilesdq"):
        ident, keyword = query.data.split("#")
        await query.message.edit_text(f"<b>Fetching Files for your query {keyword} on DB... Please wait...</b>")
        files, total = await get_bad_files(keyword)
        await query.message.edit_text("<b>ꜰɪʟᴇ ᴅᴇʟᴇᴛɪᴏɴ ᴘʀᴏᴄᴇꜱꜱ ᴡɪʟʟ ꜱᴛᴀʀᴛ ɪɴ 5 ꜱᴇᴄᴏɴᴅꜱ !</b>")
        await asyncio.sleep(5)
        deleted = 0
        async with lock:
            try:
                for file in files:
                    file_ids = file.file_id
                    file_name = file.file_name
                    result = await Media.collection.delete_one({
                        '_id': file_ids,
                    })
                    if not result.deleted_count and MULTIPLE_DB:
                        result = await Media2.collection.delete_one({
                            '_id': file_ids,
                        })
                    if result.deleted_count:
                        logger.info(
                            f'ꜰɪʟᴇ ꜰᴏᴜɴᴅ ꜰᴏʀ ʏᴏᴜʀ ǫᴜᴇʀʏ {keyword}! ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ {file_name} ꜰʀᴏᴍ ᴅᴀᴛᴀʙᴀꜱᴇ.')
                    deleted += 1
                    if deleted % 20 == 0:
                        await query.message.edit_text(f"<b>ᴘʀᴏᴄᴇꜱꜱ ꜱᴛᴀʀᴛᴇᴅ ꜰᴏʀ ᴅᴇʟᴇᴛɪɴɢ ꜰɪʟᴇꜱ ꜰʀᴏᴍ ᴅʙ. ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ {str(deleted)} ꜰɪʟᴇꜱ ꜰʀᴏᴍ ᴅʙ ꜰʀᴏʀ ʏᴏᴜʀ ǫᴜᴇʀʏ {keyword} !\n\nᴘʟᴇᴀꜱᴇ ᴡᴀɪᴛ...</b>")
            except Exception as e:
                print(f"Error In killfiledq -{e}")
                await query.message.edit_text(f'Error: {e}')
            else:
                await query.message.edit_text(f"<b>ᴘʀᴏᴄᴇꜱꜱ ᴄᴏᴍᴘʟᴇᴛᴇᴅ ꜰᴏʀ ꜰɪʟᴇ ᴅᴇʟᴇᴛɪᴏɴ !\n\nꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ {str(deleted)} ꜰɪʟᴇꜱ ꜰʀᴏᴍ ᴅʙ ꜰʀᴏʀ ʏᴏᴜʀ ǫᴜᴇʀʏ {keyword}.</b>")

    elif query.data.startswith("opnsetgrp"):
        ident, grp_id = query.data.split("#")
        userid = query.from_user.id if query.from_user else None
        st = await client.get_chat_member(grp_id, userid)
        if (
                st.status != enums.ChatMemberStatus.ADMINISTRATOR
                and st.status != enums.ChatMemberStatus.OWNER
                and str(userid) not in ADMINS
        ):
            await query.answer("ʏᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ ʀɪɢʜᴛꜱ ᴛᴏ ᴅᴏ ᴛʜɪꜱ !", show_alert=True)
            return
        title = query.message.chat.title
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

    elif query.data.startswith("opnsetpm"):
        ident, grp_id = query.data.split("#")
        userid = query.from_user.id if query.from_user else None
        st = await client.get_chat_member(grp_id, userid)
        if (
                st.status != enums.ChatMemberStatus.ADMINISTRATOR
                and st.status != enums.ChatMemberStatus.OWNER
                and str(userid) not in ADMINS
        ):
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)
            return
        title = query.message.chat.title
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
                chat_id=userid,
                text=f"<b>ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ꜱᴇᴛᴛɪɴɢꜱ ꜰᴏʀ {title} ᴀꜱ ʏᴏᴜ ᴡɪꜱʜ ⚙</b>",
                reply_markup=reply_markup,
                disable_web_page_preview=True,
                parse_mode=enums.ParseMode.HTML,
                reply_to_message_id=query.message.id
            )

    elif query.data.startswith("show_option"):
        ident, from_user = query.data.split("#")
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
        if query.from_user and query.from_user.id in ADMINS:
            reply_markup = InlineKeyboardMarkup(btn)
            await query.message.edit_reply_markup(reply_markup)
            await query.answer("Hᴇʀᴇ ᴀʀᴇ ᴛʜᴇ ᴏᴘᴛɪᴏɴs !")
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)

    elif query.data.startswith("unavailable"):
        ident, from_user = query.data.split("#")
        btn = [
            [InlineKeyboardButton("⚠️ ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️",
                                  callback_data=f"unalert#{from_user}")]
        ]
        btn2 = [
            [InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=link.invite_link),
             InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}")]
        ]
        if query.from_user and query.from_user.id in ADMINS:
            user = await client.get_users(from_user)
            reply_markup = InlineKeyboardMarkup(btn)
            content = query.message.text
            await query.message.edit_text(f"<b><strike>{content}</strike></b>")
            await query.message.edit_reply_markup(reply_markup)
            await query.answer("Sᴇᴛ ᴛᴏ Uɴᴀᴠᴀɪʟᴀʙʟᴇ !")
            content = extract_request_content(query.message.text)
            try:
                await client.send_message(
                    chat_id=int(from_user),
                    text=f"<b>Hᴇʏ {user.mention},</b>\n\n<u>{content}</u> Hᴀs Bᴇᴇɴ Mᴀʀᴋᴇᴅ ᴀs ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ...💔\n\n#Uɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️",
                    reply_markup=InlineKeyboardMarkup(btn2)
                )
            except UserIsBlocked:
                await client.send_message(
                    chat_id=int(SUPPORT_CHAT_ID),
                    text=f"<b>Hᴇʏ {user.mention},</b>\n\n<u>{content}</u> Hᴀs Bᴇᴇɴ Mᴀʀᴋᴇᴅ ᴀs ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ...💔\n\n#Uɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️\n\n<small>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</small></b>",
                    reply_markup=InlineKeyboardMarkup(btn2)
                )

    elif query.data.startswith("Not_Released"):
        ident, from_user = query.data.split("#")
        btn = [[InlineKeyboardButton(
            "📌 Not Released 📌", callback_data=f"nralert#{from_user}")]]
        btn2 = [[
            InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=link.invite_link),
            InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}")
        ]]
        if query.from_user and query.from_user.id in ADMINS:
            user = await client.get_users(from_user)
            reply_markup = InlineKeyboardMarkup(btn)
            content = query.message.text
            await query.message.edit_text(f"<b><strike>{content}</strike></b>")
            await query.message.edit_reply_markup(reply_markup)
            await query.answer("Sᴇᴛ ᴛᴏ Nᴏᴛ Rᴇʟᴇᴀꜱᴇᴅ !")
            content = extract_request_content(query.message.text)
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
                        f"<small>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</small></b>"
                    ),
                    reply_markup=InlineKeyboardMarkup(btn2)
                )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)

    elif query.data.startswith("Type_Correct_Spelling"):
        ident, from_user = query.data.split("#")
        btn = [[
            InlineKeyboardButton("♨️ Type Correct Spelling ♨️",
                                 callback_data=f"wsalert#{from_user}")
        ]]
        btn2 = [[
            InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=link.invite_link),
            InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}")
        ]]
        if query.from_user and query.from_user.id in ADMINS:
            user = await client.get_users(from_user)
            reply_markup = InlineKeyboardMarkup(btn)
            content = query.message.text
            await query.message.edit_text(f"<b><strike>{content}</strike></b>")
            await query.message.edit_reply_markup(reply_markup)
            await query.answer("Sᴇᴛ ᴛᴏ Cᴏʀʀᴇᴄᴛ Sᴘᴇʟʟɪɴɢ !")
            content = extract_request_content(query.message.text)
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
                        f"<small>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</small></b>"
                    ),
                    reply_markup=InlineKeyboardMarkup(btn2)
                )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)

    elif query.data.startswith("Not_Available_In_The_Hindi"):
        ident, from_user = query.data.split("#")
        btn = [[
            InlineKeyboardButton(
                "⚜️ Not Available In The Hindi ⚜️", callback_data=f"hnalert#{from_user}")
        ]]
        btn2 = [[
            InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=link.invite_link),
            InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}")
        ]]
        if query.from_user and query.from_user.id in ADMINS:
            user = await client.get_users(from_user)
            reply_markup = InlineKeyboardMarkup(btn)
            content = query.message.text
            await query.message.edit_text(f"<b><strike>{content}</strike></b>")
            await query.message.edit_reply_markup(reply_markup)
            await query.answer("Sᴇᴛ ᴛᴏ Nᴏᴛ Aᴠᴀɪʟᴀʙʟᴇ Iɴ Hɪɴᴅɪ !")
            content = extract_request_content(query.message.text)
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
                        f"<small>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</small></b>"
                    ),
                    reply_markup=InlineKeyboardMarkup(btn2)
                )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)

    elif query.data.startswith("uploaded"):
        ident, from_user = query.data.split("#")
        btn = [[
            InlineKeyboardButton(
                "🟢 ᴜᴘʟᴏᴀᴅᴇᴅ 🟢", callback_data=f"upalert#{from_user}")
        ]]
        btn2 = [[
            InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=link.invite_link),
            InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}")
        ], [
            InlineKeyboardButton("🔍 ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ 🔎", url=GRP_LNK)
        ]]
        if query.from_user and query.from_user.id in ADMINS:
            user = await client.get_users(from_user)
            reply_markup = InlineKeyboardMarkup(btn)
            content = query.message.text
            await query.message.edit_text(f"<b><strike>{content}</strike></b>")
            await query.message.edit_reply_markup(reply_markup)
            await query.answer("Sᴇᴛ ᴛᴏ Uᴘʟᴏᴀᴅᴇᴅ !")
            content = extract_request_content(query.message.text)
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
                        f"<small>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</small>"
                    ),
                    reply_markup=InlineKeyboardMarkup(btn2)
                )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)

    elif query.data.startswith("already_available"):
        ident, from_user = query.data.split("#")
        btn = [[
            InlineKeyboardButton("♻️ ᴀʟʀᴇᴀᴅʏ ᴀᴠᴀɪʟᴀʙʟᴇ ♻️",
                                 callback_data=f"alalert#{from_user}")
        ]]
        btn2 = [[
            InlineKeyboardButton('ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ', url=link.invite_link),
            InlineKeyboardButton("ᴠɪᴇᴡ ꜱᴛᴀᴛᴜꜱ", url=f"{query.message.link}")
        ], [
            InlineKeyboardButton("🔍 ꜱᴇᴀʀᴄʜ ʜᴇʀᴇ 🔎", url=GRP_LNK)
        ]]
        if query.from_user and query.from_user.id in ADMINS:
            user = await client.get_users(from_user)
            reply_markup = InlineKeyboardMarkup(btn)
            content = query.message.text
            await query.message.edit_text(f"<b><strike>{content}</strike></b>")
            await query.message.edit_reply_markup(reply_markup)
            await query.answer("Sᴇᴛ ᴛᴏ Aʟʀᴇᴀᴅʏ Aᴠᴀɪʟᴀʙʟᴇ !")
            content = extract_request_content(query.message.text)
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
                        f"<small>Bʟᴏᴄᴋᴇᴅ? Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ʀᴇᴄᴇɪᴠᴇ ᴍᴇꜱꜱᴀɢᴇꜱ.</small>"
                    ),
                    reply_markup=InlineKeyboardMarkup(btn2)
                )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs !", show_alert=True)

    elif query.data.startswith("alalert"):
        ident, from_user = query.data.split("#")
        if query.from_user and int(query.from_user.id) == int(from_user):
            user = await client.get_users(from_user)
            await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ Aʟʀᴇᴀᴅʏ Aᴠᴀɪʟᴀʙʟᴇ ✅",
                show_alert=True
            )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs ❌", show_alert=True)

    elif query.data.startswith("upalert"):
        ident, from_user = query.data.split("#")
        if query.from_user and int(query.from_user.id) == int(from_user):
            user = await client.get_users(from_user)
            await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ Uᴘʟᴏᴀᴅᴇᴅ 🔼",
                show_alert=True
            )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs ❌", show_alert=True)

    elif query.data.startswith("unalert"):
        ident, from_user = query.data.split("#")
        if query.from_user and int(query.from_user.id) == int(from_user):
            user = await client.get_users(from_user)
            await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ ʀᴇǫᴜᴇꜱᴛ ɪꜱ Uɴᴀᴠᴀɪʟᴀʙʟᴇ ⚠️",
                show_alert=True
            )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ sᴜғғɪᴄɪᴀɴᴛ ʀɪɢʜᴛs ᴛᴏ ᴅᴏ ᴛʜɪs ❌", show_alert=True)

    elif query.data.startswith("hnalert"):
        ident, from_user = query.data.split("#")
        if query.from_user and int(query.from_user.id) == int(from_user):
            user = await client.get_users(from_user)
            await query.answer(
                f"Hᴇʏ {user.first_name}, Tʜɪꜱ ɪꜱ Nᴏᴛ Aᴠᴀɪʟᴀʙʟᴇ ɪɴ Hɪɴᴅɪ ❌",
                show_alert=True
            )
        else:
            await query.answer("Nᴏᴛ ᴀʟʟᴏᴡᴇᴅ — ʏᴏᴜ ᴀʀᴇ ɴᴏᴛ ᴛʜᴇ ʀᴇǫᴜᴇꜱᴛᴇʀ ❌", show_alert=True)

    elif query.data.startswith("nralert"):
        ident, from_user = query.data.split("#")
        if query.from_user and int(query.from_user.id) == int(from_user):
            user = await client.get_users(from_user)
            await query.answer(
                f"Hᴇʏ {user.first_name}, Tʜᴇ Mᴏᴠɪᴇ/ꜱʜᴏᴡ ɪꜱ Nᴏᴛ Rᴇʟᴇᴀꜱᴇᴅ Yᴇᴛ 🆕",
                show_alert=True
            )
        else:
            await query.answer("Yᴏᴜ ᴄᴀɴ'ᴛ ᴅᴏ ᴛʜɪꜱ ᴀꜱ ʏᴏᴜ ᴀʀᴇ ɴᴏᴛ ᴛʜᴇ ᴏʀɪɢɪɴᴀʟ ʀᴇǫᴜᴇꜱᴛᴇʀ ❌", show_alert=True)

    elif query.data.startswith("wsalert"):
        ident, from_user = query.data.split("#")
        if query.from_user and int(query.from_user.id) == int(from_user):
            user = await client.get_users(from_user)
            await query.answer(
                f"Hᴇʏ {user.first_name}, Yᴏᴜʀ Rᴇǫᴜᴇꜱᴛ ᴡᴀꜱ ʀᴇᴊᴇᴄᴛᴇᴅ ᴅᴜᴇ ᴛᴏ ᴡʀᴏɴɢ sᴘᴇʟʟɪɴɢ ❗",
                show_alert=True
            )
        else:
            await query.answer("Yᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ ᴘᴇʀᴍɪssɪᴏɴ ᴛᴏ sᴇᴇ ᴛʜɪꜱ ❌", show_alert=True)

    elif DreamxData.startswith("generate_stream_link"):
        _, file_id = DreamxData.split(":")
        try:
            user_id = query.from_user.id if query.from_user else 0
            username = query.from_user.mention if query.from_user else "Member"
            log_msg = await client.send_cached_media(chat_id=BIN_CHANNEL, file_id=file_id)
            fileName = {quote_plus(get_name(log_msg))}
            dreamx_stream = f"{URL}watch/{str(log_msg.id)}/{quote_plus(get_name(log_msg))}?hash={get_hash(log_msg)}"
            dreamx_download = f"{URL}{str(log_msg.id)}/{quote_plus(get_name(log_msg))}?hash={get_hash(log_msg)}"
            await query.answer(MSG_ALRT)
            await asyncio.sleep(1)
            await log_msg.reply_text(
                text=f"•• ʟɪɴᴋ ɢᴇɴᴇʀᴀᴛᴇᴅ ꜰᴏʀ ɪᴅ #{user_id} \n•• ᴜꜱᴇʀɴᴀᴍᴇ : {username} \n\n•• ᖴᎥᒪᗴ Nᗩᗰᗴ : {fileName}",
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
            await dreamcinezone.delete()
            return
        except Exception as e:
            print(e)
            await query.answer(f"⚠️ SOMETHING WENT WRONG STREAM LINK  \n\n{e}", show_alert=True)
            return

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
        await dreamcinezone.delete()

    elif query.data == "pagesn1":
        await query.answer(text=script.PAGE_TXT, show_alert=True)

    elif query.data == "sinfo":
        await query.answer(text=script.SINFO, show_alert=True)

    elif query.data == "start":
        buttons = [[
            _colored_button("About", style="success", callback_data="about"),
            _colored_button("Close", style="danger", callback_data="close_data"),
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        mention = query.from_user.mention if query.from_user else "Member"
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
        await query.answer(MSG_ALRT)

    elif query.data == "donation":
        buttons = [[
            InlineKeyboardButton('🌲 Sᴇɴᴅ Dᴏɴᴀᴛᴇ Sᴄʀᴇᴇɴsʜᴏᴛ Hᴇʀᴇ', url=OWNER_LNK)
        ], [
            InlineKeyboardButton('⇍ ʙᴀᴄᴋ ⇏', callback_data='about')
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        mention = query.from_user.mention if query.from_user else "Member"
        donation_text = script.DREAMXBOTZ_DONATION.format(mention, QR_CODE, OWNER_UPI_ID)
        try:
            await client.edit_message_media(
                query.message.chat.id,
                query.message.id,
                InputMediaPhoto('https://graph.org/file/99eebf5dbe8a134f548e0.jpg')
            )
        except Exception:
            pass
        try:
            if query.message.photo and len(donation_text) <= 1024:
                await query.message.edit_caption(
                    caption=donation_text,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML
                )
            else:
                await query.message.edit_text(
                    text=donation_text,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML
                )
        except MessageNotModified:
            pass
        await query.answer()

    elif query.data == "help":
        buttons = [[
            InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ʜᴏᴍᴇ ⇋', callback_data='start')
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        await query.message.edit_text(
            text=script.HELP_TXT,
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )

    elif query.data == "about":
        buttons = [[
            InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ʜᴏᴍᴇ ⇋', callback_data='start')
        ]]

        reply_markup = InlineKeyboardMarkup(buttons)

        await query.message.edit_text(
            text=script.ABOUT_TXT.format(temp.U_NAME, temp.B_NAME, OWNER_LNK),
            reply_markup=reply_markup,
            disable_web_page_preview=True,
            parse_mode=enums.ParseMode.HTML
        )

    elif query.data == "give_trial":
        try:
            user_id = query.from_user.id if query.from_user else 0
            has_free_trial = await db.check_trial_status(user_id)
            if has_free_trial:
                await query.answer(
                    "🚸 ʏᴏᴜ'ᴠᴇ ᴀʟʀᴇᴀᴅʏ ᴄʟᴀɪᴍᴇᴅ ʏᴏᴜʀ ꜰʀᴇᴇ ᴛʀɪᴀʟ ᴏɴᴄᴇ !\n\n📌 ᴄʜᴇᴄᴋᴏᴜᴛ ᴏᴜʀ ᴘʟᴀɴꜱ ʙʏ : /plan",
                    show_alert=True
                )
                return
            else:
                await db.give_free_trial(user_id)
                await query.answer("✅ Trial activated!", show_alert=True)

                msg = await client.send_photo(
                    chat_id=query.message.chat.id,
                    photo="https://i.ibb.co/0jC8MSDZ/photo-2025-07-26-10-42-36-7531339283701956616.jpg",
                    caption=(
                        "<b>🥳 ᴄᴏɴɢʀᴀᴛᴜʟᴀᴛɪᴏɴꜱ\n\n"
                        "🎉 ʏᴏᴜ ᴄᴀɴ ᴜsᴇ ꜰʀᴇᴇ ᴛʀɪᴀʟ ꜰᴏʀ <u>5 ᴍɪɴᴜᴛᴇs</u> ꜰʀᴏᴍ ɴᴏᴡ !\n\n"
                        "ɴᴇᴇᴅ ᴘʀᴇᴍɪᴜᴍ 👉🏻 /plan</b>"
                    ),
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("🚀 Buy Premium 🚀", callback_data="premium_info")
                    ]])
                )
                await asyncio.sleep(_resolve_delete_seconds())
                return await msg.delete()
        except Exception:
            logging.exception("Error in give_trial callback")

    elif query.data == "source":
        buttons = [[
            InlineKeyboardButton('Source Code 📜', url='https://t.me/royalkrrishna'),
            InlineKeyboardButton('⇋ ʙᴀᴄᴋ ⇋', callback_data='about')
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        await query.message.edit_text(
            text=script.SOURCE_TXT,
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )

    elif query.data == "ref_point":
        uid = query.from_user.id if query.from_user else 0
        await query.answer(f'You Have: {referdb.get_refer_points(uid)} Refferal points.', show_alert=True)

    elif query.data == "disclaimer":
        btn = [[
            InlineKeyboardButton("⇋ ʙᴀᴄᴋ ⇋", callback_data="about")
        ]]
        reply_markup = InlineKeyboardMarkup(btn)
        await query.message.edit_text(
            text=(script.DISCLAIMER_TXT),
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )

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
            reply_markup = InlineKeyboardMarkup(btn)
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.BPREMIUM_TXT, parse_mode=enums.ParseMode.HTML),
                reply_markup=reply_markup
            )
        except Exception:
            logging.exception("Exception in 'premium_info' callback")

    elif query.data == "buy_info":
        try:
            btn = [[
                InlineKeyboardButton('ꜱᴛᴀʀ', callback_data='star_info'),
                InlineKeyboardButton('ᴜᴘɪ', callback_data='upi_info')
            ], [
                InlineKeyboardButton('⇋ ʙᴀᴄᴋ ᴛᴏ ᴘʀᴇᴍɪᴜᴍ ⇋', callback_data='premium_info')
            ]]
            reply_markup = InlineKeyboardMarkup(btn)
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.PREMIUM_TEXT, parse_mode=enums.ParseMode.HTML),
                reply_markup=reply_markup
            )
        except Exception:
            logging.exception("Exception in 'buy_info' callback")

    elif query.data == "upi_info":
        try:
            btn = [[
                InlineKeyboardButton('• ꜱᴇɴᴅ  ᴘᴀʏᴍᴇɴᴛ ꜱᴄʀᴇᴇɴꜱʜᴏᴛ •', url=OWNER_LNK),
            ], [
                InlineKeyboardButton('⇋ ʙᴀᴄᴋ ⇋', callback_data='buy_info')
            ]]
            reply_markup = InlineKeyboardMarkup(btn)
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.PREMIUM_UPI_TEXT.format(OWNER_UPI_ID), parse_mode=enums.ParseMode.HTML),
                reply_markup=reply_markup
            )
        except Exception:
            logging.exception("Exception in 'upi_info' callback")

    elif query.data == "star_info":
        try:
            btn = [
                InlineKeyboardButton(f"{stars}⭐", callback_data=f"buy_{stars}")
                for stars, days in STAR_PREMIUM_PLANS.items()
            ]
            buttons = [btn[i:i + 2] for i in range(0, len(btn), 2)]
            buttons.append([InlineKeyboardButton("⋞ ʙᴀᴄᴋ", callback_data="buy_info")])
            reply_markup = InlineKeyboardMarkup(buttons)
            await client.edit_message_media(
                chat_id=query.message.chat.id,
                message_id=query.message.id,
                media=InputMediaPhoto(media=SUBSCRIPTION, caption=script.PREMIUM_STAR_TEXT, parse_mode=enums.ParseMode.HTML),
                reply_markup=reply_markup
            )
        except Exception:
            logging.exception("Exception in 'star' callback")

    elif query.data.startswith("grp_pm"):
        _, grp_id = query.data.split("#")
        user_id = query.from_user.id if query.from_user else None
        if not await is_check_admin(client, int(grp_id), user_id):
            return await query.answer(script.NT_ADMIN_ALRT_TXT, show_alert=True)

        btn = await group_setting_buttons(int(grp_id))
        dreamx = await client.get_chat(int(grp_id))
        await query.message.edit(text=f"ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ɢʀᴏᴜᴘ ꜱᴇᴛᴛɪɴɢꜱ ✅\nɢʀᴏᴜᴘ ɴᴀᴍᴇ - '{dreamx.title}'</b>⚙", reply_markup=InlineKeyboardMarkup(btn))

    elif query.data.startswith("removegrp"):
        user_id = query.from_user.id if query.from_user else 0
        data = query.data
        grp_id = int(data.split("#")[1])
        if not await is_check_admin(client, grp_id, user_id):
            return await query.answer(script.NT_ADMIN_ALRT_TXT, show_alert=True)
        await db.remove_group_connection(grp_id, user_id)
        await query.answer("Group removed from your connections.", show_alert=True)
        connected_groups = await db.get_connected_grps(user_id)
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

    elif query.data.startswith("setgs"):
        ident, set_type, status, grp_id = query.data.split("#")
        userid = query.from_user.id if query.from_user else None
        if not await is_check_admin(client, int(grp_id), userid):
            await query.answer(script.NT_ADMIN_ALRT_TXT, show_alert=True)
            return
        if status == "True":
            await save_group_settings(int(grp_id), set_type, False)
            await query.answer("ᴏꜰꜰ ✗")
        else:
            await save_group_settings(int(grp_id), set_type, True)
            await query.answer("ᴏɴ ✓")
        settings = await get_settings(int(grp_id))
        if settings is not None:
            btn = await group_setting_buttons(int(grp_id))
            reply_markup = InlineKeyboardMarkup(btn)
            await query.message.edit_reply_markup(reply_markup)
    await query.answer(MSG_ALRT)


async def auto_filter(
    client,
    msg,
    spoll=False,
    skip_picker=False,
    direct_search=None,
    direct_files=None,
    base_pool_files=None,
    initial_quality=None,
):
    try:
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
                    search = message_text.lower()

                    find = search.split(" ")
                    search = ""
                    removes = ["in", "upload", "series", "full",
                               "horror", "thriller", "mystery", "print", "file"]
                    for x in find:
                        if x in removes:
                            continue
                        else:
                            search = search + x + " "
                    search = re.sub(r"\b(pl(i|e)*?(s|z+|ease|se|ese|(e+)s(e)?)|((send|snd|giv(e)?|gib)(\sme)?)|movie(s)?|new|latest|bro|bruh|broh|helo|that|find|dubbed|link|venum|iruka|pannunga|pannungga|anuppunga|anupunga|anuppungga|anupungga|film|undo|kitti|kitty|tharu|kittumo|kittum|movie|any(one)|with\ssubtitle(s)?)", "", search, flags=re.IGNORECASE)
                    search = re.sub(r"\s+", " ", search).strip()
                    search = search.replace("-", " ")
                    search = search.replace(":", "")

                    try:
                        settings = await get_settings(message.chat.id) or {}
                    except Exception:
                        settings = {}

                    files, offset, total_results = await get_ordered_page_files(
                        message.chat.id,
                        search,
                        offset=0,
                        settings=settings,
                        cache_key=key,
                    )

                    if not files:
                        await send_no_files_log(client, message, search or message.text)
                        if settings.get("spell_check", True):
                            is_misspelled = await ai_spell_check(chat_id=message.chat.id, wrong_name=search)
                            if is_misspelled:
                                message.text = is_misspelled
                                return await auto_filter(client, message)
                        return await advantage_spell_chok(client, message)

                    if not skip_picker:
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
            await msg.message.delete()

        _cache_set(FRESH, key, search)
        temp.GETALL[key] = files
        req_user_id = message.from_user.id if message.from_user else 0
        if req_user_id:
            temp.SHORT[req_user_id] = message.chat.id

        if base_pool_files:
            _cache_set(BASE_SEARCH_POOL_CACHE, key, list(base_pool_files))
        elif direct_files:
            _cache_set(BASE_SEARCH_POOL_CACHE, key, list(direct_files))

        detected_season = None
        for f in (base_pool_files or direct_files or files or []):
            s_val = _extract_file_season(f)
            if s_val is not None:
                detected_season = s_val
                break

        if initial_quality:
            q_init = str(initial_quality).lower().strip()
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": q_init,
                "language": None,
                "locked_quality": q_init,
                "season": detected_season,
            }
        else:
            ACTIVE_RESULT_FILTERS[key] = {
                "quality": None,
                "language": None,
                "locked_quality": None,
                "season": detected_season,
            }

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
        k = await message.reply(
            NO_RESULTS_TEXT,
            reply_markup=build_no_results_keyboard(search),
            parse_mode=enums.ParseMode.HTML,
        )
        asyncio.create_task(_delete_pair(k, message, 60))
        return
    if not movies:
        k = await message.reply_text(
            text=NO_RESULTS_TEXT,
            reply_markup=build_no_results_keyboard(search),
            parse_mode=enums.ParseMode.HTML,
        )
        asyncio.create_task(_delete_pair(k, message, 60))
        return
    user = message.from_user.id if message.from_user else 0
    buttons = [
        [InlineKeyboardButton(text=movie.get('title'), callback_data=f"spol#{movie.movieID}#{user}")
         ] for movie in movies]

    buttons.append([InlineKeyboardButton(
        text="🚫 ᴄʟᴏsᴇ 🚫", callback_data='close_data')])
    d = await message.reply_text(text=script.CUDNT_FND.format(message.from_user.mention if message.from_user else "Member"), reply_markup=InlineKeyboardMarkup(buttons))
    asyncio.create_task(_delete_pair(d, message, 60))