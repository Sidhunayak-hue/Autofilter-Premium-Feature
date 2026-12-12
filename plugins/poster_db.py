"""Listener for automatic indexing of new poster-channel uploads."""
import logging

from pyrogram import Client, filters

from info import POSTER_DB_CHANNEL
from database.poster_db import index_poster_message

logger = logging.getLogger(__name__)


@Client.on_message(
    filters.channel & filters.chat(POSTER_DB_CHANNEL) & filters.media,
    group=-2,
)
async def auto_index_poster(client, message):
    try:
        indexed, detail = await index_poster_message(message)
        if indexed:
            logger.info(
                "Poster indexed: %s (channel=%s, message=%s)",
                detail,
                message.chat.id,
                message.id,
            )
        elif detail != "unsupported_media":
            logger.warning(
                "Poster not indexed (%s) in channel message %s",
                detail,
                message.id,
            )
    except Exception:
        logger.exception(
            "Poster indexing failed for channel message %s",
            getattr(message, "id", "unknown"),
        )
