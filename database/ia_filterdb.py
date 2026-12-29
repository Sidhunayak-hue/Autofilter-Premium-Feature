import logging
import re
import base64
import asyncio

from struct import pack
from datetime import datetime, timedelta
from collections import defaultdict
from typing import Dict, List

from pyrogram.file_id import FileId
from pymongo.errors import DuplicateKeyError
from umongo import Instance, Document, fields
from motor.motor_asyncio import AsyncIOMotorClient
from marshmallow import ValidationError

from info import *
from utils import get_settings, save_group_settings
from database.search_query_utils import (
    normalize_search_punctuation,
    build_search_tokens,
)


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


# =========================================================
# DATABASE CONNECTION
# =========================================================

_db_stats_cache = {
    "timestamp": None,
    "primary_size": 0.0
}

client = AsyncIOMotorClient(DATABASE_URI)
db = client[DATABASE_NAME]
instance = Instance.from_db(db)

client2 = AsyncIOMotorClient(DATABASE_URI2)
db2 = client2[DATABASE_NAME]
instance2 = Instance.from_db(db2)


# =========================================================
# LANGUAGE ALIASES
# =========================================================

REGIONAL_LANGUAGE_ALIASES = {
    "telugu": ["telugu", "tel"],
    "tel": ["telugu", "tel"],

    "tamil": ["tamil", "tam"],
    "tam": ["tamil", "tam"],

    "malayalam": ["malayalam", "mal"],
    "mal": ["malayalam", "mal"],

    "kannada": ["kannada", "kan"],
    "kan": ["kannada", "kan"],

    "hindi": ["hindi", "hin"],
    "hin": ["hindi", "hin"],

    "english": ["english", "eng"],
    "eng": ["english", "eng"],
}


# =========================================================
# QUALITY ALIASES
# =========================================================

QUALITY_ALIASES = {
    "480p": ["480p", "480"],
    "720p": ["720p", "720"],
    "1080p": ["1080p", "1080"],
    "2160p": ["2160p", "2160", "4k", "uhd"],
    "4k": ["4k", "2160p", "2160", "uhd"],
    "uhd": ["uhd", "4k", "2160p", "2160"],
    "fhd": ["fhd", "1080p", "1080", "full hd"],
    "full hd": ["full hd", "fhd", "1080p", "1080"],
}


# =========================================================
# SEARCH NOISE WORDS
# =========================================================

SEARCH_NOISE_WORDS = {
    "rarbg", "dub", "dubbed", "sub", "subs",
    "subtitle", "subtitles", "esub",
    "sample", "mkv", "mp4", "avi",
    "aac", "ac3", "eac3", "dts",
    "hevc", "x264", "x265",
    "hdcam", "hdtc", "camrip",
    "ts", "tc", "telesync",
    "dvdscr", "dvdrip", "predvd",
    "webrip", "web-dl", "webdl",
    "tvrip", "hdtv", "bluray",
    "brrip", "bdrip", "hdrip",
    "ofcl", "official", "movie",
    "movies", "series", "with",
    "and", "in"
}


# =========================================================
# =========================================================
# DATABASE DOCUMENTS
# =========================================================

@instance.register
class Media(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)
    search_tokens = fields.ListField(fields.StrField(), allow_none=True)

    # ThunderF2L source information
    source_chat_id = fields.IntField(allow_none=True)
    source_message_id = fields.IntField(allow_none=True)

    class Meta:
        indexes = ("$file_name", "search_tokens")
        collection_name = COLLECTION_NAME


@instance2.register
class Media2(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)
    search_tokens = fields.ListField(fields.StrField(), allow_none=True)

    # ThunderF2L source information
    source_chat_id = fields.IntField(allow_none=True)
    source_message_id = fields.IntField(allow_none=True)

    class Meta:
        indexes = ("$file_name", "search_tokens")
        collection_name = COLLECTION_NAME



# =========================================================
# DATABASE SIZE
# =========================================================

async def check_db_size(database):

    try:
        now = datetime.utcnow()

        cache_stale = (
            _db_stats_cache["timestamp"] is None
            or now - _db_stats_cache["timestamp"] > timedelta(minutes=10)
        )

        if not cache_stale:
            return _db_stats_cache["primary_size"]

        stats = await database.command("dbstats")

        logical_size = stats.get("dataSize", 0)
        index_size = stats.get("indexSize", 0)

        size_mb = (logical_size + index_size) / (1024 * 1024)

        _db_stats_cache["primary_size"] = size_mb
        _db_stats_cache["timestamp"] = now

        return size_mb

    except Exception:
        logger.exception("Error checking database size")
        return 0


