"""Telegram admin commands for persistent language auto-post routing."""
import logging

from pyrogram import Client, filters, enums
from pyrogram.enums import ChatMemberStatus
from info import ADMINS
from database.users_chats_db import db

logger = logging.getLogger(__name__)
CONFIG = db.db["language_autopost_config"]

ALIASES = {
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

def _admin(user_id):
    try:
        return int(user_id) in {int(x) for x in (ADMINS or [])}
    except Exception:
        return False

def _language(value):
    return ALIASES.get(str(value or "").strip().lower())

async def _settings():
    return await CONFIG.find_one({"_id": "settings"}) or {"enabled": True, "channels": {}}

@Client.on_message(filters.command("setlangchannel") & filters.private)
async def set_language_channel(client, message):
    user_id = message.from_user.id if message.from_user else 0
    if not _admin(user_id):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) != 3 or not _language(parts[1]):
        return await message.reply_text(
            "Usage: <code>/setlangchannel language channel_id</code>\n"
            "Example: <code>/setlangchannel telugu -1001234567890</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    try:
        chat_id = int(parts[2])
        chat = await client.get_chat(chat_id)
        me = await client.get_me()
        member = await client.get_chat_member(chat_id, me.id)
        if member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            return await message.reply_text("❌ Make this bot an admin in the destination channel first.")
        language = _language(parts[1])
        await CONFIG.update_one(
            {"_id": "settings"},
            {"$set": {f"channels.{language}": chat_id}, "$setOnInsert": {"enabled": True}},
            upsert=True,
        )
        await message.reply_text(
            f"✅ <b>{language.title()}</b> auto-post channel set to "
            f"<b>{chat.title or chat_id}</b> (<code>{chat_id}</code>).",
            parse_mode=enums.ParseMode.HTML,
        )
    except ValueError:
        await message.reply_text("❌ Channel ID must be a numeric Telegram channel ID.")
    except Exception as exc:
        logger.exception("Could not set language auto-post channel")
        await message.reply_text(f"❌ Could not configure channel: <code>{str(exc)[:500]}</code>", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("removelangchannel") & filters.private)
async def remove_language_channel(client, message):
    user_id = message.from_user.id if message.from_user else 0
    if not _admin(user_id):
        return
    parts = (message.text or "").split(maxsplit=1)
    language = _language(parts[1]) if len(parts) == 2 else None
    if not language:
        return await message.reply_text("Usage: <code>/removelangchannel language</code>", parse_mode=enums.ParseMode.HTML)
    await CONFIG.update_one({"_id": "settings"}, {"$unset": {f"channels.{language}": ""}}, upsert=True)
    await message.reply_text(f"✅ Removed the {language.title()} destination channel.")

@Client.on_message(filters.command("langchannels") & filters.private)
async def list_language_channels(client, message):
    user_id = message.from_user.id if message.from_user else 0
    if not _admin(user_id):
        return
    config = await _settings()
    channels = config.get("channels") or {}
    lines = [f"• <b>{lang.title()}</b>: <code>{chat_id}</code>" for lang, chat_id in sorted(channels.items())]
    status = "ON" if config.get("enabled", True) else "OFF"
    await message.reply_text(
        f"📣 <b>Language Auto-Post: {status}</b>\n\n"
        + ("\n".join(lines) if lines else "No language channels configured.")
        + "\n\nCommands: <code>/setlangchannel language channel_id</code>, "
        "<code>/removelangchannel language</code>, <code>/autoposton</code>, <code>/autopostoff</code>",
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_message(filters.command("autoposton") & filters.private)
async def language_autopost_on(client, message):
    if not message.from_user or not _admin(message.from_user.id):
        return
    await CONFIG.update_one({"_id": "settings"}, {"$set": {"enabled": True}}, upsert=True)
    await message.reply_text("✅ Language auto-post enabled.")

@Client.on_message(filters.command("autopostoff") & filters.private)
async def language_autopost_off(client, message):
    if not message.from_user or not _admin(message.from_user.id):
        return
    await CONFIG.update_one({"_id": "settings"}, {"$set": {"enabled": False}}, upsert=True)
    await message.reply_text("⏸️ Language auto-post disabled.")
