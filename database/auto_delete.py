import asyncio
import logging
from datetime import datetime, timedelta

from pyrogram import enums
from database.users_chats_db import db

logger = logging.getLogger(__name__)


async def run_auto_delete_worker(client):
    """Resume persisted deletion jobs after restarts and retry transient failures."""
    collection = db.db["auto_delete_jobs"]
    logger.info("AUTO_DELETE_WORKER_STARTED")
    while True:
        try:
            now = datetime.utcnow()
            stale_claim = now - timedelta(seconds=60)
            job = await collection.find_one_and_update(
                {"$or": [
                    {"status": "pending", "due_at": {"$lte": now}},
                    {"status": "pending", "next_update_at": {"$lte": now}},
                    {"status": "pending", "next_update_at": {"$exists": False}},
                    {"status": "processing", "claimed_at": {"$lte": stale_claim}},
                ]},
                {"$set": {"status": "processing", "claimed_at": now},
                 "$inc": {"attempts": 1}},
                sort=[("due_at", 1)],
                return_document=True,
            )
            if not job:
                await asyncio.sleep(5)
                continue
            chat_id = int(job["chat_id"])
            message_ids = [int(x) for x in job.get("message_ids", [])]
            try:
                due_at = job["due_at"]
                remaining = max(0, int((due_at - datetime.utcnow()).total_seconds() + 0.999))
                if remaining > 0:
                    notice_id = job.get("notice_message_id")
                    if notice_id:
                        try:
                            notice = await client.get_messages(chat_id, int(notice_id))
                            if notice and not getattr(notice, "empty", False):
                                await notice.edit_text(
                                    f"<b>‼️ Deleting in {remaining}s, forward quickly...</b>",
                                    parse_mode=enums.ParseMode.HTML,
                                )
                        except Exception:
                            logger.exception("AUTO_DELETE_COUNTDOWN_UPDATE_FAILED job=%s", job["_id"])
                    await collection.update_one(
                        {"_id": job["_id"]},
                        {"$set": {
                            "status": "pending",
                            "next_update_at": min(due_at, datetime.utcnow() + timedelta(seconds=10)),
                        }},
                    )
                    logger.info("AUTO_DELETE_COUNTDOWN_TICK job=%s remaining=%ss", job["_id"], remaining)
                    continue

                if message_ids:
                    await client.delete_messages(chat_id, message_ids)
                notice_id = job.get("notice_message_id")
                if notice_id:
                    try:
                        notice = await client.get_messages(chat_id, int(notice_id))
                        if notice and not getattr(notice, "empty", False):
                            await notice.edit_text(
                                job.get("done_text") or "<b>Your file was successfully deleted.</b>",
                                parse_mode=enums.ParseMode.HTML,
                            )
                            await asyncio.sleep(5)
                            await notice.delete()
                    except Exception:
                        logger.exception("AUTO_DELETE_NOTICE_CLEANUP_FAILED job=%s", job["_id"])
                await collection.delete_one({"_id": job["_id"]})
                logger.info("AUTO_DELETE_COMPLETED job=%s chat=%s messages=%s",
                            job["_id"], chat_id, message_ids)
            except Exception:
                logger.exception("AUTO_DELETE_FAILED job=%s chat=%s messages=%s",
                                 job["_id"], chat_id, message_ids)
                await collection.update_one(
                    {"_id": job["_id"]},
                    {"$set": {"status": "pending",
                              "due_at": datetime.utcnow() + timedelta(seconds=30)}},
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("AUTO_DELETE_WORKER_LOOP_ERROR")
            await asyncio.sleep(5)
