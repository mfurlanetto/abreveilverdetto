"""Regole pure delle freccette."""

from datetime import UTC, datetime, timedelta

import pytest

from abreveilverdetto import darts
from abreveilverdetto.darts import DartsError, DartsGame

T0 = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)
A, B, C = 1, 2, 3


def open_game():
    return DartsGame(1, -100, A, "Ada", darts.OPEN, T0, deadline=T0 + darts.ACCEPT_TIMEOUT)


def playing():
    return darts.accept(open_game(), B, "Bob", T0)


def throw(game, user, value, now=T0, dice_id=None):
    return darts.record_throw(darts.start_throw(game, user, now), value, dice_id, now)


def play(game, values):
    """Lancia i valori nell'ordine, ognuno da chi è di turno."""
    for v in values:
        game = throw(game, game.user(game.to_throw), v)
    return game


def test_ordine_dei_lanci_turni_da_tre_poi_spareggio_alterno():
    order = [DartsGame.side_at(i) for i in range(darts.REGULATION + 4)]
    assert order[:18] == [1, 1, 1, 2, 2, 2] * 3
    assert order[18:] == [1, 2, 1, 2]


def test_accetta_annulla_e_scadenza():
    with pytest.raises(DartsError, match="te stesso"):
        darts.accept(open_game(), A, "Ada", T0)
    g = playing()
    assert (g.status, g.opponent_id, g.deadline) == (darts.PLAYING, B, T0 + darts.THROW_TIMEOUT)
    with pytest.raises(DartsError, match="già accettato"):
        darts.accept(g, C, "Cy", T0)
    with pytest.raises(DartsError, match="Solo chi"):
        darts.cancel(open_game(), B, T0)
    assert darts.cancel(open_game(), A, T0).status == darts.CANCELLED
    with pytest.raises(DartsError, match="nessuno ha accettato"):
        darts.accept(open_game(), B, "Bob", T0 + darts.ACCEPT_TIMEOUT)


def test_solo_chi_e_di_turno_lancia_e_una_freccetta_alla_volta():
    g = playing()
    with pytest.raises(DartsError, match="Tocca a Ada"):
        darts.start_throw(g, B, T0)
    with pytest.raises(DartsError, match="Non stai giocando"):
        darts.start_throw(g, C, T0)
    g = darts.start_throw(g, A, T0)
    assert (g.status, g.deadline) == (darts.THROWING, T0 + darts.THROWING_TIMEOUT)
    with pytest.raises(DartsError, match="già in volo"):  # doppio click
        darts.start_throw(g, A, T0)
    g = darts.record_throw(g, 6, 501, T0)
    assert (g.values, g.dice_messages, g.status) == ([6], [501], darts.PLAYING)
    assert g.total(1) == 50


def test_lancio_fallito_restituisce_il_turno():
    g = darts.abort_throw(darts.start_throw(playing(), A, T0), T0)
    assert (g.status, g.to_throw, g.values) == (darts.PLAYING, 1, [])
    with pytest.raises(DartsError, match="Nessun lancio"):
        darts.record_throw(g, 3, None, T0)


def test_punteggi_e_fine_turno():
    g = play(playing(), [6, 5, 4])  # Ada: 50 + 25 + 15
    assert (g.total(1), g.to_throw, darts.turn_over(g)) == (90, 2, True)
    g = play(g, [3])
    assert (g.total(2), darts.turn_over(g), g.turn, g.dart_in_turn) == (10, False, 1, 2)


def test_vince_il_totale_piu_alto_dopo_tre_turni():
    g = play(playing(), [6, 6, 6, 1, 1, 1] * 2 + [2, 2, 2, 2, 2])
    assert g.status == darts.PLAYING and g.to_throw == 2
    g = play(g, [2])
    assert (g.status, g.deadline) == (darts.FINISHED, None)
    assert (g.total(1), g.total(2)) == (315, 15)
    assert g.winner == (A, "Ada") and g.loser == (B, "Bob")
    with pytest.raises(DartsError, match="già finita"):
        darts.start_throw(g, A, T0)


def test_parita_va_allo_spareggio_finche_uno_supera_l_altro():
    g = play(playing(), [3] * darts.REGULATION)
    assert (g.status, g.in_tiebreak, g.to_throw) == (darts.PLAYING, True, 1)
    g = play(g, [4, 4])  # pari anche allo spareggio
    assert g.status == darts.PLAYING
    g = play(g, [2, 6])
    assert g.status == darts.FINISHED and g.winner == (B, "Bob")
    assert (g.total(1), g.total(2)) == (90, 90)  # il record conta solo i lanci regolari
    assert (g.total(1, tiebreak=True), g.total(2, tiebreak=True)) == (20, 65)


def test_scadenze():
    g = playing()
    assert not g.is_expired(T0 + timedelta(seconds=59))
    assert g.is_expired(T0 + darts.THROW_TIMEOUT)
    assert darts.expired_notice(g) == "Partita annullata: Ada non ha lanciato in tempo"
    assert darts.expire(g, T0 + darts.THROW_TIMEOUT).status == darts.EXPIRED
    with pytest.raises(DartsError, match="non è scaduta"):
        darts.expire(g, T0)
    assert darts.expired_notice(open_game()) == "Sfida scaduta: nessuno ha accettato in tempo"


def test_valore_non_valido():
    with pytest.raises(DartsError, match="non valido"):
        darts.record_throw(darts.start_throw(playing(), A, T0), 0, None, T0)
