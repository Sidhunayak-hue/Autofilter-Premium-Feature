import re
import logging
import asyncio
from datetime import datetime
from collections import defaultdict
from plugins.Dreamxfutures.Imdbposter import get_movie_detailsx, fetch_image, get_movie_details
from database.users_chats_db import db
from pyrogram import Client, filters, enums
from pyrogram.enums import ButtonStyle
from info import CHANNELS, MOVIE_UPDATE_CHANNEL, LINK_PREVIEW, ABOVE_PREVIEW, BAD_WORDS, LANDSCAPE_POSTER, TMDB_POSTER
from Script import script
from database.ia_filterdb import save_file
from database.language_autopost import post_language_movie_update
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from utils import temp
from pymongo.errors import PyMongoError, DuplicateKeyError
from pyrogram.errors import MessageIdInvalid, MessageNotModified, FloodWait
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# Precomputed sets for faster lookups
IGNORE_WORDS = {
    "rarbg", "dub", "sub", "sample", "mkv", "aac", "combined", "ofcl",
    "action", "adventure", "animation", "biography", "comedy", "crime",
    "documentary", "drama", "family", "fantasy", "film-noir", "history",
    "horror", "music", "musical", "mystery", "romance", "sci-fi", "sport",
    "thriller", "war", "western", "hdcam", "hdtc", "camrip", "ts", "tc",
    "telesync", "dvdscr", "dvdrip", "predvd", "webrip", "web-dl", "tvrip",
    "hdtv", "web dl", "webdl", "bluray", "brrip", "bdrip", "360p", "480p",
    "720p", "1080p", "2160p", "4k", "1440p", "", "240p", "140p", "hevc",
    "hdrip", "hin", "hindi", "tam", "tamil", "kan", "kannada", "tel", "telugu",
    "mal", "malayalam", "eng", "english", "pun", "punjabi", "ben", "bengali",
    "mar", "marathi", "guj", "gujarati", "urd", "urdu", "kor", "korean", "jpn",
    "japanese", "nf", "netflix", "sonyliv", "sony", "sliv", "amzn", "prime",
    "primevideo", "hotstar", "zee5", "jio", "jhs", "aha", "TrollerMawa", "-",
    "apple", "TrollerMawa_Ofcl", "sunnxt", "Ofcl"
} | BAD_WORDS

ALLOWED_QUALITIES = ("540p", "480p", "720p", "1080p")

MOVIE_AUTOPOST_TEXT = (
    "🎬 <b>{title}</b> <b>{year}</b>\n\n"
    "🔊 <b>Audio: {languages}</b>\n"
    "🎞️ <b>Quality: {qualities}</b>\n"
    "📝 <b>Subtitles: English</b>\n"
    "📤 <b>Uploaded By : @TrollerMawa_Ofcl</b>\n\n"
    "<b>_____________________________</b>\n\n"
    "⚡️<b>Available Now</b>\n"
    "▶️<b>Watch It In VCL Player App</b>\n"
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
    "▶️<b>Watch It In VCL Player App</b>\n"
    "👇<b>Get The F!les</b>"
)

# Constants
CAPTION_LANGUAGES = {
    "hin": "Hindi", "hindi": "Hindi",
    "tam": "Tamil", "tamil": "Tamil",
    "kan": "Kannada", "kannada": "Kannada",
    "tel": "Telugu", "telugu": "Telugu",
    "mal": "Malayalam", "malayalam": "Malayalam",
    "eng": "English", "english": "English",
    "pun": "Punjabi", "punjabi": "Punjabi",
    "ben": "Bengali", "bengali": "Bengali",
    "mar": "Marathi", "marathi": "Marathi",
    "guj": "Gujarati", "gujarati": "Gujarati",
    "urd": "Urdu", "urdu": "Urdu",
    "kor": "Korean", "korean": "Korean",
    "jpn": "Japanese", "japanese": "Japanese",
}

