import logging
import re
import uuid
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from pyrogram.enums import ButtonStyle
from info import ADMINS
from database.users_chats_db import db

logger = logging.getLogger(__name__)
COLLECTION = "movie_notify_requests"
SETTINGS = "bot_feature_settings"
FEATURE_ID = "notify_me"


def _admin(user_id):
    try:
        return int(user_id) in {int(x) for x in (ADMINS or []) if str(x).lstrip("-").isdigit()}
    except Exception:
        return False


def _database():
    database = getattr(db, "db", None)
    return database if database is not None else None


def _collection():
    database = _database()
    return database[COLLECTION] if database is not None else None


async def is_notify_enabled():
    try:
        database = _database()
        if database is None:
            return False
        doc = await database[SETTINGS].find_one({"_id": FEATURE_ID})
        return bool(doc.get("enabled", False)) if doc else False
    except Exception:
        logger.exception("Notify Me setting read failed")
        return False


async def set_notify_enabled(enabled):
    database = _database()
    if database is None:
        raise RuntimeError("MongoDB connection is unavailable")
    await database[SETTINGS].update_one(
        {"_id": FEATURE_ID},
        {"$set": {"enabled": bool(enabled)}},
        upsert=True,
    )


def normalize_title(value):
    value = str(value or "").lower()
    value = re.sub(r"@\S+|https?://\S+", " ", value)
    value = re.sub(r"\b(?:19|20)\d{2}\b", " ", value)
    value = re.sub(r"\b(?:360p|480p|540p|720p|1080p|1440p|2160p|4k|web.?dl|webrip|bluray|brrip|hdrip|mkv|mp4|aac|hevc|x264|x265|hindi|tamil|telugu|malayalam|kannada|english|dubbed|esub)\b", " ", value)
    value = re.sub(r"^\s*@?[\w.]+\s+ofcl\s*[-–—:]?\s*", " ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


async def add_request(query, user_id, first_name="User"):
    if not await is_notify_enabled():
        return "disabled"
    key = normalize_title(query)
    if not key:
        return "invalid"
    col = _collection()
    if col is None:
        return "error"
    existing = await col.find_one({"query_key": key, "user_id": int(user_id), "status": "pending"})
    if existing:
        return "exists"
    await col.insert_one({
        "query": str(query).strip()[:150],
        "query_key": key,
        "user_id": int(user_id),
        "first_name": str(first_name or "User")[:80],
        "status": "pending",
        "created_at": __import__("datetime").datetime.utcnow(),
    })
    return "saved"


async def notify_matching_requests(client, filename):
    if not await is_notify_enabled():
        return 0
    col = _collection()
    if col is None:
        return 0
    file_key = normalize_title(filename)
    if not file_key:
        return 0
    words = set(file_key.split())
    # Match the complete requested title against the indexed filename, avoiding
    # partial-word matches and preventing unrelated titles from being notified.
    cursor = col.find({"status": "pending"})
    sent = 0
    async for request in cursor:
        wanted = set((request.get("query_key") or "").split())
        if not wanted or not wanted.issubset(words):
            continue
        try:
            await client.send_message(
                int(request["user_id"]),
                "🔔 <b>It's available now!</b>\n\n"
                f"🎬 <b>{request.get('query', 'Your requested title')}</b> has been uploaded and added to our database.\n"
                "Search the title again to get the files.",
                parse_mode=enums.ParseMode.HTML,
            )
            await col.update_one({"_id": request["_id"]}, {"$set": {"status": "notified"}})
            sent += 1
        except Exception as exc:
            # Do not retry users the bot can never message (blocked bot,
            # deleted account, or a private chat the user has never opened).
            error_name = type(exc).__name__
            if error_name in {
                "PeerIdInvalid",
                "UserIsBlocked",
                "InputUserDeactivated",
                "UserDeactivated",
                "ChatWriteForbidden",
            }:
                await col.update_one(
                    {"_id": request["_id"]},
                    {
                        "$set": {
                            "status": "undeliverable",
                            "delivery_error": error_name,
                            "delivery_failed_at": __import__("datetime").datetime.utcnow(),
                        }
                    },
                )
                logger.info(
                    "Notify Me request marked undeliverable for user %s: %s",
                    request.get("user_id"),
                    error_name,
                )
            else:
                logger.warning(
                    "Notify Me delivery failed for user %s: %s",
                    request.get("user_id"),
                    exc,
                )
    return sent


async def create_notify_button(query_text):
    database = _database()
    if database is None:
        return None
    token = uuid.uuid4().hex[:20]
    await database["notify_me_query_tokens"].insert_one({
        "_id": token,
        "query": str(query_text or "").strip()[:150],
        "created_at": __import__("datetime").datetime.utcnow(),
    })
    return InlineKeyboardButton("🔔 Tell Me When It’s Uploaded", callback_data=f"notifyreq:{token}", style=ButtonStyle.PRIMARY)


@Client.on_callback_query(filters.regex(r"^notifyreq:[a-f0-9]{20}$"), group=-1000)
async def notify_request_callback(client, query):
    from_user = query.from_user
    if not from_user:
        return await query.answer("Please open the bot in private chat first.", show_alert=True)
    if not await is_notify_enabled():
        return await query.answer("Notify Me is currently turned off.", show_alert=True)
    token = query.data.split(":", 1)[1]
    database = _database()
    token_doc = await database["notify_me_query_tokens"].find_one({"_id": token}) if database is not None else None
    title = str((token_doc or {}).get("query") or "").strip()
    if not title:
        return await query.answer("This search button has expired. Please search again.", show_alert=True)
    result = await add_request(title, from_user.id, from_user.first_name)
    messages = {
        "saved": "🔔 I’ll tell you when this title is uploaded!",
        "exists": "You’re already set to be notified when this title is uploaded.",
        "disabled": "Notify Me is currently turned off.",
        "invalid": "I couldn't read that title.",
    }
    if result in {"saved", "exists"} and database is not None:
        await database["notify_me_query_tokens"].delete_one({"_id": token})
        # Show a persistent checkmark on the exact message whose button was clicked.
        try:
            markup = query.message.reply_markup
            if markup:
                rows = []
                for row in markup.inline_keyboard:
                    updated_row = []
                    for button in row:
                        if button.callback_data == query.data:
                            updated_row.append(
                                InlineKeyboardButton(
                                    "✅ Notification Set",
                                    callback_data="notifyreq_done",
                                    style=ButtonStyle.SUCCESS,
                                )
                            )
                        else:
                            updated_row.append(button)
                    rows.append(updated_row)
                await query.message.edit_reply_markup(
                    reply_markup=InlineKeyboardMarkup(rows)
                )
        except Exception:
            logger.exception("Could not mark Notify Me button as completed")
    await query.answer(messages.get(result, "Could not save your request. Please try again."), show_alert=result not in {"saved", "exists"})


@Client.on_callback_query(filters.regex(r"^notifyreq_done$"), group=-1000)
async def notify_request_done_callback(client, query):
    await query.answer("You’re already set to be notified for this title.")


@Client.on_message(filters.command("notifysettings") & filters.private, group=-1000)
async def notify_settings_command(client, message):
    user_id = message.from_user.id if message.from_user else 0
    logger.info("Notify settings command received: user_id=%s chat_id=%s", user_id, message.chat.id)

    # Reply before touching MongoDB so the command never appears to silently fail.
    status_message = await message.reply_text("⏳ Checking Notify Me settings...")
    try:
        if not _admin(user_id):
            logger.warning("Notify settings denied for user_id=%s; check Render ADMINS", user_id)
            return await status_message.edit_text(
                "⛔ Admin access required. Your Telegram ID is not listed in the bot's ADMINS configuration."
            )

        enabled = await is_notify_enabled()
        await status_message.edit_text(
            "<b>🔔 NOTIFY ME CONTROL</b>\\n\\n"
            f"Status: <b>{'ON 🟢' if enabled else 'OFF 🔴'}</b>\\n"
            "Control automatic notifications when requested titles are indexed.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🟢 Turn ON", callback_data="notifyswitch:on"),
                InlineKeyboardButton("🔴 Turn OFF", callback_data="notifyswitch:off"),
            ]]),
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception:
        logger.exception("Notify settings command failed for user_id=%s", user_id)
        try:
            await status_message.edit_text(
                "⚠️ Couldn't load Notify Me settings. The command reached the bot, but an internal error occurred. Check Render logs."
            )
        except Exception:
            logger.exception("Could not send Notify settings error reply")


@Client.on_callback_query(filters.regex(r"^notifyswitch:"), group=-1000)
async def notify_switch_callback(client, query):
    user_id = query.from_user.id if query.from_user else 0
    if not _admin(user_id):
        return await query.answer("Admins only.", show_alert=True)
    enabled = query.data.endswith(":on")
    try:
        await set_notify_enabled(enabled)
        await query.message.edit_text(
            "<b>🔔 NOTIFY ME CONTROL</b>\n\n"
            f"Status: <b>{'ON 🟢' if enabled else 'OFF 🔴'}</b>\n"
            "Saved in MongoDB. The change applies immediately.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🟢 Turn ON", callback_data="notifyswitch:on"),
                InlineKeyboardButton("🔴 Turn OFF", callback_data="notifyswitch:off"),
            ]]),
            parse_mode=enums.ParseMode.HTML,
        )
        await query.answer("Notify Me enabled." if enabled else "Notify Me disabled.")
    except Exception:
        logger.exception("Notify Me toggle failed")
        await query.answer("Couldn't update the setting. Check MongoDB.", show_alert=True)
