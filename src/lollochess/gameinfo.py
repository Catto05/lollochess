"""Informazioni sulla partita che non richiedono il motore: apertura e fase."""

from __future__ import annotations

import json
from collections.abc import Iterable
from functools import cache
from pathlib import Path

import chess


@cache
def _names() -> dict[str, list[str]]:
    return json.loads(Path(__file__).with_name("openings.json").read_text(encoding="utf-8"))


def opening(moves: Iterable[chess.Move]) -> tuple[str | None, str | None]:
    """Ultima posizione con un nome raggiunta dalla partita: (ECO, nome inglese)."""
    board = chess.Board()
    found: tuple[str | None, str | None] = (None, None)
    for move in moves:
        board.push(move)
        if entry := _names().get(board.epd()):
            found = (entry[0], entry[1])
    return found


def phase(board: chess.Board) -> str:
    """Criterio di Lichess senza la misura di mescolamento dei pezzi.

    Finale: al massimo 6 pezzi oltre a re e pedoni. Mediogioco: al massimo 10,
    oppure una prima traversa con meno di 4 pezzi propri. Altrimenti apertura.
    """
    pieces = chess.popcount(board.occupied & ~board.kings & ~board.pawns)
    if pieces <= 6:
        return "endgame"
    sparse = (
        chess.popcount(board.occupied_co[chess.WHITE] & chess.BB_RANK_1) < 4
        or chess.popcount(board.occupied_co[chess.BLACK] & chess.BB_RANK_8) < 4
    )
    return "middlegame" if pieces <= 10 or sparse else "opening"
