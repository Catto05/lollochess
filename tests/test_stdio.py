from dataclasses import replace

import pytest
from mcp import Client

from .helpers import STOCKFISH

needs_engine = pytest.mark.skipif(not STOCKFISH, reason="LOLLOCHESS_STOCKFISH non impostato")
APP_TOOLS = {"board_game", "board_explore", "board_answer", "board_move", "board_state"}
MODEL_TOOLS = {"import_games", "get_import_status", "list_games", "review_game", "analyze_position", "get_player_report"} | {"get_puzzles", "answer_puzzle", "start_game", "play_move", "get_game_state", "get_game_moves"}


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_tools_and_ui_resource(server, mode):
    async with Client(server, mode=mode) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == MODEL_TOOLS | APP_TOOLS
        for name in APP_TOOLS:
            assert tools[name].meta["ui"]["visibility"] == ["app"]
        for name in ("review_game", "analyze_position", "get_puzzles", "start_game", "play_move"):
            assert tools[name].meta["ui"] == {"resourceUri": "ui://lollochess/board.html", "visibility": ["model"]}
        page = (await client.read_resource("ui://lollochess/board.html")).contents[0]
        assert page.mime_type == "text/html;profile=mcp-app"


async def test_empty_database_gives_useful_errors(server):
    async with Client(server) as client:
        for name in ("review_game", "get_import_status"):
            result = await client.call_tool(name, {})
            assert result.is_error and "import_games" in result.content[0].text
        assert "Nessuna partita importata" in (await client.call_tool("list_games", {})).content[0].text
        result = await client.call_tool("import_games", {"platform": "lichess", "username": "../x"})
        assert result.is_error and "Username non valido" in result.content[0].text
        result = await client.call_tool("analyze_position", {"fen": "8/8/8/8/8/8/8/8 w - - 0 1"})
        assert result.is_error and "impossibile" in result.content[0].text


async def test_report_and_opening_the_board_on_a_ply(seeded, server):
    async with Client(server) as client:
        result = await client.call_tool("get_player_report", {})
        assert result.structured_content["games"] == 1 and "servono almeno 20 partite" in result.content[0].text
        none = await client.call_tool("get_player_report", {"time_class": "bullet"})
        assert none.is_error and "import_games" in none.content[0].text
        opened = await client.call_tool("review_game", {"game_id": seeded.id, "ply": 7})
        assert opened.structured_content["start_ply"] == 7


async def test_report_asks_which_player(seeded, db, server):
    other = replace(seeded, id="lichess-other-w", username="bruno", user_color="white")
    job, _ = db.create_job("lichess", "bruno", 1)
    db.add_games(job.id, [other], {})
    with db.transaction() as connection:
        connection.execute("UPDATE jobs SET status = 'done'")
    async with Client(server) as client:
        result = await client.call_tool("get_player_report", {})
        assert result.is_error and "anna (Lichess), bruno (Lichess)" in result.content[0].text
        assert not (await client.call_tool("get_player_report", {"username": "Anna"})).is_error


async def test_puzzle_answers_in_chat(seeded_puzzle, server):
    async with Client(server) as client:
        listed = await client.call_tool("get_puzzles", {})
        text = listed.content[0].text
        (item,) = listed.structured_content["puzzles"]
        # La soluzione non deve trapelare né nel testo né nei dati.
        assert "Nxe5" not in text and "best" not in item and "Nxe5" not in str(listed.structured_content)
        wrong = await client.call_tool("answer_puzzle", {"puzzle_id": item["puzzle_id"], "move": "h6"})
        assert "Sbagliato: h6" in wrong.content[0].text and "Nxc6" in wrong.structured_content["reply"]
        assert "Nxe5" not in wrong.content[0].text and "solution" not in wrong.structured_content
        illegal = await client.call_tool("answer_puzzle", {"puzzle_id": item["puzzle_id"], "move": "Qa1"})
        assert illegal.is_error
        right = await client.call_tool("answer_puzzle", {"puzzle_id": item["puzzle_id"], "move": "Nxe5"})
        assert right.structured_content["correct"] and "aveva giocato d6" in right.content[0].text
        assert (await client.call_tool("answer_puzzle", {"puzzle_id": "boh", "move": "e4"})).is_error
        again = await client.call_tool("get_puzzles", {})
        assert item["puzzle_id"] not in {p["puzzle_id"] for p in again.structured_content["puzzles"]}
        assert again.structured_content["waiting"] == 1


async def test_review_has_everything_needed_to_explain(seeded, server):
    async with Client(server) as client:
        result = await client.call_tool("review_game", {"game_id": "last"})
        moment = next(m for m in result.structured_content["moments"] if m["played"] == "b5")
        for key in ("fen_before", "best", "best_line", "punishing_line", "eval_before", "eval_after", "motifs"):
            assert moment[key]
        text = result.content[0].text
        assert "FEN prima" in text and "Fonte: Stockfish 19, profondità 12" in text and "a b c d e f g h" in text
        page = (await client.call_tool("list_games", {"result": "loss", "opening": "king"})).structured_content
        assert page["total"] == 1 and page["games"][0]["errors"]["blunder"] >= 1
        assert (await client.call_tool("list_games", {"color": "white"})).structured_content["total"] == 0


@needs_engine
async def test_analyze_position(server):
    async with Client(server) as client:
        fen = "6k1/5ppp/8/8/8/8/8/K2R4 w - - 0 1"
        result = await client.call_tool("analyze_position", {"fen": fen})
        assert result.structured_content["eval"] == "#1" and "Rd8#" in result.content[0].text
        mated = await client.call_tool("analyze_position", {"fen": fen, "move": "Rd8#"})
        assert "vince il Bianco" in mated.content[0].text and mated.structured_content["win_white"] == 100
        illegal = await client.call_tool("analyze_position", {"fen": fen, "move": "Rh8"})
        assert illegal.is_error
        black = await client.call_tool("analyze_position", {"fen": "k2r4/8/8/8/8/8/5PPP/6K1 b - - 0 1"})
        assert black.structured_content["eval"] == "#-1" and black.structured_content["win_white"] == 0