# =========================================================
# FILE ID FUNCTIONS
# =========================================================

def encode_file_id(s: bytes) -> str:

    result = b""
    zero_count = 0

    for byte in s + bytes([22]) + bytes([4]):

        if byte == 0:
            zero_count += 1

        else:
            if zero_count:
                result += b"\x00" + bytes([zero_count])
                zero_count = 0

            result += bytes([byte])

    return base64.urlsafe_b64encode(result).decode().rstrip("=")


def encode_file_ref(file_ref: bytes) -> str:

    return base64.urlsafe_b64encode(file_ref).decode().rstrip("=")


def unpack_new_file_id(new_file_id):

    decoded = FileId.decode(new_file_id)

    file_id = encode_file_id(
        pack(
            "<iiqq",
            int(decoded.file_type),
            decoded.dc_id,
            decoded.media_id,
            decoded.access_hash
        )
    )

    file_ref = encode_file_ref(decoded.file_reference)

    return file_id, file_ref


# =========================================================
# SAVE FILE
# =========================================================

async def save_file(media, source_chat_id=None, source_message_id=None):
    """Save Telegram media with its original source message reference."""

    try:
        file_id, file_ref = unpack_new_file_id(media.file_id)

        file_name = re.sub(
            r"[_\-\.#+$%^&*()!~`,;:\"'?/<>\[\]{}=|\\]",
            " ",
            str(media.file_name)
        )

        file_name = re.sub(r"\s+", " ", file_name).strip()
        caption = None
        if media.caption and INDEX_CAPTION:
            try:
                caption = media.caption.html
            except Exception:
                caption = str(media.caption)

        indexed_tokens = build_search_tokens(file_name, caption)
        # Do not erase previously stored caption tokens when Telegram sends
        # a duplicate media item without a caption (or caption indexing is off).
        metadata_update = {}
        if caption is not None:
            metadata_update.update({
                "caption": caption,
                "search_tokens": indexed_tokens,
            })
        if source_chat_id is not None and source_message_id is not None:
            metadata_update.update({
                "source_chat_id": int(source_chat_id),
                "source_message_id": int(source_message_id),
            })

        save_media = Media
        target_db = "Primary"

        if MULTIPLE_DB:
            try:
                exists = await Media.count_documents(
                    {"file_id": file_id},
                    limit=1
                )

                if exists:
                    if metadata_update:
                        await Media.collection.update_one(
                            {"_id": file_id},
                            {"$set": metadata_update}
                        )
                    logger.info(
                        f"[SKIP] '{file_name}' already in Primary DB; caption/search metadata refreshed."
                    )
                    return False, 0

                secondary_exists = await Media2.count_documents(
                    {"file_id": file_id},
                    limit=1
                )
                if secondary_exists:
                    if metadata_update:
                        await Media2.collection.update_one(
                            {"_id": file_id},
                            {"$set": metadata_update}
                        )
                    logger.info(
                        f"[SKIP] '{file_name}' already in Secondary DB; caption/search metadata refreshed."
                    )
                    return False, 0

                primary_size = await check_db_size(db)
                if primary_size >= 407:
                    save_media = Media2
                    target_db = "Secondary"

                    logger.warning("Switching to Secondary DB.")

            except Exception:
                logger.exception("Multiple DB check failed.")

        record = save_media(
            file_id=file_id,
            file_ref=file_ref,
            file_name=file_name,
            file_size=media.file_size,
            file_type=media.file_type,
            mime_type=media.mime_type,
            caption=caption,
            search_tokens=indexed_tokens,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id
        )

        try:
            await record.commit()
        except DuplicateKeyError:
            try:
                if metadata_update:
                    duplicate_update = {"$set": metadata_update}
                    await Media.collection.update_one({"_id": file_id}, duplicate_update)
                    if MULTIPLE_DB:
                        await Media2.collection.update_one({"_id": file_id}, duplicate_update)
            except Exception:
                logger.exception("Failed refreshing caption/search metadata for duplicate file.")
            logger.info(
                f"[SKIP] Duplicate file: '{file_name}'; caption/search metadata refreshed when matched."
            )
            return False, 0
        except Exception:
            logger.exception(f"[ERROR] Failed saving '{file_name}'.")
            return False, 3

        logger.info(f"[SUCCESS] '{file_name}' saved to {target_db} DB.")
        return True, 1

    except ValidationError:
        logger.exception("File validation failed.")
        return False, 2

    except Exception:
        logger.exception("Unexpected error while saving file.")
        return False, 3

        logger.info(
            f"[SUCCESS] '{file_name}' saved to {target_db} DB."
        )

        return True, 1

    except ValidationError:

        logger.exception("File validation failed.")
        return False, 2

    except Exception:

        logger.exception("Unexpected error while saving file.")
        return False, 3


