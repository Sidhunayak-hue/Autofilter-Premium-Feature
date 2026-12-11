import logging
import re

from pyrogram import filters
from dreamxbotz.Bot import dreamxbotz
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from info import ADMINS
from database.users_chats_db import db

# Dedicated access channel. This is NOT the movie/file database channel.
PREMIUM_ACCESS_CHANNEL_ID = -1006013851966
SETTINGS_COLLECTION = "premium_channel_access"
SETTINGS_ID = "global"

logger = logging.getLogger(__name__)


def _is_admin(user_id):
    try:
        return int(user_id) in {int(value) for value in (ADMINS or [])}
    except (TypeError, ValueError):
        return False


def _collection():
    return db.db[SETTINGS_COLLECTION]


async def _get_settings():
    collection = _collection()
    await collection.update_one(
        {"_id": SETTINGS_ID},
        {"$setOnInsert": {"enabled": True, "features": {}}},
        upsert=True,
    )
    # Install the first requested policy once, without overwriting later
    # administrator choices.
    await collection.update_one(
        {"_id": SETTINGS_ID, "features.daily_file_limit": {"$exists": False}},
        {"$set": {
            "enabled": True,
            "features.daily_file_limit": {
                "name": "3 files/day for non-members",
                "enabled": True,
            },
        }},
    )
    return await collection.find_one({"_id": SETTINGS_ID}) or {
        "_id": SETTINGS_ID, "enabled": True, "features": {}
    }


async def _save_settings(update):
    await _collection().update_one(
        {"_id": SETTINGS_ID}, update, upsert=True
    )


async def is_premium_channel_member(client, user_id):
    """Check live membership; never rely on a cached join/leave event."""
    try:
        member = await client.get_chat_member(
            PREMIUM_ACCESS_CHANNEL_ID, int(user_id)
        )
        status = getattr(member, "status", None)
        status = getattr(status, "value", status)
        if str(status).lower() in {"owner", "administrator", "member"}:
            return True
        return bool(getattr(member, "is_member", False))
    except Exception as exc:
        logger.warning(
            "Premium channel membership check failed for user %s: %s",
            user_id, exc
        )
        return False


async def premium_feature_allowed(client, user_id, feature_key):
    """
    Call this inside a future premium-feature handler.
    Returns True only when the master switch, feature switch, and membership
    check all pass. Bot admins can test enabled features without joining.
    """
    settings = await _get_settings()
    if not settings.get("enabled", False):
        return False
    feature = (settings.get("features") or {}).get(str(feature_key).lower())
    if not feature or not feature.get("enabled", False):
        return False
    if _is_admin(user_id):
        return True
    return await is_premium_channel_member(client, user_id)


async def _panel_text(client):
    settings = await _get_settings()
    master = "ON 🟢" if settings.get("enabled") else "OFF 🔴"
    features = settings.get("features") or {}
    lines = [
        "<b>MAWA FLIX — PREMIUM ACCESS CONTROL</b>",
        "",
        f"<b>Master switch:</b> {master}",
        f"<b>Access channel:</b> <code>{PREMIUM_ACCESS_CHANNEL_ID}</code>",
        "<b>Membership:</b> checked live whenever a gated feature is used.",
        "",
    ]
    if features:
        lines.append("<b>Feature switches:</b>")
        for key, item in sorted(features.items()):
            state = "ON 🟢" if item.get("enabled") else "OFF 🔴"
            lines.append(f"• {item.get('name', key)} — {state}")
    else:
        lines.append("<i>No premium features have been added yet.</i>")
    lines.extend([
        "",
        "<i>Use /premium_add_feature key | Feature name to add a switch.</i>",
        "<i>Use /premium_remove_feature key to remove a switch.</i>",
    ])
    return "\n".join(lines)


async def _panel_markup():
    settings = await _get_settings()
    master_label = "Turn Master OFF" if settings.get("enabled") else "Turn Master ON"
    rows = [[InlineKeyboardButton(
        master_label, callback_data="paccess:master"
    )]]
    features = settings.get("features") or {}
    for key, item in sorted(features.items()):
        state = "ON" if item.get("enabled") else "OFF"
        rows.append([InlineKeyboardButton(
            f"{item.get('name', key)}: {state}",
            callback_data=f"paccess:feature:{key}"
        )])
    return InlineKeyboardMarkup(rows)


