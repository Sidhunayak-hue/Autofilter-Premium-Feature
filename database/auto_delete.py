import asyncio
import logging
from datetime import datetime, timedelta

from pyrogram import enums
from pyrogram.errors import MessageNotModified
from database.users_chats_db import db

logger = logging.getLogger(__name__)

# Keep restart recovery quick: a worker killed during deployment may leave a
# job claimed as processing. Reclaim it after this short lease instead of the
# previous 60-second wait.
AUTO_DELETE_CLAIM_LEASE_SECONDS = 15
AUTO_DELETE_IDLE_POLL_SECONDS = 1


async def _delete_ids_strict(client, chat_id, message_ids):
    """Delete in small batches, then retry failed batches one message at a time."""
    remaining = []
    ids = list(dict.fromkeys(int(x) for x in message_ids if x))
    for offset in range(0, len(ids), 100):
        batch = ids[offset:offset + 100]
        try:
            await client.delete_messages(chat_id, batch)
            logger.info("AUTO_DELETE_BATCH_OK chat=%s ids=%s", chat_id, batch)
            continue
        except Exception:
            logger.exception("AUTO_DELETE_BATCH_FAILED chat=%s ids=%s; retrying individually", chat_id, batch)

        for message_id in batch:
            try:
                await client.delete_messages(chat_id, [message_id])
                logger.info("AUTO_DELETE_SINGLE_OK chat=%s message_id=%s", chat_id, message_id)
            except Exception:
                # A message that is already gone is complete; only retain IDs
                # that can still be fetched and therefore genuinely remain.
                try:
                    current = await client.get_messages(chat_id, message_id)
                    is_gone = (
                        current is None
                        or getattr(current, "empty", False)
                        or getattr(current, "id", None) is None
                    )
                except Exception:
                    logger.exception(
                        "AUTO_DELETE_VERIFY_FAILED chat=%s message_id=%s",
                        chat_id, message_id,
                    )
                    is_gone = False
                if not is_gone:
                    remaining.append(message_id)
                    logger.error(
                        "AUTO_DELETE_SINGLE_FAILED chat=%s message_id=%s; will retry",
                        chat_id, message_id,
                    )
    return remaining


_NOTICE_CLEANUP_TASKS = set()


