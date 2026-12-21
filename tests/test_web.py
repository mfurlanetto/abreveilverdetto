"""Server HTTP del webhook (/health e /telegram) e log diagnostico degli update."""

import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import tornado.httpserver
import tornado.netutil
from telegram import Update

from abreveilverdetto.app import build_application, describe_update
from abreveilverdetto.settings import Settings
from abreveilverdetto.storage import MemoryStorage
from abreveilverdetto.web import SECRET_HEADER, make_web_app
from tests.fakes import FakeBotAPI, FakeServices

SECRET = "segreto_di_prova"
T0 = datetime(2026, 12, 21, 10, 16, 35, tzinfo=UTC)
MESSAGE = {
    "update_id": 42,
    "message": {
        "message_id": 1,
        "date": int(T0.timestamp()),
        "chat": {"id": -100500, "type": "supergroup"},
        "from": {"id": 1, "is_bot": False, "first_name": "Alice"},
        "text": "/start@abreveilverdettobot",
        "entities": [{"type": "bot_command", "offset": 0, "length": 26}],
    },
}


@pytest.fixture
async def server():
    app = build_application(
        Settings.from_env({"TELEGRAM_TOKEN": "123:TEST"}),
        storage=MemoryStorage(),
        services=FakeServices(),
        bot_request=FakeBotAPI(),
        rate_limit=False,
    )
    await app.initialize()
    http = tornado.httpserver.HTTPServer(make_web_app(app, "telegram", SECRET))
    sockets = tornado.netutil.bind_sockets(0, "127.0.0.1")
    http.add_sockets(sockets)
    port = sockets[0].getsockname()[1]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
        yield app, client
    http.stop()
    await app.shutdown()


@pytest.mark.parametrize("path", ["/", "/health"])
async def test_health_get_e_head(server, path):
    _, client = server
    r = await client.get(path)
    assert (r.status_code, r.text) == (200, "ok")
    assert (await client.head(path)).status_code == 200


async def test_webhook_mette_l_update_in_coda(server):
    app, client = server
    r = await client.post("/telegram", json=MESSAGE, headers={SECRET_HEADER: SECRET})
    assert r.status_code == 200
    update = app.update_queue.get_nowait()
    assert update.update_id == 42 and update.message.text.startswith("/start")


@pytest.mark.parametrize("headers", [{}, {SECRET_HEADER: "sbagliato"}])
async def test_webhook_rifiuta_senza_segreto(server, headers):
    app, client = server
    r = await client.post("/telegram", json=MESSAGE, headers=headers)
    assert r.status_code == 403
    assert app.update_queue.empty()


async def test_webhook_rifiuta_get_e_json_non_valido(server):
    app, client = server
    assert (await client.get("/telegram")).status_code == 405
    r = await client.post(
        "/telegram", content="{non json", headers={SECRET_HEADER: SECRET, "Content-Type": "application/json"}
    )
    assert r.status_code == 400
    r = await client.post("/telegram", content=json.dumps(MESSAGE), headers={SECRET_HEADER: SECRET})
    assert r.status_code == 403  # manca Content-Type: application/json
    assert app.update_queue.empty()


def test_describe_update_comando_con_ritardo():
    update = Update.de_json(MESSAGE, None)
    line = describe_update(update, T0 + timedelta(seconds=83))
    assert line == "Update 42: comando /start, chat -100500, ritardo 83 s"


def test_describe_update_pulsante_senza_dati_personali():
    payload = {
        "update_id": 7,
        "callback_query": {
            "id": "1",
            "from": {"id": 1, "is_bot": False, "first_name": "Alice"},
            "chat_instance": "x",
            "message": {**MESSAGE["message"], "text": "Seleziona comando:"},
            "data": "duel:12:a",
        },
    }
    line = describe_update(Update.de_json(payload, None), T0)
    assert line == "Update 7: pulsante duel, chat -100500"
    assert "Alice" not in line


async def test_ogni_update_viene_loggato(server, caplog):
    app, _ = server
    caplog.set_level(logging.INFO, logger="abreveilverdetto.app")
    await app.process_update(Update.de_json(MESSAGE, app.bot))
    assert any(r.getMessage().startswith("Update 42: comando /start") for r in caplog.records)


async def test_serve_webhook_ciclo_completo(unused_port):
    import asyncio

    from abreveilverdetto.app import ALLOWED_UPDATES
    from abreveilverdetto.web import serve_webhook

    api = FakeBotAPI()
    settings = Settings.from_env(
        {"TELEGRAM_TOKEN": "123:TEST", "WEBHOOK_BASE_URL": "https://bot.example.app", "PORT": str(unused_port)}
    )
    app = build_application(
        settings, storage=MemoryStorage(), services=FakeServices(), bot_request=api, rate_limit=False
    )
    stop = asyncio.Event()
    task = asyncio.create_task(serve_webhook(app, settings, ALLOWED_UPDATES, stop))
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{unused_port}") as client:
        for _ in range(100):  # attende che il server sia in ascolto
            if "setWebhook" in api.methods():
                break
            await asyncio.sleep(0.02)
        hook = api.last("setWebhook").params
        assert hook["url"] == "https://bot.example.app/telegram"
        assert hook["secret_token"] == settings.webhook_secret
        assert hook["drop_pending_updates"] is False
        assert (await client.get("/health")).status_code == 200

        start = {
            **MESSAGE,
            "message": {
                **MESSAGE["message"],
                "text": "/start",
                "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
            },
        }
        r = await client.post("/telegram", json=start, headers={SECRET_HEADER: settings.webhook_secret})
        assert r.status_code == 200
        for _ in range(100):  # l'update viene gestito dal bot: /start risponde col menu
            if "sendMessage" in api.methods():
                break
            await asyncio.sleep(0.02)
        assert api.last("sendMessage").params["chat_id"] == -100500

    stop.set()
    await asyncio.wait_for(task, 5)
    assert not app.running
    with pytest.raises(httpx.ConnectError):
        async with httpx.AsyncClient() as client:
            await client.get(f"http://127.0.0.1:{unused_port}/health")


@pytest.fixture
def unused_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
