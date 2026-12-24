"""Puzzle ricavati dagli errori dell'utente e ripetizione a distanza di tempo.

Una posizione diventa un puzzle solo se il MultiPV della passata profonda mostra una mossa
nettamente migliore: scegliere la seconda costerebbe già un "errore" (10 punti). Le posizioni
senza speranza sono escluse, perché trovare la mossa meno peggio non insegna molto.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

import chess

from . import view
from .db import ANALYSIS_VERSION, Database, GameRecord
from .scoring import Evaluation

PUZZLE_VERSION = 1
MIN_GAP = 10.0
MIN_WIN = 45.0
DAY = 86_400
RETRY_AFTER = DAY
# Dopo un errore il puzzle torna il giorno dopo; ogni soluzione successiva allunga l'attesa.
INTERVALS = (3 * DAY, 7 * DAY, 21 * DAY, 60 * DAY)

THEMES = {
    "mate": "matto",
    "fork": "forchetta",
    "pin": "inchiodatura",
    "free_piece": "pezzo catturabile",
    "win_material": "guadagno di materiale",
    "defense": "evitare una perdita",
    "keep_advantage": "conservare il vantaggio",
    "opening": "apertura",
    "middlegame": "mediogioco",
    "endgame": "finale",
}
MOTIF_THEMES = {
    "missed_mate": "mate",
    "missed_fork": "fork",
    "missed_pin": "pin",
    "missed_capture": "free_piece",
    "material_missed": "win_material",
    "pawn_missed": "win_material",
    "hanging_piece": "defense",
    "allowed_fork": "defense",
    "allowed_pin": "defense",
    "allowed_mate": "defense",
    "material_lost": "defense",
    "pawn_lost": "defense",
    "wasted_advantage": "keep_advantage",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS puzzles (
  id TEXT NOT NULL, username TEXT NOT NULL, game_id TEXT NOT NULL, ply INTEGER NOT NULL,
  played_at INTEGER NOT NULL, themes TEXT NOT NULL, PRIMARY KEY (id, username, game_id)
);
CREATE TABLE IF NOT EXISTS puzzle_games (game_id TEXT PRIMARY KEY, version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS puzzle_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, puzzle_id TEXT NOT NULL, username TEXT NOT NULL,
  at REAL NOT NULL, move TEXT, correct INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS puzzle_state (
  puzzle_id TEXT NOT NULL, username TEXT NOT NULL, failed INTEGER NOT NULL, streak INTEGER NOT NULL,
  due_at REAL, PRIMARY KEY (puzzle_id, username)
);
"""


@dataclass(frozen=True)
class State:
    failed: bool  # sbagliato almeno una volta
    streak: int  # ripetizioni riuscite dopo l'ultimo errore
    due_at: float | None  # None: non va riproposto


@dataclass(frozen=True)
class Puzzle:
    id: str
    username: str
    game_id: str
    ply: int
    themes: list[str]


def next_state(state: State | None, correct: bool, now: float) -> State:
    if not correct:
        return State(True, 0, now + RETRY_AFTER)
    if state is None or not state.failed:
        return State(False, 0, None)
    if state.due_at is None or now < state.due_at:
        return state  # riprovato subito dopo l'errore: non dimostra di averlo imparato
    due = now + INTERVALS[state.streak] if state.streak < len(INTERVALS) else None
    return State(True, state.streak + 1, due)


def puzzle_id(board: chess.Board) -> str:
    return hashlib.sha256(board.epd().encode()).hexdigest()[:10]


def extract(game: GameRecord) -> list[Puzzle]:
    assert game.analysis
    user = game.user_color == "white"
    positions = view.boards(game)
    found = []
    for moment in game.analysis["moments"]:
        best = Evaluation.from_json(game.analysis["evals"][moment["ply"]]).win(user)
        if not moment["second_best"] or best < MIN_WIN:
            continue  # con una sola mossa legale non c'è nulla da trovare
        if best - Evaluation.from_json(moment["second_best"]).win(user) < MIN_GAP:
            continue
        board = positions[moment["ply"]]
        facts = view.moment_facts(game, moment, board)
        themes = dict.fromkeys(MOTIF_THEMES[motif["code"]] for motif in facts["motifs"])
        themes[moment["phase"]] = None
        found.append(Puzzle(puzzle_id(board), game.username, game.id, moment["ply"], list(themes)))
    return found


