"""Import e analisi in background, riprendibili dopo una chiusura.

Il lavoro è descritto solo dal database. Chi lo esegue rinnova una prenotazione di
30 secondi: se il processo muore, la prenotazione scade e un altro riprende dalle
partite non ancora analizzate.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid

import chess.engine
import httpx2

from . import engine as stockfish
from .analysis import analyse_game
from .db import Database, GameRecord, Job
from .sources import Http, Interrupted, SourceError, fetch_games

log = logging.getLogger("lollochess")


class Runner:
    def __init__(
        self,
        db: Database,
        installer: stockfish.Installer,
        client: httpx2.Client,
        *,
        workers: int | None = None,
        poll_seconds: float = 10,
    ) -> None:
        self.db, self.installer, self.client = db, installer, client
        self.workers = workers or stockfish.default_workers()
        self.poll_seconds = poll_seconds
        self.owner = uuid.uuid4().hex
        self.closing = threading.Event()
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="jobs", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.closing.set()
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join(timeout=5)

    def _loop(self) -> None:
        while not self.closing.is_set():
            try:
                job = self.db.claim_job(self.owner)
                if job:
                    self.run(job)
                    continue
            except Exception:
                log.exception("errore nel ciclo dei job")
            self.wake.wait(self.poll_seconds)
            self.wake.clear()

    def run(self, job: Job) -> None:
        log.info("job %s avviato, fase %s", job.id, job.phase)
        stop = threading.Event()  # chiusura del server o prenotazione persa
        analysing = threading.Event()
        finished = threading.Event()
        heart = threading.Thread(target=self._heartbeat, args=(job.id, stop, analysing, finished), daemon=True)
        heart.start()
        outcome: dict[str, str | None]
        try:
            if not job.fetched:
                self._set(job, phase="fetching", detail="Scarico le partite")
                games, skipped = fetch_games(Http(self.client, stop), self.db, job.platform, job.username, job.count)
                self.db.add_games(job.id, games, skipped)
            pending = self.db.pending_games(job.id)
            if pending:
                self._set(job, phase="engine", detail="Preparo Stockfish")
                path = self.installer.ensure(lambda text: self._set(job, detail=text))
                self._set(job, phase="analyzing", detail=None, workers=min(self.workers, len(pending)))
                analysing.set()
                self._analyse(pending, path, stop)
            outcome = {"status": "done", "phase": "done", "detail": None}
        except Interrupted:
            outcome = {}
        except (SourceError, stockfish.EngineError) as exc:
            outcome = {"status": "failed", "phase": "failed", "error": str(exc)}
        except Exception as exc:
            log.exception("job %s", job.id)
            outcome = {"status": "failed", "phase": "failed", "error": f"Errore interno: {type(exc).__name__}: {exc}"}
        finished.set()
        heart.join()
        # Interrotto: resta "running" ma libero, così chi riparte lo riprende subito.
        self.db.update_job(job.id, self.owner, lease_until=0, **outcome)
        log.info("job %s: %s", job.id, outcome or "interrotto")

    def _set(self, job: Job, **changes) -> None:
        self.db.update_job(job.id, self.owner, **changes)

    def _heartbeat(
        self, job_id: str, stop: threading.Event, analysing: threading.Event, finished: threading.Event
    ) -> None:
        counted: float | None = None
        renewed = 0.0
        while True:
            done = finished.wait(0.2)
            now = time.monotonic()
            if self.closing.is_set():
                stop.set()
            if counted is None and analysing.is_set():
                counted = now
            if done or now - renewed >= 5:
                elapsed = now - counted if counted is not None else 0.0
                try:
                    if not self.db.renew_lease(job_id, self.owner, elapsed):
                        stop.set()
                except Exception:
                    log.exception("rinnovo della prenotazione")
                else:
                    renewed = now
                    counted = now if counted is not None else None
            if done:
                return

    def _analyse(self, games: list[GameRecord], path, stop: threading.Event) -> None:
        todo: queue.SimpleQueue[GameRecord] = queue.SimpleQueue()
        for game in games:
            todo.put(game)
        errors: list[Exception] = []

        def worker() -> None:
            engine = None
            try:
                while not stop.is_set():
                    try:
                        game = todo.get_nowait()
                    except queue.Empty:
                        return
                    for attempt in (1, 2):
                        try:
                            engine = engine or stockfish.start(path, background=True)
                            self.db.save_analysis(game.id, analyse_game(engine, game, stop))
                            break
                        except chess.engine.EngineError as exc:
                            log.warning("analisi di %s, tentativo %d: %r", game.id, attempt, exc)
                            if engine:
                                engine.close()
                            engine = None
                            if attempt == 2:
                                self.db.save_analysis_error(game.id, f"{type(exc).__name__}: {exc}")
            except Interrupted:
                pass
            except Exception as exc:
                errors.append(exc)
            finally:
                if engine:
                    engine.close()

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(self.workers, len(games)))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if stop.is_set():
            raise Interrupted
        if errors:
            raise errors[0]
