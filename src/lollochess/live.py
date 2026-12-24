"""Partita contro l'avversario. Lo stato vive solo nel database: scacchiere e chat ne mostrano copie."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import chess

from . import motifs, view
from .analysis import san_line
from .db import ANALYSIS_VERSION, Database, GameRecord
from .gameinfo import opening
from .scoring import Evaluation, classify, win_loss

SCHEMA = """
CREATE TABLE IF NOT EXISTS live_games (
  id TEXT PRIMARY KEY, username TEXT NOT NULL, user_color TEXT NOT NULL, opponent TEXT NOT NULL,
  opponent_name TEXT NOT NULL, elo INTEGER NOT NULL, level TEXT NOT NULL, moves TEXT NOT NULL DEFAULT '',
  ply INTEGER NOT NULL DEFAULT 0, note TEXT, result TEXT, termination TEXT, analysis TEXT, analysis_version INTEGER,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
)
"""
ENDINGS = {
    chess.Termination.CHECKMATE: "scacco matto",
    chess.Termination.STALEMATE: "stallo",
    chess.Termination.INSUFFICIENT_MATERIAL: "materiale insufficiente",
    chess.Termination.SEVENTYFIVE_MOVES: "regola delle 50 mosse",
    chess.Termination.FIVEFOLD_REPETITION: "ripetizione",
}


@dataclass
class LiveGame:
    id: str
    username: str
    user_color: str
    opponent: str  # "maia" o "stockfish"
    opponent_name: str
    elo: int
    level: str
    moves: list[str] = field(default_factory=list)
    note: str | None = None  # che cosa è successo nell'ultimo turno, per Claude
    result: str | None = None
    termination: str | None = None
    analysis: dict[str, Any] | None = None
    created_at: float = 0

    @property
    def ply(self) -> int:
        return len(self.moves)

    @property
    def user(self) -> chess.Color:
        return self.user_color == "white"

    def board(self) -> chess.Board:
        board = chess.Board()
        for uci in self.moves:
            board.push_uci(uci)
        return board

    def finish(self, board: chess.Board) -> None:
        """Come sui siti, triplice ripetizione e 50 mosse danno patta senza doverla chiedere."""
        if outcome := board.outcome():
            self.termination = ENDINGS[outcome.termination]
            self.result = "draw" if outcome.winner is None else "win" if outcome.winner == self.user else "loss"
        elif board.is_repetition(3) or board.is_fifty_moves():
            self.result = "draw"
            self.termination = "ripetizione" if board.is_repetition(3) else "regola delle 50 mosse"

    def record(self) -> GameRecord:
        """La stessa forma delle partite importate, per rivederla. Non entra nel report né nei puzzle."""
        code, name = opening([chess.Move.from_uci(uci) for uci in self.moves])
        you, other = self.username, f"{self.opponent_name} ({self.level})"
        return GameRecord(
            id=self.id, platform="lollochess", username=you,
            white=you if self.user else other, black=other if self.user else you,
            white_rating=None, black_rating=None, user_color=self.user_color, result=self.result or "draw",
            termination=self.termination, rated=False, time_class="senza orologio", time_control=None,
            played_at=int(self.created_at), url=None, eco=code, opening=name, moves=self.moves, clocks=[],
            analysis=self.analysis,
        )  # fmt: skip


class LiveGames:
    def __init__(self, db: Database) -> None:
        self.db = db
        with db.transaction() as connection:
            connection.execute(SCHEMA)

    def create(self, game: LiveGame) -> None:
        game.created_at = time.time()
        with self.db.transaction() as db:
            db.execute(
                "INSERT INTO live_games (id, username, user_color, opponent, opponent_name, elo, level, moves, ply, note,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (game.id, game.username, game.user_color, game.opponent, game.opponent_name, game.elo, game.level)
                + (" ".join(game.moves), game.ply, game.note, game.created_at, game.created_at),
            )

    def find(self, game_id: str) -> LiveGame | None:
        """`last` è quella toccata per ultima."""
        query, values = "SELECT * FROM live_games WHERE id = ?", (game_id,)
        if game_id == "last":
            query, values = "SELECT * FROM live_games ORDER BY updated_at DESC, rowid DESC LIMIT 1", ()
        with self.db.transaction() as db:
            row = db.execute(query, values).fetchone()
        return self._game(row) if row else None

    @staticmethod
    def _game(row: sqlite3.Row) -> LiveGame:
        data = dict(row)
        current = data.pop("analysis_version") == ANALYSIS_VERSION
        data["analysis"] = json.loads(data["analysis"]) if data["analysis"] and current else None
        data["moves"] = data["moves"].split()
        del data["ply"], data["updated_at"]
        return LiveGame(**data)

    def save(self, game: LiveGame, expected_ply: int) -> bool:
        """Salva solo se nel frattempo nessun altro ha mosso: due clic o due scacchiere non raddoppiano la mossa."""
        with self.db.transaction() as db:
            changed = db.execute(
                "UPDATE live_games SET moves = ?, ply = ?, note = ?, result = ?, termination = ?, opponent = ?,"
                " opponent_name = ?, updated_at = ? WHERE id = ? AND ply = ? AND result IS NULL",
                (" ".join(game.moves), game.ply, game.note, game.result, game.termination, game.opponent)
                + (game.opponent_name, time.time(), game.id, expected_ply),
            )
        return changed.rowcount == 1

    def save_analysis(self, game_id: str, analysis: dict[str, Any]) -> None:
        with self.db.transaction() as db:
            db.execute(
                "UPDATE live_games SET analysis = ?, analysis_version = ? WHERE id = ?",
                (json.dumps(analysis, separators=(",", ":")), ANALYSIS_VERSION, game_id),
            )


def new_id() -> str:
    return f"live-{uuid.uuid4().hex[:8]}"


def move_note(
    before: chess.Board, move: chess.Move, was: dict[str, Any] | None, now: dict[str, Any] | None
) -> str:
    """Che cosa dice il motore della mossa appena giocata dall'utente."""
    label = view.move_label(before.ply(), before.san(move))
    head = f"Mossa dell'utente: {label}. FEN prima: {before.fen()}"
    if was is None or now is None or not was["lines"]:
        return f"{head}\nValutazione non disponibile: Stockfish non ha risposto. Non giudicare la mossa."
    best_line = was["lines"][0]["moves"]
    refutation = now["lines"][0]["moves"] if now["lines"] else []
    best: Evaluation = was["evaluation"]
    result: Evaluation = best if best_line[0] == move and now["lines"] else now["evaluation"]
    loss = win_loss(best, result, before.turn)
    judgement = classify(loss)
    after = before.copy()
    after.push(move)
    lines = [
        head,
        f"Migliore: {before.san(best_line[0])}. Variante migliore: {san_line(before, best_line)}",
        f"Valutazione: da {best.text} a {result.text} (vista dal Bianco). Probabilità di vittoria dell'utente: "
        f"da {best.win(before.turn):.1f}% a {result.win(before.turn):.1f}%. "
        f"Giudizio: {view.JUDGEMENTS[judgement] if judgement else 'nessun errore rilevante'}.",
    ]
    if judgement:
        found = motifs.detect(before, move, best_line, refutation, best, result)
        if refutation:
            lines.append(f"Seguito migliore per l'avversario: {san_line(after, refutation)}")
        lines.append("Motivi tattici: " + ("; ".join(f"{m['label']}: {m['detail']}" for m in found) or "nessuno riconosciuto"))
    return "\n".join(lines)