# =========================================================
# QUERY NORMALIZATION
# =========================================================

def _normalize_query_string(query: str) -> str:

    text = normalize_search_punctuation(query)

    tokens = [
        token
        for token in text.split()
        if token and token not in SEARCH_NOISE_WORDS
    ]

    return " ".join(tokens).strip()


# =========================================================
# QUALITY AND LANGUAGE REGEX
# =========================================================

def _word_regex_piece(word: str) -> str:

    word = word.lower()

    if word in REGIONAL_LANGUAGE_ALIASES:

        aliases = "|".join(
            re.escape(alias)
            for alias in REGIONAL_LANGUAGE_ALIASES[word]
        )

        return (
            rf"(?<![a-z0-9])"
            rf"(?:{aliases})"
            rf"(?![a-z0-9])"
        )

    if word in QUALITY_ALIASES:

        aliases = "|".join(
            re.escape(alias)
            for alias in sorted(
                QUALITY_ALIASES[word],
                key=len,
                reverse=True
            )
        )

        return (
            rf"(?<![a-z0-9])"
            rf"(?:{aliases})"
            rf"(?![a-z0-9])"
        )

    if re.fullmatch(r"(?:19|20)\d{2}", word):

        return (
            rf"(?<![a-z0-9])"
            rf"\(?{re.escape(word)}\)?"
            rf"(?![a-z0-9])"
        )

    if len(word) == 1:
        # A one-letter title search such as "X" should match X-Men / XX,
        # but must not match codec tags such as x264 or x265.
        return (
            rf"(?<![a-z0-9])"
            rf"{re.escape(word)}"
            rf"(?![0-9])[a-z]*"
        )

    if re.fullmatch(r"s0*\d{1,2}", word):
        # A season token also matches compact episode markers, but not another season.
        season = int(word[1:])
        return (
            rf"(?<![a-z0-9])"
            rf"s0*{season}(?:e(?:p)?0*\d{{1,3}})?"
            rf"(?![a-z0-9])"
        )

    if len(word) <= 3:
        # Short words must end at a real token boundary. Prefix matching
        # "Hi" against "Hindi" or other metadata creates unrelated results.
        return (
            rf"(?<![a-z0-9])"
            rf"{re.escape(word)}"
            rf"(?![a-z0-9])"
        )

    return (
        rf"(?<![a-z0-9])"
        rf"{re.escape(word)}"
        rf"(?![a-z0-9])"
    )


def _build_query_regex(query: str):

    raw = (query or "").strip().lower()

    if not raw:
        return None

    raw_normalized = normalize_search_punctuation(raw)

    # Preserve complete quality names such as Full HD.
    if raw_normalized in QUALITY_ALIASES:
        words = [raw_normalized]

    else:
        cleaned = _normalize_query_string(query)

        if not cleaned:
            return None

        words = cleaned.split()

    is_initial_query = len(words) > 1 and all(len(word) == 1 for word in words)

    pieces = []

    for word in words:
        if is_initial_query:
            # Initials must be complete standalone tokens; do not let "O"
            # prefix-match "Operation" or "M" prefix-match "Mole".
            pieces.append(
                rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])"
            )
        else:
            pieces.append(_word_regex_piece(word))

    # Initials/abbreviations (for example "O.M") must stay adjacent.
    # Allow punctuation and whitespace between initials, but never insert
    # arbitrary title words between them. Longer title terms retain the
    # existing bounded-gap behavior (for example "KGF 2" -> "KGF Chapter 2").
    if is_initial_query:
        separator = r"[\s._\-:/\\()\[\]{}+'’‘ʼ＇]*"
    else:
        separator = (
            r"(?:[\s._\-:/\\()\[\]{}+'’‘ʼ＇]*"
            r"|[\s._\-:/\\()\[\]{}+'’‘ʼ＇]+[a-z0-9]+"
            r"[\s._\-:/\\()\[\]{}+'’‘ʼ＇]+"
            r"|[\s._\-:/\\()\[\]{}+'’‘ʼ＇]+[a-z0-9]+"
            r"[\s._\-:/\\()\[\]{}+'’‘ʼ＇]+[a-z0-9]+"
            r"[\s._\-:/\\()\[\]{}+'’‘ʼ＇]+)"
        )

    pattern = separator.join(pieces)

    return re.compile(
        pattern,
        flags=re.IGNORECASE
    )


