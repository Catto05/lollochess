"""Il report su partite costruite a mano, dove i conteggi giusti sono noti."""

import pytest

from lollochess import report
from lollochess.scoring import Evaluation, classify, win_loss

from .helpers import LONG, lichess, lichess_game

MOVES = 16  # semimosse di LONG: 8 dell'utente per colore


def make(number, *, color="white", result="draw", evals=None, wrong=(), **changes):
    """Una partita con valutazioni scelte. `wrong` sono le semimosse da registrare come errori."""
    names = {"white": "Anna", "black": "Rivale"} if color == "white" else {"white": "Rivale", "black": "Anna"}
    winner = None if result == "draw" else color if result == "win" else {"white": "black", "black": "white"}[color]
    data = lichess(id=f"g{number}", moves=LONG, winner=winner, lastMoveAt=(1796156580 + number) * 1000, **names)
    data["players"]["white"]["rating"] = changes.pop("white_rating", 1500)
    game = lichess_game(data, "anna")
    for name, value in changes.items():
        setattr(game, name, value)
    values = [Evaluation(cp=cp) for cp in (evals or [0] * (MOVES + 1))]
    game.analysis = {
        "engine": "Stockfish di prova",
        "deep_depth": 18,
        "evals": [value.to_json() for value in values],
        "judgements": [classify(win_loss(values[i], values[i + 1], i % 2 == 0)) for i in range(MOVES)],
        "moments": [
            {
                "ply": ply,
                "judgement": "blunder",
                "loss": round(win_loss(values[ply], values[ply + 1], ply % 2 == 0), 1),
                "phase": "opening",
                "clock": None,
                "best_line": ["d2d4"] if ply == 0 else ["a2a3"],
                "refutation": [],
            }
            for ply in wrong
        ],
    }
    return game


def drop(ply, before=0, after=-400):
    """Valutazioni costanti che crollano dopo la semimossa indicata."""
    return [before] * (ply + 1) + [after] * (MOVES - ply)


def groups(data, key):
    return {item["label"]: item for item in data[key]}


def test_counts_results_and_errors_by_colour():
    games = [make(i, evals=drop(0), wrong=[0], result="loss") for i in range(10)]
    games += [make(i, color="black", result="win") for i in range(10, 22)]
    text, data = report.build(games, pending=3)
    assert (data["wins"], data["losses"], data["errors"], data["moves"]) == (12, 10, 10, 22 * 8)
    colors = groups(data, "colors")
    assert (colors["Bianco"]["losses"], colors["Bianco"]["score_percent"]) == (10, 0)
    assert colors["Bianco"]["score_evidence"] == "solid" and colors["Bianco"]["worse_score"]
    assert any(item["kind"] == "colors" and "Con il Bianco: 0% dei punti" in item["text"] for item in data["weaknesses"])
    assert not any("Con il Nero" in item["text"] for item in data["weaknesses"])
    assert "non ancora analizzate, escluse: 3" in text and "10 partite" in text


def test_black_errors_use_blacks_point_of_view():
    # +400 dopo una mossa del Nero è un suo errore; -400 sarebbe un regalo del Bianco.
    _, data = report.build([make(1, color="black", evals=drop(1, after=400))], 0)
    assert data["errors"] == 1
    _, data = report.build([make(1, color="black", evals=drop(1, after=-400))], 0)
    assert data["errors"] == 0


def test_moves_in_lost_positions_do_not_dilute_the_error_rate():
    game = make(1, evals=drop(2, after=-900), result="loss")
    _, data = report.build([game], 0)
    # Restano le semimosse 0 e 2: dopo il crollo non era più possibile perdere 10 punti.
    assert (data["moves"], data["playable_moves"], data["errors_per_100_moves"]) == (8, 2, 50.0)


