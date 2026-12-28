import asyncio
import logging
import time
from types import SimpleNamespace
from pyrogram import Client, filters, enums
from pyrogram.errors import (
    FloodWait,
    ChatAdminRequired,
    ChannelPrivate,
    PeerIdInvalid,
    MessageNotModified,
)
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, Message
from info import ADMINS, LOG_CHANNEL
from database.ia_filterdb import save_file, db
from utils import temp

logger = logging.getLogger(__name__)

if not hasattr(temp, "LOCK"):
    temp.LOCK = False
if not hasattr(temp, "CANCEL"):
    temp.CANCEL = False
if not hasattr(temp, "CURRENT"):
    temp.CURRENT = 0
if not hasattr(temp, "SKIP_OVERRIDE"):
    temp.SKIP_OVERRIDE = None

INDEX_PROGRESS = db["index_progress"]


async def _get_index_checkpoint(chat_id: int) -> int:
    try:
        doc = await INDEX_PROGRESS.find_one({"_id": str(chat_id)}, {"last_message_id": 1})
        return int((doc or {}).get("last_message_id", 0) or 0)
    except Exception:
        logger.exception("Could not read index checkpoint for %s", chat_id)
        return 0


async def _save_index_checkpoint(chat_id: int, message_id: int):
    try:
        await INDEX_PROGRESS.update_one(
            {"_id": str(chat_id)},
            {"$max": {"last_message_id": int(message_id)}, "$set": {"updated_at": time.time()}},
            upsert=True,
        )
    except Exception:
        logger.exception("Could not save index checkpoint for %s", chat_id)


