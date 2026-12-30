import os
import re, sys
import json
import base64
import logging
import random
import asyncio
import string
import pytz
from .Premium import auto_filter, record_trending_search
from database.search_query_utils import extract_requested_language
from Script import script
from datetime import datetime, timedelta
from database.refer import referdb
from database.config_db import mdb
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, ReplyKeyboardMarkup
from pyrogram import Client, filters, enums
from pyrogram.enums import ButtonStyle
from pyrogram.errors import FloodWait, ChatAdminRequired, UserNotParticipant, MessageNotModified
from database.ia_filterdb import Media, Media2, get_file_details, unpack_new_file_id, get_bad_files
from database.users_chats_db import db
from info import *
from utils import get_settings, save_group_settings, is_subscribed, is_req_subscribed, get_size, get_shortlink, is_check_admin, temp, get_readable_time, get_time, generate_settings_text, log_error, clean_filename
import time
import aiohttp



logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)


async def _send_indexed_media(client, chat_id, file_id, file_record, caption=None, protect_content=False, reply_markup=None):
    """Send cached media, falling back to its indexed source message for a different bot token."""
    try:
        return await client.send_cached_media(
            chat_id=chat_id,
            file_id=file_id,
            caption=caption,
            protect_content=protect_content,
            reply_markup=reply_markup,
        )
    except Exception as cached_error:
        source_chat_id = getattr(file_record, "source_chat_id", None)
        source_message_id = getattr(file_record, "source_message_id", None)
        if not source_chat_id or not source_message_id:
            raise
        try:
            copied = await client.copy_message(
                chat_id=chat_id,
                from_chat_id=int(source_chat_id),
                message_id=int(source_message_id),
                caption=caption,
                protect_content=protect_content,
                reply_markup=reply_markup,
            )
            logger.warning(
                "FILE_DELIVERY_SOURCE_FALLBACK file=%s source_chat=%s source_message=%s cached_error=%s",
                file_id, source_chat_id, source_message_id, cached_error,
            )
            return copied
        except Exception:
            logger.exception(
                "Source-message fallback failed for file=%s source_chat=%s source_message=%s",
                file_id, source_chat_id, source_message_id,
            )
            raise


async def _get_thunder_watch_markup(file_id, file_record=None):
    """Create a Watch Online button without blocking Telegram file delivery."""
    if not THUNDER_API_KEY:
        return None

    try:
        if file_record is None:
            file_details = await get_file_details(file_id)
            if not file_details:
                return None
            file_record = file_details[0]

        source_chat_id = getattr(file_record, "source_chat_id", None)
        source_message_id = getattr(file_record, "source_message_id", None)

        if not source_chat_id or not source_message_id:
            return None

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
                response_text = await response.text()
                try:
                    result = json.loads(response_text)
                except json.JSONDecodeError:
                    logger.error(
                        "Thunder API returned non-JSON response. HTTP %s, "
                        "Content-Type: %s, Body: %s",
                        response.status,
                        response.headers.get("Content-Type", "unknown"),
                        response_text[:1000]
                    )
                    return None

                if response.status != 200 or not result.get("success"):
                    logger.error(
                        "Thunder API error while delivering file. HTTP %s: %s",
                        response.status,
                        result
                    )
                    return None

                stream_link = result.get("stream_link")
                if not stream_link:
                    return None

                return InlineKeyboardMarkup([[
                    InlineKeyboardButton("▶️ Watch Online", url=stream_link)
                ]])

    except Exception:
        logger.exception("Could not create ThunderF2L Watch Online button")
        return None


async def _attach_thunder_watch_button(sent_message, file_id, file_record=None):
    """Attach the streaming button after the Telegram file has already been sent."""
    try:
        markup = await _get_thunder_watch_markup(file_id, file_record=file_record)
        if markup:
            await sent_message.edit_reply_markup(reply_markup=markup)
    except Exception:
        logger.exception("Could not attach ThunderF2L button to delivered file")


def _schedule_thunder_watch_button(sent_message, file_id, file_record=None):
    if THUNDER_API_KEY:
        asyncio.create_task(
            _attach_thunder_watch_button(sent_message, file_id, file_record)
        )


async def _react_to_start(message):
    """Send the optional reaction without delaying file delivery."""
    try:
        await message.react(emoji=random.choice(REACTIONS), big=True)
    except Exception:
        try:
            await message.react(emoji="⚡️", big=True)
        except Exception:
            pass

TIMEZONE = "Asia/Kolkata"

# Global Force Sub channels are stored per bot in MongoDB so admins can
# manage them from Telegram without changing Render environment variables.
async def _get_force_sub_config(client):
    bot_id = getattr(getattr(client, "me", None), "id", None) or (await client.get_me()).id
    doc = await db.botcol.find_one({"bot_id": bot_id}) or {}
    raw_channels = doc.get("AUTH_CHANNELS", list(AUTH_CHANNELS or []))
    channels = []
    for value in raw_channels or []:
        try:
            channel_id = int(value)
        except (TypeError, ValueError):
            continue
        if channel_id not in channels:
            channels.append(channel_id)
    return bot_id, channels, (doc.get("FORCE_SUB_LINK_MODES", {}) or {})


async def _get_force_sub_channels(client):
    return (await _get_force_sub_config(client))[1]


async def _force_sub_request_link_buttons(client, channel_ids=None):
    """Return saved request-mode invite links for a Force Sub error screen.

    If a request link is not cached, try to create and persist one. Never use
    a public channel URL as a substitute for a Telegram join-request link.
    """
    bot_id, configured_channels, modes = await _get_force_sub_config(client)
    channels = channel_ids if channel_ids is not None else configured_channels
    settings = await db.botcol.find_one({"bot_id": bot_id}) or {}
    saved_links = settings.get("FORCE_SUB_INVITE_LINKS", {}) or {}
    rows = []

    for raw_channel_id in channels or []:
        try:
            channel_id = int(raw_channel_id)
        except (TypeError, ValueError):
            continue
        if modes.get(str(channel_id), "direct") != "request":
            continue

        saved = saved_links.get(str(channel_id), {}) or {}
        link = saved.get("link") if saved.get("mode") == "request" else None
        if not link:
            try:
                invite = await client.create_chat_invite_link(
                    channel_id,
                    creates_join_request=True,
                )
                link = getattr(invite, "invite_link", None)
                if not link:
                    raise RuntimeError("Telegram returned an empty invite link")
                saved_links[str(channel_id)] = {"mode": "request", "link": link}
                await db.botcol.update_one(
                    {"bot_id": bot_id},
                    {"$set": {"FORCE_SUB_INVITE_LINKS": saved_links}},
                    upsert=True,
                )
                logger.info(
                    "FORCE_SUB_REQUEST_LINK_CREATED bot_id=%s channel_id=%s",
                    bot_id, channel_id,
                )
            except Exception:
                logger.exception(
                    "FORCE_SUB_REQUEST_LINK_UNAVAILABLE bot_id=%s channel_id=%s",
                    bot_id, channel_id,
                )
                continue

        rows.append([InlineKeyboardButton("📨 Request to Join", url=link)])

    return rows


def _force_sub_prompt(button_rows):
    has_pending_request = any(
        getattr(button, "text", "") == "⏳ Request Pending"
        for row in button_rows for button in row
    )
    if has_pending_request:
        return (
            "⏳ Your join request is waiting for admin approval. "
            "After approval, tap Try Again.\n\n"
            "Join any other required channels that still show a Join button."
        )
    return (
        "Join our updates channel, then click Try Again "
        "to get your requested file.\n\n"
        "📢 Join: Updates Channel"
    )


