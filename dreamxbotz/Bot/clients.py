import asyncio
import logging

from info import *
from pyrogram import Client
from pyrogram.errors import FloodWait
from dreamxbotz.util.config_parser import TokenParser
from . import multi_clients, work_loads, dreamxbotz

logger = logging.getLogger(__name__)
_additional_clients_task = None


async def _start_additional_client(client_id, token):
    """Start one secondary client without blocking the primary bot startup."""
    while client_id not in multi_clients:
        try:
            logger.info("Starting additional Telegram client %s", client_id)
            client = await Client(
                name=str(client_id),
                api_id=API_ID,
                api_hash=API_HASH,
                bot_token=token,
                sleep_threshold=SLEEP_THRESHOLD,
                no_updates=True,
                in_memory=True,
            ).start()
            multi_clients[client_id] = client
            work_loads[client_id] = 0
            logger.info("Additional Telegram client %s started", client_id)
            return
        except FloodWait as exc:
            wait_seconds = max(1, int(getattr(exc, "value", 1) or 1))
            logger.warning(
                "Additional Telegram client %s hit FloodWait; "
                "deferring only this client for %s seconds",
                client_id,
                wait_seconds,
            )
            await asyncio.sleep(wait_seconds)
        except Exception:
            logger.exception("Failed starting additional Telegram client %s", client_id)
            return


async def _start_additional_clients(tokens):
    # A single background worker starts sessions sequentially to avoid
    # concurrent Telegram authorization/start requests.
    for client_id, token in tokens.items():
        if client_id not in multi_clients:
            await _start_additional_client(client_id, token)


async def initialize_clients():
    global _additional_clients_task

    multi_clients[0] = dreamxbotz
    work_loads[0] = 0
    all_tokens = TokenParser().parse_from_env()
    if not all_tokens:
        logger.info("No additional clients configured; using the primary bot")
        return

    if _additional_clients_task is None or _additional_clients_task.done():
        _additional_clients_task = asyncio.create_task(
            _start_additional_clients(all_tokens)
        )
    logger.info(
        "Primary bot startup will continue; %s additional client(s) "
        "are being initialized in the background",
        len(all_tokens),
    )
