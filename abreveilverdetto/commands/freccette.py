"""🎯 FRECCETTE: 3 turni da 3 freccette a testa con il 🎯 animato di Telegram.

Il lancio lo fa il bot con sendDice quando chi è di turno preme 🎯 LANCIA: così il
valore lo estrae Telegram e nessuno può inoltrare un 🎯 fortunato da un'altra chat.
Il punteggio viene mostrato solo dopo l'animazione (DICE_REVEAL secondi: la durata
dell'animazione non è documentata, il valore è una stima).

Ogni lancio è un messaggio: a fine turno i 🎯 del turno vengono cancellati, così nel
gruppo resta solo il tabellone. Si usa deleteMessage uno per uno e non deleteMessages:
quest'ultimo salta in silenzio i messaggi che non riesce a cancellare
(https://core.telegram.org/bots/api#deletemessages), mentre deleteMessage dice perché.

Le notifiche dei bottoni (answerCallbackQuery) non sono indispensabili: se falliscono
(es. errore di rete) la mossa va avanti lo stesso.
"""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime

from telegram import Bot, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatType, DiceEmoji
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from .. import darts
from ..darts import DARTS_PER_TURN, POINTS, REGULATION, TURNS, DartsError, DartsGame
from ..deadlines import retry_floor
from ..registry import Callback
from ..telegram_io import HTML, Deps, deps, display_name
from ..text import esc

logger = logging.getLogger(__name__)

TITLE = "🎯 <b>FRECCETTE</b>"
PRIVATE_TEXT = "🎯 Le freccette si giocano in due: aggiungimi a un gruppo e lancia la sfida da 🎮 GIOCHI."
ACCEPT, CANCEL, THROW = "a", "x", "t"
DICE_REVEAL = 3.5  # secondi di attesa dell'animazione prima di svelare il punteggio


def _points_text() -> str:
    values = sorted(set(POINTS.values()), reverse=True)
    return "centro " + ", ".join(str(v) for v in values[:-1]) + f", fuori {values[-1]}"


def _turns_line(game: DartsGame, side: int) -> str:
    """Punti di un giocatore per turno: "50 25 10 | 5 0"."""
    points = [str(POINTS[v]) for v in game.darts(side)]
    turns = [" ".join(points[i : i + DARTS_PER_TURN]) for i in range(0, len(points), DARTS_PER_TURN)]
    return " | ".join(turns) if turns else "–"


def render(game: DartsGame, rng: random.Random, battute: list[str]) -> str:
    c, o = esc(game.challenger_name), esc(game.opponent_name or "")
    if game.status == darts.OPEN:
        accept = int(darts.ACCEPT_TIMEOUT.total_seconds() // 60)
        return (
            f"{TITLE}\nA breve qualcuno accetterà la sfida.\n\n<i>{TURNS} turni da {DARTS_PER_TURN} freccette a"
            f" testa, vince il totale più alto ({_points_text()}). Parità: spareggio a una freccetta."
            f" La sfida scade tra {accept} minuti.</i>"
        )
    if game.status == darts.CANCELLED:
        return f"{TITLE}\nSfida annullata da {c}."
    if game.status == darts.EXPIRED:
        return f"{TITLE}\n⌛ {esc(darts.expired_notice(game))}."

    lines = [
        f"{TITLE}\n<b>{c} {game.total(1)} – {game.total(2)} {o}</b>",
        f"{c}: {_turns_line(game, 1)}",
        f"{o}: {_turns_line(game, 2)}",
    ]
    if game.in_tiebreak and game.values[REGULATION:]:
        lines.append(f"Spareggio: {c} {game.total(1, tiebreak=True)} – {game.total(2, tiebreak=True)} {o}")
    if game.status == darts.FINISHED:
        (_, winner), (_, loser) = game.winner, game.loser
        lines.append(f"\n🏆 <b>Vince {esc(winner)}!</b>")
        lines.append(esc(rng.choice(battute)).format(vincitore=esc(winner), perdente=esc(loser)))
        return "\n".join(lines)

    who = esc(game.name(game.to_throw))
    if game.in_tiebreak:
        lines.append(f"\nSpareggio, una freccetta a testa: tocca a <b>{who}</b>")
    else:
        lines.append(
            f"\nTurno {game.turn}/{TURNS}: tocca a <b>{who}</b> (freccetta {game.dart_in_turn}/{DARTS_PER_TURN})"
        )
    seconds = int(darts.THROW_TIMEOUT.total_seconds())
    lines.append(f"<i>{seconds} secondi per lanciare.</i>")
    return "\n".join(lines)


def keyboard(game: DartsGame) -> InlineKeyboardMarkup | None:
    if game.status == darts.OPEN:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("ACCETTO", callback_data=DARTS_ACTION.data(game.id, ACCEPT)),
                    InlineKeyboardButton("ANNULLA", callback_data=DARTS_ACTION.data(game.id, CANCEL)),
                ]
            ]
        )
    if game.status in (darts.PLAYING, darts.THROWING):
        throw = InlineKeyboardButton("🎯 LANCIA", callback_data=DARTS_ACTION.data(game.id, THROW))
        return InlineKeyboardMarkup([[throw]])
    return None


