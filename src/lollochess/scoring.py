"""Valutazioni, probabilità di vittoria e classificazione degli errori.

Le valutazioni sono sempre dal punto di vista del Bianco. Chi confronta due posizioni
passa il colore di chi ha mosso, così il segno si inverte in un solo punto.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import chess
import chess.engine

# Punti percentuali di probabilità di vittoria persi. Sono le soglie di Lichess
# (0,1 / 0,2 / 0,3 sulla scala da -1 a 1), riportate sulla scala da 0 a 100.
THRESHOLDS = ((15.0, "blunder"), (10.0, "mistake"), (5.0, "inaccuracy"))


@dataclass(frozen=True)
class Evaluation:
    """cp oppure mate. mate=0 vuol dire matto già sulla scacchiera, vinto da `winner`."""

    cp: int | None = None
    mate: int | None = None
    winner: chess.Color | None = None

    @classmethod
    def from_engine(cls, score: chess.engine.PovScore) -> Evaluation:
        white = score.white()
        mate = white.mate()
        return cls(mate=mate) if mate is not None else cls(cp=white.score())

    @classmethod
    def from_finished(cls, board: chess.Board) -> Evaluation | None:
        """Valutazione esatta se la partita è finita sulla scacchiera, altrimenti None."""
        if board.is_checkmate():
            return cls(mate=0, winner=not board.turn)
        if board.is_stalemate() or board.is_insufficient_material():
            return cls(cp=0)
        return None

    @property
    def win_white(self) -> float:
        """Probabilità di vittoria stimata per il Bianco, da 0 a 100 (formula di Lichess)."""
        if self.mate is not None:
            white_mates = self.winner if self.mate == 0 else self.mate > 0
            return 100.0 if white_mates else 0.0
        cp = max(-1000, min(1000, self.cp or 0))
        return 100.0 / (1.0 + math.exp(-0.00368208 * cp))

    def win(self, color: chess.Color) -> float:
        return self.win_white if color == chess.WHITE else 100.0 - self.win_white

    def mates_for(self, color: chess.Color) -> bool:
        return self.mate is not None and self.win(color) == 100.0

    @property
    def text(self) -> str:
        """Dal punto di vista del Bianco: +1.20, -0.35, #3, #-2."""
        if self.mate == 0:
            return "matto (vince il Bianco)" if self.winner else "matto (vince il Nero)"
        if self.mate is not None:
            return f"#{self.mate}"
        return f"{(self.cp or 0) / 100:+.2f}"

    def to_json(self) -> dict:
        return {"cp": self.cp, "mate": self.mate, "winner": self.winner}

    @classmethod
    def from_json(cls, data: dict) -> Evaluation:
        return cls(data["cp"], data["mate"], data["winner"])


def win_loss(before: Evaluation, after: Evaluation, mover: chess.Color) -> float:
    """Punti di probabilità di vittoria persi da chi ha mosso, mai negativi."""
    return max(0.0, before.win(mover) - after.win(mover))


def classify(loss: float) -> str | None:
    return next((name for limit, name in THRESHOLDS if loss >= limit), None)
