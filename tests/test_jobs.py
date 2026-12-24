import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import chess.engine
import httpx2
import pytest

from lollochess import engine, jobs, view
from lollochess.db import Database, GameFilter

from .helpers import LONG, STOCKFISH, analysed_blunder_game, lichess, lichess_game

needs_engine = pytest.mark.skipif(not STOCKFISH, reason="LOLLOCHESS_STOCKFISH non impostato")


def games(count, moves=LONG):
    return [lichess_game(lichess(id=f"g{i}", moves=moves, lastMoveAt=1796156580174 + i * 1000), "anna") for i in range(count)]


def ndjson(count):
    return "\n".join(json.dumps(lichess(id=f"g{i}", moves=LONG)) for i in range(count))


def runner(db, tmp_path, handler=lambda r: httpx2.Response(500), **options):
    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    return jobs.Runner(db, engine.Installer(tmp_path / "engine", client), client, workers=2, **options)


class FakeEngine:
    """Sostituisce Stockfish dove conta solo la gestione del job."""

    def close(self):
        pass


@pytest.fixture
def fake(monkeypatch, tmp_path):
    analysed = []
    monkeypatch.setenv("LOLLOCHESS_STOCKFISH", __file__)
    monkeypatch.setattr(engine, "start", lambda path, background: FakeEngine())

    def analyse(process, game, stop):
        analysed.append(game.id)
        return {"counts": {"user": {}, "opponent": {}}, "moments": []}

    monkeypatch.setattr(jobs, "analyse_game", analyse)
    return analysed


def test_same_request_reuses_the_active_job(db):
    first, new = db.create_job("lichess", "Anna", 50)
    second, again = db.create_job("lichess", "anna", 50)
    assert new and not again and first.id == second.id


def test_incremental_import(db, tmp_path, fake):
    handled = runner(db, tmp_path, lambda r: httpx2.Response(200, text=ndjson(3)))
    db.create_job("lichess", "anna", 3)
    handled.run(db.claim_job(handled.owner))
    assert sorted(fake) == ["lichess-g0-b", "lichess-g1-b", "lichess-g2-b"]
    handled = runner(db, tmp_path, lambda r: httpx2.Response(200, text=ndjson(5)))
    job, _ = db.create_job("lichess", "anna", 5)
    handled.run(db.claim_job(handled.owner))
    assert sorted(fake[3:]) == ["lichess-g3-b", "lichess-g4-b"]
    status = db.job(job.id)
    assert (status.status, status.total, status.reused, status.analyzed) == ("done", 5, 3, 5)


def test_failures_are_reported(db, tmp_path):
    handled = runner(db, tmp_path, lambda r: httpx2.Response(404))
    job, _ = db.create_job("lichess", "nessuno", 5)
    handled.run(db.claim_job(handled.owner))
    status = db.job(job.id)
    assert status.status == "failed" and "non trova l'utente" in view.job_status(status)[0]


def test_zero_games(db, tmp_path):
    handled = runner(db, tmp_path, lambda r: httpx2.Response(200, text=""))
    job, _ = db.create_job("lichess", "anna", 5)
    handled.run(db.claim_job(handled.owner))
    assert "nessuna partita da analizzare" in view.job_status(db.job(job.id))[0]


def test_one_broken_game_does_not_stop_the_others(db, tmp_path, fake, monkeypatch):
    def analyse(process, game, stop):
        if game.id == "lichess-g1-b":
            raise chess.engine.EngineTerminatedError("crash")
        return {"counts": {"user": {}, "opponent": {}}, "moments": []}

    monkeypatch.setattr(jobs, "analyse_game", analyse)
    handled = runner(db, tmp_path, lambda r: httpx2.Response(200, text=ndjson(3)))
    job, _ = db.create_job("lichess", "anna", 3)
    handled.run(db.claim_job(handled.owner))
    status = db.job(job.id)
    assert (status.status, status.analyzed, status.failed) == ("done", 2, 1)


def test_live_lease_is_respected_and_expired_one_is_taken(db):
    db.create_job("lichess", "anna", 5)
    assert db.claim_job("uno")
    assert db.claim_job("due") is None
    with db.transaction() as connection:
        connection.execute("UPDATE jobs SET lease_until = ?", (time.time() - 1,))
    job = db.claim_job("due")
    assert job and not db.renew_lease(job.id, "uno", 1) and not db.update_job(job.id, "uno", status="failed")