OTT_PLATFORMS = {
    "nf": "Netflix", "netflix": "Netflix",
    "sonyliv": "SonyLiv", "sony": "SonyLiv", "sliv": "SonyLiv",
    "amzn": "Amazon Prime Video", "prime": "Amazon Prime Video", "primevideo": "Amazon Prime Video",
    "hotstar": "Disney+ Hotstar", "zee5": "Zee5",
    "jio": "JioHotstar", "jhs": "JioHotstar",
    "aha": "Aha", "hbo": "HBO Max", "paramount": "Paramount+",
    "apple": "Apple TV+", "hoichoi": "Hoichoi", "sunnxt": "Sun NXT", "viki": "Viki"
}

STANDARD_GENRES = {
    'Action', 'Adventure', 'Animation', 'Biography', 'Comedy', 'Crime', 'Documentary',
    'Drama', 'Family', 'Fantasy', 'Film-Noir', 'History', 'Horror', 'Music',
    'Musical', 'Mystery', 'Romance', 'Sci-Fi', 'Sport', 'Thriller', 'War', 'Western'
}

# Precompiled regex patterns
CLEAN_PATTERN = re.compile(r'@[^ \n\r\t\.,:;!?()\[\]{}<>\\/"\'=_%]+|\bwww\.[^\s\]\)]+|\([\@^]+\)|\[[\@^]+\]')
NORMALIZE_PATTERN = re.compile(r"[._]+|[()\[\]{}:;'–!,.?_]")
QUALITY_PATTERN = re.compile(
    r"\b(?:HDCam|HDTC|CamRip|TS|TC|TeleSync|DVDScr|DVDRip|PreDVD|"
    r"WEBRip|WEB-DL|TVRip|HDTV|WEB DL|WebDl|BluRay|BRRip|BDRip|"
    r"360p|480p|720p|1080p|2160p|4K|1440p|540p|240p|140p|HEVC|HDRip)\b",
    re.IGNORECASE
)
YEAR_PATTERN = re.compile(r"(?<![A-Za-z0-9])(?:19|20)\d{2}(?![A-Za-z0-9])")
RANGE_REGEX = re.compile(r'\bS(\d{1,2})[^\w\n\r]*E(?:p(?:isode)?)?0*(\d{1,2})\s*(?:to|-)\s*(?:E(?:p(?:isode)?)?)?0*(\d{1,2})', re.IGNORECASE)
SINGLE_REGEX = re.compile(r'\bS(\d{1,2})[^\w\n\r]*E(?:p(?:isode)?)?0*(\d{1,3})', re.IGNORECASE)
NAMED_REGEX = re.compile(r'Season\s*0*(\d{1,2})[\s\-,:]*Ep(?:isode)?\s*0*(\d{1,3})', re.IGNORECASE)
EP_ONLY_RANGE = re.compile(r'\b(?:EP|Episode)0*(\d{1,3})\s*-\s*0*(\d{1,3})\b', re.IGNORECASE)


MEDIA_FILTER = filters.document | filters.video | filters.audio
locks = defaultdict(asyncio.Lock)
pending_updates = {}


def _build_autopost_buttons(base_name: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            'ɢᴇᴛ ғɪʟᴇs',
            url=f"https://t.me/{temp.U_NAME}?start=getfile-{base_name.replace(' ', '-')}",
            style=ButtonStyle.PRIMARY,
        )
    ]])


def clean_mentions_links(text: str) -> str:
    return CLEAN_PATTERN.sub("", text or "").strip()


def normalize(s: str) -> str:
    s = NORMALIZE_PATTERN.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def remove_ignored_words(text: str) -> str:
    IGNORE_WORDS_LOWER = {w.lower() for w in IGNORE_WORDS}
    return " ".join(word for word in text.split() if word.lower() not in IGNORE_WORDS_LOWER)


