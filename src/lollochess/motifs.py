"""Motivi tattici riconosciuti con regole semplici sulle varianti del motore.

Sono fatti verificabili sulla scacchiera, non giudizi. Le inchiodature riconosciute
sono solo quelle sul re. Se non c'è un motivo preciso ma la variante cambia il materiale,
lo si dice in modo generico; se non cambia nemmeno quello, l'elenco resta vuoto.
I motivi si ricavano dalle varianti salvate, quindi una regola nuova vale subito anche
per le partite già analizzate.
"""

from __future__ import annotations

from collections.abc import Sequence

import chess

from .scoring import Evaluation

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}
NAMES = {
    chess.PAWN: "pedone",
    chess.KNIGHT: "cavallo",
    chess.BISHOP: "alfiere",
    chess.ROOK: "torre",
    chess.QUEEN: "donna",
    chess.KING: "re",
}


def _value(board: chess.Board, square: chess.Square) -> int:
    kind = board.piece_type_at(square)
    return VALUES[kind] if kind else 0


def _at(board: chess.Board, square: chess.Square) -> str:
    kind = board.piece_type_at(square)
    return f"{NAMES[kind] if kind else '?'} in {chess.square_name(square)}"


def exchange_gain(board: chess.Board, move: chess.Move) -> int:
    """Materiale guadagnato da una cattura se poi si continua a catturare sulla stessa casa."""
    captured = 1 if board.is_en_passant(move) else _value(board, move.to_square)
    promoted = VALUES[move.promotion] - 1 if move.promotion else 0
    after = board.copy(stack=False)
    after.push(move)
    replies = [m for m in after.legal_moves if m.to_square == move.to_square]
    if not replies:
        return captured + promoted
    reply = min(replies, key=lambda m: (_value(after, m.from_square), -(m.promotion or 0)))
    return captured + promoted - max(0, exchange_gain(after, reply))


def _wins_piece(board: chess.Board, move: chess.Move, already_won: int = 0) -> str | None:
    """`already_won` è ciò che l'altro ha appena catturato su quella casa: un cambio alla pari non conta."""
    if board.is_en_passant(move) or _value(board, move.to_square) < 3:
        return None
    if exchange_gain(board, move) - already_won < 2:
        return None
    return f"{_at(board, move.to_square)} catturabile con {board.san(move)}"


def _fork(board: chess.Board, move: chess.Move) -> str | None:
    after = board.copy(stack=False)
    after.push(move)
    square, side = move.to_square, board.turn
    if any(m.to_square == square and exchange_gain(after, m) > 0 for m in after.legal_moves):
        return None  # il pezzo che attacca si può semplicemente catturare
    own = _value(after, square)
    targets = [
        target
        for target in after.attacks(square) & after.occupied_co[not side]
        if _value(after, target) > own or (_value(after, target) >= 3 and not after.is_attacked_by(not side, target))
    ]
    if len(targets) < 2:
        return None
    targets.sort(key=lambda t: -_value(after, t))
    return f"dopo {board.san(move)} il {_at(after, square)} attacca insieme " + " e ".join(_at(after, t) for t in targets)


def _pin(board: chess.Board, move: chess.Move) -> str | None:
    after = board.copy(stack=False)
    after.push(move)
    enemy = not board.turn
    if after.piece_type_at(move.to_square) not in (chess.BISHOP, chess.ROOK, chess.QUEEN):
        return None
    if any(m.to_square == move.to_square and exchange_gain(after, m) > 0 for m in after.legal_moves):
        return None
    for square in chess.SquareSet(after.occupied_co[enemy]):
        if (
            3 <= _value(after, square) < 100
            and after.is_pinned(enemy, square)
            and not board.is_pinned(enemy, square)
            and move.to_square in after.pin(enemy, square)
        ):
            return f"dopo {board.san(move)} il pezzo avversario {_at(after, square)} è inchiodato al re"
    return None


def material_change(board: chess.Board, line: Sequence[chess.Move], side: chess.Color) -> int:
    """Materiale guadagnato (o perso, se negativo) da `side` lungo la variante, in pedoni.

    Le varianti salvate sono troncate: una cattura finale potrebbe essere ripresa, quindi non conta.
    """
    position = board.copy(stack=False)

    def balance() -> int:
        return sum(
            VALUES[kind] * (len(position.pieces(kind, side)) - len(position.pieces(kind, not side)))
            for kind in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
        )

    start = settled = balance()
    for move in line:
        capture = position.is_capture(move)
        before = balance()
        position.push(move)
        settled = before if capture and not position.is_checkmate() else balance()
    return settled - start


def _points(amount: int) -> str:
    return "un pedone" if amount == 1 else f"materiale per {amount} pedoni"


def detect(
    board: chess.Board,
    played: chess.Move,
    best_line: Sequence[chess.Move],
    refutation: Sequence[chess.Move],
    before: Evaluation,
    after: Evaluation,
) -> list[dict[str, str]]:
    """`board` è la posizione prima di `played`; `refutation` parte dalla posizione dopo."""
    mover = board.turn
    found: list[dict[str, str]] = []

    def add(code: str, label: str, detail: str | None) -> None:
        if detail:
            found.append({"code": code, "label": label, "detail": detail})

    if before.mates_for(mover) and not after.mates_for(mover):
        add("missed_mate", "matto mancato", f"c'era un matto forzato in {abs(before.mate or 0)}")
    if after.mates_for(not mover) and not before.mates_for(not mover):
        detail = "la mossa porta al matto" if after.mate == 0 else f"ora l'avversario ha matto in {abs(after.mate or 0)}"
        add("allowed_mate", "matto concesso", detail)
    if best_line:
        add("missed_capture", "cattura mancata", _wins_piece(board, best_line[0]))
        add("missed_fork", "forchetta mancata", _fork(board, best_line[0]))
        add("missed_pin", "inchiodatura mancata", _pin(board, best_line[0]))
    if refutation:
        next_board = board.copy(stack=False)
        next_board.push(played)
        won = _value(board, played.to_square) if refutation[0].to_square == played.to_square else 0
        add("hanging_piece", "pezzo in presa", _wins_piece(next_board, refutation[0], won))
        add("allowed_fork", "forchetta subita", _fork(next_board, refutation[0]))
        add("allowed_pin", "inchiodatura subita", _pin(next_board, refutation[0]))
    codes = {motif["code"] for motif in found}
    if refutation and not codes & {"allowed_mate", "hanging_piece", "allowed_fork", "allowed_pin"}:
        lost = -material_change(board, [played, *refutation], mover)
        if lost >= 1:
            code, label = ("material_lost", "materiale perso") if lost >= 2 else ("pawn_lost", "pedone perso")
            add(code, label, f"nella variante dopo la mossa giocata perdi {_points(lost)}")
    if best_line and not codes & {"missed_mate", "missed_capture", "missed_fork", "missed_pin"}:
        gained = material_change(board, best_line, mover)
        if gained >= 1:
            code, label = ("material_missed", "materiale mancato") if gained >= 2 else ("pawn_missed", "pedone mancato")
            add(code, label, f"nella variante migliore guadagni {_points(gained)}")
    if before.win(mover) >= 75 and after.win(mover) < 60:
        add(
            "wasted_advantage",
            "vantaggio sprecato",
            f"probabilità di vittoria da {before.win(mover):.0f}% a {after.win(mover):.0f}%",
        )
    return found
