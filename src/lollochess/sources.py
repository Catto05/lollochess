"""Scarica le partite da Chess.com e Lichess e le porta in un formato comune."""

from __future__ import annotations

import io
import json
import os
import re
import threading
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import chess.pgn
import httpx2

from .db import Database, GameRecord
from .gameinfo import opening

VERSION = "0.5.0"
MIN_PLIES = 10
MAX_ATTEMPTS = 5
USERNAME = re.compile(r"[A-Za-z0-9_-]{2,30}")
CHESSCOM_DRAWS = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}


class SourceError(Exception):
    """Problema da spiegare all'utente: il job si ferma."""


class Interrupted(Exception):
    """Il server si sta chiudendo o ha perso il job: un altro processo lo riprenderà."""


class Skip(Exception):
    """Partita da non importare. Il messaggio è il motivo, usato per il conteggio."""


def valid_username(username: str) -> bool:
    return USERNAME.fullmatch(username) is not None


def user_agent(username: str) -> str:
    contact = os.environ.get("LOLLOCHESS_CONTACT", "").strip()
    # La configurazione facoltativa vuota può arrivare come segnaposto non sostituito.
    contact = "" if contact.startswith("${") else re.sub(r"[^\x20-\x7e]", "", contact)
    return f"LolloChess/{VERSION} (username: {username}{'; contact: ' + contact if contact else ''})"