def test_clean_close_releases_the_job_and_resume_skips_finished_games(db, tmp_path, fake, monkeypatch):
    started = threading.Event()

    def slow(process, game, stop):
        started.set()
        if game.id != "lichess-g3-b" and stop.wait(20):
            raise jobs.Interrupted
        return {"counts": {"user": {}, "opponent": {}}, "moments": [], "by": "primo"}

    resumed = jobs.analyse_game
    monkeypatch.setattr(jobs, "analyse_game", slow)
    job, _ = db.create_job("lichess", "anna", 4)
    db.add_games(job.id, games(4), {})
    first = runner(db, tmp_path)
    first.start()
    assert started.wait(5)
    while db.job(job.id).analyzed < 1:
        time.sleep(0.02)
    first.close()
    assert not first.thread.is_alive()
    status = db.job(job.id)
    assert (status.status, status.lease_until, status.analyzed) == ("running", 0, 1)

    monkeypatch.setattr(jobs, "analyse_game", resumed)
    second = runner(db, tmp_path)
    second.start()
    while db.job(job.id).status != "done":
        time.sleep(0.02)
    second.close()
    assert sorted(fake) == ["lichess-g0-b", "lichess-g1-b", "lichess-g2-b"]
    assert db.game("lichess-g3-b").analysis["by"] == "primo"


@needs_engine
def test_killed_server_resumes_in_a_new_process(tmp_path):
    db = Database(tmp_path / "lollochess.db")
    job, _ = db.create_job("lichess", "anna", 6)
    db.add_games(job.id, games(6), {})
    server = Path(__file__).parents[1] / "src" / "server.py"
    env = {"LOLLOCHESS_HOME": str(tmp_path), "LOLLOCHESS_STOCKFISH": STOCKFISH, "LOLLOCHESS_WORKERS": "1"}

    def start():
        return subprocess.Popen([sys.executable, server], env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)

    def wait(condition):
        deadline = time.time() + 45
        while not condition(db.job(job.id)):
            assert time.time() < deadline, db.job(job.id)
            time.sleep(0.02)

    first = start()
    wait(lambda j: j.analyzed >= 2)
    first.send_signal(signal.SIGKILL)
    first.wait()
    interrupted = db.job(job.id)
    assert interrupted.status == "running" and 2 <= interrupted.analyzed < 6
    done_before = {g.id: g.analysis for g in db.list_games(GameFilter(), 50, 0)[1] if g.analysis}
    with db.transaction() as connection:  # evita di aspettare i 30 secondi della prenotazione
        connection.execute("UPDATE jobs SET lease_until = 0")
    second = start()
    wait(lambda j: j.status == "done")
    second.stdin.close()
    assert second.wait(10) == 0
    after = {g.id: g.analysis for g in db.list_games(GameFilter(), 50, 0)[1]}
    assert len(after) == 6 and all(after[key] == value for key, value in done_before.items())


@needs_engine
def test_real_analysis_finds_the_lost_queen():
    game, analysis = analysed_blunder_game()
    assert len(analysis["evals"]) == len(game.moves) + 1
    facts = {m["played"]: m for m in view.all_moments(game_with(game, analysis))}
    blunder = facts["b5"]
    assert blunder["judgement"] == "blunder" and blunder["depth"] == 18
    assert blunder["move"] == "4... b5" and blunder["clock_after_move"] == "2:40"
    assert blunder["punishing_line"].startswith("5. Nxf6+")
    assert "hanging_piece" in {m["code"] for m in blunder["motifs"]}
    assert blunder["win_after"] < 10 < blunder["win_before"]  # dal punto di vista del Nero
    assert not any(analysis["judgements"][m["ply"]] is None for m in analysis["moments"])


def game_with(game, analysis):
    from dataclasses import replace

    return replace(game, analysis=analysis)


def test_download_with_wrong_checksum_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("LOLLOCHESS_STOCKFISH", raising=False)
    client = httpx2.Client(transport=httpx2.MockTransport(lambda r: httpx2.Response(200, content=b"virus")))
    installer = engine.Installer(tmp_path, client)
    with pytest.raises(engine.EngineError, match="impronta"):
        installer.ensure()
    assert installer.find() is None and list(tmp_path.rglob("*.exe")) == []


@pytest.mark.skipif(os.name != "posix", reason="su Windows i permessi vengono dalla cartella dell'utente")
def test_other_users_of_the_computer_cannot_read_the_data(tmp_path):
    folder = tmp_path / "dati"
    Database(folder / "lollochess.db")
    assert folder.stat().st_mode & 0o077 == 0
