"""
main.py — Potato Firebase Link Monitor
Only BOT_TOKEN + ADMIN_ID from env. Everything else via bot.
"""
from __future__ import annotations

import asyncio
import logging
import signal
import sys

from config import Settings, setup_logging, DATA_DIR
from db import LinkStore
from user_client import UserMonitor
from bot_panel import AdminPanel

logger = logging.getLogger("main")


async def main() -> None:
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    logger.info("Starting Potato Firebase Monitor")
    logger.info("Data dir: %s", DATA_DIR)
    logger.info("API set: %s | Session: %s", settings.has_api(), settings.has_session())

    store = LinkStore(settings.db_path)
    await store.connect()

    panel_holder: dict = {}

    async def on_new_link(payload: dict) -> None:
        row = await store.add_link(
            payload["url"],
            source_chat=payload.get("source_chat"),
            source_chat_id=payload.get("source_chat_id"),
            sender=payload.get("sender"),
            sender_id=payload.get("sender_id"),
            message_id=payload.get("message_id"),
        )
        if row is None:
            logger.debug("Duplicate skipped: %s", payload["url"])
            return
        logger.info("NEW link from %s: %s", row.get("source_chat"), row["url"])
        panel = panel_holder.get("panel")
        if panel:
            await panel.notify_new_link(row)

    monitor = UserMonitor(settings, on_new_link=on_new_link)
    panel = AdminPanel(
        bot_token=settings.bot_token,
        admin_id=settings.admin_id,
        store=store,
        monitor=monitor,
        settings=settings,
    )
    panel_holder["panel"] = panel
    app = panel.build()

    authorized = await monitor.start_with_existing_session()
    if authorized:
        logger.info("Session restored — monitoring active")
    else:
        logger.warning("No session yet. Use bot → Setup / Login.")

    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    logger.info("Admin bot polling started")

    stop = asyncio.Event()

    def _signal_handler(*_):
        logger.info("Shutdown signal")
        stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _signal_handler)
        except NotImplementedError:
            pass

    try:
        if monitor.client and monitor._running:
            client_task = asyncio.create_task(monitor.run_until_disconnected())
            stop_task = asyncio.create_task(stop.wait())
            done, pending = await asyncio.wait(
                {client_task, stop_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
        else:
            while not stop.is_set():
                if monitor.client and monitor._running:
                    await monitor.run_until_disconnected()
                    break
                await asyncio.sleep(2)
    finally:
        logger.info("Shutting down…")
        await monitor.disconnect()
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        await store.close()
        logger.info("Bye")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:
        logging.exception("Fatal")
        sys.exit(1)
