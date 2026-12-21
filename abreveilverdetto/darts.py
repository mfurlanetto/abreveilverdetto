"""Freccette tra due persone: regole pure, senza Telegram né database.

Il lancio è il 🎯 animato di Telegram (sendDice): il valore, da 1 a 6, lo estrae
Telegram (https://core.telegram.org/bots/api#senddice), quindi nessuno può truccarlo.
Che 1 sia "fuori bersaglio" e 6 "centro" non è documentato: è l'interpretazione comune
dell'animazione, e qui conta solo per i nomi dei punteggi.

Regole: 3 turni da 3 freccette a testa, a turni alterni (sfidante, poi avversario).
Vince il totale più alto; in caso di parità si va allo spareggio, una freccetta a
testa finché uno dei due fa più punti dell'altro. Il record di una partita conta
solo i 9 lanci regolari.

Fasi: OPEN (sfida aperta) -> PLAYING (si aspetta un lancio) -> THROWING (il 🎯 è
partito, si aspetta il risultato) -> PLAYING ... -> FINISHED. THROWING esiste perché
un doppio click non lanci due freccette: il lancio viene prenotato prima di inviare
il 🎯 e registrato dopo.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

ACCEPT_TIMEOUT = timedelta(minutes=5)
THROW_TIMEOUT = timedelta(seconds=60)  # per lanciare quando è il proprio turno
THROWING_TIMEOUT = timedelta(seconds=30)  # sblocco di sicurezza se un lancio resta a metà (es. riavvio)

TURNS = 3
DARTS_PER_TURN = 3
REGULATION = TURNS * DARTS_PER_TURN * 2  # lanci regolari in tutto, 9 a testa
POINTS = {1: 0, 2: 5, 3: 10, 4: 15, 5: 25, 6: 50}
BULLSEYE = 6

OPEN, PLAYING, THROWING = "open", "playing", "throwing"
FINISHED, CANCELLED, EXPIRED = "finished", "cancelled", "expired"
ACTIVE = (OPEN, PLAYING, THROWING)


class DartsError(Exception):
    """Azione non consentita; il messaggio è mostrato all'utente (notifica del bottone)."""


def _ints(text: str) -> list[int]:
    return [int(t) for t in text.split(",") if t]


def _join(values: list[int]) -> str:
    return ",".join(str(v) for v in values)


