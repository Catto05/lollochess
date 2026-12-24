import json
import threading

import httpx2
import pytest

from lollochess.sources import Http, Interrupted, Skip, SourceError, fetch_games, time_class, user_agent, valid_username

from .helpers import BLUNDER, LONG, chesscom, chesscom_game, lichess, lichess_game

ROOT = "https://api.chess.com/pub/player/anna/games"


class NoWait(threading.Event):
    """Registra le attese invece di farle."""

    def __init__(self):
        super().__init__()
        self.waits = []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return self.is_set()


def http(handler):
    return Http(httpx2.Client(transport=httpx2.MockTransport(handler)), NoWait())


def test_chesscom_game_from_black_side():
    game = chesscom_game(chesscom(77), "ANNA")
    assert (game.id, game.user_color, game.result, game.termination) == ("chesscom-77-b", "black", "loss", "resigned")
    assert game.moves[:4] == ["e2e4", "e7e5", "g1f3", "d8f6"]
    assert game.clocks[:3] == [180, 179.5, 178]
    assert game.opening and game.opponent == "Bruno"


def test_draws_and_missing_time_class():
    data = chesscom(white="agreed", black="agreed", moves=LONG, time_control="600+5")
    del data["time_class"]
    game = chesscom_game(data, "Bruno")
    assert (game.result, game.user_color, game.time_class, game.clocks[0]) == ("draw", "white", "rapid", None)
    assert [time_class(t) for t in ("60", "180+2", "1/86400", "?", None)] == ["bullet", "blitz", "daily", None, None]


def test_lichess_game_against_anonymous_and_computer():
    data = lichess(winner=None, status="draw", moves=LONG)
    data["players"]["white"] = {"aiLevel": 3}
    game = lichess_game(data, "anna")
    assert (game.white, game.white_rating, game.result) == ("Stockfish livello 3", None, "draw")
    assert (game.played_at, game.time_control) == (1796156580, "180+0")


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (chesscom(rules="chess960"), "variante"),
        (chesscom(pgn=""), "senza mosse"),
        (chesscom(moves="1. e4 e5 1-0"), "troppo corta"),
        (chesscom(moves="1. e4 e5 2. Ke4 1-0"), "PGN illeggibile"),
        (chesscom(tags='[SetUp "1"]\n[FEN "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"]', moves="1. e4 1-0"), "posizione iniziale non standard"),
        (chesscom(white="lose", black="lose"), "risultato sconosciuto"),
    ],
)
def test_skipped_chesscom_games(data, reason):
    with pytest.raises(Skip, match=reason):
        chesscom_game(data, "anna")


def test_short_checkmate_is_kept_and_other_lichess_skips():
    assert len(chesscom_game(chesscom(moves="1. f3 e5 2. g4 Qh4# 0-1"), "anna").moves) == 4
    for data, reason in ((lichess(variant="chess960"), "variante"), (lichess(status="aborted"), "non conclusa")):
        with pytest.raises(Skip, match=reason):
            lichess_game(data, "anna")


def test_chesscom_reads_newest_months_first_and_stops(db):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        assert "username: Anna" in request.headers["User-Agent"]
        if request.url.path.endswith("archives"):
            return httpx2.Response(200, json={"archives": [f"{ROOT}/2026/{m:02}" for m in (10, 11, 12)]})
        month = int(request.url.path[-2:])
        games = [chesscom(month * 10 + i, end=month * 1000 + i) for i in range(3)]
        if month == 12:
            games.append(chesscom(999, end=99999, rules="bughouse"))
        return httpx2.Response(200, json={"games": games})

    games, skipped = fetch_games(http(handler), db, "chesscom", "Anna", 5)
    assert [g.id for g in games] == [f"chesscom-{n}-b" for n in (122, 121, 120, 112, 111)]
    assert skipped == {"variante": 1}
    assert not any(path.endswith("/10") for path in seen)


def test_chesscom_etag_and_429(db):
    calls = []

    def handler(request):
        calls.append((request.url.path[-8:], request.headers.get("If-None-Match")))
        if len(calls) == 1:
            return httpx2.Response(429, headers={"Retry-After": "7"})
        if request.headers.get("If-None-Match"):
            return httpx2.Response(304)
        body = {"archives": [f"{ROOT}/2026/12"]} if "archives" in request.url.path else {"games": [chesscom()]}
        return httpx2.Response(200, json=body, headers={"ETag": '"v1"'})

    client = http(handler)
    first, _ = fetch_games(client, db, "chesscom", "anna", 5)
    assert client.stop.waits == [10]
    second, _ = fetch_games(client, db, "chesscom", "anna", 5)
    assert first == second and calls[-1][1] == '"v1"'


@pytest.mark.parametrize("platform", ["chesscom", "lichess"])
def test_unknown_user_and_server_down(db, platform):
    with pytest.raises(SourceError, match="non trova l'utente"):
        fetch_games(http(lambda r: httpx2.Response(404)), db, platform, "nessuno", 5)
    client = http(lambda r: httpx2.Response(503))
    with pytest.raises(SourceError, match="dopo 5 tentativi"):
        fetch_games(client, db, platform, "anna", 5)
    assert client.stop.waits == [2, 4, 8, 16]


def test_lichess_streams_and_stops_early(db):
    sent = []

    def lines():
        for i in range(100):
            sent.append(i)
            variant = "atomic" if i == 1 else "standard"
            yield (json.dumps(lichess(id=f"game{i}", variant=variant)) + "\n").encode()

    def handler(request):
        assert request.headers["Accept"] == "application/x-ndjson"
        assert request.url.params["clocks"] == "true"
        return httpx2.Response(200, content=lines())

    games, skipped = fetch_games(http(handler), db, "lichess", "anna", 3)
    assert [g.id for g in games] == ["lichess-game0-b", "lichess-game2-b", "lichess-game3-b"]
    assert skipped == {"variante": 1} and len(sent) < 10


def test_no_games_and_interruption(db):
    assert fetch_games(http(lambda r: httpx2.Response(200, json={"archives": []})), db, "chesscom", "anna", 5) == ([], {})
    client = http(lambda r: httpx2.Response(500))
    client.stop.set()
    with pytest.raises(Interrupted):
        fetch_games(client, db, "lichess", "anna", 5)


def test_usernames_and_contact(monkeypatch):
    assert valid_username("anna_1505") and not valid_username("../admin") and not valid_username("a b")
    monkeypatch.setenv("LOLLOCHESS_CONTACT", "${user_config.contact}")
    assert user_agent("anna") == "LolloChess/0.5.0 (username: anna)"
    monkeypatch.setenv("LOLLOCHESS_CONTACT", "io@example.org\r\nX: y")
    assert user_agent("anna") == "LolloChess/0.5.0 (username: anna; contact: io@example.orgX: y)"


def test_clock_comments_do_not_change_moves():
    assert len(chesscom_game(chesscom(moves=BLUNDER), "anna").moves) == 10