async def _delete_notice_after_delay(client, chat_id, notice_id, job_id):
    """Delete the completion notice later without blocking the job queue."""
    try:
        await asyncio.sleep(5)
        await client.delete_messages(chat_id, [int(notice_id)])
        logger.info(
            "AUTO_DELETE_NOTICE_REMOVED job=%s chat=%s notice=%s",
            job_id, chat_id, notice_id,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception(
            "AUTO_DELETE_NOTICE_CLEANUP_FAILED job=%s chat=%s notice=%s",
            job_id, chat_id, notice_id,
        )


def _schedule_notice_cleanup(client, chat_id, notice_id, job_id):
    """Keep delayed notice cleanup alive while the worker handles other jobs."""
    task = asyncio.create_task(
        _delete_notice_after_delay(client, chat_id, notice_id, job_id)
    )
    _NOTICE_CLEANUP_TASKS.add(task)
    task.add_done_callback(_NOTICE_CLEANUP_TASKS.discard)


async def run_auto_delete_worker(client):
    """Resume persisted deletion jobs and retry every message until removed."""
    collection = db.db["auto_delete_jobs"]
    logger.info("AUTO_DELETE_WORKER_STARTED")
    while True:
        try:
            now = datetime.utcnow()
            stale_claim = now - timedelta(seconds=AUTO_DELETE_CLAIM_LEASE_SECONDS)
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
                await asyncio.sleep(AUTO_DELETE_IDLE_POLL_SECONDS)
                continue

            chat_id = int(job["chat_id"])
            message_ids = [int(x) for x in job.get("message_ids", [])]
            try:
                due_at = job["due_at"]
                remaining_seconds = max(
                    0, int((due_at - datetime.utcnow()).total_seconds() + 0.999)
                )
                if remaining_seconds > 0:
                    notice_id = job.get("notice_message_id")
                    notice_updated = False
                    if not notice_id:
                        logger.error(
                            "AUTO_DELETE_COUNTDOWN_NOTICE_ID_MISSING job=%s chat=%s",
                            job["_id"], chat_id,
                        )
                    else:
                        try:
                            notice = await client.get_messages(chat_id, int(notice_id))
                            if notice is None or getattr(notice, "empty", False):
                                logger.error(
                                    "AUTO_DELETE_COUNTDOWN_NOTICE_NOT_FOUND job=%s chat=%s notice=%s",
                                    job["_id"], chat_id, notice_id,
                                )
                            else:
                                countdown_text = (
                                    f"<b>‼️ Deleting in {remaining_seconds}s, forward quickly...</b>"
                                )
                                try:
                                    await notice.edit_text(
                                        countdown_text,
                                        parse_mode=enums.ParseMode.HTML,
                                    )
                                except MessageNotModified:
                                    # The visible countdown already has the desired value.
                                    pass
                                except Exception as edit_error:
                                    # Some client wrappers return a message object whose
                                    # bound edit method is unavailable; retry through Client.
                                    try:
                                        await client.edit_message_text(
                                            chat_id=chat_id,
                                            message_id=int(notice_id),
                                            text=countdown_text,
                                            parse_mode=enums.ParseMode.HTML,
                                        )
                                    except MessageNotModified:
                                        # The fallback also confirms the desired text is present.
                                        pass
                                    except Exception:
                                        raise edit_error
                                notice_updated = True
                                logger.info(
                                    "AUTO_DELETE_COUNTDOWN_UPDATED job=%s chat=%s notice=%s remaining=%ss",
                                    job["_id"], chat_id, notice_id, remaining_seconds,
                                )
                        except Exception:
                            logger.exception(
                                "AUTO_DELETE_COUNTDOWN_UPDATE_FAILED job=%s chat=%s notice=%s remaining=%s",
                                job["_id"], chat_id, notice_id, remaining_seconds,
                            )
                    await collection.update_one(
                        {"_id": job["_id"]},
                        {"$set": {
                            "status": "pending",
                            "next_update_at": min(
                                due_at, datetime.utcnow() + timedelta(seconds=10)
                            ),
                        }},
                    )
                    logger.info(
                        "AUTO_DELETE_COUNTDOWN_TICK job=%s remaining=%ss notice_updated=%s",
                        job["_id"], remaining_seconds, notice_updated,
                    )
                    continue

                remaining_ids = await _delete_ids_strict(client, chat_id, message_ids)
                if remaining_ids:
                    await collection.update_one(
                        {"_id": job["_id"]},
                        {"$set": {
                            "status": "pending",
                            "message_ids": remaining_ids,
                            "due_at": datetime.utcnow() + timedelta(seconds=15),
                            "next_update_at": datetime.utcnow() + timedelta(seconds=15),
                            "last_error": "Some messages could not be deleted; retrying",
                        }},
                    )
                    logger.error(
                        "AUTO_DELETE_PARTIAL job=%s chat=%s remaining_ids=%s",
                        job["_id"], chat_id, remaining_ids,
                    )
                    continue

                notice_id = job.get("notice_message_id")
                if notice_id:
                    try:
                        notice = await client.get_messages(chat_id, int(notice_id))
                        if notice and not getattr(notice, "empty", False):
                            try:
                                await notice.edit_text(
                                    job.get("done_text")
                                    or "<b>Your file was successfully deleted.</b>",
                                    parse_mode=enums.ParseMode.HTML,
                                )
                            except MessageNotModified:
                                # The completion text is already visible; still remove the notice.
                                pass
                            _schedule_notice_cleanup(
                                client, chat_id, int(notice_id), job["_id"]
                            )
                    except Exception:
                        logger.exception(
                            "AUTO_DELETE_NOTICE_CLEANUP_FAILED job=%s", job["_id"]
                        )
                await collection.delete_one({"_id": job["_id"]})
                logger.info(
                    "AUTO_DELETE_COMPLETED job=%s chat=%s messages=%s",
                    job["_id"], chat_id, message_ids,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "AUTO_DELETE_FAILED job=%s chat=%s messages=%s",
                    job["_id"], chat_id, message_ids,
                )
                await collection.update_one(
                    {"_id": job["_id"]},
                    {"$set": {
                        "status": "pending",
                        "due_at": datetime.utcnow() + timedelta(seconds=30),
                        "next_update_at": datetime.utcnow() + timedelta(seconds=30),
                    }},
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("AUTO_DELETE_WORKER_LOOP_ERROR")
            await asyncio.sleep(5)