@Client.on_message(filters.private & filters.command(["addfsub", "fsubadd"]) & filters.user(ADMINS), group=90)
async def add_force_sub_channel(client, message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.reply_text(
            "Usage: <code>/addfsub @channelusername</code> or <code>/addfsub -1001234567890</code>"
        )
    target = parts[1].strip()
    try:
        chat = await client.get_chat(int(target) if re.fullmatch(r"-?\d+", target) else target)
        channel_id = int(chat.id)
        bot_id = getattr(getattr(client, "me", None), "id", None) or (await client.get_me()).id
        bot_member = await client.get_chat_member(channel_id, bot_id)
        status = getattr(bot_member, "status", None)
        status = getattr(status, "value", status)
        if str(status).lower() not in {"owner", "administrator"}:
            return await message.reply_text("⚠️ Make me an administrator in that channel first, then run /addfsub again.")
        channels = await _get_force_sub_channels(client)
        if channel_id in channels:
            return await message.reply_text(f"ℹ️ <b>{chat.title}</b> is already a Force Sub channel.")
        channels.append(channel_id)
        await db.botcol.update_one({"bot_id": bot_id}, {"$set": {"AUTH_CHANNELS": channels}}, upsert=True)
        await message.reply_text(
            f"✅ <b>{chat.title}</b> added to Force Sub.\n"
            f"Total mandatory channels: <b>{len(channels)}</b>."
        )
        logger.info("FORCE_SUB_CHANNEL_ADDED bot_id=%s channel_id=%s by=%s", bot_id, channel_id, message.from_user.id)
    except Exception as exc:
        logger.exception("Could not add Force Sub channel: %s", target)
        await message.reply_text(
            "❌ Couldn't add that channel. Check the channel ID/link and make sure I'm an administrator there."
        )


@Client.on_message(filters.private & filters.command(["delfsub", "fsubdel", "removefsub"]) & filters.user(ADMINS), group=90)
async def remove_force_sub_channel(client, message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.reply_text("Usage: <code>/delfsub -1001234567890</code> or <code>/delfsub @channelusername</code>")
    target = parts[1].strip()
    try:
        chat = await client.get_chat(int(target) if re.fullmatch(r"-?\d+", target) else target)
        channel_id = int(chat.id)
        bot_id = getattr(getattr(client, "me", None), "id", None) or (await client.get_me()).id
        channels = await _get_force_sub_channels(client)
        if channel_id not in channels:
            return await message.reply_text(f"ℹ️ <b>{chat.title}</b> is not in the managed Force Sub list.")
        channels.remove(channel_id)
        if channel_id in {int(value) for value in (AUTH_CHANNELS or [])}:
            return await message.reply_text("⚠️ This channel is mandatory in bot configuration and cannot be removed here.")
        await db.botcol.update_one({"bot_id": bot_id}, {"$set": {"AUTH_CHANNELS": channels}}, upsert=True)
        await message.reply_text(f"✅ Removed <b>{chat.title}</b> from Force Sub.\nRemaining channels: <b>{len(channels)}</b>.")
        logger.info("FORCE_SUB_CHANNEL_REMOVED bot_id=%s channel_id=%s by=%s", bot_id, channel_id, message.from_user.id)
    except Exception:
        logger.exception("Could not remove Force Sub channel: %s", target)
        await message.reply_text("❌ Couldn't remove that channel. Send its valid Telegram username or numeric ID.")



@Client.on_message(filters.private & filters.command(["setfsubmode", "fsubmode"]) & filters.user(ADMINS), group=90)
async def set_force_sub_link_mode(client, message):
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        return await message.reply_text(
            "Usage:\n<code>/setfsubmode CHANNEL_ID request</code>\n"
            "<code>/setfsubmode CHANNEL_ID direct</code>\n"
            "request = users request to join; direct = users join immediately."
        )
    try:
        channel_id = int((await client.get_chat(parts[1])).id)
    except Exception:
        try:
            channel_id = int(parts[1])
        except ValueError:
            return await message.reply_text("⚠️ Invalid channel ID or username.")
    mode = parts[2].strip().lower()
    if mode not in {"request", "direct"}:
        return await message.reply_text("⚠️ Mode must be request or direct.")
    bot_id, channels, modes = await _get_force_sub_config(client)
    if channel_id not in channels:
        return await message.reply_text("⚠️ Add this channel first with /addfsub.")
    modes[str(channel_id)] = mode
    update_fields = {"FORCE_SUB_LINK_MODES": modes}
    request_link = None

    # Provision request links when the mode is configured, not later inside
    # an error handler. Every subscription/retry screen can then reuse the
    # same persistent Telegram join-request URL.
    if mode == "request":
        settings = await db.botcol.find_one({"bot_id": bot_id}) or {}
        saved_links = settings.get("FORCE_SUB_INVITE_LINKS", {}) or {}
        saved = saved_links.get(str(channel_id), {}) or {}
        request_link = saved.get("link") if saved.get("mode") == "request" else None
        if not request_link:
            try:
                invite = await client.create_chat_invite_link(
                    channel_id,
                    creates_join_request=True,
                )
                request_link = getattr(invite, "invite_link", None)
                if not request_link:
                    raise RuntimeError("Telegram returned an empty join-request invite link")
            except Exception as exc:
                logger.exception(
                    "FORCE_SUB_REQUEST_LINK_SETUP_FAILED bot_id=%s channel_id=%s",
                    bot_id, channel_id,
                )
                return await message.reply_text(
                    "❌ Could not create the Request to Join link. "
                    "Check that I am an administrator with invite-user permission, "
                    "then run /setfsubmode again."
                )

        saved_links[str(channel_id)] = {"mode": "request", "link": request_link}
        update_fields["FORCE_SUB_INVITE_LINKS"] = saved_links

    await db.botcol.update_one(
        {"bot_id": bot_id}, {"$set": update_fields}, upsert=True
    )
    logger.info(
        "FORCE_SUB_MODE_CONFIGURED bot_id=%s channel_id=%s mode=%s request_link_ready=%s",
        bot_id, channel_id, mode, bool(request_link),
    )
    return await message.reply_text(
        f"✅ Force Sub link mode updated to <b>{mode.upper()}</b> for <code>{channel_id}</code>."
        + ("\n📨 Request link is created and saved." if mode == "request" else "")
    )


@Client.on_message(filters.private & filters.command(["fsub", "fsublist"]) & filters.user(ADMINS), group=90)
async def list_force_sub_channels(client, message):
    bot_id, channels, modes = await _get_force_sub_config(client)
    if not channels:
        return await message.reply_text("Force Sub is currently disabled: no mandatory channels are configured.")
    lines = ["<b>📢 FORCE SUB CHANNELS</b>", ""]
    for index, channel_id in enumerate(channels, 1):
        try:
            chat = await client.get_chat(channel_id)
            name = chat.title or str(channel_id)
            username = getattr(chat, "username", None)
            suffix = f" — @{username}" if username else ""
        except Exception:
            name, suffix = str(channel_id), " — ⚠️ unable to fetch channel"
        mode_label = modes.get(str(channel_id), "direct").upper()
        lines.append(f"{index}. <b>{name}</b>{suffix} — <b>{mode_label}</b>\n   <code>{channel_id}</code>")
    lines.append("\nAdd: <code>/addfsub @username</code>\nRemove: <code>/delfsub channel_id</code>")
    await message.reply_text("\n".join(lines))



BATCH_FILES = {}
DEFAULT_AUTO_DELETE_SECONDS = 90

# Non-members receive three files per India calendar day. Payment-premium
# users, admins, and members of the private Premium Access channel are exempt.
DAILY_FILE_LIMIT = 3
DAILY_USAGE_COLLECTION = "premium_daily_file_usage"
PREMIUM_ACCESS_COLLECTION = "premium_channel_access"
PREMIUM_ACCESS_CHANNEL_ID = -1006013851966
DAILY_LIMIT_LOCK = asyncio.Lock()
_DAILY_LIMIT_CONFIG_CACHE = {"expires": 0.0, "enabled": None}
_PREMIUM_CHANNEL_CACHE = {}
_PREMIUM_CHANNEL_CACHE_TTL = 15


async def _ensure_daily_limit_config():
    now = time.monotonic()
    cached = _DAILY_LIMIT_CONFIG_CACHE
    if cached["enabled"] is not None and now < cached["expires"]:
        return cached["enabled"]

    collection = db.db[PREMIUM_ACCESS_COLLECTION]
    await collection.update_one(
        {"_id": "global"},
        {"$setOnInsert": {"enabled": True, "features": {}}},
        upsert=True,
    )
    await collection.update_one(
        {"_id": "global", "features.daily_file_limit": {"$exists": False}},
        {"$set": {
            "enabled": True,
            "features.daily_file_limit": {
                "name": "3 files/day for non-members",
                "enabled": True,
            },
        }},
    )
    settings = await collection.find_one({"_id": "global"}) or {}
    feature = (settings.get("features") or {}).get("daily_file_limit") or {}
    enabled = bool(settings.get("enabled") and feature.get("enabled"))
    _DAILY_LIMIT_CONFIG_CACHE.update({"enabled": enabled, "expires": now + 60})
    return enabled


async def _has_unlimited_file_access(client, user_id, paid_premium=None):
    try:
        if int(user_id) in {int(x) for x in (ADMINS or [])}:
            return True
    except (TypeError, ValueError):
        pass

    if paid_premium is None:
        try:
            paid_premium = await db.has_premium_access(int(user_id))
        except Exception:
            logger.exception("Could not check existing paid-premium access for %s", user_id)
            paid_premium = False
    if paid_premium:
        return True

    now = time.monotonic()
    cached = _PREMIUM_CHANNEL_CACHE.get(int(user_id))
    if cached and now < cached[0]:
        return cached[1]

    try:
        member = await client.get_chat_member(PREMIUM_ACCESS_CHANNEL_ID, int(user_id))
        status = getattr(member, "status", None)
        status = getattr(status, "value", status)
        is_member = (
            str(status).lower() in {"owner", "administrator", "member"}
            or bool(getattr(member, "is_member", False))
        )
        _PREMIUM_CHANNEL_CACHE[int(user_id)] = (now + _PREMIUM_CHANNEL_CACHE_TTL, is_member)
        return is_member
    except Exception as exc:
        # Fail closed: if membership cannot be verified, apply the free limit.
        logger.warning("Premium channel membership check failed for %s: %s", user_id, exc)
        return False


async def _reserve_daily_file_slots(client, user_id, requested, has_premium=None):
    requested = max(0, int(requested or 0))
    if requested == 0:
        return 0, False

    if not await _ensure_daily_limit_config():
        return requested, False
    if await _has_unlimited_file_access(client, user_id, paid_premium=has_premium):
        return requested, False

    day = datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d")
    doc_id = f"{day}:{int(user_id)}"
    collection = db.db[DAILY_USAGE_COLLECTION]

    # Serialize reservations in this single Render worker, while MongoDB
    # keeps the count persistent across restarts.
    async with DAILY_LIMIT_LOCK:
        doc = await collection.find_one({"_id": doc_id})
        used = int((doc or {}).get("count", 0))
        allowed = max(0, min(requested, DAILY_FILE_LIMIT - used))
        if allowed:
            await collection.update_one(
                {"_id": doc_id},
                {"$inc": {"count": allowed},
                 "$setOnInsert": {"user_id": int(user_id), "day": day}},
                upsert=True,
            )
        return allowed, True


async def _release_daily_file_slots(user_id, count=1):
    count = max(0, int(count or 0))
    if not count:
        return
    day = datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d")
    doc_id = f"{day}:{int(user_id)}"
    async with DAILY_LIMIT_LOCK:
        await db.db[DAILY_USAGE_COLLECTION].update_one(
            {"_id": doc_id, "count": {"$gte": count}},
            {"$inc": {"count": -count}},
        )


async def _send_daily_limit_notice(message, user_id):
    day = datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d")
    doc = await db.db[DAILY_USAGE_COLLECTION].find_one(
        {"_id": f"{day}:{int(user_id)}"}
    )
    used = min(DAILY_FILE_LIMIT, int((doc or {}).get("count", 0)))
    if used < DAILY_FILE_LIMIT:
        return
    text = (
        f"⛔ You've reached your free limit of <b>{DAILY_FILE_LIMIT} files today</b>. "
        "Join the Premium Access channel for unlimited files, or try again after midnight (IST)."
    )
    try:
        await message.reply_text(text, parse_mode=enums.ParseMode.HTML)
    except Exception:
        logger.exception("Could not send daily file limit notice to %s", user_id)


# Premium-only movie titles are independent from the daily free-file quota.
PREMIUM_MOVIE_COLLECTION = "premium_movie_titles"
_PREMIUM_TITLE_CACHE = {"expires": 0.0, "items": None}
_PREMIUM_TITLE_CACHE_TTL = 30


async def _get_enabled_premium_titles():
    now = time.monotonic()
    cached = _PREMIUM_TITLE_CACHE
    if cached["items"] is not None and now < cached["expires"]:
        return cached["items"]
    cursor = db.db[PREMIUM_MOVIE_COLLECTION].find({"enabled": True})
    items = await cursor.to_list(length=500)
    _PREMIUM_TITLE_CACHE.update({
        "items": items,
        "expires": now + _PREMIUM_TITLE_CACHE_TTL,
    })
    return items


def _normalize_premium_title(value):
    value = str(value or "").casefold()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _bot_admin(user_id):
    try:
        return int(user_id) in {int(x) for x in (ADMINS or [])}
    except (TypeError, ValueError):
        return False


def _file_matches_premium_title(file_obj, title):
    normalized_title = _normalize_premium_title(title)
    if not normalized_title:
        return False
    file_name = getattr(file_obj, "file_name", "") or ""
    caption = getattr(file_obj, "caption", "") or ""
    haystack = _normalize_premium_title(f"{file_name} {caption}")
    return f" {normalized_title} " in f" {haystack} "


async def _get_premium_title_for_file(file_obj):
    titles = await _get_enabled_premium_titles()
    for item in titles:
        title = item.get("title") or ""
        if _file_matches_premium_title(file_obj, title):
            return title
    return None


async def _premium_title_access_denied(client, user_id, file_objects, paid_premium=None):
    if not file_objects or await _has_unlimited_file_access(
        client, user_id, paid_premium=paid_premium
    ):
        return None
    for file_obj in file_objects:
        title = await _get_premium_title_for_file(file_obj)
        if title:
            return title
    return None


async def _premium_movie_notice(message, title):
    safe_title = re.sub(r"[<>&]", "", str(title or "this movie"))
    return await message.reply_text(
        f"🔒 <b>{safe_title}</b> is available to Premium Access members only.\n\n"
        "Join our private Premium Access channel to unlock this movie.",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.private & filters.command("premium_movie"), group=90)
async def mark_premium_movie(client, message):
    if not message.from_user or not _bot_admin(message.from_user.id):
        return await message.reply_text("You are not authorized to manage premium movies.")
    parts = (message.text or "").split(None, 1)
    if len(parts) < 2 or not _normalize_premium_title(parts[1]):
        return await message.reply_text("Usage: <code>/premium_movie Movie Title</code>")
    title = re.sub(r"\s+", " ", parts[1]).strip()
    key = _normalize_premium_title(title)
    await db.db[PREMIUM_MOVIE_COLLECTION].update_one(
        {"_id": key},
        {"$set": {"title": title, "normalized_title": key, "enabled": True,
                  "updated_by": message.from_user.id,
                  "updated_at": datetime.now(pytz.timezone(TIMEZONE))}},
        upsert=True,
    )
    _PREMIUM_TITLE_CACHE.update({"items": None, "expires": 0.0})
    await message.reply_text(
        f"🔒 <b>{title}</b> is now premium-only. All matching files are protected."
    )


@Client.on_message(filters.private & filters.command("free_movie"), group=90)
async def unmark_premium_movie(client, message):
    if not message.from_user or not _bot_admin(message.from_user.id):
        return await message.reply_text("You are not authorized to manage premium movies.")
    parts = (message.text or "").split(None, 1)
    if len(parts) < 2:
        return await message.reply_text("Usage: <code>/free_movie Movie Title</code>")
    key = _normalize_premium_title(parts[1])
    result = await db.db[PREMIUM_MOVIE_COLLECTION].delete_one({"_id": key})
    if result.deleted_count:
        _PREMIUM_TITLE_CACHE.update({"items": None, "expires": 0.0})
    if result.deleted_count:
        await message.reply_text(f"🔓 <b>{parts[1].strip()}</b> is now available to everyone.")
    else:
        await message.reply_text("That title is not in the premium-only list.")


@Client.on_message(filters.private & filters.command("premium_movies"), group=90)
async def list_premium_movies(client, message):
    if not message.from_user or not _bot_admin(message.from_user.id):
        return await message.reply_text("You are not authorized.")
    cursor = db.db[PREMIUM_MOVIE_COLLECTION].find({"enabled": True}).sort("title", 1)
    items = await cursor.to_list(length=100)
    if not items:
        return await message.reply_text("No premium-only movie titles are configured.")
    lines = ["<b>🔒 PREMIUM-ONLY MOVIES</b>", ""]
    lines.extend("• " + re.sub(r"[<>&]", "", item.get("title", "")) for item in items)
    await message.reply_text("\n".join(lines))

_STYLE_MAP = {
    "primary": ButtonStyle.PRIMARY,
    "success": ButtonStyle.SUCCESS,
    "danger": ButtonStyle.DANGER,
}


def _get_auto_delete_seconds() -> int:
    try:
        val = int(globals().get("DELETE_TIME", DEFAULT_AUTO_DELETE_SECONDS))
        return val if val > 0 else DEFAULT_AUTO_DELETE_SECONDS
    except Exception:
        return DEFAULT_AUTO_DELETE_SECONDS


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


async def _delete_messages_safely(client: Client, chat_id: int, msgs: list[Message]):
    valid_ids = []
    for m in msgs:
        if not m:
            continue
        try:
            await m.delete()
        except Exception as e:
            logger.error("m.delete() failed for msg %s: %s", getattr(m, "id", None), e)
            msg_id = getattr(m, "id", None)
            if msg_id is not None:
                valid_ids.append(msg_id)
    if valid_ids:
        try:
            await client.delete_messages(chat_id=chat_id, message_ids=valid_ids)
        except Exception as e:
            logger.error("delete_messages fallback failed for %s: %s", valid_ids, e)


async def _send_delete_notice(client: Client, chat_id: int, reply_to_msg: Message | None, seconds: int):
    text = f"<b>‼️ Deleting in {seconds}s, forward quickly...</b>"
    try:
        if reply_to_msg is not None:
            return await reply_to_msg.reply(                text,
                parse_mode=enums.ParseMode.HTML,
            )
    except Exception as e:
        logger.error("reply_to_msg.reply failed in _send_delete_notice: %s", e)

    try:
        return await client.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        logger.error("client.send_message failed in _send_delete_notice: %s", e)
        return None


async def _countdown_delete_notice(client: Client, chat_id: int, notice_msg, target_msgs, total_seconds: int | None = None, step: int = 10, done_text: str = "<b>ʏᴏᴜʀ ᴠɪᴅᴇᴏ / ꜰɪʟᴇ ɪꜱ sᴜᴄᴄᴇssғᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ !!</b>"):
    """Legacy fallback used only if MongoDB scheduling fails."""
    await asyncio.sleep(max(1, int(total_seconds or _get_auto_delete_seconds())))
    await _delete_messages_safely(client, chat_id, list(target_msgs or []))
    if notice_msg is not None:
        try:
            await notice_msg.edit_text(done_text, parse_mode=enums.ParseMode.HTML)
            await asyncio.sleep(5)
            await notice_msg.delete()
        except Exception:
            logger.exception("AUTO_DELETE_NOTICE_CLEANUP_FAILED chat=%s", chat_id)


async def _schedule_file_auto_delete(client: Client, chat_id: int, sent_msgs: list[Message], reply_to_msg: Message | None = None, done_text: str = "<b>ʏᴏᴜʀ ᴠɪᴅᴇᴏ / ꜰɪʟᴇ ɪꜱ sᴜᴄᴄᴇssғᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ !!</b>", enabled: bool | None = None):
    """Persist deletion before returning, so Render restarts cannot lose it."""
    if enabled is None:
        enabled = AUTO_DELETE
    if not enabled:
        logger.info("AUTO_DELETE_NOT_SCHEDULED chat=%s reason=disabled", chat_id)
        return

    message_ids = [int(msg.id) for msg in (sent_msgs or []) if msg and getattr(msg, "id", None)]
    if not message_ids:
        logger.warning("AUTO_DELETE_NOT_SCHEDULED chat=%s reason=no_message_ids", chat_id)
        return

    del_seconds = _get_auto_delete_seconds()
    notice = await _send_delete_notice(client, chat_id, reply_to_msg, del_seconds)
    now = datetime.utcnow()
    job = {
        "chat_id": int(chat_id),
        "message_ids": message_ids,
        "notice_message_id": int(notice.id) if notice and getattr(notice, "id", None) else None,
        "due_at": now + timedelta(seconds=del_seconds),
        "next_update_at": now + timedelta(seconds=10),
        "status": "pending",
        "attempts": 0,
        "done_text": done_text,
        "created_at": now,
    }
    try:
        result = await db.db["auto_delete_jobs"].insert_one(job)
        logger.info(
            "AUTO_DELETE_SCHEDULED job=%s chat=%s messages=%s delay=%ss due_at=%s",
            result.inserted_id, chat_id, message_ids, del_seconds, job["due_at"].isoformat(),
        )
    except Exception:
        logger.exception("AUTO_DELETE_PERSIST_FAILED chat=%s messages=%s", chat_id, message_ids)
        asyncio.create_task(_countdown_delete_notice(
            client, chat_id, notice, sent_msgs,
            total_seconds=del_seconds, done_text=done_text,
        ))


@Client.on_message(filters.command("start") & filters.incoming)
async def start(client, message):
    request_started = time.perf_counter()
    if EMOJI_MODE:
        asyncio.create_task(_react_to_start(message))
    m = message
    if len(m.command) == 2 and m.command[1].startswith(('notcopy', 'sendall')):
        _, userid, verify_id, file_id = m.command[1].split("_", 3)
        user_id = int(userid)
        grp_id = temp.VERIFICATIONS.get(user_id, 0)
        settings = await get_settings(grp_id)         
        verify_id_info = await db.get_verify_id_info(user_id, verify_id)
        if not verify_id_info or verify_id_info["verified"]:
            return await message.reply("<b>ʟɪɴᴋ ᴇxᴘɪʀᴇᴅ ᴛʀʏ ᴀɢᴀɪɴ...</b>")  
        
        ist_timezone = pytz.timezone('Asia/Kolkata')
        if await db.user_verified(user_id):
            key = "third_time_verified"
        else:
            key = "second_time_verified" if await db.is_user_verified(user_id) else "last_verified"
        current_time = datetime.now(tz=ist_timezone)
        result = await db.update_notcopy_user(user_id, {key:current_time})
        await db.update_verify_id_info(user_id, verify_id, {"verified":True})
        if key == "third_time_verified": 
            num = 3 
        else: 
            num =  2 if key == "second_time_verified" else 1 
        if key == "third_time_verified": 
            msg = script.THIRDT_VERIFY_COMPLETE_TEXT
        else:
            msg = script.SECOND_VERIFY_COMPLETE_TEXT if key == "second_time_verified" else script.VERIFY_COMPLETE_TEXT
        if message.command[1].startswith('sendall'):
            verifiedfiles = f"https://telegram.me/{temp.U_NAME}?start=allfiles_{grp_id}_{file_id}"
        else:
            verifiedfiles = f"https://telegram.me/{temp.U_NAME}?start=file_{grp_id}_{file_id}"
        await client.send_message(settings['log'], script.VERIFIED_LOG_TEXT.format(m.from_user.mention, user_id, datetime.now(pytz.timezone('Asia/Kolkata')).strftime('%d %B %Y'), num))
        btn = [[
            InlineKeyboardButton("✅ ᴄʟɪᴄᴋ ʜᴇʀᴇ ᴛᴏ ɢᴇᴛ ꜰɪʟᴇ ✅", url=verifiedfiles),
        ]]
        reply_markup=InlineKeyboardMarkup(btn)
        dlt=await m.reply_photo(
            photo=(VERIFY_IMG),
            caption=msg.format(message.from_user.mention, get_readable_time(TWO_VERIFY_GAP)),
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )
        await asyncio.sleep(300)
        await dlt.delete()
        return         
    if message.chat.type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        buttons = [[
                    InlineKeyboardButton('❤️ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ ❤️', url=f'http://t.me/{temp.U_NAME}?startgroup=true')
                ],[
                    InlineKeyboardButton('🍁 Update Channel 🍁', url=UPDATE_CHNL_LNK)
                  ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        await message.reply(script.GSTART_TXT.format(message.from_user.mention if message.from_user else message.chat.title, temp.U_NAME, temp.B_NAME), reply_markup=reply_markup, disable_web_page_preview=True)
        await asyncio.sleep(2) 
        if not await db.get_chat(message.chat.id):
            total=await client.get_chat_members_count(message.chat.id)
            await client.send_message(LOG_CHANNEL, script.LOG_TEXT_G.format(message.chat.title, message.chat.id, total, "Unknown"))       
            await db.add_chat(message.chat.id, message.chat.title)
        return 
    if not await db.is_user_exist(message.from_user.id):
        await db.add_user(message.from_user.id, message.from_user.first_name)
        # User registration is required, but the admin log must not delay file delivery.
        asyncio.create_task(
            client.send_message(
                LOG_CHANNEL,
                script.LOG_TEXT_P.format(message.from_user.id, message.from_user.mention),
            )
        )
    
    if len(message.command) == 2 and message.command[1].startswith("trend_"):
        token = message.command[1].split("_", 1)[1]
        try:
            link_data = await db.db["trending_search_links"].find_one(
                {"_id": token, "day": datetime.now(pytz.timezone("Asia/Kolkata")).strftime("%Y-%m-%d")}
            )
            search_text = str((link_data or {}).get("query") or "").strip()
            if not search_text:
                return await message.reply_text("⚠️ This trending search link has expired. Please run /trending again.")
            message.text = search_text
            # Opening a trending deep link is a new search event.
            await record_trending_search(search_text)
            await auto_filter(client, message)
        except Exception:
            logger.exception("Failed to open trending search link")
            await message.reply_text("⚠️ Couldn't start that search. Please try again.")
        return

    if len(message.command) != 2:
        buttons = [[
            _colored_button("𝙰𝚋𝚘𝚞𝚝", style="success", callback_data="about"),
            _colored_button("𝙲𝚕𝚘𝚜𝚎", style="danger", callback_data="close_data"),
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)

        await message.reply_photo(
            photo=random.choice(PICS),
            caption=_build_welcome_caption(message.from_user.mention),
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )
        return

    if len(message.command) == 2 and message.command[1] in ["subscribe", "error", "okay", "help"]:
        buttons = [[
            _colored_button("About", style="success", callback_data="about"),
            _colored_button("Close", style="danger", callback_data="close_data"),
        ]]
        reply_markup = InlineKeyboardMarkup(buttons)

        await message.reply_photo(
            photo=random.choice(PICS),
            caption=_build_welcome_caption(message.from_user.mention),
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )
        return
    if message.command[1].startswith("reff_"):
        try:
            user_id = int(message.command[1].split("_")[1])
        except ValueError:
            await message.reply_text("Invalid refer!")
            return
        if user_id == message.from_user.id:
            await message.reply_text("Hᴇʏ Dᴜᴅᴇ, Yᴏᴜ Cᴀɴ'ᴛ Rᴇғᴇʀ Yᴏᴜʀsᴇʟғ 🤣!\n\nsʜᴀʀᴇ ʟɪɴᴋ ʏᴏᴜʀ ғʀɪᴇɴᴅ ᴀɴᴅ ɢᴇᴛ 10 ʀᴇғᴇʀʀᴀʟ ᴘᴏɪɴᴛ ɪғ ʏᴏᴜ ᴀʀᴇ ᴄᴏʟʟᴇᴄᴛɪɴɢ 100 ʀᴇғᴇʀʀᴀʟ ᴘᴏɪɴᴛs ᴛʜᴇɴ ʏᴏᴜ ᴄᴀɴ ɢᴇᴛ 1 ᴍᴏɴᴛʜ ғʀᴇᴇ ᴘʀᴇᴍɪᴜᴍ ᴍᴇᴍʙᴇʀsʜɪᴘ.")
            return
        if referdb.is_user_in_list(message.from_user.id):
            await message.reply_text("Yᴏᴜ ʜᴀᴠᴇ ʙᴇᴇɴ ᴀʟʀᴇᴀᴅʏ ɪɴᴠɪᴛᴇᴅ ❗")
            return
        if await db.is_user_exist(message.from_user.id): 
            await message.reply_text("‼️ Yᴏᴜ Hᴀᴠᴇ Bᴇᴇɴ Aʟʀᴇᴀᴅʏ Iɴᴠɪᴛᴇᴅ ᴏʀ Jᴏɪɴᴇᴅ")
            return 
        try:
            uss = await client.get_users(user_id)
        except Exception:
            return 	    
        referdb.add_user(message.from_user.id)
        fromuse = referdb.get_refer_points(user_id) + 10
        if fromuse == 100:
            referdb.add_refer_points(user_id, 0) 
            await message.reply_text(f"🎉 𝗖𝗼𝗻𝗴𝗿𝗮𝘁𝘂𝗹𝗮𝘁𝗶𝗼𝗻𝘀! 𝗬𝗼𝘂 𝘄𝗼𝗻 𝟭𝟬 𝗥𝗲𝗳𝗲𝗿𝗿𝗮𝗹 𝗽𝗼𝗶𝗻𝘁 𝗯𝗲𝗰𝗮𝘂𝘀𝗲 𝗬𝗼𝘂 𝗵𝗮𝘃𝗲 𝗯𝗲𝗲𝗻 𝗦𝘂𝗰𝗰𝗲𝘀𝘀𝗳𝘂𝗹𝗹𝘆 𝗜𝗻𝘃𝗶𝘁𝗲𝗱 ☞ {uss.mention}!")		    
            await client.send_message(chat_id=user_id, text=f"You have been successfully invited by {message.from_user.mention}!") 	
            seconds = 2592000
            if seconds > 0:
                expiry_time = datetime.datetime.now() + datetime.timedelta(seconds=seconds)
                user_data = {"id": user_id, "expiry_time": expiry_time}
                await db.update_user(user_data)
                await client.send_message(
                chat_id=user_id,
                text=f"<b>Hᴇʏ {uss.mention}\n\nYᴏᴜ ɢᴏᴛ 1 ᴍᴏɴᴛʜ ᴘʀᴇᴍɪᴜᴍ sᴜʙsᴄʀɪᴘᴛɪᴏɴ ʙʏ ɪɴᴠɪᴛɪɴɢ 10 ᴜsᴇʀs ❗", disable_web_page_preview=True              
                )
            for admin in ADMINS:
                await client.send_message(chat_id=admin, text=f"Sᴜᴄᴄᴇss ғᴜʟʟʏ ᴛᴀsᴋ ᴄᴏᴍᴘʟᴇᴛᴇᴅ ʙʏ ᴛʜɪs ᴜsᴇʀ:\n\nuser Nᴀᴍᴇ: {uss.mention}\n\nUsᴇʀ ɪᴅ: {uss.id}!")	
        else:
            referdb.add_refer_points(user_id, fromuse)
            await message.reply_text(f"You have been successfully invited by {uss.mention}!")
            await client.send_message(user_id, f"𝗖𝗼𝗻𝗴𝗿𝗮𝘁𝘂𝗹𝗮𝘁𝗶𝗼𝗻𝘀! 𝗬𝗼𝘂 𝘄𝗼𝗻 𝟭𝟬 𝗥𝗲𝗳𝗲𝗿𝗿𝗮𝗹 𝗽𝗼𝗶𝗻𝘁 𝗯𝗲𝗰𝗮𝘂𝘀𝗲 𝗬𝗼𝘂 𝗵𝗮𝘃𝗲 𝗯𝗲𝗲𝗻 𝗦𝘂𝗰𝗰𝗲𝘀𝘀𝗳𝘂𝗹𝗹𝘆 𝗜𝗻𝘃𝗶𝘁𝗲𝗱 ☞{message.from_user.mention}!")
        return
        
    if len(message.command) == 2 and message.command[1] in ["premium"]:
        buttons = [[
                    InlineKeyboardButton('📲 ꜱᴇɴᴅ ᴘᴀʏᴍᴇɴᴛ ꜱᴄʀᴇᴇɴꜱʜᴏᴛ', url=OWNER_LNK)
                  ],[
                    InlineKeyboardButton('❌ ᴄʟᴏꜱᴇ ❌', callback_data='close_data')
                  ]]
        reply_markup = InlineKeyboardMarkup(buttons)
        await message.reply_photo(
            photo=(SUBSCRIPTION),
            caption=script.PREPLANS_TXT.format(message.from_user.mention, OWNER_UPI_ID, QR_CODE),
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML
        )
        return  
    
    if len(message.command) == 2 and message.command[1].startswith('getfile'):
        movies = message.command[1].split("-", 1)[1]

        # New links carry a short opaque token; resolve it to the complete
        # original query stored by the group search handler. Keep legacy
        # human-readable slugs working for links already posted in groups.
        if re.fullmatch(r"[0-9a-f]{12}", movies, re.IGNORECASE):
            try:
                link_doc = (
                    await db.db["group_getfile_links"].find_one({"_id": movies})
                    if getattr(db, "db", None) is not None else None
                )
                if link_doc and link_doc.get("query"):
                    movies = str(link_doc["query"])
                else:
                    logger.warning("Get Files deep-link token not found: %s", movies)
                    await message.reply_text(
                        "⚠️ This Get Files link has expired or is invalid. Please search the title again in the group."
                    )
                    return
            except Exception:
                logger.exception("Failed to resolve Get Files deep-link token")
                await message.reply_text(
                    "⚠️ Could not open this Get Files link. Please try the group search again."
                )
                return

        # Get Files deep links enter here before the normal file-delivery
        # force-sub gate below. Enforce the same global subscription rules
        # before allowing a search to run from a group link.
        if not await db.has_premium_access(message.from_user.id):
            sub_buttons = []
            fsub_channels = await _get_force_sub_channels(client)
            sub_tasks = []
            if fsub_channels:
                sub_tasks.append(asyncio.create_task(
                    is_subscribed(client, message.from_user.id, fsub_channels)
                ))
            if AUTH_REQ_CHANNELS:
                sub_tasks.append(asyncio.create_task(
                    is_req_subscribed(client, message.from_user.id, AUTH_REQ_CHANNELS)
                ))
            if sub_tasks:
                sub_results = await asyncio.gather(*sub_tasks, return_exceptions=True)
                for result in sub_results:
                    if isinstance(result, Exception):
                        logger.error("Get Files force-sub check failed: %r", result)
                        sub_buttons.append([
                            InlineKeyboardButton(
                                "⚠️ Subscription check unavailable — try again",
                                callback_data=f"checksub#getfile#{movies}"
                            )
                        ])
                    else:
                        sub_buttons.extend(result)

            if sub_buttons:
                sub_buttons.append([
                    InlineKeyboardButton(
                        "♻️ ᴛʀʏ ᴀɢᴀɪɴ ♻️",
                        callback_data=f"checksub#getfile#{movies}"
                    )
                ])
                await message.reply_text(
                    _force_sub_prompt(sub_buttons),
                    reply_markup=InlineKeyboardMarkup(sub_buttons)
                )
                logger.info(
                    "FORCE_SUB_BLOCK source=getfile user_id=%s query=%r",
                    message.from_user.id, movies
                )
                return

        quality_match = re.search(r"-q?(360p|480p|540p|720p|1080p|1440p|2160p|4k)$", movies, re.IGNORECASE)
        deep_link_quality = quality_match.group(1).lower() if quality_match else None
        if quality_match:
            movies = movies[:quality_match.start()]

        # Parse language from the untouched Get Files slug before converting
        # separators. Pass it explicitly so language intent cannot be lost or
        # reinterpreted by later query normalization.
        deep_link_language = extract_requested_language(movies.replace("-", " "))
        movie = movies.replace('-', ' ')
        message.text = movie
        # Exact SxxEyy deep links must filter episode and requested language
        # before any broad season/quality results can be displayed.
        # Count only after token resolution and force-sub checks succeed, when
        # the Get Files deep link is actually about to execute its search.
        await record_trending_search(movie)
        await auto_filter(
            client, message, deep_link=True, deep_link_quality=deep_link_quality,
            deep_link_language=deep_link_language,
        )
        return
    
    data = message.command[1]
    try:
        _, grp_id, file_id = data.split("_", 2)
        grp_id = int(grp_id)
    except:
        _, grp_id, file_id = "", 0, data

    # Start independent lookups together so database latency overlaps.
    file_details_task = asyncio.create_task(get_file_details(file_id))
    premium_task = asyncio.create_task(db.has_premium_access(message.from_user.id))
    settings_task = asyncio.create_task(get_settings(grp_id)) if grp_id else None
    has_premium = await premium_task
    settings = await settings_task if settings_task else None

    if not has_premium: 
        try:
            btn = []
            # The second payload field is a group ID only for legacy file links.
            # Some valid file identifiers/title slugs are non-numeric (e.g. "nightborn").
            # In that case, skip group-specific settings but still enforce global Force Sub.
            chat = grp_id if grp_id else None
            settings = await get_settings(chat) if chat is not None else None
            group_fsub_channels = (settings.get("fsub", []) if settings else []) or []
            fsub_channels = list(dict.fromkeys(group_fsub_channels + await _get_force_sub_channels(client))) 

            # Check both subscription groups concurrently when both are configured.
            sub_tasks = []
            if fsub_channels:
                sub_tasks.append(asyncio.create_task(
                    is_subscribed(client, message.from_user.id, fsub_channels)
                ))
            if AUTH_REQ_CHANNELS:
                sub_tasks.append(asyncio.create_task(
                    is_req_subscribed(client, message.from_user.id, AUTH_REQ_CHANNELS)
                ))
            if sub_tasks:
                sub_results = await asyncio.gather(*sub_tasks, return_exceptions=True)
                for result in sub_results:
                    if isinstance(result, Exception):
                        raise result
                    btn += result
            if btn:
                if len(message.command) > 1 and "_" in message.command[1]:
                    kk, file_id = message.command[1].split("_", 1)
                    btn.append([
                        InlineKeyboardButton("♻️ ᴛʀʏ ᴀɢᴀɪɴ ♻️", callback_data=f"checksub#{kk}#{file_id}")
                    ])
                    reply_markup = InlineKeyboardMarkup(btn)
                await message.reply_text(
                    _force_sub_prompt(btn),
                    reply_markup=reply_markup
                )
                return

        except Exception as e:
            # Never deliver a file when a required membership check failed.
            await log_error(client, f"❗️ Force Sub Error (blocked):\n\n{repr(e)}")
            logger.exception("FORCE_SUB_CHECK_UNAVAILABLE user_id=%s; blocking file delivery", message.from_user.id)

            # Get Files deep links use getfile-<slug>, not the legacy
            # underscore payload. Preserve both formats for Try Again.
            retry_data = message.command[1]
            if retry_data.startswith("getfile-"):
                retry_key, retry_file = "getfile", retry_data[len("getfile-"):]
            elif "_" in retry_data:
                retry_key, retry_file = retry_data.split("_", 1)
            else:
                retry_key, retry_file = retry_data, ""

            retry_rows = []
            try:
                retry_channels = locals().get("fsub_channels")
                if not retry_channels:
                    retry_channels = await _get_force_sub_channels(client)
                retry_rows = await _force_sub_request_link_buttons(
                    client, retry_channels
                )
            except Exception:
                logger.exception(
                    "Could not build fallback Force Sub request links for user_id=%s",
                    message.from_user.id,
                )

            if retry_file:
                retry_rows.append([InlineKeyboardButton(
                    "♻️ TRY AGAIN",
                    callback_data=f"checksub#{retry_key}#{retry_file}"
                )])

            retry_markup = InlineKeyboardMarkup(retry_rows) if retry_rows else None
            await message.reply_text(
                "⚠️ <b>Subscription check unavailable.</b>\n\n"
                "If you are not a channel member, use the Request to Join button below. "
                "After submitting your request, tap Try Again. File delivery stays paused "
                "until Telegram confirms your membership or pending join request.",
                reply_markup=retry_markup,
                parse_mode=enums.ParseMode.HTML,
            )
            return


    user_id = m.from_user.id
    if not has_premium:
        try:
            grp_id = int(grp_id)
            if settings is None:
                settings = await get_settings(grp_id)

            # Skip verification-related database reads entirely when verification is disabled.
            if settings.get("is_verify", IS_VERIFY):
                user_verified = await db.is_user_verified(user_id)
                is_second_shortener = await db.use_second_shortener(user_id, settings.get('verify_time', TWO_VERIFY_GAP))
                is_third_shortener = await db.use_third_shortener(user_id, settings.get('third_verify_time', THREE_VERIFY_GAP))
            else:
                user_verified = True
                is_second_shortener = False
                is_third_shortener = False

            if settings.get("is_verify", IS_VERIFY) and (not user_verified or is_second_shortener or is_third_shortener):
                verify_id = ''.join(random.choices(string.ascii_uppercase + string.digits, k=7))
                await db.create_verify_id(user_id, verify_id)
                temp.VERIFICATIONS[user_id] = grp_id
                if message.command[1].startswith('allfiles'):
                    verify = await get_shortlink(f"https://telegram.me/{temp.U_NAME}?start=sendall_{user_id}_{verify_id}_{file_id}", grp_id, is_second_shortener, is_third_shortener)
                else:
                    verify = await get_shortlink(f"https://telegram.me/{temp.U_NAME}?start=notcopy_{user_id}_{verify_id}_{file_id}", grp_id, is_second_shortener, is_third_shortener)
                if is_third_shortener:
                    howtodownload = settings.get('tutorial_3', TUTORIAL_3)
                else:
                    howtodownload = settings.get('tutorial_2', TUTORIAL_2) if is_second_shortener else settings.get('tutorial', TUTORIAL)
                buttons = [[
                    InlineKeyboardButton(text="♻️ ᴄʟɪᴄᴋ ʜᴇʀᴇ ᴛᴏ ᴠᴇʀɪꜰʏ ♻️", url=verify)
                ],[
                    InlineKeyboardButton(text="⁉️ ʜᴏᴡ ᴛᴏ ᴠᴇʀɪꜰʏ ⁉️", url=howtodownload)
                ]]
                reply_markup=InlineKeyboardMarkup(buttons)
                if await db.user_verified(user_id): 
                    msg = script.THIRDT_VERIFICATION_TEXT
                else:            
                    msg = script.SECOND_VERIFICATION_TEXT if is_second_shortener else script.VERIFICATION_TEXT
                n=await m.reply_text(
                    text=msg.format(message.from_user.mention),
                    protect_content = True,
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML
                )
                await asyncio.sleep(300) 
                await n.delete()
                await m.delete()
                return
        except Exception as e:
            print(f"Error In Verification - {e}")
            pass

    files_ = await file_details_task

    # Check premium-only titles before any file is delivered.
    if data.startswith("allfiles"):
        candidate_files = temp.GETALL.get(file_id) or []
        restricted_title = await _premium_title_access_denied(
            client, message.from_user.id, candidate_files, paid_premium=has_premium
        )
        if restricted_title:
            return await _premium_movie_notice(message, restricted_title)
    else:
        candidate_files = files_ or []
        if not candidate_files and file_id:
            try:
                candidate_files = await get_file_details(file_id) or []
            except Exception:
                candidate_files = []
        restricted_title = await _premium_title_access_denied(
            client, message.from_user.id, candidate_files, paid_premium=has_premium
        )
        if restricted_title:
            return await _premium_movie_notice(message, restricted_title)

    if data.startswith("allfiles"):
        try:
            files = temp.GETALL.get(file_id)
            if not files:
                return await message.reply('<b><i>ɴᴏ ꜱᴜᴄʜ ғɪʟᴇ ᴇxɪsᴛꜱ !</b></i>')

            allowed, quota_applies = await _reserve_daily_file_slots(
                client, message.from_user.id, len(files), has_premium=has_premium
            )
            if allowed <= 0:
                return await _send_daily_limit_notice(message, message.from_user.id)

            filesarr = []
            failed_reservations = 0
            if settings is None:
                settings = await get_settings(int(grp_id))
            for item in files[:allowed]:
                try:
                    current_file_id = item.file_id
                    f_caption = item.caption if item.caption else item.file_name
                    sent = await _send_indexed_media(
                        client, message.from_user.id, current_file_id, item,
                        caption=f_caption,
                        protect_content=settings.get('file_secure', PROTECT_CONTENT),
                        reply_markup=None,
                    )
                    filesarr.append(sent)
                    _schedule_thunder_watch_button(sent, current_file_id, item)
                except Exception:
                    failed_reservations += 1
                    logger.exception("Failed to deliver one file in allfiles batch")

            if quota_applies and failed_reservations:
                await _release_daily_file_slots(message.from_user.id, failed_reservations)

            if filesarr:
                await _schedule_file_auto_delete(
                    client,
                    message.from_user.id,
                    filesarr,
                    reply_to_msg=filesarr[-1],
                    done_text="<b>ʏᴏᴜʀ ᴀʟʟ ᴠɪᴅᴇᴏꜱ/ғɪʟᴇꜱ ᴀʀᴇ ᴅᴇʟᴇᴛᴇᴅ ꜱᴜᴄᴄᴇssғᴜʟʟʏ !\\nᴋɪɴᴅʟʏ ꜱᴇᴀʀᴄʜ ᴀɢᴀɪɴ</b>",
                    enabled=settings.get("auto_delete", AUTO_DELETE),
                )

            if quota_applies:
                await _send_daily_limit_notice(message, message.from_user.id)
            return
        except Exception as e:
            logger.exception(e)
            return

    user = message.from_user.id
    if settings is None:
        settings = await get_settings(int(grp_id))
    if not files_:
        try:
            _, file_id = ((base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))).decode("ascii")).split("_", 1)
        except Exception:
            logger.exception("Could not decode fallback file identifier")
            return await message.reply('ɴᴏ ꜱᴜᴄʜ ғɪʟᴇ ᴇxɪsᴛꜱ !')

        allowed, quota_applies = await _reserve_daily_file_slots(
            client, message.from_user.id, 1, has_premium=has_premium
        )
        if allowed <= 0:
            return await _send_daily_limit_notice(message, message.from_user.id)

        try:
            msg = await client.send_cached_media(
                chat_id=message.from_user.id,
                file_id=file_id,
                protect_content=settings.get('file_secure', PROTECT_CONTENT),
                reply_markup=None
            )
            filetype = msg.media
            file = getattr(msg, filetype.value)
            f_caption = getattr(msg, "caption", None) or file.file_name
            await msg.edit_caption(f_caption, reply_markup=None)
            await _schedule_file_auto_delete(
                client, message.from_user.id, [msg], reply_to_msg=msg,
                enabled=settings.get("auto_delete", AUTO_DELETE),
            )
            if quota_applies:
                await _send_daily_limit_notice(message, message.from_user.id)
            return
        except Exception as e:
            if quota_applies:
                await _release_daily_file_slots(message.from_user.id, 1)
            logger.exception(e)
            return await message.reply('ɴᴏ ꜱᴜᴄʜ ғɪʟᴇ ᴇxɪsᴛꜱ !')

    files = files_[0]
    allowed, quota_applies = await _reserve_daily_file_slots(client, message.from_user.id, 1, has_premium=has_premium)
    if allowed <= 0:
        return await _send_daily_limit_notice(message, message.from_user.id)

    f_caption = files.caption if files.caption else files.file_name
    try:
        send_started = time.perf_counter()
        msg = await _send_indexed_media(
            client, message.from_user.id, file_id, files,
            caption=f_caption,
            protect_content=settings.get('file_secure', PROTECT_CONTENT),
            reply_markup=None,
        )
        send_ms = (time.perf_counter() - send_started) * 1000
        total_ms = (time.perf_counter() - request_started) * 1000
        logger.info(
            "FILE_DELIVERY user=%s file=%s telegram_send_ms=%.0f total_ms=%.0f",
            message.from_user.id, file_id, send_ms, total_ms
        )
        _schedule_thunder_watch_button(msg, file_id, files)
        await _schedule_file_auto_delete(
            client, message.from_user.id, [msg], reply_to_msg=msg,
            enabled=settings.get("auto_delete", AUTO_DELETE),
        )
        if quota_applies:
            await _send_daily_limit_notice(message, message.from_user.id)
        return
    except Exception:
        if quota_applies:
            await _release_daily_file_slots(message.from_user.id, 1)
        logger.exception("Could not deliver requested file")
        return await message.reply("⚠️ I couldn't send that file. Please try again.")



@Client.on_message(filters.command('logs') & filters.user(ADMINS))
async def log_file(bot, message):
    try:
        await message.reply_document('DreamXlogs.txt', caption="📑 **ʟᴏɢꜱ**")
    except Exception as e:
        await message.reply(str(e))



@Client.on_message(filters.command("delete") & filters.user(ADMINS))
async def delete(bot, message):
    reply = message.reply_to_message

    if not reply or not reply.media:
        return await message.reply_text(
            "Reply to a database file with /delete."
        )

    media = None

    for file_type in ("document", "video", "audio"):
        media = getattr(reply, file_type, None)
        if media:
            break

    if not media:
        return await message.reply_text(
            "Unsupported file format."
        )

    try:
        file_id, file_ref = unpack_new_file_id(media.file_id)

        # First try the exact indexed file ID.
        result = await Media.collection.delete_one(
            {"_id": file_id}
        )

        if not result.deleted_count:
            result = await Media2.collection.delete_one(
                {"_id": file_id}
            )

        # Fallback: find one matching file by metadata.
        if not result.deleted_count:
            file_name = re.sub(
                r"(_|\-|\.|\+)",
                " ",
                str(media.file_name)
            )

            query = {
                "file_size": media.file_size,
                "mime_type": media.mime_type,
            }

            for name in (file_name, media.file_name):
                if name:
                    query["file_name"] = name

                    result = await Media.collection.delete_one(query)

                    if not result.deleted_count:
                        result = await Media2.collection.delete_one(query)

                    if result.deleted_count:
                        break

        if result.deleted_count:
            await message.reply_text(
                "Fɪʟᴇ sᴜᴄᴄᴇssғᴜʟʟʏ ᴅᴇʟᴇᴛᴇᴅ ғʀᴏᴍ ᴅᴀᴛᴀʙᴀsᴇ ✅"
            )
        else:
            await message.reply_text(
                "Fɪʟᴇ ɴᴏᴛ ғᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀsᴇ ❌"
            )

    except Exception as e:
        logger.exception("Delete file error: %s", e)
        await message.reply_text(
            "An error occurred while deleting the file. Check Render logs."
        )



@Client.on_message(filters.command('deleteall') & filters.user(ADMINS))
async def delete_all_index(bot, message):
    await message.reply_text(
        'ᴛʜɪꜱ ᴡɪʟʟ ᴅᴇʟᴇᴛᴇ ᴀʟʟ ʏᴏᴜʀ ɪɴᴅᴇxᴇᴅ ꜰɪʟᴇꜱ !\nᴅᴏ ʏᴏᴜ ꜱᴛɪʟʟ ᴡᴀɴᴛ ᴛᴏ ᴄᴏɴᴛɪɴᴜᴇ ?',
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        text="⚠️ ʏᴇꜱ ⚠️", callback_data="autofilter_delete"
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="❌ ɴᴏ ❌", callback_data="close_data"
                    )
                ],
            ]
        ),
        quote=True,
    )