class Http:
    """Richieste in serie, con attesa sui 429 e interruzione immediata alla chiusura."""

    def __init__(self, client: httpx2.Client, stop: threading.Event) -> None:
        self.client, self.stop = client, stop

    def _pause(self, response: httpx2.Response | None, attempt: int, minimum: float) -> None:
        delay = max(minimum if response is not None and response.status_code == 429 else 0, 2.0**attempt)
        header = response.headers.get("Retry-After", "") if response is not None else ""
        if header.isdigit():
            delay = max(delay, float(header))
        elif header:
            try:
                delay = max(delay, (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError):
                pass
        if self.stop.wait(min(delay, 300)):
            raise Interrupted

    def open(self, url: str, *, params: dict[str, str] | None = None, headers: dict[str, str], wait_429: float):
        """Restituisce una risposta in streaming che il chiamante deve chiudere."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if self.stop.is_set():
                raise Interrupted
            response = None
            try:
                request = self.client.build_request("GET", url, params=params, headers=headers)
                response = self.client.send(request, stream=True)
                if response.status_code != 429 and response.status_code < 500:
                    return response
                response.close()
                problem = f"risposta {response.status_code}"
            except httpx2.TransportError as exc:
                problem = f"connessione non riuscita ({type(exc).__name__})"
            if attempt < MAX_ATTEMPTS:
                self._pause(response, attempt, wait_429)
        raise SourceError(f"{httpx2.URL(url).host} non risponde dopo {MAX_ATTEMPTS} tentativi: {problem}.")


def parse_moves(pgn: str) -> tuple[chess.pgn.Headers, list[chess.Move], list[float | None]]:
    game = chess.pgn.read_game(io.StringIO(pgn))
    if game is None or game.errors:
        raise Skip("PGN illeggibile")
    if game.headers.get("Variant", "Standard").lower() not in ("standard", "chess", "from position"):
        raise Skip("variante")
    if game.board().fen() != chess.STARTING_FEN:
        raise Skip("posizione iniziale non standard")
    nodes = list(game.mainline())
    moves = [node.move for node in nodes]
    if len(moves) < MIN_PLIES and not (nodes and nodes[-1].board().is_checkmate()):
        raise Skip("troppo corta")
    return game.headers, moves, [node.clock() for node in nodes]


def time_class(time_control: str | None) -> str | None:
    """Categoria di Chess.com ricavata dal tempo, se la risposta non la contiene."""
    if not time_control:
        return None
    if "/" in time_control:
        return "daily"
    base, _, increment = time_control.partition("+")
    try:
        estimated = int(base) + 40 * int(increment or 0)
    except ValueError:
        return None
    return "bullet" if estimated < 180 else "blitz" if estimated < 600 else "rapid"


def _outcome(winner: str | None, user_color: str) -> str:
    return "draw" if winner is None else "win" if winner == user_color else "loss"


def chesscom_game(data: dict[str, Any], username: str) -> GameRecord:
    if data.get("rules") != "chess":
        raise Skip("variante")
    if not data.get("pgn"):
        raise Skip("senza mosse")
    white, black = data["white"], data["black"]
    if username.lower() not in (white["username"].lower(), black["username"].lower()):
        raise Skip("giocatore non trovato nella partita")
    color = "white" if white["username"].lower() == username.lower() else "black"
    if white["result"] == "win":
        winner, reason = "white", black["result"]
    elif black["result"] == "win":
        winner, reason = "black", white["result"]
    elif white["result"] in CHESSCOM_DRAWS or black["result"] in CHESSCOM_DRAWS:
        winner, reason = None, white["result"]
    else:
        raise Skip("risultato sconosciuto")
    _, moves, clocks = parse_moves(data["pgn"])
    eco, name = opening(moves)
    number = data["url"].rstrip("/").rsplit("/", 1)[-1]
    return GameRecord(
        id=f"chesscom-{number}-{color[0]}",
        platform="chesscom",
        username=username.lower(),
        white=white["username"],
        black=black["username"],
        white_rating=white.get("rating"),
        black_rating=black.get("rating"),
        user_color=color,
        result=_outcome(winner, color),
        termination=reason,
        rated=data.get("rated"),
        time_class=data.get("time_class") or time_class(data.get("time_control")),
        time_control=data.get("time_control"),
        played_at=int(data["end_time"]),
        url=data["url"],
        eco=eco,
        opening=name,
        moves=[move.uci() for move in moves],
        clocks=clocks,
    )


def lichess_game(data: dict[str, Any], username: str) -> GameRecord:
    if data.get("variant") != "standard":
        raise Skip("variante")
    if data.get("status") in ("created", "started", "aborted", "noStart", "unknownFinish"):
        raise Skip("non conclusa")
    if not data.get("pgn"):
        raise Skip("senza mosse")
    players = data["players"]

    def name_of(color: str) -> str:
        player = players[color]
        if user := player.get("user"):
            return user["name"]
        return f"Stockfish livello {player['aiLevel']}" if "aiLevel" in player else "Anonimo"

    colors = [c for c in ("white", "black") if name_of(c).lower() == username.lower()]
    if not colors:
        raise Skip("giocatore non trovato nella partita")
    color = colors[0]
    _, moves, clocks = parse_moves(data["pgn"])
    eco, name = opening(moves)
    clock = data.get("clock")
    return GameRecord(
        id=f"lichess-{data['id']}-{color[0]}",
        platform="lichess",
        username=username.lower(),
        white=name_of("white"),
        black=name_of("black"),
        white_rating=players["white"].get("rating"),
        black_rating=players["black"].get("rating"),
        user_color=color,
        result=_outcome(data.get("winner"), color),
        termination=data["status"],
        rated=data.get("rated"),
        time_class=data.get("speed"),
        time_control=f"{clock['initial']}+{clock['increment']}" if clock else None,
        played_at=int(data["lastMoveAt"]) // 1000,
        url=f"https://lichess.org/{data['id']}",
        eco=eco,
        opening=name,
        moves=[move.uci() for move in moves],
        clocks=clocks,
    )


def _chesscom_json(http: Http, db: Database, url: str, username: str) -> dict[str, Any]:
    headers = {"User-Agent": user_agent(username)}
    cached = db.cached(url)
    if cached:
        etag, last_modified, _ = cached
        headers |= {"If-None-Match": etag} if etag else {}
        headers |= {"If-Modified-Since": last_modified} if last_modified else {}
    response = http.open(url, headers=headers, wait_429=10)
    try:
        if response.status_code == 304 and cached:
            return json.loads(cached[2])
        if response.status_code in (404, 410):
            raise SourceError(f"Chess.com non trova l'utente {username!r}: controlla lo username.")
        if response.status_code != 200:
            raise SourceError(f"Chess.com ha risposto con l'errore {response.status_code}.")
        body = response.read()
        data = json.loads(body)
        db.cache(url, response.headers.get("ETag"), response.headers.get("Last-Modified"), body)
        return data
    finally:
        response.close()


def _chesscom(http: Http, db: Database, username: str) -> Iterator[dict[str, Any]]:
    root = f"https://api.chess.com/pub/player/{username.lower()}/games"
    for url in reversed(_chesscom_json(http, db, f"{root}/archives", username)["archives"]):
        if not url.startswith("https://api.chess.com/pub/player/"):
            raise SourceError("Chess.com ha restituito un indirizzo di archivio inatteso.")
        yield from sorted(
            _chesscom_json(http, db, url, username)["games"], key=lambda game: game["end_time"], reverse=True
        )


def _lichess(http: Http, username: str) -> Iterator[dict[str, Any]]:
    response = http.open(
        f"https://lichess.org/api/games/user/{username}",
        params={
            "pgnInJson": "true",
            "clocks": "true",
            "sort": "dateDesc",
            "perfType": "ultraBullet,bullet,blitz,rapid,classical,correspondence",
        },
        headers={"User-Agent": user_agent(username), "Accept": "application/x-ndjson"},
        wait_429=60,
    )
    try:
        if response.status_code == 404:
            raise SourceError(f"Lichess non trova l'utente {username!r}: controlla lo username.")
        if response.status_code != 200:
            raise SourceError(f"Lichess ha risposto con l'errore {response.status_code}.")
        for line in response.iter_lines():
            if line.strip():
                yield json.loads(line)
    finally:
        response.close()


def fetch_games(
    http: Http, db: Database, platform: str, username: str, count: int
) -> tuple[list[GameRecord], dict[str, int]]:
    """Le ultime `count` partite valide, dalla più recente, e quante sono state escluse e perché."""
    raw = _chesscom(http, db, username) if platform == "chesscom" else _lichess(http, username)
    convert = chesscom_game if platform == "chesscom" else lichess_game
    games: dict[str, GameRecord] = {}
    skipped: Counter[str] = Counter()
    try:
        for data in raw:
            if http.stop.is_set():
                raise Interrupted
            try:
                game = convert(data, username)
                games[game.id] = game
            except Skip as exc:
                skipped[str(exc)] += 1
            if len(games) >= count:
                break
    except httpx2.TransportError as exc:
        raise SourceError(f"Connessione interrotta durante il download ({type(exc).__name__}). Riprova.") from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise SourceError(f"Risposta inattesa da {platform}: {type(exc).__name__} {exc}.") from exc
    finally:
        raw.close()  # type: ignore[attr-defined]
    return list(games.values()), dict(skipped)
