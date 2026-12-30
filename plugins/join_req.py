# Join-request tracking for legacy and admin-managed Force Sub channels.

import logging
from datetime import datetime, timedelta, timezone

from pyrogram import Client, filters
from pyrogram.types import ChatJoinRequest

from database.users_chats_db import db
from info import ADMINS, AUTH_REQ_CHANNELS

logger = logging.getLogger(__name__)


@Client.on_chat_join_request()
async def join_reqs(client, message: ChatJoinRequest):
    if not message.from_user or not message.chat:
        return

    user_id = int(message.from_user.id)
    channel_id = int(message.chat.id)

    # Preserve the existing request-channel tracking behavior.
    if channel_id in AUTH_REQ_CHANNELS:
        await db.add_join_req(user_id, channel_id)

    # Admin-managed Force Sub channels are stored per bot in bot_settings.
    # Only request-mode channels are tracked by this pending-request path.
    try:
        bot_id = getattr(getattr(client, "me", None), "id", None) or (await client.get_me()).id
        settings = await db.botcol.find_one({"bot_id": bot_id}) or {}
        managed_channels = {
            int(value) for value in (settings.get("AUTH_CHANNELS", []) or [])
            if str(value).lstrip("-").isdigit()
        }
        modes = settings.get("FORCE_SUB_LINK_MODES", {}) or {}
        if channel_id not in managed_channels or modes.get(str(channel_id), "direct") != "request":
            return

        now = datetime.now(timezone.utc)
        await db.db["force_sub_pending_requests"].update_one(
            {"_id": f"{bot_id}:{channel_id}:{user_id}"},
            {"$set": {
                "bot_id": int(bot_id),
                "channel_id": channel_id,
                "user_id": user_id,
                "requested_at": now,
                "expires_at": now + timedelta(hours=48),
            }},
            upsert=True,
        )
        logger.info(
            "FORCE_SUB_JOIN_REQUEST_RECEIVED bot_id=%s channel_id=%s user_id=%s",
            bot_id, channel_id, user_id
        )
    except Exception:
        logger.exception(
            "Could not record managed Force Sub join request channel_id=%s user_id=%s",
            channel_id, user_id
        )


@Client.on_message(filters.command("delreq") & filters.private & filters.user(ADMINS))
async def del_requests(client, message):
    await db.del_join_req()
    await message.reply("<b>⚙ ꜱᴜᴄᴄᴇꜱꜱғᴜʟʟʏ ᴄʜᴀɴɴᴇʟ ʟᴇғᴛ ᴜꜱᴇʀꜱ ᴅᴇʟᴇᴛᴇᴅ</b>")