@dreamxbotz.on_message(filters.private & filters.command("premium_access"), group=100)
async def premium_access_panel(client, message):
    logger.info("Premium Access command received from user_id=%s", getattr(message.from_user, "id", None))
    if not message.from_user or not _is_admin(message.from_user.id):
        return await message.reply_text("You are not authorized to manage Premium Access.")

    # Acknowledge immediately so a slow database/channel API cannot leave the
    # admin with a completely silent command.
    try:
        status_message = await message.reply_text("⏳ Opening Premium Access controls...")
        logger.info("Premium Access acknowledgement sent")
        panel_text = await _panel_text(client)
        panel_markup = await _panel_markup()
        await status_message.edit_text(
            panel_text,
            reply_markup=panel_markup
        )
        logger.info("Premium Access panel displayed successfully")
    except Exception as exc:
        logger.exception("Premium Access panel failed")
        error_text = (
            "⚠️ Premium Access panel could not load.\\n"
            f"Error: <code>{type(exc).__name__}: {str(exc)[:300]}</code>"
        )
        try:
            if "status_message" in locals():
                await status_message.edit_text(error_text)
            else:
                await message.reply_text(error_text)
        except Exception:
            logger.exception("Could not send Premium Access error message")

@dreamxbotz.on_message(filters.private & filters.command("premium_add_feature"), group=100)
async def premium_add_feature(client, message):
    logger.info("Premium Add Feature command received from user_id=%s", getattr(message.from_user, "id", None))
    if not message.from_user or not _is_admin(message.from_user.id):
        return await message.reply_text("You are not authorized.")
    raw = message.text or ""
    parts = raw.split(None, 1)
    if len(parts) < 2 or "|" not in parts[1]:
        return await message.reply_text(
            "Usage: <code>/premium_add_feature key | Feature name</code>"
        )
    key, name = [part.strip() for part in parts[1].split("|", 1)]
    key = re.sub(r"[^a-z0-9_]", "_", key.lower()).strip("_")[:24]
    name = name[:48].strip()
    if not key or not name:
        return await message.reply_text("Please provide a valid key and feature name.")
    await _save_settings({"$set": {f"features.{key}": {
        "name": name, "enabled": False
    }}})
    await message.reply_text(
        f"Added <b>{name}</b> as OFF.\nOpen /premium_access to control it."
    )


@dreamxbotz.on_message(filters.private & filters.command("premium_remove_feature"), group=100)
async def premium_remove_feature(client, message):
    logger.info("Premium Remove Feature command received from user_id=%s", getattr(message.from_user, "id", None))
    if not message.from_user or not _is_admin(message.from_user.id):
        return await message.reply_text("You are not authorized.")
    parts = (message.text or "").split(None, 1)
    if len(parts) < 2:
        return await message.reply_text("Usage: <code>/premium_remove_feature key</code>")
    key = re.sub(r"[^a-z0-9_]", "_", parts[1].strip().lower())[:24]
    await _save_settings({"$unset": {f"features.{key}": ""}})
    await message.reply_text(f"Removed feature switch <code>{key}</code>.")


@dreamxbotz.on_callback_query(filters.regex(r"^paccess:"), group=100)
async def premium_access_callbacks(client, query):
    user_id = getattr(getattr(query, "from_user", None), "id", None)
    logger.info("Premium Access button pressed: user_id=%s data=%s", user_id, getattr(query, "data", None))
    if not query.from_user or not _is_admin(query.from_user.id):
        return await query.answer("Admins only.", show_alert=True)

    data = query.data or ""
    try:
        settings = await _get_settings()
        if data == "paccess:master":
            new_value = not bool(settings.get("enabled", False))
            await _save_settings({"$set": {"enabled": new_value}})
            answer = "Premium access is now " + ("ON" if new_value else "OFF")
        elif data.startswith("paccess:feature:"):
            key = data.split(":", 2)[2]
            features = settings.get("features") or {}
            item = features.get(key)
            if not item:
                return await query.answer("Feature no longer exists. Refresh the panel.", show_alert=True)
            new_value = not bool(item.get("enabled", False))
            await _save_settings({"$set": {f"features.{key}.enabled": new_value}})
            answer = f"{item.get('name', key)} is now " + ("ON" if new_value else "OFF")
        else:
            return await query.answer("Unknown Premium Access button.", show_alert=True)

        # Acknowledge the tap after the database write succeeds.
        await query.answer(answer, show_alert=False)
        await query.message.edit_text(
            await _panel_text(client),
            reply_markup=await _panel_markup()
        )
        logger.info("Premium Access button updated successfully: %s", answer)
    except Exception as exc:
        logger.exception("Premium Access button failed for user_id=%s data=%s", user_id, data)
        try:
            await query.answer("Could not update this switch. Please try again.", show_alert=True)
        except Exception:
            pass



__all__ = ["is_premium_channel_member", "premium_feature_allowed"]
