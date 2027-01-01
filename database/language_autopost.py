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
from database.series_autopost_utils import extract_episodes as _extract_episodes, format_post_text as _post_text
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




async def post_language_movie_update(bot, media_info, source_chat_id, source_message_id, filename="", caption=""):
    """Post/update movie cards per language; post one combined card per series season."""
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

    qualities = [
        q.strip().lower()
        for q in str(media_info.get("quality") or "").split(",")
        if q.strip().lower() in _QUALITY_ORDER
    ]
    year = str(media_info.get("year") or "").strip()
    title = base_name
    if year and re.fullmatch(r"(?:19|20)\d{2}", year):
        title = re.sub(
            rf"\s*[\(\[]?{re.escape(year)}[\)\]]?\s*$",
            "",
            title,
            flags=re.IGNORECASE,
        ).strip()

    collection = db.db[_COLLECTION]
    source_key = f"{source_chat_id}:{source_message_id}"

    # Movies: create exactly one post per unique configured destination channel.
    # Every channel receives the combined language list; later language uploads
    # edit that channel's existing post instead of creating another one.
    if content_type == "movie":
        lock_key = f"movie:{title.casefold()}:{year}"
        lock = _LOCKS.setdefault(lock_key, asyncio.Lock())
        async with lock:
            query = {"content_type": "movie", "title": title, "year": year}
            existing_docs = [item async for item in collection.find(query)]
            all_languages = set(languages)
            all_sources = set()
            all_qualities = set(qualities)
            for item in existing_docs:
                if item.get("language"):
                    all_languages.add(str(item["language"]).lower())
                all_languages.update(str(value).lower() for value in (item.get("languages") or []))
                all_sources.update(item.get("source_keys") or [])
                all_qualities.update(item.get("qualities") or [])

            # The main movie_updates collection is the authoritative inventory
            # of all files already indexed for this movie. Include its file
            # language metadata so every language destination gets the same
            # complete language list, even when some files predate this
            # language-autopost record or arrived through another route.
            try:
                movie_inventory = await db.db["movie_updates"].find_one({"_id": base_name})
                if movie_inventory:
                    for file_info in movie_inventory.get("files") or []:
                        all_languages.update(
                            _get_languages(
                                file_info.get("filename", ""),
                                file_info.get("language", ""),
                            )
                        )
                        raw_language = str(file_info.get("language") or "")
                        if raw_language and raw_language.strip().lower() not in {"n/a", "na", "unknown"}:
                            all_languages.update(
                                value.strip().lower()
                                for value in re.split(r"[,|/]+", raw_language)
                                if value.strip()
                            )
                        raw_quality = str(file_info.get("quality") or "")
                        all_qualities.update(
                            value.strip().lower()
                            for value in raw_quality.split(",")
                            if value.strip().lower() in _QUALITY_ORDER
                        )
            except Exception:
                logger.exception(
                    "AUTOPOST_MOVIE_INVENTORY_LOOKUP_FAILED title=%r; using language-autopost records",
                    base_name,
                )

            inventory_id = f"movie-languages:{title.casefold()}:{year}"
            await collection.update_one(
                {"_id": inventory_id},
                {
                    "$set": {
                        "content_type": "movie",
                        "title": title,
                        "year": year,
                        "languages": sorted(all_languages),
                        "qualities": sorted(all_qualities),
                        "source_keys": sorted(all_sources | {source_key}),
                    },
                    "$setOnInsert": {
                        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
                    },
                },
                upsert=True,
            )

            caption_doc = {
                "content_type": "movie",
                "title": title,
                "year": year,
                "languages": sorted(all_languages),
                "qualities": sorted(all_qualities),
            }
            text = _post_text(caption_doc)

            username = str(getattr(temp, "U_NAME", "") or "").lstrip("@")
            markup = None
            if username:
                deep_link = f"https://t.me/{username}?start=getfile-{quote(base_name.replace(' ', '-'))}"
                markup = InlineKeyboardMarkup([[
                    InlineKeyboardButton("Get Files", url=deep_link, style=ButtonStyle.PRIMARY)
                ]])

            # Route only to channels for languages that actually exist for
            # this movie. A Hindi-only upload must never create a Telugu-channel
            # post. Keep the full all_languages list in the caption for every
            # matching destination, and de-duplicate chat IDs when multiple
            # configured language keys point to the same Telegram channel.
            normalized_languages = {
                _LANGUAGE_ALIASES.get(str(language).strip().lower(), str(language).strip().lower())
                for language in all_languages
                if str(language).strip()
            }
            destination_chat_ids = sorted({
                int(chat_id)
                for language, chat_id in channels.items()
                if _LANGUAGE_ALIASES.get(str(language).strip().lower()) in normalized_languages
            })
            for chat_id in destination_chat_ids:
                doc_id = f"movie:{chat_id}:{title.casefold()}:{year}"
                legacy_docs = [
                    item for item in existing_docs
                    if int(item.get("chat_id") or 0) == chat_id
                    and item.get("_id") not in {inventory_id, doc_id}
                ]
                canonical = await collection.find_one({"_id": doc_id})
                candidates = ([canonical] if canonical else []) + [
                    item for item in legacy_docs if item.get("_id") != doc_id
                ]
                kept_message_id = next(
                    (item.get("message_id") for item in candidates if item and item.get("message_id")),
                    None,
                )

                merged_sources = set(all_sources) | {source_key}
                merged_qualities = set(all_qualities)
                for item in candidates:
                    if not item:
                        continue
                    merged_sources.update(item.get("source_keys") or [])
                    merged_qualities.update(item.get("qualities") or [])
                    if item.get("language"):
                        all_languages.add(str(item["language"]).lower())
                    all_languages.update(str(value).lower() for value in (item.get("languages") or []))

                # Persist one canonical record per channel/title/year. This also
                # migrates the old language-specific records without reposting.
                await collection.update_one(
                    {"_id": doc_id},
                    {
                        "$setOnInsert": {
                            "chat_id": chat_id,
                            "content_type": "movie",
                            "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc),
                        },
                        "$set": {
                            "title": title,
                            "year": year,
                            "message_id": kept_message_id,
                            "languages": sorted(all_languages),
                            "qualities": sorted(merged_qualities),
                            "source_keys": sorted(merged_sources),
                        },
                    },
                    upsert=True,
                )

                # Retire duplicate legacy records/posts only inside this same
                # destination channel; never touch posts in another channel.
                for old_doc in legacy_docs:
                    old_message_id = old_doc.get("message_id")
                    if old_message_id and old_message_id != kept_message_id:
                        try:
                            await bot.delete_messages(chat_id, int(old_message_id))
                            logger.info(
                                "AUTOPOST_MOVIE_LEGACY_DUPLICATE_REMOVED chat_id=%s message_id=%s title=%r",
                                chat_id, old_message_id, base_name,
                            )
                        except Exception:
                            logger.exception(
                                "AUTOPOST_MOVIE_LEGACY_DUPLICATE_REMOVE_FAILED chat_id=%s message_id=%s title=%r",
                                chat_id, old_message_id, base_name,
                            )
                    await collection.delete_one({"_id": old_doc["_id"]})

                # Rebuild caption after merging any legacy language records.
                caption_doc["languages"] = sorted(all_languages)
                caption_doc["qualities"] = sorted(merged_qualities)
                text = _post_text(caption_doc)

                if kept_message_id:
                    try:
                        await bot.edit_message_caption(
                            chat_id=chat_id,
                            message_id=int(kept_message_id),
                            caption=text,
                            reply_markup=markup,
                            parse_mode=ParseMode.HTML,
                        )
                        logger.info(
                            "AUTOPOST_MOVIE_CAPTION_UPDATED chat_id=%s message_id=%s title=%r languages=%s",
                            chat_id, kept_message_id, base_name, sorted(all_languages),
                        )
                    except MessageNotModified:
                        pass
                    except Exception:
                        logger.exception(
                            "AUTOPOST_MOVIE_CAPTION_EDIT_FAILED chat_id=%s message_id=%s title=%r",
                            chat_id, kept_message_id, base_name,
                        )
                    continue

                try:
                    sent = await _send_poster_post(bot, chat_id, caption_doc, text, markup)
                    await collection.update_one(
                        {"_id": doc_id},
                        {"$set": {"message_id": sent.id, "chat_id": chat_id}},
                    )
                    logger.info(
                        "AUTOPOST_MOVIE_SENT chat_id=%s message_id=%s title=%r languages=%s",
                        chat_id, sent.id, base_name, sorted(all_languages),
                    )
                except FloodWait as exc:
                    await asyncio.sleep(int(getattr(exc, "value", 5)) + 1)
                    try:
                        sent = await _send_poster_post(bot, chat_id, caption_doc, text, markup)
                        await collection.update_one(
                            {"_id": doc_id},
                            {"$set": {"message_id": sent.id, "chat_id": chat_id}},
                        )
                        logger.info(
                            "AUTOPOST_MOVIE_SENT chat_id=%s message_id=%s title=%r retry=true",
                            chat_id, sent.id, base_name,
                        )
                    except Exception:
                        logger.exception(
                            "AUTOPOST_MOVIE_FAILED chat_id=%s title=%r retry=true",
                            chat_id, base_name,
                        )
                except Exception:
                    logger.exception(
                        "AUTOPOST_MOVIE_FAILED chat_id=%s title=%r",
                        chat_id, base_name,
                    )
        return

    # Series: aggregate languages globally for this title/season before routing.
    # Every configured destination gets the same complete language list, and each
    # later upload edits the existing post in every affected channel.
    global_lock_key = f"series:global:{title.casefold()}:s{season:02d}:{year}"
    lock = _LOCKS.setdefault(global_lock_key, asyncio.Lock())
    async with lock:
        series_query = {
            "content_type": "series",
            "title": title,
            "season": season,
        }
        global_docs = [
            item async for item in collection.find(series_query)
            if not year or not item.get("year") or str(item.get("year")) == year
        ]

        merged_languages = set(languages)
        merged_sources = {source_key}
        merged_qualities = set(qualities)
        merged_episodes = {
            str(ep) for ep in _extract_episodes(filename, caption)
        }
        for item in global_docs:
            if item.get("language"):
                merged_languages.update(
                    _get_languages(str(item.get("language")))
                    or [str(item["language"]).strip().lower()]
                )
            for value in item.get("languages") or []:
                normalized = _LANGUAGE_ALIASES.get(
                    str(value).strip().lower(), str(value).strip().lower()
                )
                if normalized:
                    merged_languages.add(normalized)
            merged_sources.update(item.get("source_keys") or [])
            merged_qualities.update(
                str(value).strip().lower()
                for value in (item.get("qualities") or [])
                if str(value).strip().lower() in _QUALITY_ORDER
            )
            merged_episodes.update(
                str(ep) for ep in (item.get("episodes") or []) if str(ep).isdigit()
            )

        merged_languages = {
            _LANGUAGE_ALIASES.get(str(value).strip().lower(), str(value).strip().lower())
            for value in merged_languages
            if str(value).strip()
        }
        destination_chat_ids = sorted({
            int(chat_id)
            for language, chat_id in channels.items()
            if _LANGUAGE_ALIASES.get(str(language).strip().lower())
            in merged_languages
        })
        if not destination_chat_ids:
            logger.info(
                "AUTOPOST_SKIPPED reason=no_series_destinations title=%r season=%s languages=%s",
                base_name, season, sorted(merged_languages),
            )
            return

        ordered_episodes = sorted(merged_episodes, key=lambda value: int(value))
        ordered_qualities = [
            quality for quality in _QUALITY_ORDER if quality in merged_qualities
        ]
        username = str(getattr(temp, "U_NAME", "") or "").lstrip("@")
        markup = None
        if username:
            link_title = f"{base_name} S{season:02d}"
            deep_link = (
                f"https://t.me/{username}?start=getfile-"
                f"{quote(link_title.replace(' ', '-'))}"
            )
            markup = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "Get Files", url=deep_link, style=ButtonStyle.PRIMARY
                )
            ]])

        for chat_id in destination_chat_ids:
            doc_id = f"series:{chat_id}:{base_name.casefold()}:s{season:02d}"
            channel_query = {
                "content_type": "series",
                "title": title,
                "season": season,
                "chat_id": chat_id,
            }
            channel_docs = [
                item async for item in collection.find(channel_query)
                if not year or not item.get("year") or str(item.get("year")) == year
            ]
            canonical = next(
                (item for item in channel_docs if item.get("_id") == doc_id),
                None,
            )
            legacy_docs = [
                item for item in channel_docs if item.get("_id") != doc_id
            ]
            candidates = ([canonical] if canonical else []) + legacy_docs
            kept_message_id = next(
                (
                    item.get("message_id")
                    for item in candidates
                    if item and item.get("message_id")
                ),
                None,
            )

            # Preserve any channel-local metadata while forcing the global
            # language inventory into every destination's canonical record.
            channel_sources = set(merged_sources)
            channel_qualities = set(ordered_qualities)
            channel_episodes = set(ordered_episodes)
            for item in candidates:
                if not item:
                    continue
                channel_sources.update(item.get("source_keys") or [])
                channel_qualities.update(
                    str(value).strip().lower()
                    for value in (item.get("qualities") or [])
                    if str(value).strip().lower() in _QUALITY_ORDER
                )
                channel_episodes.update(
                    str(ep) for ep in (item.get("episodes") or [])
                    if str(ep).isdigit()
                )

            final_qualities = [
                quality for quality in _QUALITY_ORDER
                if quality in channel_qualities
            ]
            final_episodes = sorted(channel_episodes, key=lambda value: int(value))
            await collection.update_one(
                {"_id": doc_id},
                {
                    "$setOnInsert": {
                        "chat_id": chat_id,
                        "content_type": "series",
                        "created_at": __import__("datetime").datetime.now(
                            __import__("datetime").timezone.utc
                        ),
                    },
                    "$set": {
                        "title": title,
                        "year": year,
                        "season": season,
                        "message_id": kept_message_id,
                        "languages": sorted(merged_languages),
                        "qualities": final_qualities,
                        "episodes": final_episodes,
                        "source_keys": sorted(channel_sources),
                    },
                },
                upsert=True,
            )

            # Retire duplicate records/posts in this channel only.
            for old in legacy_docs:
                old_message_id = old.get("message_id")
                if old_message_id and old_message_id != kept_message_id:
                    try:
                        await bot.delete_messages(chat_id, int(old_message_id))
                        logger.info(
                            "AUTOPOST_SERIES_LEGACY_DUPLICATE_REMOVED "
                            "chat_id=%s message_id=%s title=%r season=%s",
                            chat_id, old_message_id, base_name, season,
                        )
                    except Exception:
                        logger.exception(
                            "AUTOPOST_SERIES_LEGACY_DUPLICATE_REMOVE_FAILED "
                            "chat_id=%s message_id=%s",
                            chat_id, old_message_id,
                        )
                await collection.delete_one({"_id": old["_id"]})

            doc = await collection.find_one({"_id": doc_id})
            text = _post_text(doc)
            message_id = doc.get("message_id")
            if message_id:
                try:
                    await bot.edit_message_caption(
                        chat_id=chat_id,
                        message_id=int(message_id),
                        caption=text,
                        reply_markup=markup,
                        parse_mode=ParseMode.HTML,
                    )
                    logger.info(
                        "AUTOPOST_SERIES_CAPTION_UPDATED chat_id=%s message_id=%s "
                        "title=%r season=%s languages=%s episodes=%s",
                        chat_id, message_id, base_name, season,
                        doc.get("languages"), doc.get("episodes"),
                    )
                except MessageNotModified:
                    pass
                except Exception:
                    # Do not create a duplicate if Telegram rejects an edit.
                    logger.exception(
                        "AUTOPOST_SERIES_CAPTION_EDIT_FAILED chat_id=%s "
                        "message_id=%s title=%r season=%s",
                        chat_id, message_id, base_name, season,
                    )
                continue

            try:
                sent = await _send_poster_post(bot, chat_id, doc, text, markup)
                await collection.update_one(
                    {"_id": doc_id},
                    {"$set": {"message_id": sent.id, "chat_id": chat_id}},
                )
                logger.info(
                    "AUTOPOST_SERIES_SENT chat_id=%s message_id=%s title=%r "
                    "season=%s languages=%s episodes=%s",
                    chat_id, sent.id, base_name, season,
                    doc.get("languages"), doc.get("episodes"),
                )
            except FloodWait as exc:
                await asyncio.sleep(int(getattr(exc, "value", 5)) + 1)
                try:
                    sent = await _send_poster_post(bot, chat_id, doc, text, markup)
                    await collection.update_one(
                        {"_id": doc_id},
                        {"$set": {"message_id": sent.id, "chat_id": chat_id}},
                    )
                    logger.info(
                        "AUTOPOST_SERIES_SENT chat_id=%s message_id=%s "
                        "title=%r season=%s retry=true",
                        chat_id, sent.id, base_name, season,
                    )
                except Exception:
                    logger.exception(
                        "AUTOPOST_SERIES_FAILED chat_id=%s title=%r "
                        "season=%s retry=true",
                        chat_id, base_name, season,
                    )
            except Exception:
                logger.exception(
                    "AUTOPOST_SERIES_FAILED chat_id=%s title=%r season=%s",
                    chat_id, base_name, season,
                )