@dataclass(frozen=True)
class DartsGame:
    id: int
    chat_id: int
    challenger_id: int
    challenger_name: str
    status: str
    updated_at: datetime
    opponent_id: int | None = None
    opponent_name: str | None = None
    throws: str = ""  # valori dei 🎯 (1-6) in ordine di lancio, separati da virgole
    dice_ids: str = ""  # messaggi 🎯 del turno in corso, da cancellare a fine turno
    deadline: datetime | None = None  # OPEN: accettare; PLAYING: lanciare; THROWING: sblocco
    message_id: int | None = None

    # --- stato derivato ------------------------------------------------------------

    @property
    def values(self) -> list[int]:
        return _ints(self.throws)

    @property
    def dice_messages(self) -> list[int]:
        return _ints(self.dice_ids)

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE

    def side_of(self, user_id: int) -> int | None:
        if user_id == self.challenger_id:
            return 1
        if user_id == self.opponent_id:
            return 2
        return None

    def name(self, side: int) -> str:
        return self.challenger_name if side == 1 else self.opponent_name or ""

    def user(self, side: int) -> int | None:
        return self.challenger_id if side == 1 else self.opponent_id

    @staticmethod
    def side_at(index: int) -> int:
        """Chi lancia la freccetta numero ``index`` (da 0): turni da 3, poi spareggio alterno."""
        if index < REGULATION:
            return 1 if (index // DARTS_PER_TURN) % 2 == 0 else 2
        return 1 if (index - REGULATION) % 2 == 0 else 2

    @property
    def to_throw(self) -> int:
        """Lato a cui tocca lanciare."""
        return self.side_at(len(self.values))

    def darts(self, side: int, *, tiebreak: bool = False) -> list[int]:
        """Valori lanciati da ``side`` nei lanci regolari (o nello spareggio)."""
        part = self.values[REGULATION:] if tiebreak else self.values[:REGULATION]
        start = REGULATION if tiebreak else 0
        return [v for i, v in enumerate(part, start=start) if self.side_at(i) == side]

    def total(self, side: int, *, tiebreak: bool = False) -> int:
        return sum(POINTS[v] for v in self.darts(side, tiebreak=tiebreak))

    @property
    def in_tiebreak(self) -> bool:
        return len(self.values) >= REGULATION

    @property
    def turn(self) -> int:
        """Turno in corso (1-3) durante i lanci regolari."""
        return min(len(self.values), REGULATION - 1) // (DARTS_PER_TURN * 2) + 1

    @property
    def dart_in_turn(self) -> int:
        """Freccetta del turno in corso (1-3) durante i lanci regolari."""
        return len(self.values) % DARTS_PER_TURN + 1

    def _decided_side(self) -> int | None:
        """Lato vincente se la partita è decisa, altrimenti None."""
        values = self.values
        if len(values) < REGULATION:
            return None
        a, b = self.total(1), self.total(2)
        if a != b:
            return 1 if a > b else 2
        extra = values[REGULATION:]
        if len(extra) < 2 or len(extra) % 2:
            return None
        last_a, last_b = POINTS[extra[-2]], POINTS[extra[-1]]
        if last_a == last_b:
            return None
        return 1 if last_a > last_b else 2

    @property
    def winner_side(self) -> int | None:
        return self._decided_side() if self.status == FINISHED else None

    @property
    def winner(self) -> tuple[int, str] | None:
        side = self.winner_side
        return None if side is None else (self.user(side), self.name(side))

    @property
    def loser(self) -> tuple[int, str] | None:
        side = self.winner_side
        return None if side is None else (self.user(3 - side), self.name(3 - side))

    def is_due(self, now: datetime) -> bool:
        return self.is_active and self.deadline is not None and now >= self.deadline

    def is_expired(self, now: datetime) -> bool:
        return self.is_due(now)


def expired_notice(game: DartsGame) -> str:
    if game.opponent_id is None:
        return "Sfida scaduta: nessuno ha accettato in tempo"
    return f"Partita annullata: {game.name(game.to_throw)} non ha lanciato in tempo"


def _check_alive(game: DartsGame, now: datetime) -> None:
    if game.status == EXPIRED or game.is_expired(now):
        raise DartsError(expired_notice(game))
    if game.status == CANCELLED:
        raise DartsError("Sfida annullata")
    if game.status == FINISHED:
        raise DartsError("Partita già finita")


def accept(game: DartsGame, user_id: int, user_name: str, now: datetime) -> DartsGame:
    _check_alive(game, now)
    if game.status != OPEN:
        raise DartsError("Qualcuno ha già accettato")
    if user_id == game.challenger_id:
        raise DartsError("Non puoi sfidare te stesso")
    return replace(
        game, status=PLAYING, opponent_id=user_id, opponent_name=user_name, updated_at=now, deadline=now + THROW_TIMEOUT
    )


def cancel(game: DartsGame, user_id: int, now: datetime) -> DartsGame:
    _check_alive(game, now)
    if user_id != game.challenger_id:
        raise DartsError("Solo chi ha lanciato la sfida può annullarla")
    if game.status != OPEN:
        raise DartsError("La partita è già iniziata")
    return replace(game, status=CANCELLED, updated_at=now, deadline=None)


def start_throw(game: DartsGame, user_id: int, now: datetime) -> DartsGame:
    """Prenota il lancio di chi è di turno: fino al risultato nessun altro lancio vale."""
    _check_alive(game, now)
    if game.status == OPEN:
        raise DartsError("Aspetta che qualcuno accetti la sfida")
    side = game.side_of(user_id)
    if side is None:
        raise DartsError("Non stai giocando questa partita")
    if game.status == THROWING:
        raise DartsError("Freccetta già in volo")
    if side != game.to_throw:
        raise DartsError(f"Tocca a {game.name(game.to_throw)}")
    return replace(game, status=THROWING, updated_at=now, deadline=now + THROWING_TIMEOUT)


def record_throw(game: DartsGame, value: int, dice_message_id: int | None, now: datetime) -> DartsGame:
    """Registra il valore del 🎯 appena lanciato (dal messaggio di Telegram)."""
    if game.status != THROWING:
        raise DartsError("Nessun lancio in corso")
    if value not in POINTS:
        raise DartsError(f"Valore del lancio non valido: {value}")
    new = replace(
        game,
        throws=_join([*game.values, value]),
        dice_ids=_join([*game.dice_messages, dice_message_id]) if dice_message_id is not None else game.dice_ids,
        updated_at=now,
    )
    if new._decided_side() is not None:
        return replace(new, status=FINISHED, deadline=None)
    return replace(new, status=PLAYING, deadline=now + THROW_TIMEOUT)


def abort_throw(game: DartsGame, now: datetime) -> DartsGame:
    """Il 🎯 non è partito (errore di Telegram): il turno resta a chi stava lanciando."""
    if game.status != THROWING:
        raise DartsError("Nessun lancio in corso")
    return replace(game, status=PLAYING, updated_at=now, deadline=now + THROW_TIMEOUT)


def turn_over(game: DartsGame) -> bool:
    """Il lanciatore è appena cambiato (o la partita è finita): è il momento di ripulire i 🎯."""
    n = len(game.values)
    if n == 0:
        return False
    return game.status == FINISHED or game.side_at(n) != game.side_at(n - 1)


def clear_dice(game: DartsGame) -> DartsGame:
    return replace(game, dice_ids="")


def expire(game: DartsGame, now: datetime) -> DartsGame:
    if not game.is_expired(now):
        raise DartsError("La partita non è scaduta")
    return replace(game, status=EXPIRED, updated_at=now, deadline=None)
