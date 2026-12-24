import chess

from lollochess.gameinfo import opening, phase
from lollochess.motifs import detect, exchange_gain, material_change
from lollochess.scoring import Evaluation


def codes(fen, played, best=(), refutation=(), before=0, after=0):
    board = chess.Board(fen)

    def evaluation(value):
        return value if isinstance(value, Evaluation) else Evaluation(cp=value)

    found = detect(
        board,
        board.parse_san(played),
        [board.parse_san(best)] if best else [],
        [chess.Move.from_uci(refutation)] if refutation else [],
        evaluation(before),
        evaluation(after),
    )
    return {motif["code"]: motif["detail"] for motif in found}


def test_hanging_piece():
    found = codes("4k3/8/8/3p4/8/8/3N4/4K3 w - - 0 1", "Ne4", refutation="d5e4")
    assert found == {"hanging_piece": "cavallo in e4 catturabile con dxe4"}


def test_defended_piece_is_not_hanging():
    # La donna può prendere il cavallo in e4, ma il pedone d3 riprende.
    assert codes("4k3/4q3/8/8/8/2NP4/8/4K3 w - - 0 1", "Ne4", refutation="e7e4") == {}


def test_even_trade_is_not_a_hanging_piece():
    # Il cavallo cattura un alfiere e viene ripreso.
    fen = "4k3/8/8/n7/2b5/8/3N4/4K3 w - - 0 1"
    assert codes(fen, "Nxc4", refutation="a5c4") == {}
    # Se invece cattura solo un pedone, il cavallo è perso davvero.
    assert "hanging_piece" in codes(fen.replace("2b5", "2p5"), "Nxc4", refutation="a5c4")


def test_missed_fork_and_allowed_fork():
    fen = "r3k3/8/8/1N6/8/8/8/4K3 w - - 0 1"
    assert codes(fen, "Kd1", best="Nc7+") == {
        "missed_fork": "dopo Nc7+ il cavallo in c7 attacca insieme re in e8 e torre in a8"
    }
    assert codes("4k3/7p/8/8/1n6/8/7P/R3K3 w - - 0 1", "h3", refutation="b4c2") == {
        "allowed_fork": "dopo Nc2+ il cavallo in c2 attacca insieme re in e1 e torre in a1"
    }


def test_fork_by_a_capturable_piece_does_not_count():
    assert codes("r3k3/1q6/8/1N6/8/8/8/4K3 w - - 0 1", "Kd1", best="Nc7+") == {}


def test_pin_to_the_king():
    found = codes("4k3/8/2n5/8/8/8/8/4KB2 w - - 0 1", "Kd1", best="Bb5")
    assert found == {"missed_pin": "dopo Bb5 il pezzo avversario cavallo in c6 è inchiodato al re"}


def test_mates_from_both_colours():
    fen = "4k3/8/8/8/8/8/8/4K2R w - - 0 1"
    assert "missed_mate" in codes(fen, "Kd1", before=Evaluation(mate=2), after=100)
    assert "allowed_mate" in codes(fen, "Kd1", before=0, after=Evaluation(mate=-3))
    black = "4k2r/8/8/8/8/8/8/4K3 b - - 0 1"
    assert "missed_mate" in codes(black, "Kd7", before=Evaluation(mate=-2), after=-100)
    assert "missed_mate" not in codes(black, "Kd7", before=Evaluation(mate=2), after=100)


def test_wasted_advantage_uses_the_movers_side():
    black = "4k2r/8/8/8/8/8/8/4K3 b - - 0 1"
    assert "wasted_advantage" in codes(black, "Kd7", before=-500, after=0)
    assert "wasted_advantage" not in codes(black, "Kd7", before=500, after=0)


def test_material_along_a_line_ignores_an_unfinished_exchange():
    board = chess.Board("4k3/8/4p3/3p4/8/2N5/8/3RK3 w - - 0 1")
    line = [chess.Move.from_uci(uci) for uci in ("c3d5", "e6d5", "d1d5")]
    assert material_change(board, line[:2], chess.WHITE) == 1  # l'ultima cattura potrebbe essere ripresa
    assert material_change(board, [*line, chess.Move.from_uci("e8e7")], chess.WHITE) == -1
    assert material_change(board, [*line, chess.Move.from_uci("e8e7")], chess.BLACK) == 1


def test_generic_material_only_without_a_precise_motif():
    fen = "4k3/8/8/3p4/8/8/3N4/4K3 w - - 0 1"
    assert set(codes(fen, "Ne4", refutation="d5e4")) == {"hanging_piece"}


def test_exchange_with_en_passant_and_promotion():
    board = chess.Board("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 2")
    assert exchange_gain(board, chess.Move.from_uci("e5d6")) == 1
    board = chess.Board("1r5k/P7/8/8/8/8/8/K7 w - - 0 1")
    assert exchange_gain(board, chess.Move.from_uci("a7b8q")) == 13


def test_opening_and_phase():
    board = chess.Board()
    moves = [board.push_san(san) for san in "e4 e5 Nf3 Nc6 Bb5 a6 h4".split()]
    assert opening(moves)[1].startswith("Ruy Lopez: Morphy Defense")
    assert opening([]) == (None, None)
    assert phase(chess.Board()) == "opening"
    assert phase(chess.Board("4k3/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w - - 0 1")) == "endgame"
    assert phase(chess.Board("r1bqk2r/pppppppp/8/8/8/8/PPPPPPPP/R1BQK2R w KQkq - 0 1")) == "middlegame"
