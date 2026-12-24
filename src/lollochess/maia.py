"""Maia-3 in NumPy: prevede la mossa che giocherebbe una persona di un certo livello.

Riscrittura della sola inferenza di https://github.com/CSSLab/maia3 (AGPL-3.0, CSSLab, Università di
Toronto), limitata alla testa delle mosse e alla configurazione "Maia3 5M". Questo file resta quindi
sotto AGPL-3.0, che la sezione 13 della GPL-3.0 permette di combinare con il resto del progetto.
Evita PyTorch, che su Windows peserebbe oltre 100 MB. I pesi non sono inclusi: si scaricano al primo uso.
"""

from __future__ import annotations

import math
import os
import pickle
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

import chess
import numpy as np

REVISION = "b6559de2398d7140b985f28fd2c19fb5e47ddabe"
WEIGHTS_URL = f"https://huggingface.co/UofTCSSLab/Maia3-5M/resolve/{REVISION}/maia3-5m.pt"
WEIGHTS_SHA256 = "ba14208b2992d85502f5fb501934abf6aaaeb355e9f3fdf90e326911f562524f"
NAME = "Maia-3 5M"

HISTORY, BLOCKS, HEADS, GAB = 8, 8, 8, 64
MAX_ELO = 5000
PROMOTIONS = (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT)

Weights = dict[str, np.ndarray]


class _TensorReader(pickle.Unpickler):
    """Legge un checkpoint di soli tensori: ogni altra classe viene rifiutata, quindi non esegue codice."""

    def __init__(self, archive: zipfile.ZipFile, folder: str) -> None:
        super().__init__(archive.open(f"{folder}/data.pkl"))
        self.archive, self.folder = archive, folder

    def find_class(self, module: str, name: str) -> Any:
        allowed = {
            ("collections", "OrderedDict"): OrderedDict,
            ("torch", "FloatStorage"): np.dtype("<f4"),
            ("torch._utils", "_rebuild_tensor_v2"): self._tensor,
        }
        if (module, name) not in allowed:
            raise pickle.UnpicklingError(f"classe non ammessa: {module}.{name}")
        return allowed[module, name]

    def persistent_load(self, pid: Any) -> np.ndarray:
        _, dtype, key, _, _ = pid
        return np.frombuffer(self.archive.read(f"{self.folder}/data/{key}"), dtype=dtype)

    @staticmethod
    def _tensor(storage: np.ndarray, offset: int, shape: tuple, stride: tuple, *_: Any) -> np.ndarray:
        steps = tuple(step * storage.itemsize for step in stride)
        return np.ascontiguousarray(np.lib.stride_tricks.as_strided(storage[offset:], shape, steps))


def load_weights(path: Path) -> Weights:
    with zipfile.ZipFile(path) as archive:
        folder = next(name for name in archive.namelist() if name.endswith("/data.pkl")).rsplit("/", 1)[0]
        return dict(_TensorReader(archive, folder).load())


def _erf(x: np.ndarray) -> np.ndarray:
    """Approssimazione di Chebyshev (Numerical Recipes, erfc), errore relativo sotto 1,2e-7."""
    t = 1.0 / (1.0 + 0.5 * np.abs(x))
    coefficients = (
        -1.26551223, 1.00002368, 0.37409196, 0.09678418, -0.18628806,
        0.27886807, -1.13520398, 1.48851587, -0.82215223, 0.17087277,
    )  # fmt: skip
    total = np.zeros_like(t)
    for value in reversed(coefficients):
        total = total * t + value
    complement = t * np.exp(-x * x + total)
    return np.where(x >= 0, 1.0 - complement, complement - 1.0)


def _gelu(x: np.ndarray) -> np.ndarray:
    return 0.5 * x * (1.0 + _erf(x / math.sqrt(2.0)))


def _layer_norm(x: np.ndarray, weights: Weights, name: str) -> np.ndarray:
    centred = x - x.mean(-1, keepdims=True)
    scale = np.sqrt((centred * centred).mean(-1, keepdims=True) + 1e-5)
    return centred / scale * weights[f"{name}.weight"] + weights[f"{name}.bias"]


def _rms_norm(x: np.ndarray, weights: Weights, name: str) -> np.ndarray:
    scale = np.sqrt((x * x).mean(-1, keepdims=True) + np.finfo(np.float32).eps)
    return x / scale * weights[f"{name}.weight"]