def get_qualities(text: str) -> str:
    qualities = QUALITY_PATTERN.findall(text)
    found = []
    for q in qualities:
        ql = q.lower()
        if ql in ALLOWED_QUALITIES and ql not in found:
            found.append(ql)
    return ", ".join(found) if found else "N/A"


def extract_ott_platform(text: str) -> str:
    text = text.lower()
    platforms = {plat for key, plat in OTT_PLATFORMS.items() if key in text}
    return " | ".join(platforms) if platforms else "N/A"


def extract_season_episode(filename: str) -> Tuple[Optional[int], Optional[str]]:
    if m := EP_ONLY_RANGE.search(filename):
        return 1, f"{int(m.group(1))}-{int(m.group(2))}"
    for pattern in (RANGE_REGEX, SINGLE_REGEX, NAMED_REGEX):
        if m := pattern.search(filename):
            season = int(m.group(1))
            if pattern == RANGE_REGEX:
                ep = f"{m.group(2)}-{m.group(3)}"
            else:
                ep = m.group(2)
            return season, ep
    return None, None


def schedule_update(bot, base_name, delay=5):
    if handle := pending_updates.get(base_name):
        if not handle.cancelled():
            handle.cancel()

    loop = asyncio.get_event_loop()
    pending_updates[base_name] = loop.call_later(
        delay,
        lambda: asyncio.create_task(update_movie_message(bot, base_name))
    )


def extract_media_info(filename: str, caption: str):
    filename = normalize(clean_mentions_links(filename).title())
    caption_clean = clean_mentions_links(caption).lower() if caption else ""
    unified = f"{caption_clean} {filename.lower()}".strip()

    season = episode = year = None
    tag = "#MOVIE"
    processed_raw = base_raw = filename
    quality = get_qualities(caption_clean)
    if quality == "N/A":
        quality = get_qualities(filename.lower())
    ott_platform = extract_ott_platform(f"{filename} {caption_clean}")

    lang_keys = {k for k in CAPTION_LANGUAGES if k in caption_clean or k in filename.lower()}
    language = ", ".join(sorted({CAPTION_LANGUAGES[k] for k in lang_keys})) if lang_keys else "N/A"

    season, episode = extract_season_episode(filename)
    if season is not None:
        tag = "#SERIES"
        if m := (RANGE_REGEX.search(filename) or SINGLE_REGEX.search(filename) or NAMED_REGEX.search(filename) or EP_ONLY_RANGE.search(filename)):
            match_str = m.group(0)
            start_idx = filename.lower().find(match_str.lower())
            end_idx = start_idx + len(match_str)
            processed_raw = filename[:end_idx]
            base_raw = filename[:start_idx]
            if year_match := YEAR_PATTERN.search(filename.lower()[end_idx:]):
                y = year_match.group(0)
                yi = filename.lower().find(y, end_idx)
                if yi != -1:
                    processed_raw = filename[:yi + 4]
                    base_raw += f" {y}"
    else:
        if year_match := YEAR_PATTERN.search(unified):
            year = year_match.group(0)
            year_idx = filename.lower().find(year.lower())
            if year_idx != -1:
                processed_raw = filename[:year_idx + 4]
                base_raw = processed_raw
        else:
            if qual_match := QUALITY_PATTERN.search(unified):
                qual_str = qual_match.group(0)
                qual_idx = filename.lower().find(qual_str.lower())
                if qual_idx != -1:
                    processed_raw = filename[:qual_idx]
                    base_raw = processed_raw

    base_name = normalize(remove_ignored_words(normalize(base_raw)))
    if year and year not in base_name:
        base_name += f" {year}"

    if base_name.endswith(")"):
        base_name = re.sub(r"\s+\(\d{4}\)$", "", base_name)
        if year:
            base_name += f" ({year})"

    return {
        "processed": normalize(processed_raw),
        "base_name": base_name,
        "tag": tag,
        "season": season,
        "episode": episode,
        "year": year,
        "quality": quality,
        "ott_platform": ott_platform,
        "language": language
    }