def test_few_games_give_numbers_but_no_weaknesses():
    games = [make(i, evals=drop(0), wrong=[0], result="loss") for i in range(19)]
    text, data = report.build(games, 0)
    assert data["weaknesses"] == [] and "servono almeno 20 partite, qui sono 19" in text
    _, data = report.build([*games, make(19, evals=drop(0), wrong=[0], result="loss")], 0)
    assert data["weaknesses"]


def test_small_groups_are_marked_and_never_become_weaknesses():
    games = [make(i, evals=drop(0), wrong=[0], result="loss") for i in range(7)]
    games += [make(i, color="black", result="win") for i in range(7, 40)]
    _, data = report.build(games, 0)
    white = groups(data, "colors")["Bianco"]
    assert white["score_evidence"] == white["error_evidence"] == "small"
    assert not any(item["kind"] in ("colors", "openings") for item in data["weaknesses"])


def test_no_difference_is_reported_as_such():
    games = [make(i, color=color, result=result) for i, (color, result) in enumerate(
        [(c, r) for c in ("white", "black") for r in ("win", "loss")] * 6
    )]
    text, data = report.build(games, 0)
    assert data["weaknesses"] == [] and "Nessuna differenza supera la soglia" in text


def test_repeated_mistakes_count_games_and_moves():
    games = [make(i, evals=drop(0), wrong=[0]) for i in range(3)] + [make(3), make(4, color="black")]
    _, data = report.build(games, 0)
    (item,) = data["repeated_mistakes"]
    # Con il Bianco la posizione iniziale compare 4 volte; la partita con il Nero non conta.
    assert (item["wrong_in_games"], item["reached_in_games"]) == (3, 4)
    assert item["played"] == {"e4": 3} and item["best"] == "d4"


def test_wasted_advantages_point_to_the_last_good_position():
    wasted = make(1, evals=[0, 0] + [500] * 5 + [0] * 10, result="loss")
    won = make(2, evals=[500] * 17, result="win")
    black = make(3, color="black", evals=[-500] * 9 + [0] * 8, result="draw")
    even = make(4)
    _, data = report.build([wasted, won, black, even], 0)
    advantage = data["advantages"]
    assert (advantage["games_with_advantage"], advantage["not_won"]) == (3, 2)
    assert {item["game_id"]: item["ply"] for item in advantage["examples"]} == {"lichess-g1-w": 6, "lichess-g3-b": 8}


def test_clock_uses_time_before_the_move_and_skips_the_opening(monkeypatch):
    monkeypatch.setattr(report, "phase", lambda board: "middlegame" if board.ply() >= 4 else "opening")
    clocks = [100, 100, 90, 100, 45, 100, 15, 100, 14, 100, 13, 100, 12, 100, 11, 100]
    _, data = report.build([make(1, clocks=clocks, time_control="100+1")], 0)
    counts = {label: item["moves"] for label, item in groups(data, "clock").items()}
    # Tempo prima delle semimosse 4, 6, 8, 10, 12, 14: 90, 45, 15, 14, 13, 12 su 100.
    assert counts == {"oltre metà": 1, "tra 20% e metà": 1, "sotto il 20%": 4}
    # Tempo usato con incremento 1: 46, 31, 2, 2, 2, 2.
    assert {k: v["moves"] for k, v in groups(data, "pace").items()} == {"meno di 5 secondi": 4, "5 secondi o più": 2}


@pytest.mark.parametrize("control", [None, "1/86400", "?"])
def test_games_without_a_clock(control):
    text, data = report.build([make(1, time_control=control, clocks=[None] * 16)], 0)
    assert data["clock"] == data["pace"] == [] and "dati non disponibili" in text


def test_opponent_strength_from_both_sides():
    games = [make(1, white_rating=1700), make(2, color="black", white_rating=1700), make(3)]
    _, data = report.build(games, 0)
    # Rivale è a 1480 se ha il Nero; Anna con il Nero è a 1480.
    assert set(groups(data, "opponents")) == {"più deboli (oltre -100)", "più forti (oltre +100)", "di pari livello"}
