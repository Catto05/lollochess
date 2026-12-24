"""Database SQLite locale, condiviso da tutti i processi del server.

Claude Desktop può avviare più copie del server: nessuno stato importante vive in
memoria e le scritture sono transazioni esclusive.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Da aumentare quando cambia il significato dei dati salvati: le partite vengono rianalizzate.
ANALYSIS_VERSION = 1
LEASE_SECONDS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  id TEXT PRIMARY KEY, platform TEXT NOT NULL, username TEXT NOT NULL,
  white TEXT NOT NULL, black TEXT NOT NULL, white_rating INTEGER, black_rating INTEGER,
  user_color TEXT NOT NULL, result TEXT NOT NULL, termination TEXT, rated INTEGER,
  time_class TEXT, time_control TEXT, played_at INTEGER NOT NULL, url TEXT,
  eco TEXT, opening TEXT, moves TEXT NOT NULL, clocks TEXT NOT NULL, ply_count INTEGER NOT NULL,
  analysis TEXT, analysis_version INTEGER, analysis_error TEXT
);
CREATE INDEX IF NOT EXISTS games_by_date ON games (played_at DESC);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, platform TEXT NOT NULL, username TEXT NOT NULL, count INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued', phase TEXT NOT NULL DEFAULT 'queued', detail TEXT,
  error TEXT, fetched INTEGER NOT NULL DEFAULT 0, skipped TEXT NOT NULL DEFAULT '{}',
  reused INTEGER NOT NULL DEFAULT 0, analysis_seconds REAL NOT NULL DEFAULT 0, workers INTEGER,
  created_at REAL NOT NULL, owner TEXT, lease_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS job_games (
  job_id TEXT NOT NULL REFERENCES jobs(id), game_id TEXT NOT NULL REFERENCES games(id),
  PRIMARY KEY (job_id, game_id)
);
CREATE TABLE IF NOT EXISTS http_cache (
  url TEXT PRIMARY KEY, etag TEXT, last_modified TEXT, body BLOB NOT NULL
);
"""


@dataclass
class GameRecord:
    id: str
    platform: str
    username: str
    white: str
    black: str
    white_rating: int | None
    black_rating: int | None
    user_color: str
    result: str  # win, loss o draw, dal punto di vista dell'utente
    termination: str | None
    rated: bool | None
    time_class: str | None
    time_control: str | None
    played_at: int
    url: str | None
    eco: str | None
    opening: str | None
    moves: list[str]
    clocks: list[float | None]
    analysis: dict[str, Any] | None = None
    analysis_error: str | None = None

    @property
    def opponent(self) -> str:
        return self.black if self.user_color == "white" else self.white


@dataclass
class Job:
    id: str
    platform: str
    username: str
    count: int
    status: str
    phase: str
    detail: str | None
    error: str | None
    fetched: bool
    skipped: dict[str, int]
    reused: int
    analysis_seconds: float
    workers: int | None
    lease_until: float
    total: int = 0
    analyzed: int = 0
    failed: int = 0

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running")


@dataclass
class GameFilter:
    username: str | None = None
    platform: str | None = None
    color: str | None = None
    result: str | None = None
    time_class: str | None = None
    opening: str | None = None

    def where(self) -> tuple[str, list[Any]]:
        clauses, values = ["1=1"], []
        columns = {"platform": "platform", "color": "user_color", "result": "result", "time_class": "time_class"}
        for name, column in columns.items():
            if value := getattr(self, name):
                clauses.append(f"{column} = ?")
                values.append(value)
        if self.username:
            clauses.append("username = ?")
            values.append(self.username.lower())
        if self.opening:
            clauses.append("(instr(lower(opening), lower(?)) > 0 OR eco = upper(?))")
            values += [self.opening, self.opening]
        return " AND ".join(clauses), values


