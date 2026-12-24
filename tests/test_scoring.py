import chess
import chess.engine
import pytest

from lollochess.scoring import Evaluation, classify, win_loss

W, B = chess.WHITE, chess.BLACK


def cp(value):
    return Evaluation(cp=value)


def test_win_probability_is_symmetric_and_bounded():
    assert cp(0).win_white == 50
    assert cp(100).win_white == pytest.approx(59.1, abs=0.1)
    assert cp(250).win(W) + cp(250).win(B) == 100
    assert cp(5000).win_white == cp(1000).win_white < 100


def test_engine_scores_are_converted_to_white_point_of_view():
    pov = chess.engine.PovScore(chess.engine.Cp(150), B)
    assert Evaluation.from_engine(pov).cp == -150
    mate = Evaluation.from_engine(chess.engine.PovScore(chess.engine.Mate(3), B))
    assert (mate.mate, mate.win(B), mate.text) == (-3, 100, "#-3")
    assert Evaluation.from_engine(chess.engine.PovScore(chess.engine.Mate(-2), W)).win(W) == 0


@pytest.mark.parametrize(
    ("before", "after", "mover", "expected"),
    [
        (cp(0), cp(-300), W, "blunder"),
        (cp(0), cp(-300), B, None),  # per il Nero è un miglioramento
        (cp(0), cp(300), B, "blunder"),
        (cp(0), cp(-60), W, "inaccuracy"),
        (cp(0), cp(-120), W, "mistake"),
        (cp(0), cp(-40), W, None),
        (cp(900), cp(600), W, "inaccuracy"),  # 300 centipawn, ma la partita è ancora vinta
        (Evaluation(mate=2), cp(900), W, None),  # matto mancato, posizione ancora stravinta
        (Evaluation(mate=2), cp(100), W, "blunder"),
        (Evaluation(mate=-2), cp(-100), B, "blunder"),
        (Evaluation(mate=2), Evaluation(mate=6), W, None),
        (Evaluation(mate=2), Evaluation(mate=-1), W, "blunder"),
        (cp(-1500), Evaluation(mate=-4), W, None),  # era già perso
        (cp(0), Evaluation(mate=0, winner=B), W, "blunder"),
        (Evaluation(mate=1), Evaluation(mate=0, winner=W), W, None),
        (Evaluation(mate=-1), Evaluation(mate=0, winner=B), B, None),
    ],
)
def test_classification(before, after, mover, expected):
    assert classify(win_loss(before, after, mover)) == expected


def test_finished_positions():
    mated = chess.Board("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
    assert Evaluation.from_finished(mated) == Evaluation(mate=0, winner=B)
    assert Evaluation.from_finished(chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")) == cp(0)
    assert Evaluation.from_finished(chess.Board("8/8/4k3/8/8/4K3/8/8 w - - 0 1")) == cp(0)
    assert Evaluation.from_finished(chess.Board()) is None


def test_json_round_trip():
    for value in (cp(-35), Evaluation(mate=0, winner=B), Evaluation(mate=4)):
        assert Evaluation.from_json(value.to_json()) == value
