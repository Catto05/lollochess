import chess
import pytest

from lollochess.puzzles import DAY, PuzzleBook, State, extract, next_state, puzzle_id
from lollochess.scoring import Evaluation

from .test_report import drop, make


def puzzle_game(number, *, best=0, second=-400, ply=0, **changes):
    game = make(number, evals=drop(ply, before=best), wrong=[ply], **changes)
    if ply % 2:
        game.analysis["moments"][0]["best_line"] = ["a7a6"]
    game.analysis["moments"][0]["second_best"] = Evaluation(cp=second).to_json() if second is not None else None
    return game


def store(db, *games):
    job, _ = db.create_job("lichess", "anna", len(games))
    db.add_games(job.id, list(games), {})
    for game in games:
        db.save_analysis(game.id, game.analysis)
    book = PuzzleBook(db)
    book.sync()
    return book


def choose(book, now=0.0, theme=None, count=10):
    return book.choose("anna", theme, count, now)


@pytest.mark.parametrize(
    ("best", "second", "color", "ply", "kept"),
    [
        (0, -400, "white", 0, True),
        (0, -50, "white", 0, False),  # la seconda mossa è quasi buona quanto la prima
        (0, None, "white", 0, False),  # una sola mossa legale
        (-500, -900, "white", 0, False),  # posizione già persa
        (0, 400, "black", 1, True),
        (0, -400, "black", 1, False),  # per il Nero la seconda mossa sarebbe migliore
        (500, 900, "black", 1, False),
    ],
)
def test_only_clearly_best_moves_become_puzzles(best, second, color, ply, kept):
    assert bool(extract(puzzle_game(1, best=best, second=second, color=color, ply=ply))) == kept


def test_same_position_is_one_puzzle(db):
    book = store(db, puzzle_game(1), puzzle_game(2), puzzle_game(3, ply=2))
    chosen, info = choose(book)
    assert info["total"] == len(chosen) == 2
    assert {p.game_id for p in chosen} == {"lichess-g2-w", "lichess-g3-w"}


def test_identity_ignores_move_numbers():
    board = chess.Board()
    later = chess.Board(board.fen().replace("0 1", "4 9"))
    assert puzzle_id(board) == puzzle_id(later)


def test_schedule():
    failed = next_state(None, False, 0)
    assert failed == State(True, 0, DAY)
    assert next_state(failed, True, 60) == failed  # giusto subito dopo l'errore: torna comunque domani
    state, now, waits = failed, DAY, []
    while state.due_at is not None:
        now = state.due_at
        state = next_state(state, True, now)
        waits.append(state.due_at and (state.due_at - now) / DAY)
    assert waits == [3, 7, 21, 60, None]
    assert next_state(State(True, 3, 5 * DAY), False, 5 * DAY) == State(True, 0, 6 * DAY)
    assert next_state(None, True, 0) == State(False, 0, None)


def test_failed_puzzles_come_back_first_when_due(db):
    book = store(db, puzzle_game(1), puzzle_game(2, ply=2), puzzle_game(3, ply=4))
    first, second, third = choose(book)[0]
    book.record(second, "a2a3", False, now=0)
    book.record(third, "a2a3", True, now=0)
    chosen, info = choose(book, now=DAY / 2)
    assert [p.id for p in chosen] == [first.id] and info["waiting"] == 1 and info["next_due_at"] == DAY
    chosen, info = choose(book, now=DAY)
    assert [p.id for p in chosen] == [second.id, first.id] and info["repeats"] == 1
    book.record(second, "a2a3", True, now=DAY)
    assert choose(book, now=2 * DAY)[1]["next_due_at"] == 4 * DAY


def test_theme_filter_and_count(db):
    book = store(db, puzzle_game(1), puzzle_game(2, ply=2))
    assert len(choose(book, theme="opening", count=1)[0]) == 1
    assert choose(book, theme="endgame")[1]["total"] == 0


def test_new_games_are_added_later_and_attempts_survive(db):
    book = store(db, puzzle_game(1))
    solved = choose(book)[0][0]
    book.record(solved, "a2a3", True, now=0)
    book = store(db, puzzle_game(1), puzzle_game(2, ply=2))
    assert [p.game_id for p in choose(book)[0]] == ["lichess-g2-w"]
