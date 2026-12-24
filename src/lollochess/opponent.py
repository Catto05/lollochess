"""Chi gioca contro l'utente. Per aggiungere un avversario basta una classe con `name` e `choose`."""

from __future__ import annotations

import logging
import math
import os
import pickle
import random
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Protocol

import chess
import chess.engine
import httpx2

from . import maia
from .engine import EngineError, PositionEngine, download
from .scoring import Evaluation

log = logging.getLogger("lollochess")


class Opponent(Protocol):
    name: str

    def choose(self, board: chess.Board, elo: int) -> chess.Move:
        """La mossa per chi deve muovere. `elo` è il livello di entrambi, sulla scala Lichess blitz."""


class MaiaOpponent:
    """Pesca la mossa tra quelle umane con la probabilità prevista: non gioca sempre la più comune."""

    name = maia.NAME

    def __init__(self, path: Path, rng: random.Random | None = None) -> None:
        self.model = maia.Maia(path)
        self.rng = rng or random.Random()

    def choose(self, board: chess.Board, elo: int) -> chess.Move:
        policy = self.model.policy(board, elo, elo)
        return self.rng.choices(list(policy), weights=list(policy.values()))[0]


class StockfishOpponent:
    """Riserva. Da 1320 usa la forza limitata di Stockfish, che più in basso non scende: lì pesca tra le
    mosse, con quelle peggiori via via più probabili. La corrispondenza col livello non è tarata."""

    name = "Stockfish a forza limitata"
    LOWEST, HIGHEST = 1320, 3190

    def __init__(self, engine: PositionEngine, rng: random.Random | None = None) -> None:
        self.engine = engine
        self.rng = rng or random.Random()

    def choose(self, board: chess.Board, elo: int) -> chess.Move:
        if elo >= self.LOWEST:
            options = {"UCI_LimitStrength": True, "UCI_Elo": min(elo, self.HIGHEST)}
            result = self.engine.use(lambda e: e.play(board, chess.engine.Limit(time=0.2), options=options))
            if result.move is None:
                raise EngineError("Stockfish non ha scelto una mossa.")
            return result.move
        limit = chess.engine.Limit(depth=6)
        infos = self.engine.use(lambda e: e.analyse(board, limit, multipv=board.legal_moves.count()))
        found = [(info["pv"][0], Evaluation.from_engine(info["score"]).win(board.turn)) for info in infos]
        best = max(win for _, win in found)
        tolerance = 3 + (self.LOWEST - elo) / 80  # punti di probabilità di vittoria
        weights = [math.exp((win - best) / tolerance) for _, win in found]
        return self.rng.choices([move for move, _ in found], weights=weights)[0]


class Opponents:
    """Prepara Maia-3 al primo uso e passa a Stockfish se non è disponibile."""

    def __init__(self, folder: Path, client: httpx2.Client, engine: PositionEngine) -> None:
        self.path = maia.weights_path(folder)
        self.client, self.engine = client, engine
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.loaded: MaiaOpponent | None = None
        self.problem: str | None = None

    def prepare(self, seconds: float) -> bool:
        """Scarica e carica Maia. Falso se dopo `seconds` sta ancora lavorando."""
        with self.lock:
            if self.loaded:
                return True
            if self.thread is None or not self.thread.is_alive():
                self.problem = None
                self.thread = threading.Thread(target=self._load, daemon=True)
                self.thread.start()
            thread = self.thread
        thread.join(seconds)
        return not thread.is_alive()

    def get(self, kind: str) -> Opponent:
        if kind == "maia" and self.prepare(30) and self.loaded:
            return self.loaded
        return StockfishOpponent(self.engine)

    def _load(self) -> None:
        try:
            if not self.path.is_file():
                if os.environ.get("LOLLOCHESS_MAIA"):
                    raise EngineError("Il percorso in LOLLOCHESS_MAIA non esiste.")
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=self.path.parent) as temporary:
                    file = Path(temporary) / self.path.name
                    download(self.client, maia.WEIGHTS_URL, file, maia.WEIGHTS_SHA256, "Maia-3")
                    os.replace(file, self.path)
            self.loaded = MaiaOpponent(self.path)
        except httpx2.HTTPError as exc:
            self.problem = f"download di Maia-3 non riuscito ({type(exc).__name__})"
        except (EngineError, OSError, KeyError, ValueError, zipfile.BadZipFile, pickle.UnpicklingError) as exc:
            self.problem = f"Maia-3 non si carica ({exc})"
        if self.problem:
            log.warning("%s", self.problem)