# =========================================================
# INDEXED SEARCH CANDIDATE FILTER
# =========================================================

def _build_indexed_candidate_filter(query):
    """Narrow regex searches with indexed tokens while preserving legacy docs.

    The original filename/caption regex remains mandatory. Documents not yet
    backfilled are included through the missing-field branch so migration can
    run gradually without causing false no-result responses.
    """
    queries = query if isinstance(query, list) else [query]
    query_filters = []

    for item in queries:
        raw_normalized = normalize_search_punctuation(item or "")
        if raw_normalized in QUALITY_ALIASES:
            words = [raw_normalized]
        else:
            words = _normalize_query_string(str(item or "")).split()

        if not words:
            return None

        word_filters = []
        for word in words:
            aliases = (
                REGIONAL_LANGUAGE_ALIASES.get(word)
                or QUALITY_ALIASES.get(word)
                or [word]
            )
            alias_filters = []
            for alias in aliases:
                alias_tokens = normalize_search_punctuation(alias).split()
                if alias_tokens:
                    alias_filters.append({
                        "search_tokens": {"$all": alias_tokens}
                    })

            # Existing indexed documents predate season-token expansion.
            # Match their compact S01E05/S01EP05 token without requiring a
            # reindex, while retaining the filename regex as final validation.
            if re.fullmatch(r"s0*\d{1,2}", word):
                season = int(word[1:])
                alias_filters.append({
                    "search_tokens": {
                        "$regex": rf"^s0*{season}e(?:p)?0*\d{{1,3}}$"
                    }
                })
            if not alias_filters:
                return None
            word_filters.append({"$or": alias_filters})

        query_filters.append({"$and": word_filters})

    if not query_filters:
        return None

    indexed_match = (
        query_filters[0]
        if len(query_filters) == 1
        else {"$or": query_filters}
    )
    return {
        "$or": [
            indexed_match,
            {"search_tokens": {"$exists": False}},
        ]
    }


# =========================================================
# BUILD DATABASE FILTER
# =========================================================

def _build_database_filter(query, file_type=None):

    if isinstance(query, list):

        compiled = []

        for item in query:

            if not item:
                continue

            regex = _build_query_regex(str(item))

            if regex:
                compiled.append(regex)

        if not compiled:
            return None

        conditions = [
            {"file_name": regex}
            for regex in compiled
        ]

        if USE_CAPTION_FILTER:
            conditions.extend(
                {"caption": regex}
                for regex in compiled
            )

        mongo_filter = {
            "$or": conditions
        }

    else:

        regex = _build_query_regex(str(query or ""))

        if regex is None:
            return None

        if USE_CAPTION_FILTER:

            mongo_filter = {
                "$or": [
                    {"file_name": regex},
                    {"caption": regex}
                ]
            }

        else:

            mongo_filter = {
                "file_name": regex
            }

    if file_type:
        mongo_filter["file_type"] = file_type

    return mongo_filter


# =========================================================
# SEARCH RESULTS
# =========================================================

