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
ppath = "plugins/*.py"
files = sorted(glob.glob(ppath))


ppath = "plugins/*.py"
files = sorted(glob.glob(ppath))
async def dreamxbotz_start():
    print('\n\nInitializing DreamxBotz', flush=True)
    await dreamxbotz.start()
    bot_info = await dreamxbotz.get_me()
    dreamxbotz.username = bot_info.username
    await initialize_clients()

    
    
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


    # Index historical poster-channel uploads in the background. The live listener
    # is registered by plugins.poster_db during the plugin-loading loop above.
    poster_plugin = sys.modules.get("plugins.poster_db")
    if poster_plugin and hasattr(poster_plugin, "backfill_poster_channel"):
        asyncio.create_task(poster_plugin.backfill_poster_channel(dreamxbotz))
    else:
        logging.error("Poster DB plugin/backfill function was not loaded; historical posters will not be indexed.")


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

    asyncio.create_task(check_expired_premium(dreamxbotz))
    logging.info(f"{me.first_name} with Pyrogram v{__version__} (Layer {layer}) started on {me.username}.")
    logging.info(LOG_STR)
    logging.info(script.LOGO)

    tz = pytz.timezone('Asia/Kolkata')
    today = date.today()
    now = datetime.now(tz)
    now_time = now.strftime("%H:%M:%S %p")
    await dreamxbotz.send_message(chat_id=LOG_CHANNEL, text=script.RESTART_TXT.format(temp.B_LINK, today, now_time))

    app = web.AppRunner(await web_server())
    await app.setup()
    bind_address = "0.0.0.0"
    await web.TCPSite(app, bind_address, PORT).start()
    asyncio.create_task(keep_alive())
    await idle()


if __name__ == '__main__':
    while True:
        try:
            asyncio.run(dreamxbotz_start())
            break
        except FloodWait as e:
            print(f"FloodWait! Sleeping for {e.value} seconds.", flush=True)
            time.sleep(e.value)
        except KeyboardInterrupt:
            logging.info('Service Stopped Bye 👋')
            break