class PuzzleBook:
    def __init__(self, db: Database) -> None:
        self.db = db
        with db.transaction() as connection:
            for statement in SCHEMA.split(";"):
                connection.execute(statement)

    def sync(self) -> None:
        """Aggiunge i puzzle delle partite analizzate dall'ultima volta."""
        version = f"{ANALYSIS_VERSION}.{PUZZLE_VERSION}"
        for game in self.db.games_without_puzzles(version):
            puzzles = extract(game)
            with self.db.transaction() as connection:
                connection.execute("DELETE FROM puzzles WHERE game_id = ?", (game.id,))
                connection.executemany(
                    "INSERT OR IGNORE INTO puzzles VALUES (?, ?, ?, ?, ?, ?)",
                    [(p.id, p.username, p.game_id, p.ply, game.played_at, json.dumps(p.themes)) for p in puzzles],
                )
                connection.execute("INSERT OR REPLACE INTO puzzle_games VALUES (?, ?)", (game.id, version))

    @staticmethod
    def _puzzle(row: sqlite3.Row) -> Puzzle:
        return Puzzle(row["id"], row["username"], row["game_id"], row["ply"], json.loads(row["themes"]))

    @staticmethod
    def _state(row: sqlite3.Row | None) -> State | None:
        return State(bool(row["failed"]), row["streak"], row["due_at"]) if row else None

    def players(self) -> list[str]:
        with self.db.transaction() as connection:
            rows = connection.execute("SELECT DISTINCT username FROM games ORDER BY username").fetchall()
        return [row["username"] for row in rows]

    def find(self, puzzle: str) -> Puzzle | None:
        with self.db.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM puzzles WHERE id = ? ORDER BY played_at DESC LIMIT 1", (puzzle,)
            ).fetchone()
        return self._puzzle(row) if row else None

    def choose(self, username: str, theme: str | None, count: int, now: float) -> tuple[list[Puzzle], dict[str, Any]]:
        """Prima le ripetizioni scadute, poi i nuovi, alternando i temi più frequenti negli errori."""
        with self.db.transaction() as connection:
            # La stessa posizione può venire da più partite: vale la più recente.
            rows = connection.execute(
                "SELECT *, MAX(played_at) FROM puzzles WHERE username = ? GROUP BY id ORDER BY played_at DESC, ply",
                (username,),
            ).fetchall()
            states = {
                row["puzzle_id"]: self._state(row)
                for row in connection.execute("SELECT * FROM puzzle_state WHERE username = ?", (username,))
            }
        every = [self._puzzle(row) for row in rows]
        matching = [p for p in every if theme is None or theme in p.themes]
        due = sorted(
            (p for p in matching if (s := states.get(p.id)) and s.due_at is not None and s.due_at <= now),
            key=lambda p: states[p.id].due_at,  # type: ignore[union-attr, arg-type, return-value]
        )
        new = [p for p in matching if p.id not in states]
        waiting = [s.due_at for p in matching if (s := states.get(p.id)) and s.due_at is not None and s.due_at > now]
        chosen = due[:count]
        chosen += _alternate(new, every)[: count - len(chosen)]
        return chosen, {
            "total": len(matching),
            "repeats": min(len(due), count),
            "new_left": len(new),
            "waiting": len(waiting),
            "next_due_at": min(waiting, default=None),
        }

    def record(self, puzzle: Puzzle, move: str | None, correct: bool, now: float | None = None) -> State:
        """`move` è None se l'utente ha chiesto la soluzione: vale come errore."""
        now = time.time() if now is None else now
        with self.db.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM puzzle_state WHERE puzzle_id = ? AND username = ?", (puzzle.id, puzzle.username)
            ).fetchone()
            state = next_state(self._state(row), correct, now)
            connection.execute(
                "INSERT INTO puzzle_attempts (puzzle_id, username, at, move, correct) VALUES (?, ?, ?, ?, ?)",
                (puzzle.id, puzzle.username, now, move, correct),
            )
            connection.execute(
                "INSERT OR REPLACE INTO puzzle_state VALUES (?, ?, ?, ?, ?)",
                (puzzle.id, puzzle.username, state.failed, state.streak, state.due_at),
            )
        return state