def data_dir() -> Path:
    override = os.environ.get("LOLLOCHESS_HOME")
    return Path(override) if override else Path.home() / ".lollochess"


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":  # su Windows la cartella dell'utente è già riservata a lui
            path.parent.chmod(0o700)
        db = sqlite3.connect(path, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        finally:
            db.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    # Partite

    @staticmethod
    def _game(row: sqlite3.Row) -> GameRecord:
        data = dict(row)
        version = data.pop("analysis_version")
        data.pop("ply_count")
        data["moves"] = data["moves"].split()
        data["clocks"] = json.loads(data["clocks"])
        data["rated"] = None if data["rated"] is None else bool(data["rated"])
        current = data["analysis"] is not None and version == ANALYSIS_VERSION
        data["analysis"] = json.loads(data["analysis"]) if current else None
        return GameRecord(**data)

    def add_games(self, job_id: str, games: list[GameRecord], skipped: dict[str, int]) -> None:
        """Salva le partite nuove, lascia intatte quelle già presenti e le collega al job."""
        with self.transaction() as db:
            reused = 0
            for game in games:
                row = asdict(game)
                del row["analysis"], row["analysis_error"]
                row |= {
                    "moves": " ".join(game.moves),
                    "clocks": json.dumps(game.clocks),
                    "ply_count": len(game.moves),
                }
                names = ", ".join(row)
                marks = ", ".join(f":{name}" for name in row)
                db.execute(f"INSERT OR IGNORE INTO games ({names}) VALUES ({marks})", row)
                reused += db.execute(
                    "SELECT COUNT(*) FROM games WHERE id = ? AND analysis IS NOT NULL AND analysis_version = ?",
                    (game.id, ANALYSIS_VERSION),
                ).fetchone()[0]
                db.execute("INSERT OR IGNORE INTO job_games VALUES (?, ?)", (job_id, game.id))
            db.execute(
                "UPDATE jobs SET fetched = 1, reused = ?, skipped = ? WHERE id = ?",
                (reused, json.dumps(skipped), job_id),
            )

    def pending_games(self, job_id: str) -> list[GameRecord]:
        with self.transaction() as db:
            rows = db.execute(
                "SELECT g.* FROM games g JOIN job_games j ON j.game_id = g.id WHERE j.job_id = ?"
                " AND (g.analysis IS NULL OR g.analysis_version IS NOT ?) AND g.analysis_error IS NULL"
                " ORDER BY g.played_at DESC",
                (job_id, ANALYSIS_VERSION),
            ).fetchall()
        return [self._game(row) for row in rows]

    def save_analysis(self, game_id: str, analysis: dict[str, Any]) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE games SET analysis = ?, analysis_version = ?, analysis_error = NULL WHERE id = ?",
                (json.dumps(analysis, separators=(",", ":")), ANALYSIS_VERSION, game_id),
            )

    def save_analysis_error(self, game_id: str, error: str) -> None:
        with self.transaction() as db:
            db.execute("UPDATE games SET analysis_error = ? WHERE id = ?", (error, game_id))

    def game(self, game_id: str) -> GameRecord | None:
        query, values = "SELECT * FROM games WHERE id = ?", (game_id,)
        if game_id == "last":
            query, values = "SELECT * FROM games ORDER BY played_at DESC, id LIMIT 1", ()
        with self.transaction() as db:
            row = db.execute(query, values).fetchone()
        return self._game(row) if row else None

    def list_games(self, where: GameFilter, limit: int, offset: int) -> tuple[int, list[GameRecord]]:
        clause, values = where.where()
        with self.transaction() as db:
            total = db.execute(f"SELECT COUNT(*) FROM games WHERE {clause}", values).fetchone()[0]
            rows = db.execute(
                f"SELECT * FROM games WHERE {clause} ORDER BY played_at DESC, id LIMIT ? OFFSET ?",
                [*values, limit, offset],
            ).fetchall()
        return total, [self._game(row) for row in rows]

    def games_without_puzzles(self, version: str) -> list[GameRecord]:
        with self.transaction() as db:
            rows = db.execute(
                "SELECT g.* FROM games g LEFT JOIN puzzle_games p ON p.game_id = g.id AND p.version = ?"
                " WHERE p.game_id IS NULL AND g.analysis IS NOT NULL AND g.analysis_version = ?",
                (version, ANALYSIS_VERSION),
            ).fetchall()
        return [self._game(row) for row in rows]

    # Job

    def create_job(self, platform: str, username: str, count: int) -> tuple[Job, bool]:
        """Restituisce il job e se è nuovo: una richiesta identica ancora attiva viene riusata."""
        username = username.lower()
        with self.transaction() as db:
            row = db.execute(
                "SELECT id FROM jobs WHERE platform = ? AND username = ? AND count = ?"
                " AND status IN ('queued', 'running')",
                (platform, username, count),
            ).fetchone()
            job_id = row["id"] if row else uuid.uuid4().hex[:12]
            if row is None:
                db.execute(
                    "INSERT INTO jobs (id, platform, username, count, created_at) VALUES (?, ?, ?, ?, ?)",
                    (job_id, platform, username, count, time.time()),
                )
                # Un nuovo import dà un'altra possibilità alle partite la cui analisi era fallita.
                db.execute(
                    "UPDATE games SET analysis_error = NULL WHERE platform = ? AND username = ?",
                    (platform, username),
                )
            return self._job(db, job_id), row is None  # type: ignore[return-value]

    @staticmethod
    def _job(db: sqlite3.Connection, job_id: str) -> Job | None:
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        for name in ("owner", "created_at"):
            del data[name]
        data["fetched"] = bool(data["fetched"])
        data["skipped"] = json.loads(data["skipped"])
        counts = db.execute(
            "SELECT COUNT(*) AS total,"
            " COUNT(CASE WHEN g.analysis IS NOT NULL AND g.analysis_version = ? THEN 1 END) AS analyzed,"
            " COUNT(g.analysis_error) AS failed"
            " FROM job_games j JOIN games g ON g.id = j.game_id WHERE j.job_id = ?",
            (ANALYSIS_VERSION, job_id),
        ).fetchone()
        return Job(**data, **dict(counts))

    def job(self, job_id: str) -> Job | None:
        with self.transaction() as db:
            if job_id == "last":
                row = db.execute("SELECT id FROM jobs ORDER BY created_at DESC LIMIT 1").fetchone()
                job_id = row["id"] if row else ""
            return self._job(db, job_id)

    def claim_job(self, owner: str) -> Job | None:
        """Prende il job più vecchio da fare o abbandonato. Ne gira uno solo alla volta."""
        now = time.time()
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM jobs WHERE status = 'running' AND lease_until > ?", (now,)).fetchone():
                return None
            row = db.execute(
                "SELECT id FROM jobs WHERE status IN ('queued', 'running') ORDER BY created_at LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE jobs SET status = 'running', owner = ?, lease_until = ? WHERE id = ?",
                (owner, now + LEASE_SECONDS, row["id"]),
            )
            return self._job(db, row["id"])

    def update_job(self, job_id: str, owner: str, **changes: Any) -> bool:
        """Aggiorna il job solo se `owner` lo possiede ancora."""
        names = ", ".join(f"{name} = ?" for name in changes)
        with self.transaction() as db:
            cursor = db.execute(
                f"UPDATE jobs SET {names} WHERE id = ? AND owner = ? AND status = 'running'",
                [*changes.values(), job_id, owner],
            )
            return cursor.rowcount == 1

    def renew_lease(self, job_id: str, owner: str, analysis_seconds: float) -> bool:
        with self.transaction() as db:
            cursor = db.execute(
                "UPDATE jobs SET lease_until = ?, analysis_seconds = analysis_seconds + ?"
                " WHERE id = ? AND owner = ? AND status = 'running'",
                (time.time() + LEASE_SECONDS, analysis_seconds, job_id, owner),
            )
            return cursor.rowcount == 1

    # Cache HTTP

    def cached(self, url: str) -> tuple[str | None, str | None, bytes] | None:
        with self.transaction() as db:
            row = db.execute("SELECT etag, last_modified, body FROM http_cache WHERE url = ?", (url,)).fetchone()
        return (row["etag"], row["last_modified"], zlib.decompress(row["body"])) if row else None

    def cache(self, url: str, etag: str | None, last_modified: str | None, body: bytes) -> None:
        with self.transaction() as db:
            db.execute(
                "INSERT OR REPLACE INTO http_cache VALUES (?, ?, ?, ?)",
                (url, etag, last_modified, zlib.compress(body)),
            )