@Client.on_message(filters.chat(CHANNELS) & MEDIA_FILTER)
async def media_handler(bot, message):
    media = next(
        (
            getattr(message, ft)
            for ft in ("document", "video", "audio")
            if getattr(message, ft, None)
        ),
        None
    )

    if not media:
        return

    media.file_type = next(
        ft for ft in ("document", "video", "audio")
        if getattr(message, ft, None)
    )
    media.caption = message.caption or ""

    success, info = await save_file(
        media,
        source_chat_id=message.chat.id,
        source_message_id=message.id
    )

    if not success:
        return

    try:
        from plugins.notify_me import notify_matching_requests
        await notify_matching_requests(bot, media.file_name or "")
    except Exception:
        logger.exception("Notify Me processing failed after channel indexing")

    # Independent language-channel routing. This does not depend on or alter
    # the existing single-channel movie-update setting.
    try:
        language_media_info = extract_media_info(
            media.file_name or "",
            media.caption,
        )
        await post_language_movie_update(
            bot,
            language_media_info,
            message.chat.id,
            message.id,
            media.file_name or "",
            media.caption,
        )
    except Exception:
        logger.exception("Independent language movie autopost failed")

    try:
        if await db.movie_update_status(bot.me.id):
            await process_and_send_update(
                bot,
                media.file_name,
                media.caption
            )
    except Exception:
        logger.exception("Error processing media")



async def process_and_send_update(bot, filename, caption):
    try:
        media_info = extract_media_info(filename, caption)
        base_name = media_info["base_name"]
        processed = media_info["processed"]

        lock = locks[base_name]
        async with lock:
            await _process_with_lock(bot, filename, caption, media_info, base_name, processed)
    except PyMongoError as e:
        logger.error("Database error: %s", e)
    except Exception as e:
        logger.exception("Processing failed: %s", e)


async def get_best_movie_details(base_name):
    """Try TMDB first (when enabled), then IMDb; tolerate missing poster data."""
    queries = [base_name]
    series_title = re.sub(r"\s+S\d{1,2}\s*E\d{1,2}.*$", "", base_name, flags=re.IGNORECASE).strip()
    if series_title and series_title.casefold() != base_name.casefold():
        queries.append(series_title)

    tmdb_details = {}
    if TMDB_POSTER:
        for query in queries:
            try:
                result = await get_movie_detailsx(query)
                if isinstance(result, dict) and not result.get("error"):
                    tmdb_details = result
                    if tmdb_details.get("poster_url"):
                        break
            except Exception:
                logger.exception("TMDB lookup failed for %r", query)

    imdb_details = {}
    if not tmdb_details.get("poster_url"):
        for query in queries:
            try:
                result = await get_movie_details(query)
                if isinstance(result, dict):
                    imdb_details = result
                    if imdb_details.get("poster_url"):
                        break
            except Exception:
                logger.exception("IMDb lookup failed for %r", query)

    details = dict(imdb_details)
    details.update(tmdb_details)
    details["poster_url"] = tmdb_details.get("poster_url") or imdb_details.get("poster_url")
    details["url"] = details.get("url") or imdb_details.get("url")
    details["tmdb_url"] = details.get("tmdb_url") or tmdb_details.get("tmdb_url")
    return details