@Client.on_message(filters.command('settings'))
async def settings(client, message):
    user_id = message.from_user.id if message.from_user else None
    if not user_id:
        return await message.reply(f"ʏᴏᴜ'ʀᴇ ᴀɴᴏɴʏᴍᴏᴜꜱ ᴀᴅᴍɪɴ.")
    chat_type = message.chat.type
    if chat_type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        grp_id = message.chat.id
        if not await is_check_admin(client, grp_id, message.from_user.id):
            return await message.reply_text(script.NT_ADMIN_ALRT_TXT)
        await db.connect_group(grp_id, user_id)
        btn = [[
                InlineKeyboardButton("👤 ᴏᴘᴇɴ ɪɴ ᴘʀɪᴠᴀᴛᴇ ᴄʜᴀᴛ 👤", callback_data=f"opnsetpm#{grp_id}")
              ],[
                InlineKeyboardButton("👥 ᴏᴘᴇɴ ʜᴇʀᴇ 👥", callback_data=f"opnsetgrp#{grp_id}")
              ]]
        await message.reply_text(
                text="<b>ᴡʜᴇʀᴇ ᴅᴏ ʏᴏᴜ ᴡᴀɴᴛ ᴛᴏ ᴏᴘᴇɴ ꜱᴇᴛᴛɪɴɢꜱ ᴍᴇɴᴜ ? ⚙️</b>",
                reply_markup=InlineKeyboardMarkup(btn),
                disable_web_page_preview=True,
                parse_mode=enums.ParseMode.HTML,
                reply_to_message_id=message.id
        )
    elif chat_type == enums.ChatType.PRIVATE:
        connected_groups = await db.get_connected_grps(user_id)
        if not connected_groups:
            return await message.reply_text("Nᴏ Cᴏɴɴᴇᴄᴛᴇᴅ Gʀᴏᴜᴘs Fᴏᴜɴᴅ .")
        group_list = []
        for group in connected_groups:
            try:
                Chat = await client.get_chat(group)
                group_list.append([ InlineKeyboardButton(text=Chat.title, callback_data=f"grp_pm#{Chat.id}") ])
            except Exception as e:
                print(f"Error In PM Settings Button - {e}")
                pass
        await message.reply_text(
                    "⚠️ ꜱᴇʟᴇᴄᴛ ᴛʜᴇ ɢʀᴏᴜᴘ ᴡʜᴏꜱᴇ ꜱᴇᴛᴛɪɴɢꜱ ʏᴏᴜ ᴡᴀɴᴛ ᴛᴏ ᴄʜᴀɴɢᴇ.\n\n"
                    "ɪꜰ ʏᴏᴜʀ ɢʀᴏᴜᴘ ɪꜱ ɴᴏᴛ ꜱʜᴏᴡɪɴɢ ʜᴇʀᴇ,\n"
                    "ᴜꜱᴇ /reload ɪɴ ᴛʜᴀᴛ ɢʀᴏᴜᴘ ᴀɴᴅ ɪᴛ ᴡɪʟʟ ᴀᴘᴘᴇᴀʀ ʜᴇʀᴇ.",
                    reply_markup=InlineKeyboardMarkup(group_list)
                )