async def get_search_results(
    chat_id,
    query,
    file_type=None,
    max_results=None,
    offset=0,
    filter=False
):

    try:

        if max_results is None:

            if chat_id is not None:

                settings = await get_settings(int(chat_id))

                if settings is None:
                    settings = {}

                if "max_btn" not in settings:

                    await save_group_settings(
                        int(chat_id),
                        "max_btn",
                        True
                    )

                    settings = await get_settings(int(chat_id))

                max_results = (
                    10 if settings.get("max_btn")
                    else int(MAX_B_TN)
                )

            else:

                max_results = int(MAX_B_TN)

        max_results = max(1, int(max_results))
        offset = max(0, int(offset))

        mongo_filter = _build_database_filter(
            query,
            file_type
        )

        if not mongo_filter:
            return [], "", 0

        # Use the multikey token index to reduce candidates. Keep the original
        # regex filter in the same $and expression for identical search
        # semantics, and retain an explicit legacy branch during backfill.
        indexed_candidates = _build_indexed_candidate_filter(query)
        if indexed_candidates:
            mongo_filter = {
                "$and": [
                    mongo_filter,
                    indexed_candidates,
                ]
            }

        # -------------------------------------------------
        # ULTRA FAST MODE
        # -------------------------------------------------

        if ULTRA_FAST_MODE:

            limit = max_results + 1

            tasks = [
                Media.find(mongo_filter)
                .sort("$natural", -1)
                .skip(offset)
                .limit(limit)
                .to_list(length=limit)
            ]

            if MULTIPLE_DB:

                tasks.append(
                    Media2.find(mongo_filter)
                    .sort("$natural", -1)
                    .skip(offset)
                    .limit(limit)
                    .to_list(length=limit)
                )

            results = await asyncio.gather(*tasks)

            files = results[0]

            if MULTIPLE_DB:
                files.extend(results[1])

            files = files[:limit]

            has_next_page = len(files) > max_results

            if has_next_page:
                files = files[:max_results]
                next_offset = offset + len(files)
            else:
                next_offset = ""

            total_results = (
                offset + len(files) + (1 if has_next_page else 0)
            )

        # -------------------------------------------------
        # NORMAL MODE
        # -------------------------------------------------

        else:

            count_tasks = [
                Media.count_documents(mongo_filter)
            ]

            find_tasks = [
                Media.find(mongo_filter)
                .sort("$natural", -1)
                .skip(offset)
                .limit(max_results)
                .to_list(length=max_results)
            ]

            if MULTIPLE_DB:

                count_tasks.append(
                    Media2.count_documents(mongo_filter)
                )

                find_tasks.append(
                    Media2.find(mongo_filter)
                    .sort("$natural", -1)
                    .skip(offset)
                    .limit(max_results)
                    .to_list(length=max_results)
                )

            count_results, find_results = await asyncio.gather(
                asyncio.gather(*count_tasks),
                asyncio.gather(*find_tasks)
            )

            total_results = sum(count_results)

            files = find_results[0]

            if MULTIPLE_DB:
                files.extend(find_results[1])

            files = files[:max_results]

            next_offset = offset + len(files)

            if next_offset >= total_results:
                next_offset = ""

        return files, next_offset, total_results

    except Exception:

        logger.exception(
            "Error while searching database."
        )

        return [], "", 0


# =========================================================
# BAD FILE SEARCH
# =========================================================

async def get_bad_files(query, file_type=None):

    query = (query or "").strip()

    if not query:
        raw_pattern = "."

    elif " " not in query:

        raw_pattern = (
            r"(\b|[\.\+\-_])"
            + re.escape(query)
            + r"(\b|[\.\+\-_])"
        )

    else:

        raw_pattern = re.escape(query).replace(
            r"\ ",
            r".*[\s\.\+\-_()]"
        )

    try:

        regex = re.compile(
            raw_pattern,
            flags=re.IGNORECASE
        )

    except Exception:

        return [], 0

    if USE_CAPTION_FILTER:

        mongo_filter = {
            "$or": [
                {"file_name": regex},
                {"caption": regex}
            ]
        }

    else:

        mongo_filter = {
            "file_name": regex
        }

    if file_type:
        mongo_filter["file_type"] = file_type

    files1 = await Media.find(
        mongo_filter
    ).sort(
        "$natural", -1
    ).to_list(
        length=await Media.count_documents(mongo_filter)
    )

    files = files1

    if MULTIPLE_DB:

        files2 = await Media2.find(
            mongo_filter
        ).sort(
            "$natural", -1
        ).to_list(
            length=await Media2.count_documents(mongo_filter)
        )

        files.extend(files2)

    return files, len(files)


# =========================================================
# GET FILE DETAILS
# =========================================================

async def get_file_details(query):

    mongo_filter = {
        "file_id": query
    }

    tasks = [
        Media.find(mongo_filter).to_list(length=1)
    ]

    if MULTIPLE_DB:

        tasks.append(
            Media2.find(mongo_filter).to_list(length=1)
        )

    results = await asyncio.gather(*tasks)

    for file_details in results:

        if file_details:
            return file_details

    return []


