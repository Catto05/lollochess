import os
import threading
from functools import cache
from pathlib import Path

from lollochess import engine
from lollochess.analysis import analyse_game
from lollochess.sources import chesscom_game, lichess_game

STOCKFISH = os.environ.get("LOLLOCHESS_STOCKFISH")

# Il Nero (Anna) lascia la donna in presa in f6 e poi prende matto.
BLUNDER = (
    "1. e4 { [%clk 0:03:00] } e5 { [%clk 0:02:59.5] } 2. Nf3 { [%clk 0:02:58] } Qf6 { [%clk 0:02:50] } "
    "3. Nc3 { [%clk 0:02:57] } a6 { [%clk 0:02:45] } 4. Nd5 { [%clk 0:02:55] } b5 { [%clk 0:02:40] } "
    "5. Nxf6+ { [%clk 0:02:50] } Nxf6 { [%clk 0:02:30] } 1-0"
)
# Il Bianco regala un cavallo in e5 e il Nero (Anna) non lo riprende.
MISSED = "1. e4 e5 2. Nf3 Nc6 3. Nxe5 d6 4. Nxc6 bxc6 5. d3 Nf6 6. Be2 Be7 1-0"
LONG = "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6 8. c3 O-O 1/2-1/2"


def lichess(id="abcd1234", moves=BLUNDER, white="Bruno", black="Anna", winner="white", tags="", **changes):
    data = {
        "id": id,
        "rated": True,
        "variant": "standard",
        "speed": "blitz",
        "status": "resign",
        "createdAt": 1796156195394,
        "lastMoveAt": 1796156580174,
        "players": {
            "white": {"user": {"name": white, "id": white.lower()}, "rating": 1500},
            "black": {"user": {"name": black, "id": black.lower()}, "rating": 1480},
        },
        "clock": {"initial": 180, "increment": 0, "totalTime": 180},
        "pgn": f"{tags}\n\n{moves}",
        **changes,
    }
    if winner:
        data["winner"] = winner
    return data


def chesscom(number=1, moves=BLUNDER, white="win", black="resigned", end=1796156580, tags="", **changes):
    return {
        "url": f"https://www.chess.com/game/live/{number}",
        "pgn": f"{tags}\n\n{moves}",
        "time_control": "180",
        "end_time": end,
        "rated": True,
        "time_class": "blitz",
        "rules": "chess",
        "white": {"username": "Bruno", "rating": 900, "result": white},
        "black": {"username": "Anna", "rating": 880, "result": black},
        **changes,
    }


@cache
def analysed_blunder_game():
    return analysed(lichess())


@cache
def analysed_missed_game():
    return analysed(lichess(id="missed01", moves=MISSED))


def analysed(data):
    game = lichess_game(data, "anna")
    process = engine.start(Path(STOCKFISH), background=False)
    try:
        return game, analyse_game(process, game, threading.Event())
    finally:
        process.close()


__all__ = ["BLUNDER", "LONG", "STOCKFISH", "analysed_blunder_game", "analysed_missed_game", "chesscom", "chesscom_game", "lichess", "lichess_game"]