@Client.on_message(filters.command("setskip") & filters.private)
async def set_index_skip_cmd(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else 0
    if not _is_admin(user_id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].isdigit():
        return await message.reply_text("Usage: <code>/setskip 50000</code>", parse_mode=enums.ParseMode.HTML)
    temp.SKIP_OVERRIDE = int(parts[1])
    await message.reply_text(f"⏭️ Manual skip set to <code>{temp.SKIP_OVERRIDE}</code>. It will apply to the next indexing prompt.", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("getskip") & filters.private)
async def get_index_skip_cmd(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else 0
    if not _is_admin(user_id):
        return
    value = "Automatic (per-channel checkpoint)" if temp.SKIP_OVERRIDE is None else str(temp.SKIP_OVERRIDE)
    await message.reply_text(f"Current skip mode: <code>{value}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("resetskip") & filters.private)
async def reset_index_skip_cmd(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else 0
    if not _is_admin(user_id):
        return
    temp.SKIP_OVERRIDE = None
    await message.reply_text("✅ Automatic per-channel resume restored. Saved checkpoints are unchanged.", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("clearindexcheckpoint") & filters.private)
async def clear_index_checkpoint_cmd(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else 0
    if not _is_admin(user_id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        return await message.reply_text("Reply to a forwarded channel message and use <code>/clearindexcheckpoint CHAT_ID</code>.", parse_mode=enums.ParseMode.HTML)
    try:
        await INDEX_PROGRESS.delete_one({"_id": str(int(parts[1]))})
        await message.reply_text("✅ Checkpoint cleared for that chat.", parse_mode=enums.ParseMode.HTML)
    except ValueError:
        await message.reply_text("Invalid chat ID.", parse_mode=enums.ParseMode.HTML)


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {
            int(a) for a in (ADMINS or []) if str(a).lstrip("-").isdigit()
        }
    except Exception:
        return False


def _readable_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    mins, secs = divmod(seconds, 60)
    hrs, mins = divmod(mins, 60)
    if hrs:
        return f"{hrs}h {mins}m {secs}s"
    if mins:
        return f"{mins}m {secs}s"
    return f"{secs}s"


def _get_reader_client(bot_client: Client) -> Client:
    reader = getattr(temp, "BOT", None)
    if reader is not None and getattr(reader, "is_connected", True):
        return reader
    return bot_client


def _extract_forward_source(message: Message) -> tuple[int | str | None, int | None]:
    """Extract (source_chat_id_or_username, source_message_id) across Pyrogram/Pyrofork versions."""
    fwd_chat = getattr(message, "forward_from_chat", None)
    fwd_msg_id = getattr(message, "forward_from_message_id", None)
    if fwd_chat is not None:
        src_id = getattr(fwd_chat, "username", None) or getattr(fwd_chat, "id", None)
        return src_id, fwd_msg_id

    origin = getattr(message, "forward_origin", None)
    if origin is not None:
        chat = getattr(origin, "chat", None) or getattr(origin, "sender_chat", None)
        msg_id = getattr(origin, "message_id", None) or fwd_msg_id
        if chat is not None:
            src_id = getattr(chat, "username", None) or getattr(chat, "id", None)
            return src_id, msg_id

    return None, None


def _build_save_file_payload(message: Message):
    """Build a media object compatible with `database.ia_filterdb.save_file(media)`."""
    if not message or getattr(message, "empty", False) or getattr(message, "service", None):
        return None

    for attr_name, file_type in (
        ("document", "document"),
        ("video", "video"),
        ("audio", "audio"),
    ):
        media = getattr(message, attr_name, None)
        if media and getattr(media, "file_id", None):
            raw_name = (
                getattr(media, "file_name", None)
                or getattr(message, "caption", None)
                or f"{file_type}_file"
            )
            if hasattr(raw_name, "html"):
                raw_name = raw_name.html

            return SimpleNamespace(
                file_id=media.file_id,
                file_name=str(raw_name),
                file_size=int(getattr(media, "file_size", 0) or 0),
                file_type=file_type,
                mime_type=str(getattr(media, "mime_type", None) or ""),
                caption=getattr(message, "caption", None),
            )

    return None


@Client.on_message(filters.command("resetlock") & filters.private)
async def reset_index_lock_cmd(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else 0
    if not _is_admin(user_id):
        return
    temp.LOCK = False
    temp.CANCEL = False
    await message.reply_text("🔓 <b>Index lock reset.</b>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.private & filters.forwarded & filters.incoming)
async def index_forwarded_prompt(client: Client, message: Message):
    """Show confirmation prompt when an admin forwards a channel/group message in PM."""
    user_id = message.from_user.id if message.from_user else 0
    if not _is_admin(user_id):
        return

    src_chat, last_msg_id = _extract_forward_source(message)
    if not src_chat or not last_msg_id:
        return await message.reply_text(
            "⚠️ <b>Could not read source channel/group details from this forwarded message.</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    reader = _get_reader_client(client)
    resolved_chat_id = src_chat
    chat_label = str(src_chat)
    try:
        chat_obj = await reader.get_chat(src_chat)
        resolved_chat_id = getattr(chat_obj, "id", src_chat)
        chat_label = (
            getattr(chat_obj, "title", None)
            or getattr(chat_obj, "username", None)
            or str(resolved_chat_id)
        )
    except Exception as e:
        logger.warning("Could not resolve forwarded chat %s: %s", src_chat, e)

    saved_checkpoint = await _get_index_checkpoint(int(resolved_chat_id))
    manual_skip = getattr(temp, "SKIP_OVERRIDE", None)
    skip = int(manual_skip if manual_skip is not None else saved_checkpoint)
    skip_mode = "Manual" if manual_skip is not None else "Automatic resume"
    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ Yes",
                callback_data=f"index#accept#{resolved_chat_id}#{last_msg_id}#{skip}",
            ),
            InlineKeyboardButton(
                "❌ Close",
                callback_data="index#close",
            ),
        ]
    ])

    await message.reply_text(
        f"<b>Do You Want To Index This Channel / Group ?</b>\n\n"
        f"📌 <b>Chat:</b> <code>{chat_label}</code>\n"
        f"🆔 <b>Chat ID:</b> <code>{resolved_chat_id}</code>\n"
        f"📨 <b>Last Message ID:</b> <code>{last_msg_id}</code>\n"
        f"⏭️ <b>Skip:</b> <code>{skip}</code> ({skip_mode})",
        reply_markup=buttons,
        parse_mode=enums.ParseMode.HTML,
    )


async def run_index_job(
    bot_client: Client,
    status_msg,
    chat_id: int,
    last_msg_id: int,
    skip: int = 0,
):
    """Fetch messages from `skip + 1` to `last_msg_id` and save media via `save_file()`."""
    reader = _get_reader_client(bot_client)

    saved_count = 0
    dup_count = 0
    err_count = 0
    checked_count = 0
    start_time = time.monotonic()
    last_edit_time = 0.0

    temp.LOCK = True
    temp.CANCEL = False
    temp.CURRENT = int(skip or 0)
    last_completed_id = int(skip or 0)

    try:
        try:
            chat = await reader.get_chat(chat_id)
            chat_title = (
                getattr(chat, "title", None)
                or getattr(chat, "first_name", None)
                or str(chat_id)
            )
        except (ChatAdminRequired, ChannelPrivate, PeerIdInvalid) as e:
            await status_msg.edit_text(
                f"❌ <b>Cannot access target chat</b> <code>{chat_id}</code>\n"
                f"<b>Error:</b> <code>{e}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
            return
        except Exception as e:
            logger.warning("get_chat failed for %s: %s", chat_id, e)
            chat_title = str(chat_id)

        start_id = max(1, int(skip or 0) + 1)
        end_id = int(last_msg_id)

        if start_id > end_id:
            await status_msg.edit_text(
                f"⚠️ <b>Nothing to index:</b> start ID (<code>{start_id}</code>) > last message ID (<code>{end_id}</code>).",
                parse_mode=enums.ParseMode.HTML,
            )
            return

        cancel_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("⛔ Cancel Indexing", callback_data="index#cancel")]
        ])

        # Fetch Telegram messages in batches and save media concurrently.
        # A limit of 10 keeps MongoDB writes fast without flooding Telegram/Atlas.
        batch_size = 100
        save_semaphore = asyncio.Semaphore(10)

        async def save_one(payload, message_id):
            async with save_semaphore:
                try:
                    outcome = await save_file(
                        payload,
                        source_chat_id=chat_id,
                        source_message_id=message_id
                    )
                    if outcome[0]:
                        logger.info("AUTOPOST_INDEX_SAVED chat_id=%s message_id=%s filename=%r", chat_id, message_id, payload.file_name)
                        try:
                            from plugins.notify_me import notify_matching_requests
                            await notify_matching_requests(bot_client, payload.file_name)
                        except Exception:
                            logger.exception("Notify Me processing failed during bulk indexing")
                        try:
                            # Reuse the active search parser so title/year/quality
                            # metadata follows the same rules as file search.
                            from plugins.Premium import parse_file_entry
                            parsed = parse_file_entry(payload)
                            if parsed and parsed.get("title"):
                                from database.language_autopost import post_language_movie_update
                                is_series = parsed.get("season") is not None
                                media_info = {
                                    "tag": "#SERIES" if is_series else "#MOVIE",
                                    "base_name": parsed.get("title"),
                                    "year": parsed.get("year") or "",
                                    "season": parsed.get("season") if is_series else None,
                                    "quality": str(parsed.get("quality") or ""),
                                }
                                await post_language_movie_update(
                                    bot_client, media_info, chat_id, message_id,
                                    filename=payload.file_name, caption=payload.caption or "",
                                )
                                logger.info(
                                    "AUTOPOST_PROCESSED chat_id=%s message_id=%s type=%s title=%r season=%s",
                                    chat_id, message_id, media_info["tag"], parsed.get("title"), media_info["season"],
                                )
                        except Exception:
                            logger.exception("AUTOPOST_PROCESSING_ERROR chat_id=%s message_id=%s filename=%r", chat_id, message_id, payload.file_name)
                    return outcome
                except Exception:
                    logger.exception("Failed indexing message %s", message_id)
                    return False, 3

        for batch_start in range(start_id, end_id + 1, batch_size):
            if temp.CANCEL:
                break

            batch_end = min(end_id, batch_start + batch_size - 1)
            msg_ids = list(range(batch_start, batch_end + 1))

            try:
                messages = await reader.get_messages(chat_id, msg_ids)
            except FloodWait as fw:
                await asyncio.sleep(int(getattr(fw, "value", 5)) + 1)
                messages = await reader.get_messages(chat_id, msg_ids)
            except Exception as e:
                logger.exception("get_messages error for chat %s (%s-%s): %s", chat_id, batch_start, batch_end, e)
                err_count += len(msg_ids)
                # Stop here: later checkpoints must not jump over this unread batch.
                break

            if not isinstance(messages, list):
                messages = [messages] if messages else []

            checked_count += len(messages)
            payload_jobs = []
            batch_cancelled = False
            for msg in messages:
                msg_id = getattr(msg, "id", None)
                if msg_id:
                    temp.CURRENT = max(int(temp.CURRENT or 0), int(msg_id))

                if temp.CANCEL:
                    batch_cancelled = True
                    break

                payload = _build_save_file_payload(msg)
                if payload:
                    payload_jobs.append(save_one(payload, msg_id))

            if payload_jobs:
                outcomes = await asyncio.gather(*payload_jobs, return_exceptions=True)
                for outcome in outcomes:
                    if isinstance(outcome, Exception):
                        err_count += 1
                    else:
                        _ok, code = outcome
                        if code == 1:
                            saved_count += 1
                        elif code == 0:
                            dup_count += 1
                        else:
                            err_count += 1

            # Save only fully scanned batches so a restart/cancel never skips unprocessed messages.
            if batch_cancelled or temp.CANCEL:
                break
            last_completed_id = batch_end
            await _save_index_checkpoint(chat_id, last_completed_id)

            now = time.monotonic()
            if now - last_edit_time >= 3.0 or batch_end == end_id:
                last_edit_time = now
                elapsed = _readable_time(now - start_time)
                try:
                    await status_msg.edit_text(
                        f"⏳ <b>Indexing in progress...</b>\n\n"
                        f"📌 <b>Chat:</b> <code>{chat_title}</code> (<code>{chat_id}</code>)\n"
                        f"📨 <b>Scanned Up To:</b> <code>{batch_end}</code> / <code>{end_id}</code>\n"
                        f"✅ <b>Indexed:</b> <code>{saved_count}</code> | ♻️ <b>Dupes:</b> <code>{dup_count}</code> | ⚠️ <b>Errors:</b> <code>{err_count}</code>\n"
                        f"⏱️ <b>Elapsed:</b> <code>{elapsed}</code>",
                        reply_markup=cancel_kb,
                        parse_mode=enums.ParseMode.HTML,
                    )
                except FloodWait as fw:
                    await asyncio.sleep(int(getattr(fw, "value", 3)) + 1)
                except MessageNotModified:
                    pass
                except Exception:
                    pass

        elapsed = _readable_time(time.monotonic() - start_time)
        heading = "⛔ Indexing Cancelled!" if temp.CANCEL else "✅ Indexing Finished!"
        summary = (
            f"<b>{heading}</b>\n\n"
            f"📌 <b>Chat:</b> <code>{chat_title}</code> (<code>{chat_id}</code>)\n"
            f"📥 <b>Files Indexed:</b> <code>{saved_count}</code>\n"
            f"⏭️ <b>Resume From:</b> <code>{last_completed_id}</code>\n"
            f"♻️ <b>Duplicates Skipped:</b> <code>{dup_count}</code>\n"
            f"⚠️ <b>Errors:</b> <code>{err_count}</code>\n"
            f"🔎 <b>Messages Checked:</b> <code>{checked_count}</code>\n"
            f"⏱️ <b>Duration:</b> <code>{elapsed}</code>"
        )
        try:
            await status_msg.edit_text(summary, parse_mode=enums.ParseMode.HTML)
        except Exception:
            pass

        if LOG_CHANNEL:
            try:
                await bot_client.send_message(int(LOG_CHANNEL), summary, parse_mode=enums.ParseMode.HTML)
            except Exception:
                pass

    except Exception as e:
        logger.exception("Indexing job failed unexpectedly for chat %s: %s", chat_id, e)
        try:
            await status_msg.edit_text(f"❌ <b>Indexing error:</b>\n<code>{e}</code>", parse_mode=enums.ParseMode.HTML)
        except Exception:
            pass
    finally:
        temp.SKIP_OVERRIDE = None
        temp.LOCK = False
        temp.CANCEL = False


@Client.on_callback_query(filters.regex(r"^index#accept#"), group=-1)
async def index_accept_cb(client: Client, query: CallbackQuery):
    raw_data = query.data or ""
    logger.warning("Index YES callback received: %r", raw_data)

    actor_id = query.from_user.id if query.from_user else 0
    if not _is_admin(actor_id):
        return await query.answer("Only bot admins can start indexing.", show_alert=True)

    if getattr(temp, "LOCK", False):
        return await query.answer(
            "⏳ An indexing process is already running. Wait until it completes or cancel it.",
            show_alert=True,
        )

    parts = raw_data.split("#")
    numeric_parts = [p for p in parts[2:] if p.lstrip("-").isdigit()]

    if len(numeric_parts) < 2:
        return await query.answer(f"Could not parse payload: {raw_data}", show_alert=True)

    try:
        chat_id = int(numeric_parts[0])
        last_msg_id = int(numeric_parts[1])
        skip = int(numeric_parts[2]) if len(numeric_parts) >= 3 else int(getattr(temp, "SKIP_NO", 0) or 0)
    except ValueError:
        return await query.answer("Invalid chat ID or message ID.", show_alert=True)

    # Consume the one-time manual override after the prompt has been accepted.
    temp.SKIP_OVERRIDE = None

    await query.answer("🚀 Starting indexing...")

    try:
        status_msg = await query.message.edit_text(
            f"⏳ <b>Starting index job...</b>\n"
            f"📌 <b>Chat ID:</b> <code>{chat_id}</code>\n"
            f"📨 <b>Last Message ID:</b> <code>{last_msg_id}</code>\n"
            f"⏭️ <b>Skip:</b> <code>{skip}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception:
        status_msg = query.message

    asyncio.create_task(
        run_index_job(
            bot_client=client,
            status_msg=status_msg,
            chat_id=chat_id,
            last_msg_id=last_msg_id,
            skip=skip,
        )
    )


@Client.on_callback_query(filters.regex(r"^index#cancel$"), group=-1)
async def index_cancel_cb(client: Client, query: CallbackQuery):
    actor_id = query.from_user.id if query.from_user else 0
    if not _is_admin(actor_id):
        return await query.answer("Only bot admins can cancel indexing.", show_alert=True)

    if not getattr(temp, "LOCK", False):
        return await query.answer("No indexing process is currently running.", show_alert=True)

    temp.CANCEL = True
    await query.answer("⛔ Cancelling indexing...", show_alert=False)


@Client.on_callback_query(filters.regex(r"^index#close$"), group=-1)
async def index_close_cb(client: Client, query: CallbackQuery):
    actor_id = query.from_user.id if query.from_user else 0
    if not _is_admin(actor_id):
        return await query.answer("Only bot admins can close this prompt.", show_alert=True)

    await query.answer("Closed.")
    try:
        await query.message.delete()
    except Exception:
        pass