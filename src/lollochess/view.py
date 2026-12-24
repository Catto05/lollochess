"""Trasforma i dati salvati nei fatti per Claude (testo e JSON) e per la scacchiera."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import chess

from . import motifs
from .analysis import san_line
from .db import GameFilter, GameRecord, Job
from .scoring import Evaluation

JUDGEMENTS = {"inaccuracy": "imprecisione", "mistake": "errore", "blunder": "errore grave"}
PHASES = {"opening": "apertura", "middlegame": "mediogioco", "endgame": "finale"}
RESULTS = {"win": "vittoria", "loss": "sconfitta", "draw": "patta"}
COLORS = {"white": "Bianco", "black": "Nero"}
SITES = {"chesscom": "Chess.com", "lichess": "Lichess", "lollochess": "LolloChess"}
RULE = (
    "Usa solo le valutazioni, le mosse e le varianti scritte qui. "
    "Per qualsiasi altra posizione o mossa chiama analyze_position."
)


def text_board(board: chess.Board) -> str:
    rows = str(board).splitlines()
    return "\n".join([f"{8 - i} {row}" for i, row in enumerate(rows)] + ["  a b c d e f g h"])


def legal_dests(board: chess.Board) -> dict[str, list[str]]:
    dests: dict[str, list[str]] = {}
    for move in board.legal_moves:
        targets = dests.setdefault(chess.square_name(move.from_square), [])
        target = chess.square_name(move.to_square)
        if target not in targets:  # le quattro promozioni hanno la stessa casa di arrivo
            targets.append(target)
    return dests


def _date(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%d")


def _clock(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


def move_label(ply: int, san: str) -> str:
    return f"{ply // 2 + 1}{'.' if ply % 2 == 0 else '...'} {san}"


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{label}: {counts.get(code, 0)}" for code, label in JUDGEMENTS.items())


def game_summary(game: GameRecord) -> dict[str, Any]:
    return {
        "game_id": game.id,
        "platform": SITES[game.platform],
        "date": _date(game.played_at),
        "white": game.white,
        "black": game.black,
        "white_rating": game.white_rating,
        "black_rating": game.black_rating,
        "user": game.username,
        "user_color": game.user_color,
        "result": game.result,
        "termination": game.termination,
        "time_class": game.time_class,
        "time_control": game.time_control,
        "eco": game.eco,
        "opening": game.opening,
        "moves": (len(game.moves) + 1) // 2,
        "url": game.url,
        "analyzed": game.analysis is not None,
        "errors": game.analysis["counts"]["user"] if game.analysis else None,
    }


def boards(game: GameRecord) -> list[chess.Board]:
    board = chess.Board()
    found = [board.copy()]
    for uci in game.moves:
        board.push_uci(uci)
        found.append(board.copy())
    return found


def moment_facts(game: GameRecord, moment: dict[str, Any], before: chess.Board) -> dict[str, Any]:
    """Tutto ciò che serve a spiegare un errore, già in SAN."""
    assert game.analysis
    ply = moment["ply"]
    user = game.user_color == "white"
    played = chess.Move.from_uci(game.moves[ply])
    after = before.copy()
    after.push(played)
    best_line = [chess.Move.from_uci(uci) for uci in moment["best_line"]]
    refutation = [chess.Move.from_uci(uci) for uci in moment["refutation"]]
    eval_before = Evaluation.from_json(game.analysis["evals"][ply])
    eval_after = Evaluation.from_json(game.analysis["evals"][ply + 1])
    return {
        "ply": ply,
        "move": move_label(ply, before.san(played)),
        "judgement": moment["judgement"],
        "judgement_label": JUDGEMENTS[moment["judgement"]],
        "fen_before": before.fen(),
        "played": before.san(played),
        "played_uci": played.uci(),
        "best": before.san(best_line[0]),
        "best_uci": best_line[0].uci(),
        "best_line": san_line(before, best_line),
        "punishing_line": san_line(after, refutation),
        "eval_before": eval_before.text,
        "eval_after": eval_after.text,
        "win_before": round(eval_before.win(user), 1),
        "win_after": round(eval_after.win(user), 1),
        "win_loss": moment["loss"],
        "phase": PHASES[moment["phase"]],
        "clock_after_move": _clock(moment["clock"]),
        "motifs": motifs.detect(before, played, best_line, refutation, eval_before, eval_after),
        "depth": game.analysis["deep_depth"],
    }


def all_moments(game: GameRecord) -> list[dict[str, Any]]:
    assert game.analysis
    positions = boards(game)
    return [moment_facts(game, moment, positions[moment["ply"]]) for moment in game.analysis["moments"]]


def _moment_text(facts: dict[str, Any], number: int) -> str:
    found = "; ".join(f"{m['label']}: {m['detail']}" for m in facts["motifs"]) or (
        "nessuno riconosciuto, e le varianti non mostrano materiale perso"
    )
    lines = [
        f"{number}. {facts['move']} ({facts['judgement_label']}, {facts['phase']}, ply {facts['ply']})",
        f"   FEN prima: {facts['fen_before']}",
        f"   Giocata: {facts['played']}. Migliore: {facts['best']}. Variante migliore: {facts['best_line']}",
        f"   Valutazione: da {facts['eval_before']} a {facts['eval_after']} (vista dal Bianco). "
        f"Probabilità di vittoria dell'utente: da {facts['win_before']}% a {facts['win_after']}%",
    ]
    if facts["punishing_line"]:
        lines.append(f"   Seguito dopo la mossa giocata: {facts['punishing_line']}")
    lines.append(f"   Motivi tattici: {found}")
    if facts["clock_after_move"]:
        lines.append(f"   Tempo rimasto dopo la mossa: {facts['clock_after_move']}")
    return "\n".join(lines)


def _heading(game: GameRecord) -> str:
    def player(name: str, rating: int | None) -> str:
        return f"{name} ({rating})" if rating else name

    return (
        f"{player(game.white, game.white_rating)} - {player(game.black, game.black_rating)}, "
        f"{_date(game.played_at)}, {SITES[game.platform]}, {game.time_class or 'tempo sconosciuto'}"
    )


def review(game: GameRecord, ply: int | None = None) -> tuple[str, dict[str, Any]]:
    """Con `ply` la scacchiera si apre su quella posizione invece che sul primo errore."""
    assert game.analysis
    moments = all_moments(game)
    positions = boards(game)
    analysis = game.analysis
    lines = [
        f"Partita {game.id}: {_heading(game)}",
        f"L'utente è {game.username}, con il {COLORS[game.user_color]}. "
        f"Risultato: {RESULTS[game.result]} ({game.termination}). Mosse: {(len(game.moves) + 1) // 2}.",
        f"Apertura: {game.eco or '?'} {game.opening or 'non riconosciuta'}",
        f"Errori dell'utente: {_counts(analysis['counts']['user'])}.",
        f"Errori dell'avversario (solo passata veloce): {_counts(analysis['counts']['opponent'])}.",
        f"Fonte: {analysis['engine']}, profondità {analysis['fast_depth']} su tutte le mosse "
        f"e {analysis['deep_depth']} sui momenti critici dell'utente.",
        "",
        "Momenti critici:" if moments else "Nessun errore dell'utente sopra la soglia di imprecisione.",
        *(_moment_text(facts, number) for number, facts in enumerate(moments, 1)),
        "",
        f"FEN finale: {positions[-1].fen()}",
        text_board(positions[-1]),
        "",
        RULE,
    ]
    return "\n".join(lines), {
        "view": "review",
        "start_ply": ply,
        **game_summary(game),
        "moments": moments,
    }


def review_board(game: GameRecord) -> dict[str, Any]:
    """Dati completi per la scacchiera: una voce per ogni posizione."""
    assert game.analysis
    positions = boards(game)
    analysis = game.analysis
    entries = []
    for index, board in enumerate(positions):
        evaluation = Evaluation.from_json(analysis["evals"][index])
        previous = positions[index - 1] if index else None
        entries.append(
            {
                "fen": board.fen(),
                "turn": "white" if board.turn else "black",
                "check": board.is_check(),
                "dests": legal_dests(board),
                "uci": game.moves[index - 1] if index else None,
                "san": previous.san(chess.Move.from_uci(game.moves[index - 1])) if previous else None,
                "judgement": analysis["judgements"][index - 1] if index else None,
                "eval": evaluation.text,
                "win_white": round(evaluation.win_white, 1),
                "best": analysis["best"][index],
                "depth": analysis["depths"][index],
            }
        )
    return {**game_summary(game), "title": _heading(game), "positions": entries, "moments": all_moments(game)}


def study_game(game: GameRecord) -> dict[str, Any]:
    """Partita completa in forma compatta: la pagina di studio ricostruisce da sé le posizioni."""
    assert game.analysis
    evaluations = [Evaluation.from_json(value) for value in game.analysis["evals"]]
    return {
        **game_summary(game),
        "uci": game.moves,
        "evals": [[value.text, round(value.win_white, 1)] for value in evaluations],
        "judgements": game.analysis["judgements"],
        "moments": all_moments(game),
    }


def position(board: chess.Board, result: dict[str, Any], engine: str) -> tuple[str, dict[str, Any]]:
    evaluation: Evaluation = result["evaluation"]
    mover = "white" if board.turn else "black"
    lines = [
        {
            "move": board.san(line["moves"][0]),
            "uci": line["moves"][0].uci(),
            "line": san_line(board, line["moves"]),
            "eval": line["evaluation"].text,
            "win_mover": round(line["evaluation"].win(board.turn), 1),
        }
        for line in result["lines"]
    ]
    text = [f"FEN: {board.fen()}", text_board(board)]
    if result["depth"] is None:
        text.append(f"Partita finita: {evaluation.text if evaluation.mate == 0 else 'patta'}.")
    else:
        text += [
            f"Tocca al {COLORS[mover]}. Valutazione: {evaluation.text} (vista dal Bianco). "
            f"Probabilità di vittoria di chi muove: {evaluation.win(board.turn):.1f}%",
            f"Fonte: {engine}, profondità {result['depth']}.",
            "Mosse migliori, in ordine:",
            *(f"{n}. {line['move']} ({line['eval']}): {line['line']}" for n, line in enumerate(lines, 1)),
        ]
    text += ["", RULE]
    return "\n".join(text), {
        "view": "position",
        "fen": board.fen(),
        "turn": mover,
        "check": board.is_check(),
        "dests": legal_dests(board),
        "eval": evaluation.text,
        "win_white": round(evaluation.win_white, 1),
        "depth": result["depth"],
        "finished": result["depth"] is None,
        "lines": lines,
    }


def game_list(total: int, games: list[GameRecord], where: GameFilter, offset: int) -> tuple[str, dict[str, Any]]:
    if not games:
        text = "Nessuna partita corrisponde ai filtri." if any(vars(where).values()) else "Nessuna partita importata."
        if total:
            text = f"Pagina vuota: le partite trovate sono {total}."
        return text, {"total": total, "offset": offset, "games": []}
    lines = [f"Partite {offset + 1}-{offset + len(games)} di {total}, dalla più recente:"]
    for game in games:
        errors = _counts(game.analysis["counts"]["user"]) if game.analysis else "non ancora analizzata"
        if game.analysis_error:
            errors = "analisi non riuscita"
        lines.append(
            f"- {game.id}: {_heading(game)}. {game.username} con il {COLORS[game.user_color]}, "
            f"{RESULTS[game.result]}. {game.opening or 'Apertura non riconosciuta'}. {errors}"
        )
    return "\n".join(lines), {"total": total, "offset": offset, "games": [game_summary(game) for game in games]}


def job_status(job: Job) -> tuple[str, dict[str, Any]]:
    new = job.total - job.reused
    done_new = max(0, job.analyzed - job.reused)
    data: dict[str, Any] = {
        "job_id": job.id,
        "platform": SITES[job.platform],
        "username": job.username,
        "requested": job.count,
        "status": job.status,
        "phase": job.phase,
        "found": job.total,
        "already_analyzed": job.reused,
        "analyzed": job.analyzed,
        "failed": job.failed,
        "skipped": job.skipped,
        "analysis_seconds": round(job.analysis_seconds, 1),
        "workers": job.workers,
        "error": job.error,
    }
    skipped = ", ".join(f"{reason}: {n}" for reason, n in job.skipped.items())
    excluded = f" Partite escluse: {skipped}." if skipped else ""
    head = f"Import {job.id} ({SITES[job.platform]}, {job.username}): "
    if job.status == "failed":
        text = f"{head}non riuscito. {job.error}"
    elif job.status == "done" and not job.total:
        text = f"{head}finito, ma non c'è nessuna partita da analizzare.{excluded}"
    elif job.status == "done":
        text = f"{head}finito. Partite: {job.total}, di cui {job.reused} già analizzate prima.{excluded}"
        if done_new:
            text += (
                f" Tempo di analisi misurato: {job.analysis_seconds:.0f} s per {done_new} partite"
                f" con {job.workers} processi Stockfish."
            )
        if job.failed:
            text += f" Analisi non riuscite: {job.failed}."
        if job.total < job.count:
            text += f" Ne erano state chieste {job.count}: non ce ne sono altre valide."
    elif job.phase == "analyzing":
        text = f"{head}analizzate {job.analyzed} partite su {job.total}.{excluded}"
        if done_new >= 3:
            remaining = job.analysis_seconds / done_new * (new - done_new - job.failed)
            data["estimated_seconds_left"] = round(remaining)
            text += f" Stima dal ritmo misurato finora: ancora circa {max(1, round(remaining / 60))} min."
    else:
        text = f"{head}{job.detail or 'in attesa di partire'}."
    if job.active:
        text += " Prosegue in background: ricontrolla quando l'utente lo chiede, non in continuazione."
    return text, data
