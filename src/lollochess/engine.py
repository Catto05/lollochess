"""Stockfish: installazione verificata e avvio dei processi."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import chess
import chess.engine
import httpx2

from .analysis import analyse_position

T = TypeVar("T")

RELEASE = "https://github.com/official-stockfish/Stockfish/releases/download/sf_19"


@dataclass(frozen=True)
class Build:
    archive: str
    member: str
    sha256: str


BUILDS = {
    "win32": Build(
        "stockfish-windows-x86-64-universal.zip",
        "stockfish/stockfish-windows-x86-64-universal.exe",
        "3c8bf1f9ea66a09350a40df4f632288285ac206d99f33ab5842c408fc30b48a7",
    ),
    "darwin": Build(
        "stockfish-macos-universal.tar.gz",
        "stockfish/stockfish-macos-universal",
        "a1f0e3bcc5a6927a11fe6fc8e54a779754645f3c2bae2cf13420fd1957adaa77",
    ),
    "linux": Build(
        "stockfish-linux-x86-64-universal.tar.gz",
        "stockfish/stockfish-linux-x86-64-universal",
        "9defc0d4e55d49c65a6d042f3e571a39fcea499ade6dbe741b53b8c65e03611f",
    ),
}


class EngineError(Exception):
    """Stockfish non è disponibile."""


def default_workers() -> int:
    """Metà dei core logici: circa i core fisici, così il PC resta utilizzabile."""
    override = os.environ.get("LOLLOCHESS_WORKERS", "")
    if override.isdigit() and int(override) > 0:
        return int(override)
    return max(1, (os.cpu_count() or 2) // 2)


def download(
    client: httpx2.Client,
    url: str,
    path: Path,
    sha256: str,
    label: str,
    progress: Callable[[str], None] = lambda text: None,
) -> None:
    """Scarica un file e lo rifiuta se l'impronta non è quella attesa."""
    digest = hashlib.sha256()
    with client.stream("GET", url, follow_redirects=True) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length", 0))
        done, shown = 0, -1
        with path.open("wb") as file:
            for chunk in response.iter_bytes(1 << 20):
                file.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                percent = done * 100 // total if total else 0
                if percent >= shown + 5:
                    shown = percent
                    progress(f"Scarico {label}: {done >> 20} MB" + (f" su {total >> 20}" if total else ""))
    if digest.hexdigest() != sha256:
        raise EngineError(f"Il file di {label} scaricato non corrisponde all'impronta attesa: non lo uso.")


class Installer:
    """Scarica Stockfish al primo uso e ne controlla l'impronta SHA-256."""

    def __init__(self, folder: Path, client: httpx2.Client) -> None:
        self.folder, self.client = folder, client
        self.lock = threading.Lock()
        self.background: threading.Thread | None = None
        self.error: str | None = None

    def find(self) -> Path | None:
        if override := os.environ.get("LOLLOCHESS_STOCKFISH"):
            path = Path(override)
        else:
            path = self.folder / "sf_19" / ("stockfish.exe" if sys.platform == "win32" else "stockfish")
        return path if path.is_file() else None

    def ensure(self, progress: Callable[[str], None] = lambda text: None) -> Path:
        with self.lock:
            return self.find() or self._install(progress)

    def ensure_in_background(self) -> None:
        if self.background is None or not self.background.is_alive():
            self.error = None
            self.background = threading.Thread(target=self._quiet_install, daemon=True)
            self.background.start()

    def _quiet_install(self) -> None:
        try:
            self.ensure()
        except EngineError as exc:
            self.error = str(exc)

    def _install(self, progress: Callable[[str], None]) -> Path:
        if os.environ.get("LOLLOCHESS_STOCKFISH"):
            raise EngineError("Il percorso in LOLLOCHESS_STOCKFISH non esiste.")
        build = BUILDS.get(sys.platform)
        if build is None:
            raise EngineError(f"Nessuna versione di Stockfish prevista per {sys.platform}.")
        target = self.folder / "sf_19" / ("stockfish.exe" if sys.platform == "win32" else "stockfish")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(dir=self.folder) as temporary:
                archive = Path(temporary) / build.archive
                download(self.client, f"{RELEASE}/{build.archive}", archive, build.sha256, "Stockfish 19", progress)
                binary = Path(temporary) / "stockfish"
                self._extract(archive, build.member, binary)
                binary.chmod(0o755)
                try:
                    os.replace(binary, target)
                except PermissionError:
                    # Su Windows un altro processo può averlo già installato e avviato.
                    if not target.is_file():
                        raise
        except httpx2.HTTPError as exc:
            raise EngineError(f"Download di Stockfish non riuscito ({type(exc).__name__}). Controlla internet.") from exc
        except (OSError, zipfile.BadZipFile, tarfile.TarError, KeyError) as exc:
            raise EngineError(f"Installazione di Stockfish non riuscita: {exc}") from exc
        return target

    @staticmethod
    def _extract(archive: Path, member: str, target: Path) -> None:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as file, file.open(member) as source:
                Installer._copy(source, target)
        else:
            with tarfile.open(archive) as file:
                source = file.extractfile(member)
                if source is None:
                    raise KeyError(member)
                with source:
                    Installer._copy(source, target)

    @staticmethod
    def _copy(source, target: Path) -> None:
        with target.open("wb") as file:
            while chunk := source.read(1 << 20):
                file.write(chunk)


def start(path: Path, *, background: bool, hash_mb: int = 32) -> chess.engine.SimpleEngine:
    """Un processo Stockfish con un solo thread. In background ha priorità ridotta."""
    options: dict = {"stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | (
            subprocess.BELOW_NORMAL_PRIORITY_CLASS if background else 0
        )
    try:
        engine = chess.engine.SimpleEngine.popen_uci(str(path), timeout=30, **options)
        engine.configure({"Threads": 1, "Hash": hash_mb})
    except (OSError, chess.engine.EngineError, TimeoutError) as exc:
        raise EngineError(f"Stockfish non si avvia: {exc or type(exc).__name__}") from exc
    return engine


class PositionEngine:
    """Uno Stockfish sempre pronto per le posizioni singole, una richiesta alla volta."""

    def __init__(self, installer: Installer) -> None:
        self.installer = installer
        self.lock = threading.Lock()
        self.engine: chess.engine.SimpleEngine | None = None

    def use(self, action: Callable[[chess.engine.SimpleEngine], T]) -> T:
        path = self.installer.find()
        if path is None:
            if self.installer.error:
                message, self.installer.error = self.installer.error, None
                raise EngineError(message)
            self.installer.ensure_in_background()
            raise EngineError("Sto scaricando Stockfish, serve solo la prima volta. Riprova tra un minuto.")
        with self.lock:
            for attempt in (1, 2):
                try:
                    self.engine = self.engine or start(path, background=False)
                    return action(self.engine)
                except chess.engine.EngineError as exc:
                    self._close()
                    if attempt == 2:
                        raise EngineError(f"Stockfish si è interrotto: {exc}") from exc
        raise AssertionError("irraggiungibile")

    def analyse(self, board: chess.Board, *, depth: int, seconds: float) -> tuple[dict[str, Any], str]:
        return self.use(
            lambda engine: (
                analyse_position(engine, board, depth=depth, seconds=seconds, lines=3),
                engine.id.get("name", "Stockfish"),
            )
        )

    def _close(self) -> None:
        if self.engine:
            self.engine.close()
            self.engine = None

    def close(self) -> None:
        with self.lock:
            self._close()
