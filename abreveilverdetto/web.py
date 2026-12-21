"""Server HTTP del webhook: riceve gli update di Telegram e risponde ai controlli di salute.

Sostituisce ``Application.run_webhook`` di python-telegram-bot, che espone solo il
percorso del webhook: qui ci sono anche ``/`` e ``/health`` (GET e HEAD, 200 "ok"),
per i servizi di ping che tengono sveglio il servizio gratuito di Render.

Il ciclo di vita ricalca quello di ``run_webhook`` (initialize, post_init, start,
set_webhook; poi stop, post_stop, shutdown, post_shutdown), così il comportamento del
bot non cambia. Gli update ricevuti finiscono in ``application.update_queue``, la
stessa coda usata da python-telegram-bot.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import signal
from http import HTTPStatus

import tornado.httpserver
import tornado.netutil
import tornado.web
from telegram import Update
from telegram.ext import Application

from .settings import Settings

logger = logging.getLogger(__name__)

HEALTH_PATHS = ("/", "/health")
SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"  # noqa: S105 - nome dell'header, non un segreto


class HealthHandler(tornado.web.RequestHandler):
    """Risponde sempre 200: basta che il processo sia in piedi (non tocca il database)."""

    def set_default_headers(self) -> None:
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.set_header("Cache-Control", "no-store")

    def get(self) -> None:
        self.write("ok")

    def head(self) -> None:
        self.set_status(HTTPStatus.OK)


class TelegramHandler(tornado.web.RequestHandler):
    """Riceve un update in POST, verifica il segreto e lo mette in coda."""

    SUPPORTED_METHODS = ("POST",)

    def initialize(self, bot_app: Application, secret: str) -> None:
        self.bot_app = bot_app
        self.secret = secret

    async def post(self) -> None:
        if self.request.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise tornado.web.HTTPError(HTTPStatus.FORBIDDEN)
        token = self.request.headers.get(SECRET_HEADER, "")
        if self.secret and not hmac.compare_digest(token.encode(), self.secret.encode()):
            logger.warning("Richiesta al webhook senza il segreto corretto da %s", self.request.remote_ip)
            raise tornado.web.HTTPError(HTTPStatus.FORBIDDEN)
        try:
            update = Update.de_json(json.loads(self.request.body), self.bot_app.bot)
        except Exception as exc:
            logger.exception("Update non leggibile, scartato")
            raise tornado.web.HTTPError(HTTPStatus.BAD_REQUEST) from exc
        if update is not None:
            await self.bot_app.update_queue.put(update)
        self.set_status(HTTPStatus.OK)


class WebApp(tornado.web.Application):
    def log_request(self, handler: tornado.web.RequestHandler) -> None:
        """Niente log per ogni richiesta: gli update sono già loggati dal bot, i ping sarebbero rumore."""


def make_web_app(application: Application, webhook_path: str, secret: str) -> tornado.web.Application:
    health = [(path, HealthHandler) for path in HEALTH_PATHS]
    webhook = (rf"/{webhook_path.strip('/')}/?", TelegramHandler, {"bot_app": application, "secret": secret})
    return WebApp([*health, webhook])


async def serve_webhook(
    application: Application,
    settings: Settings,
    allowed_updates: list[str],
    stop: asyncio.Event | None = None,
) -> None:
    """Avvia il bot, il server HTTP e registra il webhook; si ferma con SIGTERM o SIGINT (o ``stop``)."""
    if stop is None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)

    await application.initialize()
    if application.post_init:
        await application.post_init(application)
    await application.start()
    server = tornado.httpserver.HTTPServer(make_web_app(application, settings.webhook_path, settings.webhook_secret))
    server.add_sockets(tornado.netutil.bind_sockets(settings.port, settings.listen))
    try:
        await application.bot.set_webhook(
            settings.webhook_url,
            allowed_updates=allowed_updates,
            secret_token=settings.webhook_secret,
            # Mai True: con lo scale-to-zero l'update che risveglia l'istanza è in coda.
            drop_pending_updates=False,
        )
        logger.info("Webhook registrato, in ascolto sulla porta %d", settings.port)
        await stop.wait()
    finally:
        logger.info("Arresto in corso")
        server.stop()
        with contextlib.suppress(Exception):
            await server.close_all_connections()
        await application.stop()
        if application.post_stop:
            await application.post_stop(application)
        await application.shutdown()
        if application.post_shutdown:
            await application.post_shutdown(application)
