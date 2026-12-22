"""Listener and one-time backfill for the dedicated Telegram poster channel."""
import asyncio
import logging

from pyrogram import Client, filters
from pyrogram.errors import FloodWait

from info import POSTER_DB_CHANNEL
from database.poster_db import index_poster_message, POSTERS

logger = logging.getLogger(__name__)
SYNC_STATE = POSTERS.database["poster_sync_state"]
_backfill_started = False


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
                detail, message.chat.id, message.id,
            )
        elif detail != "unsupported_media":
            logger.warning(
                "Poster not indexed (%s) in channel message %s",
                detail, message.id,
            )
    except Exception:
        logger.exception(
            "Poster indexing failed for channel message %s",
            getattr(message, "id", "unknown"),
        )


async def backfill_poster_channel(client):
    """Index older channel posts once; upserts make retries safe."""
    global _backfill_started
    if _backfill_started:
        return
    _backfill_started = True

    channel_id = int(POSTER_DB_CHANNEL)
    state_id = str(channel_id)
    try:
        state = await SYNC_STATE.find_one({"_id": state_id})
        if state and state.get("completed"):
            logger.info("Poster channel backfill already completed: %s", channel_id)
            return

        logger.info("Starting poster channel history backfill: channel=%s", channel_id)
        scanned = indexed_count = skipped = 0

        async for message in client.get_chat_history(channel_id):
            scanned += 1
            if not getattr(message, "media", None):
                skipped += 1
                continue

            try:
                indexed, detail = await index_poster_message(message)
                if indexed:
                    indexed_count += 1
                elif detail != "unsupported_media":
                    skipped += 1
                    logger.warning(
                        "Backfill skipped channel=%s message=%s reason=%s",
                        channel_id, message.id, detail,
                    )
            except Exception:
                logger.exception(
                    "Backfill failed on channel=%s message=%s; it will retry next restart",
                    channel_id, getattr(message, "id", "unknown"),
                )
                raise

            if scanned % 100 == 0:
                await SYNC_STATE.update_one(
                    {"_id": state_id},
                    {"$set": {
                        "channel_id": channel_id,
                        "completed": False,
                        "scanned": scanned,
                        "indexed": indexed_count,
                    }},
                    upsert=True,
                )
                logger.info(
                    "Poster backfill progress: scanned=%s indexed=%s skipped=%s",
                    scanned, indexed_count, skipped,
                )
                await asyncio.sleep(0)

        await SYNC_STATE.update_one(
            {"_id": state_id},
            {"$set": {
                "channel_id": channel_id,
                "completed": True,
                "scanned": scanned,
                "indexed": indexed_count,
                "skipped": skipped,
            }},
            upsert=True,
        )
        logger.info(
            "Poster channel backfill complete: channel=%s scanned=%s indexed=%s skipped=%s",
            channel_id, scanned, indexed_count, skipped,
        )
    except FloodWait as exc:
        logger.error(
            "Poster backfill stopped by Telegram FloodWait (%s seconds); restart will retry",
            exc.value,
        )
    except Exception:
        logger.exception(
            "Poster channel backfill failed for channel=%s; restart will retry",
            channel_id,
        )
    finally:
        _backfill_started = False
