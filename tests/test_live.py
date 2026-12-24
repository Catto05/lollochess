import json
import os
import random
from pathlib import Path

import chess
import httpx2
import pytest
from mcp import Client

from lollochess import maia
from lollochess.app import create_server
from lollochess.db import Database
from lollochess.live import LiveGame, LiveGames, new_id
from lollochess.opponent import MaiaOpponent, StockfishOpponent
from lollochess.engine import Installer, PositionEngine
from lollochess.ratings import estimate, to_lichess_blitz

from .helpers import STOCKFISH, chesscom, chesscom_game

WEIGHTS = os.environ.get("LOLLOCHESS_MAIA")
needs_maia = pytest.mark.skipif(not WEIGHTS, reason="LOLLOCHESS_MAIA non impostato")
needs_stockfish = pytest.mark.skipif(not STOCKFISH, reason="LOLLOCHESS_STOCKFISH non impostato")


@pytest.fixture(scope="module")
def model():
    return maia.Maia(Path(WEIGHTS))


async def start(client, **args):
    result = await client.call_tool("start_game", {"rating": 800, **args})
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def play(client, state, move, ply=None, tool="play_move"):
    args = {"game_id": state["game_id"], "move": move, "expected_ply": state["ply"] if ply is None else ply}
    return await client.call_tool(tool, args)


# Maia-3


@needs_maia
def test_policy_matches_the_original_code(model):
    """Riferimento prodotto dal codice originale di CSSLab con PyTorch e gli stessi pesi."""
    cases = json.loads((Path(__file__).parent / "data/maia_reference.json").read_text())
    for case in cases:
        board = chess.Board(case["fen0"]) if case["fen0"] else chess.Board()
        for uci in case["moves"]:
            board.push_uci(uci)
        policy = {move.uci(): p for move, p in model.policy(board, *case["elo"]).items()}
        assert policy == pytest.approx(case["policy"], abs=1e-4)


@needs_maia
def test_maia_samples_instead_of_repeating_the_top_move():
    opponent = MaiaOpponent(Path(WEIGHTS), random.Random(3))
    chosen = {opponent.choose(chess.Board(), 1000) for _ in range(30)}
    assert len(chosen) > 2 and all(chess.Board().is_legal(move) for move in chosen)


def test_checkpoint_cannot_run_code(tmp_path):
    import pickle
    import zipfile

    class Evil:
        def __reduce__(self):
            return os.system, ("true",)

    path = tmp_path / "evil.pt"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("x/data.pkl", pickle.dumps(Evil()))
    with pytest.raises(pickle.UnpicklingError, match="non ammessa"):
        maia.load_weights(path)


# Riserva e livello


@needs_stockfish
@pytest.mark.parametrize("elo", [700, 1500])
def test_stockfish_fallback_plays_legal_moves(tmp_path, elo):
    engine = PositionEngine(Installer(tmp_path, httpx2.Client()))
    try:
        opponent, board = StockfishOpponent(engine, random.Random(1)), chess.Board()
        for _ in range(8):
            board.push(opponent.choose(board, elo))
        assert engine.analyse(chess.Board(), depth=8, seconds=2)[0]["evaluation"].cp < 100
    finally:
        engine.close()


def test_rating_scales():
    assert to_lichess_blitz(995, "chesscom", "rapid") == 1225
    assert to_lichess_blitz(900, "chesscom", "blitz") == 1360  # stesso numero, scala diversa
    assert to_lichess_blitz(1500, "lichess", "blitz") == 1500
    assert to_lichess_blitz(900, "chesscom", "rapid") == pytest.approx(1154, abs=1)
    assert to_lichess_blitz(100, "chesscom", "rapid") == 600 and to_lichess_blitz(2990, "lichess", "blitz") == 2600
    for scale in (("chesscom", "rapid"), ("chesscom", "blitz"), ("lichess", "rapid")):
        values = [to_lichess_blitz(rating, *scale) for rating in range(100, 3000, 50)]
        assert values == sorted(values)


def test_level_comes_from_the_latest_game_of_the_usual_kind(db):
    games = [chesscom_game(chesscom(n, end=1796156580 + n, time_class="rapid"), "anna") for n in range(3)]
    games[2].black_rating = 912
    games.append(chesscom_game(chesscom(9, end=1796159999, time_class="bullet"), "anna"))
    games[3].black_rating = 100
    job, _ = db.create_job("chesscom", "anna", 4)
    db.add_games(job.id, games, {})
    level = estimate(db, "anna", None)
    assert (level.rating, level.time_class) == (912, "rapid")
    assert estimate(db, "anna", 1500).lichess_blitz == 1620
    assert estimate(db, "nessuno", None) is None


# Partita