# =========================================================
# FETCH MEDIA
# =========================================================

async def dreamxbotz_fetch_media(limit: int) -> List[dict]:

    try:

        if MULTIPLE_DB:

            db_size = await check_db_size(db)

            if db_size > 407:

                cursor = Media2.find().sort(
                    "$natural", -1
                ).limit(limit)

                return await cursor.to_list(length=limit)

        cursor = Media.find().sort(
            "$natural", -1
        ).limit(limit)

        return await cursor.to_list(length=limit)

    except Exception:

        logger.exception(
            "Error in dreamxbotz_fetch_media."
        )

        return []


# =========================================================
# CLEAN MOVIE TITLE
# =========================================================

async def dreamxbotz_clean_title(
    filename: str,
    is_series: bool = False
) -> str:

    try:

        year_match = re.search(
            r"^(.*?(\d{4}|\(\d{4}\)))",
            filename,
            re.IGNORECASE
        )

        if year_match:

            title = year_match.group(1).replace(
                "(", ""
            ).replace(")", "")

            return re.sub(
                r"(?:@[^ \n\r\t.,:;!?()\[\]{}<>\\\/\"'=_%]+|[._\-\[\]@()]+)",
                " ",
                title
            ).strip().title()

        if is_series:

            season_match = re.search(
                r"(.*?)(?:S(\d{1,2})|Season\s*(\d+)|Season(\d+))(?:\s*Combined)?",
                filename,
                re.IGNORECASE
            )

            if season_match:

                title = season_match.group(1).strip()

                season = (
                    season_match.group(2)
                    or season_match.group(3)
                    or season_match.group(4)
                )

                title = re.sub(
                    r"(?:@[^ \n\r\t.,:;!?()\[\]{}<>\\\/\"'=_%]+|[._\-\[\]@()]+)",
                    " ",
                    title
                ).strip().title()

                return f"{title} S{int(season):02}"

        return re.sub(
            r"(?:@[^ \n\r\t.,:;!?()\[\]{}<>\\\/\"'=_%]+|[._\-\[\]@()]+)",
            " ",
            filename
        ).strip().title()

    except Exception:

        logger.exception(
            "Error in dreamxbotz_clean_title."
        )

        return filename


# =========================================================
# GET MOVIES
# =========================================================

async def dreamxbotz_get_movies(
    limit: int = 20
) -> List[str]:

    try:

        cursor = await dreamxbotz_fetch_media(limit * 2)

        results = set()

        pattern = (
            r"(?:s\d{1,2}|season\s*\d+|season\d+)"
            r"(?:\s*combined)?"
            r"(?:e\d{1,2}|episode\s*\d+)?\b"
        )

        for file in cursor:

            file_name = getattr(
                file,
                "file_name",
                ""
            )

            if not re.search(
                pattern,
                file_name,
                re.IGNORECASE
            ):

                title = await dreamxbotz_clean_title(
                    file_name
                )

                results.add(title)

            if len(results) >= limit:
                break

        return sorted(results)[:limit]

    except Exception:

        logger.exception(
            "Error in dreamxbotz_get_movies."
        )

        return []


# =========================================================
# GET SERIES
# =========================================================

async def dreamxbotz_get_series(
    limit: int = 30
) -> Dict[str, List[int]]:

    try:

        cursor = await dreamxbotz_fetch_media(limit * 5)

        grouped = defaultdict(list)

        pattern = (
            r"(.*?)(?:S(\d{1,2})|Season\s*(\d+)|Season(\d+))"
            r"(?:\s*Combined)?"
            r"(?:E(\d{1,2})|Episode\s*(\d+))?\b"
        )

        for file in cursor:

            file_name = getattr(
                file,
                "file_name",
                ""
            )

            match = re.search(
                pattern,
                file_name,
                re.IGNORECASE
            )

            if match:

                title = await dreamxbotz_clean_title(
                    match.group(1),
                    is_series=True
                )

                season = int(
                    match.group(2)
                    or match.group(3)
                    or match.group(4)
                )

                grouped[title].append(season)

        return {
            title: sorted(set(seasons))[:10]
            for title, seasons in grouped.items()
            if seasons
        }

    except Exception:

        logger.exception(
            "Error in dreamxbotz_get_series."
        )

        return {}