def _result_text(game: LiveGame) -> str:
    who = {"win": "ha vinto l'utente", "loss": f"ha vinto {game.opponent_name}", "draw": "patta"}[game.result or "draw"]
    return f"Partita finita: {who} ({game.termination})."


def state(game: LiveGame, lead: str = "") -> tuple[str, dict[str, Any]]:
    board, replay, sans = game.board(), chess.Board(), []
    for uci in game.moves:
        move = chess.Move.from_uci(uci)
        sans.append(replay.san(move))
        replay.push(move)
    turn = "white" if board.turn else "black"
    if game.result:
        status = f"{_result_text(game)} Per rivederla con gli errori usa review_game con game_id {game.id}."
    else:
        status = f"Tocca all'utente, con il {view.COLORS[turn]}. Per la prossima mossa usa expected_ply {game.ply}."
    text = [
        *([lead] if lead else []),
        f"Partita {game.id} contro {game.opponent_name}, livello {game.level}. "
        f"L'utente ha il {view.COLORS[game.user_color]}.",
        *([game.note] if game.note else []),
        f"Mosse: {chess.Board().variation_san(replay.move_stack) if replay.move_stack else 'nessuna'}",
        f"FEN: {board.fen()}",
        view.text_board(board),
        status,
    ]
    if not game.result:
        text.append(
            "Le mosse dell'avversario le sceglie il server: non sceglierne tu e non giocare al posto dell'utente. "
            "Non suggerire che cosa fare adesso se non lo chiede; se lo chiede, usa analyze_position."
        )
    text.append(view.RULE)
    summary = "\n".join(text)
    return summary, {
        "view": "live",
        "game_id": game.id,
        "user_color": game.user_color,
        "opponent": game.opponent_name,
        "level": game.level,
        "fen": board.fen(),
        "turn": turn,
        "check": board.is_check(),
        "dests": {} if game.result else view.legal_dests(board),
        "uci": game.moves[-1] if game.moves else None,
        "moves": sans,
        "ply": game.ply,
        "result": game.result,
        "termination": game.termination,
        "summary": summary,
    }
