"""Analisi di una partita in due passate e analisi di una posizione singola."""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Sequence
from typing import Any

import chess
import chess.engine

from .db import GameRecord
from .gameinfo import phase
from .scoring import Evaluation, classify, win_loss
from .sources import Interrupted

FAST_DEPTH = 12
DEEP_DEPTH = 18
# Sotto la soglia di imprecisione (5): la passata veloce può sottostimare un errore.
DEEP_CANDIDATE_LOSS = 3.0
LINE_PLIES = 8


def san_line(board: chess.Board, moves: Sequence[chess.Move], limit: int = LINE_PLIES) -> str:
    return board.variation_san(moves[:limit]) if moves else ""


def _evaluate(
    engine: chess.engine.SimpleEngine, board: chess.Board, depth: int, game: object
) -> tuple[Evaluation, list[chess.Move]]:
    if finished := Evaluation.from_finished(board):
        return finished, []
    info = engine.analyse(board, chess.engine.Limit(depth=depth), game=game)
    return Evaluation.from_engine(info["score"]), info.get("pv", [])


def analyse_game(engine: chess.engine.SimpleEngine, game: GameRecord, stop: threading.Event) -> dict[str, Any]:
    user = game.user_color == "white"
    moves = [chess.Move.from_uci(uci) for uci in game.moves]

    def check() -> None:
        if stop.is_set():
            raise Interrupted

    # Prima passata: tutte le posizioni, compresa quella finale.
    board = chess.Board()
    evals: list[Evaluation] = []
    best: list[chess.Move | None] = []
    for index in range(len(moves) + 1):
        check()
        evaluation, line = _evaluate(engine, board, FAST_DEPTH, game.id)
        evals.append(evaluation)
        best.append(line[0] if line else None)
        if index < len(moves):
            board.push(moves[index])
    judgements = [classify(win_loss(evals[i], evals[i + 1], i % 2 == 0)) for i in range(len(moves))]
    depths = [FAST_DEPTH] * len(evals)

    # Seconda passata: solo le mosse dell'utente che sembrano costare qualcosa.
    moments: list[dict[str, Any]] = []
    board = chess.Board()
    for ply, move in enumerate(moves):
        if board.turn == user and win_loss(evals[ply], evals[ply + 1], user) >= DEEP_CANDIDATE_LOSS:
            check()
            infos = engine.analyse(board, chess.engine.Limit(depth=DEEP_DEPTH), multipv=2, game=game.id)
            before, best_line = Evaluation.from_engine(infos[0]["score"]), infos[0].get("pv", [])
            following = board.copy()
            following.push(move)
            check()
            after, refutation = _evaluate(engine, following, DEEP_DEPTH, game.id)
            is_best = bool(best_line) and best_line[0] == move
            loss = 0.0 if is_best else win_loss(before, after, user)
            # L'utente muove a semimosse alterne: queste due posizioni non toccano altri suoi errori.
            evals[ply], evals[ply + 1] = before, after
            depths[ply] = depths[ply + 1] = DEEP_DEPTH
            best[ply] = best_line[0] if best_line else None
            best[ply + 1] = refutation[0] if refutation else None
            judgements[ply] = classify(loss)
            if judgements[ply]:
                second = Evaluation.from_engine(infos[1]["score"]) if len(infos) > 1 else None
                moments.append(
                    {
                        "ply": ply,
                        "judgement": judgements[ply],
                        "loss": round(loss, 1),
                        "phase": phase(board),
                        "clock": game.clocks[ply] if ply < len(game.clocks) else None,
                        "best_line": [m.uci() for m in best_line[:LINE_PLIES]],
                        "refutation": [m.uci() for m in refutation[:LINE_PLIES]],
                        "second_best": second.to_json() if second else None,
                    }
                )
        board.push(move)
    return {
        "engine": engine.id.get("name", "Stockfish"),
        "fast_depth": FAST_DEPTH,
        "deep_depth": DEEP_DEPTH,
        "evals": [e.to_json() for e in evals],
        "depths": depths,
        "best": [m.uci() if m else None for m in best],
        "judgements": judgements,
        "moments": moments,
        "counts": {
            "user": dict(Counter(j for i, j in enumerate(judgements) if j and (i % 2 == 0) == user)),
            "opponent": dict(Counter(j for i, j in enumerate(judgements) if j and (i % 2 == 0) != user)),
        },
    }


def analyse_position(
    engine: chess.engine.SimpleEngine, board: chess.Board, *, depth: int, seconds: float, lines: int
) -> dict[str, Any]:
    if finished := Evaluation.from_finished(board):
        return {"evaluation": finished, "depth": None, "lines": []}
    infos = engine.analyse(board, chess.engine.Limit(depth=depth, time=seconds), multipv=lines)
    found = [
        {"evaluation": Evaluation.from_engine(info["score"]), "moves": info["pv"]} for info in infos if info.get("pv")
    ]
    return {"evaluation": found[0]["evaluation"], "depth": min(i.get("depth", 0) for i in infos), "lines": found}