def _linear(x: np.ndarray, weights: Weights, name: str) -> np.ndarray:
    return x @ weights[f"{name}.weight"].T + weights[f"{name}.bias"]


def _softmax(x: np.ndarray) -> np.ndarray:
    exponent = np.exp(x - x.max(-1, keepdims=True))
    return exponent / exponent.sum(-1, keepdims=True)


def _planes(board: chess.Board) -> np.ndarray:
    """64 case per 12 tipi di pezzo, viste da chi muove (la scacchiera è ribaltata per il Nero)."""
    if board.turn == chess.BLACK:
        board = board.mirror()
    planes = np.zeros((64, 12), dtype=np.float32)
    for square, piece in board.piece_map().items():
        planes[square, piece.piece_type - 1 + (0 if piece.color else 6)] = 1
    return planes


def _elo(weights: Weights, elo: float) -> np.ndarray:
    share = min(MAX_ELO, max(0, elo)) / MAX_ELO
    return share * weights["elo_embedding_low.weight"][0] + (1 - share) * weights["elo_embedding_high.weight"][0]


def _attention(x: np.ndarray, weights: Weights, name: str) -> np.ndarray:
    size = x.shape[1] // HEADS
    # Pregiudizio geometrico: quanto ogni casa guarda le altre dipende dalla posizione intera.
    bias = _gelu(_linear(x.mean(0), weights, f"{name}.sm2"))
    bias = _gelu(_linear(_layer_norm(bias, weights, f"{name}.ln1"), weights, f"{name}.sm3"))
    bias = _layer_norm(bias, weights, f"{name}.ln2").reshape(HEADS, GAB)
    bias = (bias @ weights["smolgen_shared_weight"].T).reshape(HEADS, 64, 64)
    projected = x @ weights[f"{name}.mha.in_proj_weight"].T
    query, key, value = (part.reshape(64, HEADS, size).transpose(1, 0, 2) for part in np.split(projected, 3, axis=1))
    mixed = _softmax(query @ key.transpose(0, 2, 1) / math.sqrt(size) + bias) @ value
    return mixed.transpose(1, 0, 2).reshape(64, -1) @ weights[f"{name}.mha.out_proj.weight"].T


class Maia:
    def __init__(self, path: Path) -> None:
        self.weights = load_weights(path)

    def policy(self, board: chess.Board, elo: float, opponent_elo: float) -> dict[chess.Move, float]:
        """Probabilità di ogni mossa legale per un giocatore `elo` contro `opponent_elo` (Lichess blitz).

        Usa le ultime mosse contenute in `board`, perché il modello guarda anche come si è arrivati lì."""
        w = self.weights
        past, history = board.copy(), [_planes(board)]
        while past.move_stack and len(history) < HISTORY:
            past.pop()
            history.insert(0, _planes(past))
        history = [history[0]] * (HISTORY - len(history)) + history
        ratings = np.concatenate([_elo(w, elo), _elo(w, opponent_elo)])
        x = np.concatenate([*history, np.tile(ratings, (64, 1))], axis=1).astype(np.float32)
        x = _linear(x, w, "token_projection")
        for index in range(BLOCKS):
            layer = f"transformer.layers.{index}"
            x = _rms_norm(x + _attention(x, w, f"{layer}.self_attn"), w, f"{layer}.norm1")
            hidden = _gelu(_linear(x, w, f"{layer}.linear1"))
            x = _rms_norm(x + _linear(hidden, w, f"{layer}.linear2"), w, f"{layer}.norm2")
        x = _layer_norm(x, w, "transformer.norm")
        origin, target = x @ w["proj_sq_from.weight"].T, x @ w["proj_sq_to.weight"].T
        root = math.sqrt(origin.shape[1])
        scores = origin @ target.T / root
        promotion = target[56:] @ w["promo_bias_proj.weight"].T * root

        moves = list(board.legal_moves)
        logits = []
        for move in moves:
            flip = 0 if board.turn else 56  # le case del Nero vanno ribaltate come la scacchiera
            start, end = move.from_square ^ flip, move.to_square ^ flip
            score = float(scores[start, end])
            if move.promotion:
                score += float(promotion[end - 56, PROMOTIONS.index(move.promotion)])
            logits.append(score)
        return dict(zip(moves, _softmax(np.array(logits)).tolist(), strict=True)) if moves else {}


def weights_path(folder: Path) -> Path:
    override = os.environ.get("LOLLOCHESS_MAIA")
    return Path(override) if override else folder / "maia3-5m.pt"