def _alternate(new: list[Puzzle], every: list[Puzzle]) -> list[Puzzle]:
    """Un puzzle per tema a turno, partendo dai temi che ricorrono di più negli errori."""
    phases = {"opening", "middlegame", "endgame"}

    def main_theme(puzzle: Puzzle) -> str:
        return next((theme for theme in puzzle.themes if theme not in phases), puzzle.themes[-1])

    frequency = Counter(main_theme(puzzle) for puzzle in every)
    queues: dict[str, list[Puzzle]] = {theme: [] for theme, _ in frequency.most_common()}
    for puzzle in new:
        queues[main_theme(puzzle)].append(puzzle)
    ordered = []
    while any(queues.values()):
        ordered += [queue.pop(0) for queue in queues.values() if queue]
    return ordered


def labels(themes: list[str]) -> str:
    return ", ".join(THEMES[theme] for theme in themes)


def question(puzzle: Puzzle, game: GameRecord) -> dict[str, Any]:
    """Il puzzle senza la soluzione: questi dati arrivano anche alla scacchiera."""
    board = view.boards(game)[puzzle.ply]
    return {
        "puzzle_id": puzzle.id,
        "fen": board.fen(),
        "turn": "white" if board.turn else "black",
        "check": board.is_check(),
        "dests": view.legal_dests(board),
        "themes": puzzle.themes,
        "opponent": game.opponent,
        "date": view.game_summary(game)["date"],
    }


def facts_of(puzzle: Puzzle, game: GameRecord) -> dict[str, Any]:
    assert game.analysis
    moment = next(m for m in game.analysis["moments"] if m["ply"] == puzzle.ply)
    facts = view.moment_facts(game, moment, view.boards(game)[puzzle.ply])
    user = game.user_color == "white"
    second = Evaluation.from_json(moment["second_best"])
    return {**facts, "second_best_win": round(second.win(user), 1)}


def chosen_text(items: list[dict[str, Any]], info: dict[str, Any], username: str, theme: str | None) -> str:
    about = f" sul tema {THEMES[theme]}" if theme else ""
    if not items:
        if info["waiting"]:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(info["next_due_at"]))
            return f"Nessun puzzle{about} da fare adesso. Prossima ripetizione: {when}. In attesa: {info['waiting']}."
        if info["total"]:
            return f"Puzzle{about} finiti: ne esistevano {info['total']}. Ne nascono di nuovi importando altre partite."
        return (
            f"Nessun puzzle{about} dalle partite di {username}. Serve un errore in una posizione con una sola mossa "
            "nettamente migliore."
        )
    lines = [
        f"{len(items)} puzzle{about} dagli errori di {username}, di cui {info['repeats']} da ripetere. "
        f"Disponibili in tutto: {info['total']}.",
        *(
            f"{n}. puzzle_id {item['puzzle_id']}: muove il {view.COLORS[item['turn']]}. FEN: {item['fen']}. "
            f"Temi: {labels(item['themes'])}. Da una partita contro {item['opponent']} del {item['date']}"
            for n, item in enumerate(items, 1)
        ),
        "",
        "La soluzione è nascosta di proposito: non proporre mosse né chiamare analyze_position su queste posizioni "
        "finché l'utente non ha risposto. Come indizio puoi usare solo i temi, e solo se li chiede. "
        "Se risponde in chat invece che sulla scacchiera, verifica la mossa con answer_puzzle.",
    ]
    return "\n".join(lines)


def next_text(state: State) -> str:
    if state.due_at is None:
        return "Non verrà riproposto."
    return f"Verrà riproposto dal {time.strftime('%Y-%m-%d', time.localtime(state.due_at))}."


def solved_text(puzzle: Puzzle, facts: dict[str, Any], state: State, heading: str) -> str:
    return "\n".join(
        [
            heading,
            f"Soluzione: {facts['best']}. Variante: {facts['best_line']}",
            f"Valutazione: {facts['eval_before']} (vista dal Bianco). Probabilità di vittoria: {facts['win_before']}% con "
            f"la mossa giusta, {facts['second_best_win']}% con la seconda migliore.",
            f"In partita l'utente aveva giocato {facts['played']}, scendendo a {facts['win_after']}%. "
            f"Seguito: {facts['punishing_line'] or 'nessuno'}",
            f"Temi: {labels(puzzle.themes)}. Partita {puzzle.game_id}, ply {puzzle.ply}, profondità {facts['depth']}.",
            next_text(state),
            "",
            view.RULE,
        ]
    )
