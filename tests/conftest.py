import os
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters

from lollochess.app import create_server
from lollochess.db import Database

from .helpers import STOCKFISH, analysed_blunder_game, analysed_missed_game

ROOT = Path(__file__).parents[1]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "lollochess.db")


@pytest.fixture
def server(request, tmp_path):
    """Parametri per avviare il server vero, su stdio, con dati in una cartella temporanea.
    Con l'avversario `scripted` il server gira invece in questo processo, dove si può sostituire."""
    if "scripted" in request.fixturenames:
        return create_server(tmp_path)
    return StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "src" / "server.py")],
        env={**os.environ, "LOLLOCHESS_HOME": str(tmp_path), "LOLLOCHESS_WORKERS": "2"},
    )


@pytest.fixture
def seeded(db):
    """Un database con una partita vera già analizzata da Stockfish."""
    if not STOCKFISH:
        pytest.skip("LOLLOCHESS_STOCKFISH non impostato")
    game, analysis = analysed_blunder_game()
    job, _ = db.create_job("lichess", "anna", 1)
    db.add_games(job.id, [game], {})
    db.save_analysis(game.id, analysis)
    with db.transaction() as connection:
        connection.execute("UPDATE jobs SET status = 'done', phase = 'done'")
    return game


@pytest.fixture
def seeded_puzzle(db, seeded):
    """Aggiunge una partita da cui nasce un puzzle: tocca al Nero, l'unica mossa buona è Nxe5."""
    game, analysis = analysed_missed_game()
    job, _ = db.create_job("lichess", "anna", 1)
    db.add_games(job.id, [game], {})
    db.save_analysis(game.id, analysis)
    return game


@pytest.fixture
def scripted(monkeypatch):
    """Un avversario con mosse prestabilite al posto di Maia: verifica anche che sia sostituibile."""

    class Scripted:
        name = "Copione"
        moves: list[str] = []

        def choose(self, board, elo):
            return board.parse_san(self.moves.pop(0))

    opponent = Scripted()
    opponent.moves = []

    def prepare(self, seconds):
        self.loaded = opponent
        return True

    monkeypatch.setattr("lollochess.opponent.Opponents.prepare", prepare)
    return opponent