async def test_moves_are_not_doubled_and_errors_do_not_change_the_game(server, scripted):
    scripted.moves = ["e5", "Nc6"]
    async with Client(server) as client:
        state = await start(client, color="white")
        assert (state["turn"], state["ply"], state["opponent"]) == ("white", 0, "Copione")
        first = (await play(client, state, "e4")).structured_content
        assert first["moves"] == ["e4", "e5"] and first["ply"] == 2
        doubled = await play(client, state, "e4")
        assert doubled.is_error and "Mossa non giocata" in doubled.content[0].text
        assert (await play(client, first, "Ke4")).is_error
        # Una mossa fatta sulla scacchiera si vede dalla chat.
        await play(client, first, "g1f3", tool="board_move")
        seen = await client.call_tool("get_game_state", {})
        assert seen.structured_content["moves"] == ["e4", "e5", "Nf3", "Nc6"]
        assert "Risposta di Copione: 2... Nc6" in seen.content[0].text


async def test_failed_reply_leaves_the_move_unplayed(server, scripted):
    async with Client(server) as client:
        state = await start(client, color="white")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(scripted.__class__, "choose", lambda self, board, elo: chess.Move.null())
            assert (await play(client, state, "e4")).is_error
        scripted.moves = ["e5"]
        assert (await play(client, state, "e4")).structured_content["ply"] == 2


async def test_state_survives_a_restart(tmp_path, scripted):
    scripted.moves = ["e4", "Nf3"]
    async with Client(create_server(tmp_path)) as client:
        state = await start(client, color="black")
        assert state["moves"] == ["e4"] and state["turn"] == "black"
    async with Client(create_server(tmp_path)) as client:
        assert (await play(client, state, "e5")).structured_content["moves"] == ["e4", "e5", "Nf3"]


@needs_stockfish
async def test_mate_ends_the_game_and_it_can_be_reviewed(server, scripted):
    scripted.moves = ["e5", "Nc6", "Nf6"]
    async with Client(server) as client:
        state = await start(client, color="white")
        for move in ("e4", "Bc4", "Qh5"):
            result = await play(client, state, move)
            state = result.structured_content
        assert "Migliore:" in result.content[0].text and "Valutazione: da" in result.content[0].text
        early = await client.call_tool("review_game", {"game_id": state["game_id"]})
        assert early.is_error and "in corso" in early.content[0].text
        final = await play(client, state, "Qxf7#")
        state = final.structured_content
        assert (state["result"], state["termination"], state["dests"]) == ("win", "scacco matto", {})
        assert (await play(client, state, "a3")).is_error
        review = await client.call_tool("review_game", {"game_id": state["game_id"]})
        assert not review.is_error and "vittoria (scacco matto)" in review.content[0].text
        # Le partite contro l'avversario non si mescolano a quelle importate.
        assert (await client.call_tool("list_games", {})).structured_content["total"] == 0


async def test_resign_and_colours(server, scripted):
    async with Client(server) as client:
        state = await start(client, color="white")
        final = (await play(client, state, "abbandona")).structured_content
        assert (final["result"], final["termination"]) == ("loss", "abbandono")


@pytest.mark.parametrize(
    ("moves", "ending"),
    [
        ("f3 e5 g4 Qh4#", ("loss", "scacco matto")),
        ("Nf3 Nf6 Ng1 Ng8 Nf3 Nf6 Ng1 Ng8", ("draw", "ripetizione")),
        ("e3 a5 Qh5 Ra6 Qxa5 h5 h4 Rah6 Qxc7 f6 Qxd7+ Kf7 Qxb7 Qd3 Qxb8 Qh7 Qxc8 Kg6 Qe6", ("draw", "stallo")),
    ],
)
def test_endings(moves, ending):
    game, board = LiveGame("x", "anna", "white", "maia", "Maia", 1000, "1000"), chess.Board()
    for san in moves.split():
        assert game.result is None
        board.push_san(san)
        game.finish(board)
    assert (game.result, game.termination) == ending


def test_only_one_of_two_simultaneous_moves_is_saved(db: Database):
    games = LiveGames(db)
    games.create(LiveGame(new_id(), "anna", "white", "maia", "Maia", 1000, "1000"))
    one, two = games.find("last"), games.find("last")
    one.moves, two.moves = ["e2e4", "e7e5"], ["d2d4", "d7d5"]
    assert games.save(one, 0) and not games.save(two, 0)
    assert games.find("last").moves == ["e2e4", "e7e5"]


@needs_stockfish
async def test_falls_back_to_stockfish_when_maia_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("LOLLOCHESS_MAIA", str(tmp_path / "manca.pt"))
    async with Client(create_server(tmp_path)) as client:
        result = await client.call_tool("start_game", {"rating": 800, "color": "black"})
        assert "Maia-3 non è disponibile" in result.content[0].text
        assert result.structured_content["opponent"].startswith("Stockfish") and result.structured_content["ply"] == 1


async def test_unknown_level_asks_for_games_or_rating(server, scripted):
    async with Client(server) as client:
        result = await client.call_tool("start_game", {})
        assert result.is_error and "import_games" in result.content[0].text