def _is_private(message: Message) -> bool:
    return message.chat.type == ChatType.PRIVATE


def _schedule(d: Deps, game: DartsGame) -> None:
    if d.game_timer is not None:
        d.game_timer.schedule(game.deadline)


async def freccette_menu(query: CallbackQuery, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Dal menu: sfida aperta, il primo che accetta gioca."""
    d = deps(context)
    if _is_private(query.message):
        await query.edit_message_text(PRIVATE_TEXT)
        return
    user = query.from_user
    game = await d.storage.create_darts(query.message.chat.id, user.id, display_name(user), d.now())
    battute = d.content.texts["freccette_battute"]
    await query.edit_message_text(render(game, d.rng, battute), parse_mode=HTML, reply_markup=keyboard(game))
    await d.storage.set_darts_message(game.id, query.message.message_id)
    _schedule(d, game)


async def _show(bot: Bot, game: DartsGame, text: str) -> None:
    if game.message_id is None:
        return
    try:
        await bot.edit_message_text(text, game.chat_id, game.message_id, parse_mode=HTML, reply_markup=keyboard(game))
    except BadRequest as exc:  # stesso contenuto: non è un errore
        if "not modified" not in str(exc).lower():
            raise


async def _answer(query: CallbackQuery, text: str) -> None:
    try:
        await query.answer(text)
    except TelegramError as exc:
        logger.warning("Notifica del bottone delle freccette non inviata: %s", exc)


async def _delete_dice(bot: Bot, game: DartsGame) -> None:
    """Cancella i 🎯 del turno; non indispensabile, quindi gli errori finiscono solo nel log."""
    ids = game.dice_messages
    if not ids:
        return
    results = await asyncio.gather(
        *(bot.delete_message(game.chat_id, message_id) for message_id in ids), return_exceptions=True
    )
    failed = {i: r for i, r in zip(ids, results, strict=True) if isinstance(r, BaseException)}
    for message_id, exc in failed.items():
        if not isinstance(exc, TelegramError):
            raise exc
        logger.warning("🎯 %d della partita %d non cancellato: %s", message_id, game.id, exc)
    logger.info("🎯 della partita %d: cancellati %d su %d (id %s)", game.id, len(ids) - len(failed), len(ids), ids)


async def remove_expired(bot: Bot, game: DartsGame, battute: list[str]) -> None:
    """Cancella tabellone e 🎯 di una partita scaduta; se non si può, il tabellone diventa "⌛ …"."""
    await _delete_dice(bot, game)
    if game.message_id is None:
        return
    try:
        await bot.delete_message(game.chat_id, game.message_id)
        return
    except TelegramError as exc:
        logger.info("Messaggio delle freccette %d non cancellato: %s", game.id, exc)
    try:
        await bot.edit_message_text(render(game, random.Random(), battute), game.chat_id, game.message_id)
    except TelegramError:
        logger.info("Messaggio delle freccette %d non modificabile", game.id)


async def _throw(query: CallbackQuery, d: Deps, game: DartsGame, battute: list[str]) -> None:
    """Lancio prenotato (THROWING): invia il 🎯, aspetta l'animazione e registra il valore."""
    bot = query.get_bot()
    try:
        dice = await bot.send_dice(game.chat_id, emoji=DiceEmoji.DARTS)
    except TelegramError:
        logger.warning("🎯 non inviato per la partita %d", game.id, exc_info=True)
        game = await d.storage.apply_darts(game.id, lambda g: darts.abort_throw(g, d.now()))
        await _show(bot, game, render(game, d.rng, battute))
        _schedule(d, game)
        return

    await asyncio.sleep(DICE_REVEAL)
    value = dice.dice.value if dice.dice else 0
    game = await d.storage.apply_darts(game.id, lambda g: darts.record_throw(g, value, dice.message_id, d.now()))
    if darts.turn_over(game):
        await _delete_dice(bot, game)
        game = await d.storage.apply_darts(game.id, darts.clear_dice)
    await _show(bot, game, render(game, d.rng, battute))
    _schedule(d, game)


async def on_darts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    d = deps(context)
    _, game_id_raw, action = query.data.split(":")
    game_id = int(game_id_raw)
    user = query.from_user
    now = d.now()
    battute = d.content.texts["freccette_battute"]

    game = await d.storage.get_darts(game_id)
    if game is None:
        await _answer(query, "Partita non trovata")
        return
    if game.is_expired(now):  # il timer non è ancora passato: si annulla qui
        await _answer(query, darts.expired_notice(game))
        try:
            expired = await d.storage.apply_darts(game_id, lambda g: darts.expire(g, now))
        except DartsError:
            return
        await remove_expired(query.get_bot(), expired, battute)
        return

    try:
        if action == ACCEPT:
            new = await d.storage.apply_darts(game_id, lambda g: darts.accept(g, user.id, display_name(user), now))
            notice = f"Sfida accettata: inizia {game.challenger_name}"
        elif action == CANCEL:
            new = await d.storage.apply_darts(game_id, lambda g: darts.cancel(g, user.id, now))
            notice = "Sfida annullata"
        else:
            new = await d.storage.apply_darts(game_id, lambda g: darts.start_throw(g, user.id, now))
            await _answer(query, "🎯 Lancio!")
            await _throw(query, d, new, battute)
            return
    except DartsError as exc:
        await _answer(query, str(exc))
        return

    await _answer(query, notice)
    await _show(query.get_bot(), new, render(new, d.rng, battute))
    _schedule(d, new)


async def _handle_due(bot: Bot, d: Deps, due: DartsGame, now: datetime, battute: list[str]) -> bool:
    """Annulla una partita scaduta; False se è fallito e va ritentato a breve."""
    try:
        try:
            game = await d.storage.apply_darts(due.id, lambda g: darts.expire(g, now))
        except DartsError:  # un click è arrivato prima del timer e ha già cambiato lo stato
            return True
        await remove_expired(bot, game, battute)
        return True
    except Exception:
        logger.exception("Scadenza delle freccette %d non gestita, riprovo a breve", due.id)
        return False


async def on_darts_deadline(bot: Bot, d: Deps, now: datetime) -> datetime | None:
    """Dal timer: annulla sfide non accettate e partite in cui nessuno lancia."""
    battute = d.content.texts["freccette_battute"]
    due = await d.storage.due_darts(now)
    results = await asyncio.gather(*(_handle_due(bot, d, g, now, battute) for g in due))
    following = await d.storage.next_darts_deadline()
    return retry_floor(following, now, failed=not all(results))


# a: accetta, x: annulla, t: lancia
DARTS_ACTION = Callback("darts", r"\d+:[axt]", on_darts)