async def _process_with_lock(bot, filename, caption, media_info, base_name, processed):
    if not hasattr(db, 'movie_updates'):
        db.movie_updates = db.db.movie_updates

    movie_doc = await db.movie_updates.find_one({"_id": base_name})
    file_data = {
        "filename": filename,
        "processed": processed,
        "quality": media_info["quality"],
        "language": media_info["language"],
        "ott_platform": media_info["ott_platform"],
        "timestamp": datetime.now(),
        "tag": media_info["tag"],
        "season": media_info["season"],
        "episode": media_info["episode"]
    }

    if not movie_doc:
        details = await get_best_movie_details(base_name)

        raw_genres = details.get("genres", "N/A")
        if isinstance(raw_genres, str):
            genre_list = [g.strip() for g in raw_genres.split(",")]
            genres = ", ".join(g for g in genre_list if g in STANDARD_GENRES) or "N/A"
        else:
            genres = ", ".join(g for g in raw_genres if g in STANDARD_GENRES) or "N/A"
        movie_doc = {
            "_id": base_name,
            "files": [file_data],
            "poster_url": details.get("poster_url"),
            "genres": genres,
            "rating": details.get("rating", "N/A"),
            "imdb_url": details.get("tmdb_url") or details.get("url", ""),
            "year": media_info["year"] or details.get("year"),
            "tag": media_info["tag"],
            "ott_platform": media_info["ott_platform"],
            "message_id": None,
            "is_photo": False
        }
        try:
            await db.movie_updates.insert_one(movie_doc)
            await send_movie_update(bot, base_name)
            movie_doc = await db.movie_updates.find_one({"_id": base_name})
        except DuplicateKeyError:
            movie_doc = await db.movie_updates.find_one({"_id": base_name})
            if movie_doc:
                if any(f["filename"] == filename for f in movie_doc["files"]):
                    return
                await db.movie_updates.update_one(
                    {"_id": base_name},
                    {"$push": {"files": file_data}}
                )
                movie_doc["files"].append(file_data)
                schedule_update(bot, base_name)
    else:
        if any(f["filename"] == filename for f in movie_doc["files"]):
            return
        await db.movie_updates.update_one(
            {"_id": base_name},
            {"$push": {"files": file_data}}
        )
        movie_doc["files"].append(file_data)

        if not movie_doc.get("poster_url"):
            refreshed = await get_best_movie_details(base_name)
            poster_url = refreshed.get("poster_url")
            if poster_url:
                await db.movie_updates.update_one(
                    {"_id": base_name},
                    {"$set": {"poster_url": poster_url}}
                )
                movie_doc["poster_url"] = poster_url
                old_message_id = movie_doc.get("message_id")
                if old_message_id and not movie_doc.get("is_photo", False):
                    try:
                        await bot.delete_messages(MOVIE_UPDATE_CHANNEL, old_message_id)
                    except Exception:
                        logger.warning("Could not replace previous text-only movie post for %s", base_name)
                    await db.movie_updates.update_one(
                        {"_id": base_name},
                        {"$set": {"message_id": None, "is_photo": False}}
                    )
                    movie_doc["message_id"] = None

        if movie_doc.get("poster_url") and not movie_doc.get("message_id"):
            await send_movie_update(bot, base_name)
        else:
            schedule_update(bot, base_name)


async def send_movie_update(bot, base_name):
    max_retries = 3
    for attempt in range(max_retries):
        try:
            movie_doc = await db.movie_updates.find_one({"_id": base_name})
            if not movie_doc:
                return None

            text = generate_movie_message(movie_doc, base_name)
            buttons = _build_autopost_buttons(base_name)

            resized_poster = None
            if movie_doc.get("poster_url") and not LINK_PREVIEW:
                resized_poster = await fetch_image(movie_doc["poster_url"])

            if resized_poster is not None and not LINK_PREVIEW:
                msg = await bot.send_photo(
                    chat_id=MOVIE_UPDATE_CHANNEL,
                    photo=resized_poster,
                    caption=text,
                    reply_markup=buttons,
                    parse_mode=enums.ParseMode.HTML
                )
                is_photo = True
            else:
                send_params = {
                    "chat_id": MOVIE_UPDATE_CHANNEL,
                    "text": text,
                    "reply_markup": buttons,
                    "parse_mode": enums.ParseMode.HTML
                }
                if movie_doc.get("poster_url") and LINK_PREVIEW:
                    send_params["invert_media"] = ABOVE_PREVIEW
                msg = await bot.send_message(**send_params)
                is_photo = False

            await db.movie_updates.update_one(
                {"_id": base_name},
                {"$set": {"message_id": msg.id, "is_photo": is_photo}}
            )
            return msg
        except FloodWait as e:
            wait_time = e.value + 2
            await asyncio.sleep(wait_time)
        except Exception as e:
            logger.error(f"Failed to send movie update: {e}")
            break
    return None


