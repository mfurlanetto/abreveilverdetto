"""Costruzione dell'Application python-telegram-bot e registrazione degli handler."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
from datetime import UTC, datetime, timedelta

from telegram import BotCommand, Update
from telegram.error import TelegramError
from telegram.ext import (
    AIORateLimiter,
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    TypeHandler,
    filters,
)
from telegram.request import BaseRequest

from .commands import COMMANDS, on_menu, on_stale_button
from .commands.chat import on_text
from .commands.giochi import next_deadline, process_deadlines
from .content import Content
from .deadlines import DeadlineTimer
from .errors import on_error
from .registry import Registry
from .services import Services
from .settings import Settings
from .storage import Storage, create_storage
from .telegram_io import Deps

logger = logging.getLogger(__name__)

ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY]
RATE_LIMIT_RETRIES = 3


def describe_update(update: Update, now: datetime) -> str:
    """Riga di log di un update, senza testi né nomi: tipo, chat e ritardo di consegna.

    Il ritardo (ora di arrivo meno ora del messaggio) mostra se Telegram ha dovuto
    ritentare la consegna, per esempio mentre Render risvegliava il servizio.
    """
    chat = update.effective_chat.id if update.effective_chat else None
    if update.callback_query is not None:
        data = (update.callback_query.data or "").split(":")[0]
        return f"Update {update.update_id}: pulsante {data or '?'}, chat {chat}"
    message = update.effective_message
    if message is not None:
        text = message.text or ""
        kind = f"comando {text.split()[0].split('@')[0]}" if text.startswith("/") else "messaggio"
        delay = (now - message.date).total_seconds()
        return f"Update {update.update_id}: {kind}, chat {chat}, ritardo {delay:.0f} s"
    return f"Update {update.update_id}: altro tipo, chat {chat}"


async def log_update(update: object, context: object) -> None:
    if isinstance(update, Update):
        logger.info(describe_update(update, datetime.now(UTC)))


def register_handlers(app: Application, registry: Registry = COMMANDS) -> None:
    # Gruppo -1: eseguito prima di tutti gli altri handler, non ne blocca nessuno.
    app.add_handler(TypeHandler(Update, log_update), group=-1)
    for slash in registry.slash:
        app.add_handler(CommandHandler(list(slash.names), slash.handler))

    app.add_handler(CallbackQueryHandler(on_menu, pattern=registry.menu_regex))
    for callback in registry.callbacks():
        app.add_handler(CallbackQueryHandler(callback.handler, pattern=callback.regex))
    app.add_handler(CallbackQueryHandler(on_stale_button))  # deve restare l'ultimo

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)


def bot_commands(registry: Registry = COMMANDS) -> list[BotCommand]:
    """Comandi mostrati da Telegram nell'autocompletamento (solo il primo nome di ciascuno)."""
    return [BotCommand(s.names[0], s.description) for s in registry.slash]


def build_application(
    settings: Settings,
    *,
    content: Content | None = None,
    storage: Storage | None = None,
    services: Services | None = None,
    rng: random.Random | None = None,
    bot_request: BaseRequest | None = None,
    rate_limit: bool = True,
) -> Application:
    content = content or Content.load()
    storage = storage or create_storage(settings.database_url)
    services = services or Services.create(settings.http_timeout, settings.openweathermap_api_key)
    deps = Deps(settings, content, storage, services, rng or random.SystemRandom())
    background: list[asyncio.Task] = []

    async def post_init(app: Application) -> None:
        await storage.setup()
        purged = await storage.purge_games(deps.now() - timedelta(days=7))
        if purged:
            logger.info("Eliminate %d partite vecchie", purged)
        # Scadenze di morra e duello: anche quelle maturate mentre il bot era spento (riavvio,
        # deploy, scale-to-zero di Render) vengono gestite subito alla ripartenza.
        timer = DeadlineTimer(lambda: process_deadlines(app.bot, deps, deps.now()), deps.now)
        deps.game_timer = timer
        timer.schedule(await next_deadline(deps))
        background.append(asyncio.create_task(timer.run(), name="game-deadlines"))
        try:
            await app.bot.set_my_commands(bot_commands())
        except TelegramError:  # non indispensabile: il bot funziona anche senza
            logger.warning("Impossibile aggiornare l'elenco dei comandi su Telegram", exc_info=True)

    async def post_shutdown(app: Application) -> None:
        for task in background:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await services.close()
        await storage.close()

    builder = ApplicationBuilder().token(settings.telegram_token)
    if settings.telegram_api_base_url:
        base = settings.telegram_api_base_url.rstrip("/")
        builder = builder.base_url(f"{base}/bot").base_file_url(f"{base}/file/bot")
    if bot_request is not None:  # usato dai test per intercettare le chiamate alla Bot API
        builder = builder.request(bot_request)
    if rate_limit:
        # Limiti di Telegram (circa 20 messaggi al minuto per gruppo, 30 al secondo in totale):
        # le chiamate oltre il limite vengono accodate invece di fallire, e dopo un RetryAfter
        # si ritenta fino a RATE_LIMIT_RETRIES volte. Morra e duello modificano un messaggio
        # a ogni click, quindi due partite nello stesso gruppo possono arrivare al limite.
        builder = builder.rate_limiter(AIORateLimiter(max_retries=RATE_LIMIT_RETRIES))
    app = (
        builder
        # Lo stato vive nello storage, quindi gli update possono essere gestiti in parallelo
        # (una chiamata HTTP lenta non blocca più gli altri utenti).
        .concurrent_updates(8)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.bot_data["deps"] = deps
    register_handlers(app)
    return app