@Client.on_message(filters.command('reload'))
async def connect_group(client, message):
    user_id = message.from_user.id
    if message.chat.type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        await db.connect_group(message.chat.id, user_id)
        await message.reply_text("Gʀᴏᴜᴘ Rᴇʟᴏᴀᴅᴇᴅ ✅ Nᴏᴡ Yᴏᴜ Cᴀɴ Mᴀɴᴀɢᴇ Tʜɪs Gʀᴏᴜᴘ Fʀᴏᴍ PM.")
    elif message.chat.type == enums.ChatType.PRIVATE:
        if len(message.command) < 2:
            await message.reply_text("Example: /reload 123456789")
            return
        try:
            group_id = int(message.command[1])
            if not await is_check_admin(client, group_id, user_id):
                await message.reply_text(script.NT_ADMIN_ALRT_TXT)
                return
            chat = await client.get_chat(group_id)
            await db.connect_group(group_id, user_id)
            await message.reply_text(f"Lɪɴᴋᴇᴅ sᴜᴄᴄᴇssғᴜʟʟʏ ✅ {chat.title} ᴛᴏ PM.")
        except:
            await message.reply_text("Invalid group ID or error occurred.")


@Client.on_message(filters.command('set_template'))
async def save_template(client, message):
    user_id = message.from_user.id if message.from_user else None
    if not user_id:
        return await message.reply("ʏᴏᴜ'ʀᴇ ᴀɴᴏɴʏᴍᴏᴜꜱ ᴀᴅᴍɪɴ.")

    if message.chat.type not in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        return await message.reply("⚠️ ᴜꜱᴇ ᴛʜɪꜱ ᴄᴏᴍᴍᴀɴᴅ ɪɴ ᴀ ɢʀᴏᴜᴘ ᴄʜᴀᴛ.")

    group_id = message.chat.id
    title = message.chat.title
    if not await is_check_admin(client, group_id, user_id):
        await message.reply_text(script.NT_ADMIN_ALRT_TXT)
        return
    if len(message.command) < 2:
        return await message.reply("⚠️ ɴᴏ ᴛᴇᴍᴘʟᴀᴛᴇ ᴘʀᴏᴠɪᴅᴇᴅ!")

    template = message.text.split(" ", 1)[1]
    await save_group_settings(group_id, 'template', template)
    await message.reply(
        f"✅ ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ᴜᴘᴅᴀᴛᴇᴅ ᴛᴇᴍᴘʟᴀᴛᴇ ꜰᴏʀ <code>{title}</code> ᴛᴏ:\n\n{template}"
    )