async def update_movie_message(bot, base_name):
    try:
        movie_doc = await db.movie_updates.find_one({"_id": base_name})
        if not movie_doc:
            return

        text = generate_movie_message(movie_doc, base_name)
        buttons = _build_autopost_buttons(base_name)

        message_id = movie_doc.get("message_id")
        is_photo = movie_doc.get("is_photo", False)

        if not message_id:
            await send_movie_update(bot, base_name)
            return

        try:
            if is_photo:
                await bot.edit_message_caption(
                    chat_id=MOVIE_UPDATE_CHANNEL,
                    message_id=message_id,
                    caption=text,
                    reply_markup=buttons,
                    parse_mode=enums.ParseMode.HTML
                )
            else:
                await bot.edit_message_text(
                    chat_id=MOVIE_UPDATE_CHANNEL,
                    message_id=message_id,
                    text=text,
                    reply_markup=buttons,
                    parse_mode=enums.ParseMode.HTML,
                    invert_media=ABOVE_PREVIEW,
                    disable_web_page_preview=not LINK_PREVIEW
                )
            return
        except (MessageIdInvalid, MessageNotModified):
            pass
        except Exception:
            try:
                await bot.delete_messages(
                    chat_id=MOVIE_UPDATE_CHANNEL,
                    message_ids=message_id
                )
                await db.movie_updates.update_one(
                    {"_id": base_name},
                    {"$set": {"message_id": None, "is_photo": False}}
                )
            except Exception:
                pass
            await send_movie_update(bot, base_name)
    except Exception as e:
        logger.error(f"Failed to update movie message: {e}")


def generate_movie_message(movie_doc, base_name):
    all_qualities = set()
    all_languages = set()
    all_tags = set()
    seasons_found = set()

    for file in movie_doc["files"]:
        if file.get("quality") and file["quality"] != "N/A":
            for q in file["quality"].split(","):
                ql = q.strip().lower()
                if ql in ALLOWED_QUALITIES:
                    all_qualities.add(ql)
        if file.get("language") and file["language"] != "N/A":
            all_languages.update(l.strip() for l in file["language"].split(",") if l.strip())
        if file.get("tag"):
            all_tags.add(file["tag"])
        if file.get("season") is not None:
            seasons_found.add(int(file["season"]))

    is_series = ("#SERIES" in all_tags) or (movie_doc.get("tag") == "#SERIES") or bool(seasons_found)

    clean_title = re.sub(r"\s*\(?(?:19|20)\d{2}\)?\s*$", "", base_name).strip() or base_name
    filtered_qualities = [q for q in ALLOWED_QUALITIES if q in all_qualities]
    quality_str = " • ".join(filtered_qualities) if filtered_qualities else "N/A"
    language_str = ", ".join(sorted(all_languages)) if all_languages else "N/A"

    if is_series:
        if seasons_found:
            season_str = ", ".join(f"S{s:02d}" for s in sorted(seasons_found))
        else:
            season_str = "S01"
        return SERIES_AUTOPOST_TEXT.format(
            title=clean_title,
            season=season_str,
            languages=language_str,
            qualities=quality_str,
        )

    year_val = movie_doc.get("year")
    if not year_val:
        ym = YEAR_PATTERN.search(base_name)
        year_val = ym.group(0) if ym else ""

    return MOVIE_AUTOPOST_TEXT.format(
        title=clean_title,
        year=str(year_val).strip(),
        languages=language_str,
        qualities=quality_str,
    )