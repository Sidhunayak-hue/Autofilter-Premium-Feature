import sys
import glob
import importlib
from pathlib import Path
from pyrogram import Client, idle, __version__
from pyrogram.raw.all import layer
import time
from pyrogram.errors import FloodWait
import asyncio
from datetime import date, datetime
import pytz
from aiohttp import web
from database.ia_filterdb import Media, Media2
from database.users_chats_db import db
from info import *
from utils import temp
from Script import script
from plugins import web_server, check_expired_premium, keep_alive
from dreamxbotz.Bot import dreamxbotz
from dreamxbotz.util.keepalive import ping_server
from dreamxbotz.Bot.clients import initialize_clients
from PIL import Image

Image.MAX_IMAGE_PIXELS = 500_000_000

import logging
import logging.config

logging.config.fileConfig('logging.conf')
logging.getLogger().setLevel(logging.INFO)
logging.getLogger("pyrogram").setLevel(logging.ERROR)
logging.getLogger("imdbpy").setLevel(logging.ERROR)
logging.getLogger("aiohttp").setLevel(logging.ERROR)
logging.getLogger("aiohttp.web").setLevel(logging.ERROR)
logging.getLogger("pymongo").setLevel(logging.WARNING)

botStartTime = time.time()
_plugins_loaded = False
_clients_initialized = False
_background_tasks_started = False
_restart_notice_sent = False
ppath = "plugins/*.py"
files = sorted(glob.glob(ppath))


ppath = "plugins/*.py"
files = sorted(glob.glob(ppath))
async def dreamxbotz_start():
    global _plugins_loaded, _clients_initialized
    global _background_tasks_started, _restart_notice_sent

    print('\n\nInitializing DreamxBotz', flush=True)
    # Render's HTTP port is opened by main() before Telegram initialization.
    if not dreamxbotz.is_connected:
        await dreamxbotz.start()
    bot_info = await dreamxbotz.get_me()
    dreamxbotz.username = bot_info.username

    if not _clients_initialized:
        await initialize_clients()
        _clients_initialized = True

    
    
    if not _plugins_loaded:
        for name in files:
            patt = Path(name)
            plugin_name = patt.stem
    
            # Premium.py is the active filter plugin.
            # Avoid loading duplicate handlers from pmfilter.py.
            if plugin_name.lower() == "pmfilter":
                print("Skipping duplicate plugin: pmfilter", flush=True)
                continue
    
            plugins_dir = Path(name)
            import_path = f"plugins.{plugin_name}"
    
            spec = importlib.util.spec_from_file_location(
                import_path, plugins_dir
            )
            load = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(load)
            sys.modules[import_path] = load
    
            print(f"DreamxBotz Imported => {plugin_name}", flush=True)
        _plugins_loaded = True


    # Telegram Bot API does not permit bots to fetch channel history
    # (messages.GetHistory returns BOT_METHOD_INVALID). New uploads are
    # indexed by the live listener in plugins.poster_db. Older posts must
    # be reposted/forwarded after the listener is active to be indexed.
    logging.info("Poster DB live channel listener loaded; historical backfill is unavailable to bot accounts.")


    if ON_HEROKU:
        asyncio.create_task(ping_server())

    b_users, b_chats = await db.get_banned()
    temp.BANNED_USERS = b_users
    temp.BANNED_CHATS = b_chats

    await Media.ensure_indexes()
    if MULTIPLE_DB:
        await Media2.ensure_indexes()
        print("Multiple Database Mode On. Now Files Will Be Save In Second DB If First DB Is Full", flush=True)
    else:
        print("Single DB Mode On ! Files Will Be Save In First Database", flush=True)

    me = await dreamxbotz.get_me()
    temp.ME = me.id
    temp.U_NAME = me.username
    temp.B_NAME = me.first_name
    temp.B_LINK = me.mention
    dreamxbotz.username = '@' + me.username

    if not _background_tasks_started:
        asyncio.create_task(check_expired_premium(dreamxbotz))
        asyncio.create_task(keep_alive())
        _background_tasks_started = True

    logging.info(f"{me.first_name} with Pyrogram v{__version__} (Layer {layer}) started on {me.username}.")
    logging.info(LOG_STR)
    logging.info(script.LOGO)

    tz = pytz.timezone('Asia/Kolkata')
    today = date.today()
    now = datetime.now(tz)
    now_time = now.strftime("%H:%M:%S %p")
    if not _restart_notice_sent:
        await dreamxbotz.send_message(
            chat_id=LOG_CHANNEL,
            text=script.RESTART_TXT.format(temp.B_LINK, today, now_time)
        )
        _restart_notice_sent = True


async def main():
    # Start the public HTTP listener first so Render's TCP health check
    # succeeds even if Telegram delays startup with FloodWait.
    app = web.AppRunner(await web_server())
    await app.setup()
    bind_address = "0.0.0.0"
    await web.TCPSite(app, bind_address, PORT).start()
    logging.info("HTTP server listening on %s:%s", bind_address, PORT)

    while True:
        try:
            await dreamxbotz_start()
            break
        except FloodWait as e:
            wait_seconds = int(getattr(e, "value", 0) or 0)
            logging.warning(
                "Telegram FloodWait: retrying startup in %s seconds; HTTP server remains healthy.",
                wait_seconds
            )
            await asyncio.sleep(wait_seconds)
        except KeyboardInterrupt:
            logging.info('Service Stopped Bye 👋')
            break

    await idle()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info('Service Stopped Bye 👋')