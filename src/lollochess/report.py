"""Debolezze ricorrenti su più partite, con numerosità e solidità del dato.

I confronti usano due misure:
- errori ogni 100 mosse dell'utente (contano "errore" ed "errore grave", non le imprecisioni);
- punti a partita (vittoria 1, patta 0,5).
Contano solo le mosse in cui un errore era possibile: con una sola mossa legale, o con meno del
10% di probabilità di vittoria, non si possono perdere 10 punti. Contarle farebbe sembrare
buone le fasi in cui la partita è già decisa.
Ogni gruppo è confrontato con il resto delle partite o delle mosse dello stesso giocatore, non
con altri giocatori. La solidità dice quanto è improbabile che la differenza sia un caso; non
dice quale sia la causa.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


from . import view
from .db import GameRecord
from .gameinfo import phase
from .scoring import Evaluation

SMALL_GAMES = 8  # sotto questo numero di partite un gruppo non può diventare una debolezza
SMALL_REPORT = 20  # sotto questo numero di partite il report non propone debolezze
WINNING = 75.0  # probabilità di vittoria da cui un vantaggio è considerato netto (circa +3)
PLAYABLE = 10.0  # sotto questa probabilità di vittoria non si possono perdere 10 punti
QUICK_SECONDS = 5.0
RESULT_POINTS = {"win": 1.0, "draw": 0.5, "loss": 0.0}
SERIOUS = ("mistake", "blunder")
EVIDENCE = {"solid": "dato solido", "hint": "indizio", "none": "nessuna differenza chiara", "small": "campione piccolo"}
EVIDENCE["count"] = "conteggio, senza confronto"


@dataclass(frozen=True)
class PlayedMove:
    """Una mossa dell'utente con ciò che serve a raggrupparla."""

    game: GameRecord
    ply: int
    phase: str
    playable: bool  # un errore era possibile
    judgement: str | None
    clock_share: float | None  # tempo rimasto rispetto a quello iniziale
    spent: float | None  # secondi usati per la mossa
    position: str  # EPD prima della mossa
    facts: dict[str, Any] | None  # presente solo se la mossa è un errore

    @property
    def serious(self) -> bool:
        return self.judgement in SERIOUS


@dataclass
class Group:
    label: str
    games: dict[str, GameRecord] = field(default_factory=dict)
    moves: list[PlayedMove] = field(default_factory=list)

    @property
    def score(self) -> float:
        return sum(RESULT_POINTS[g.result] for g in self.games.values()) / len(self.games) if self.games else 0.0

    @property
    def errors(self) -> int:
        return sum(move.serious for move in self.moves)

    @property
    def error_rate(self) -> float:
        return 100 * self.errors / len(self.moves) if self.moves else 0.0


def _clock_settings(game: GameRecord) -> tuple[float | None, float]:
    base, _, increment = (game.time_control or "").partition("+")
    try:
        return float(base) or None, float(increment or 0)
    except ValueError:
        return None, 0.0  # per corrispondenza o senza tempo


def played_moves(game: GameRecord) -> list[PlayedMove]:
    assert game.analysis
    user = game.user_color == "white"
    evals = game.analysis["evals"]
    facts = {moment["ply"]: moment for moment in view.all_moments(game)}
    base, increment = _clock_settings(game)
    clocks = game.clocks
    found = []
    for ply, board in enumerate(view.boards(game)[:-1]):
        if board.turn != user:
            continue
        clock = clocks[ply] if ply < len(clocks) else None
        before = base if ply < 2 else clocks[ply - 2] if ply < len(clocks) else None
        # Il tempo disponibile al momento di decidere è quello prima della mossa.
        share = before / base if before is not None and base else None
        spent = max(0.0, before - clock + increment) if None not in (before, clock) else None
        playable = Evaluation.from_json(evals[ply]).win(user) >= PLAYABLE and board.legal_moves.count() > 1
        found.append(
            PlayedMove(
                game=game,
                ply=ply,
                phase=phase(board),
                playable=playable,
                judgement=game.analysis["judgements"][ply],
                clock_share=share,
                spent=spent,
                position=board.epd(),
                facts=facts.get(ply),
            )
        )
    return found


def _strength(z: float) -> str:
    return "solid" if abs(z) >= 2.6 else "hint" if abs(z) >= 1.6 else "none"


def _rate_z(group: Group, rest: Group) -> float:
    """Differenza tra due percentuali di errore, in deviazioni standard."""
    n, m = len(group.moves), len(rest.moves)
    if not n or not m:
        return 0.0
    pooled = (group.errors + rest.errors) / (n + m)
    spread = math.sqrt(pooled * (1 - pooled) * (1 / n + 1 / m))
    return (group.errors / n - rest.errors / m) / spread if spread else 0.0


def _score_z(group: Group, rest: Group) -> float:
    """Differenza tra due punteggi medi, in deviazioni standard."""
    n, m = len(group.games), len(rest.games)
    if n < 2 or m < 2:
        return 0.0
    every = [RESULT_POINTS[g.result] for g in (*group.games.values(), *rest.games.values())]
    mean = sum(every) / len(every)
    variance = sum((value - mean) ** 2 for value in every) / (len(every) - 1)
    return (group.score - rest.score) / math.sqrt(variance * (1 / n + 1 / m)) if variance else 0.0


def _example(move: PlayedMove) -> dict[str, Any]:
    assert move.facts
    return {
        "game_id": move.game.id,
        "ply": move.ply,
        "move": move.facts["move"],
        "best": move.facts["best"],
        "win_before": move.facts["win_before"],
        "win_after": move.facts["win_after"],
        "opponent": move.game.opponent,
    }


def _examples(moves: Iterable[PlayedMove], limit: int = 2) -> list[dict[str, Any]]:
    """Gli errori più costosi, al massimo uno per partita."""
    chosen: dict[str, PlayedMove] = {}
    for move in sorted((m for m in moves if m.facts), key=lambda m: -m.facts["win_loss"]):  # type: ignore[index]
        chosen.setdefault(move.game.id, move)
    return [_example(move) for move in list(chosen.values())[:limit]]


def _describe(group: Group, rest: Group, *, by_score: bool) -> dict[str, Any]:
    results = Counter(game.result for game in group.games.values())
    small = len(group.games) < SMALL_GAMES
    rate_z, score_z = _rate_z(group, rest), _score_z(group, rest)
    data: dict[str, Any] = {
        "label": group.label,
        "games": len(group.games),
        "moves": len(group.moves),
        "errors": group.errors,
        "errors_per_100_moves": round(group.error_rate, 1),
        "rest_errors_per_100_moves": round(rest.error_rate, 1) if rest.moves else None,
        "error_evidence": "small" if small else _strength(rate_z),
        "worse_errors": rate_z > 0,
        "examples": _examples(group.moves),
    }
    if by_score:
        data |= {
            "wins": results["win"],
            "draws": results["draw"],
            "losses": results["loss"],
            "score_percent": round(100 * group.score),
            "rest_score_percent": round(100 * rest.score) if rest.games else None,
            "score_evidence": "small" if small else _strength(score_z),
            "worse_score": score_z < 0,
        }
    return data


def _by_game(games: dict[str, list[PlayedMove]], key: Callable[[GameRecord], str | None]) -> list[dict[str, Any]]:
    """Gruppi di partite intere, confrontati con tutte le altre partite."""
    groups: dict[str, Group] = {}
    for moves in games.values():
        game = moves[0].game
        if label := key(game):
            group = groups.setdefault(label, Group(label))
            group.games[game.id] = game
            group.moves += [move for move in moves if move.playable]
    found = []
    for group in groups.values():
        rest = Group("resto")
        for game_id, moves in games.items():
            if game_id not in group.games:
                rest.games[game_id] = moves[0].game
                rest.moves += [move for move in moves if move.playable]
        found.append(_describe(group, rest, by_score=True))
    return sorted(found, key=lambda data: -data["games"])


def _by_move(
    moves: list[PlayedMove], key: Callable[[PlayedMove], str | None], order: Iterable[str]
) -> list[dict[str, Any]]:
    """Gruppi di mosse, confrontati con le altre mosse per cui il dato è noto."""
    groups = {label: Group(label) for label in order}
    for move in moves:
        if move.playable and (label := key(move)):
            groups[label].games[move.game.id] = move.game
            groups[label].moves.append(move)
    found = []
    for group in groups.values():
        if group.moves:
            rest = Group("resto", moves=[m for g in groups.values() if g is not group for m in g.moves])
            found.append(_describe(group, rest, by_score=False))
    return found


def _clock_label(move: PlayedMove) -> str | None:
    share = move.clock_share
    if share is None or move.phase == "opening":
        return None  # in apertura il tempo è quasi sempre pieno: si confronterebbero le fasi
    return CLOCK[0] if share > 0.5 else CLOCK[1] if share > 0.2 else CLOCK[2]


def _pace_label(move: PlayedMove) -> str | None:
    if move.spent is None or move.phase == "opening":
        return None  # in apertura è normale muovere in fretta
    return PACE[0] if move.spent < QUICK_SECONDS else PACE[1]


CLOCK = ("oltre metà", "tra 20% e metà", "sotto il 20%")
PACE = ("meno di 5 secondi", "5 secondi o più")


def _rating_label(game: GameRecord) -> str | None:
    if game.white_rating is None or game.black_rating is None:
        return None
    gap = game.black_rating - game.white_rating
    gap = gap if game.user_color == "white" else -gap
    return "più forti (oltre +100)" if gap > 100 else "più deboli (oltre -100)" if gap < -100 else "di pari livello"


def _opening_label(game: GameRecord) -> str | None:
    if not game.opening:
        return None
    return f"{game.opening.split(':')[0]} con il {view.COLORS[game.user_color]}"


def _motifs(moves: list[PlayedMove]) -> list[dict[str, Any]]:
    found: dict[str, list[PlayedMove]] = defaultdict(list)
    labels: dict[str, str] = {}
    for move in moves:
        for motif in move.facts["motifs"] if move.facts else ():
            found[motif["code"]].append(move)
            labels[motif["code"]] = motif["label"]
    return sorted(
        (
            {
                "code": code,
                "label": labels[code],
                "count": len(cases),
                "games": len({m.game.id for m in cases}),
                "examples": _examples(cases),
            }
            for code, cases in found.items()
            if code != "wasted_advantage"
        ),
        key=lambda data: -data["count"],
    )


def _advantages(games: list[GameRecord]) -> dict[str, Any]:
    """Partite in cui l'utente ha avuto un vantaggio netto e com'è andata a finire."""
    reached, wasted = 0, []
    for game in games:
        assert game.analysis
        user = game.user_color == "white"
        wins = [Evaluation.from_json(data).win(user) for data in game.analysis["evals"]]
        ahead = [ply for ply, win in enumerate(wins) if win >= WINNING]
        if not ahead:
            continue
        reached += 1
        if game.result != "win":
            wasted.append(
                {
                    "game_id": game.id,
                    "ply": ahead[-1],  # l'ultima posizione prima di perdere il vantaggio
                    "opponent": game.opponent,
                    "result": game.result,
                    "termination": game.termination,
                    "best_win_percent": round(max(wins), 1),
                }
            )
    wasted.sort(key=lambda data: -data["best_win_percent"])
    return {"threshold": WINNING, "games_with_advantage": reached, "not_won": len(wasted), "examples": wasted[:3]}


def _repeated(moves: list[PlayedMove]) -> list[dict[str, Any]]:
    """Posizioni identiche in cui l'utente ha perso qualcosa in almeno due partite."""
    seen: dict[str, dict[str, PlayedMove]] = defaultdict(dict)
    for move in moves:
        seen[move.position].setdefault(move.game.id, move)
    found = []
    for by_game in seen.values():
        wrong = [move for move in by_game.values() if move.facts]
        if len(wrong) < 2:
            continue
        first = wrong[0].facts
        assert first
        found.append(
            {
                "fen": first["fen_before"],
                "reached_in_games": len(by_game),
                "wrong_in_games": len(wrong),
                "played": dict(Counter(move.facts["played"] for move in wrong).most_common()),  # type: ignore[index]
                "best": first["best"],
                "best_line": first["best_line"],
                "average_win_loss": round(sum(m.facts["win_loss"] for m in wrong) / len(wrong), 1),  # type: ignore[index]
                "examples": _examples(wrong),
            }
        )
    return sorted(found, key=lambda data: (-data["wrong_in_games"], -data["average_win_loss"]))[:5]


def _weaknesses(data: dict[str, Any], total: int) -> list[dict[str, Any]]:
    """Differenze che superano la soglia di indizio, dalle più solide, poi i conteggi ricorrenti."""
    found: list[dict[str, Any]] = []

    def add(kind: str, item: dict[str, Any], evidence: str, text: str) -> None:
        found.append({"kind": kind, "evidence": evidence, "text": text, "examples": item["examples"]})

    names = {
        "colors": "Con il {}",
        "openings": "Apertura {}",
        "phases": "Fase: {}",
        "clock": "Tempo rimasto {} (dopo l'apertura)",
        "pace": "Mosse giocate in {} (dopo l'apertura)",
    }
    # Sbagliare di più con molto tempo non è un problema di tempo: le mosse difficili ne richiedono.
    not_a_weakness = {CLOCK[0], PACE[1]}
    for kind, template in names.items():
        for item in data[kind]:
            name = template.format(item["label"])
            if item["label"] in not_a_weakness:
                continue
            if item["error_evidence"] in ("solid", "hint") and item["worse_errors"]:
                add(
                    kind,
                    item,
                    item["error_evidence"],
                    f"{name}: {item['errors_per_100_moves']} errori ogni 100 mosse contro "
                    f"{item['rest_errors_per_100_moves']} nel resto ({item['games']} partite, {item['moves']} mosse)",
                )
            if item.get("score_evidence") in ("solid", "hint") and item["worse_score"]:
                add(
                    kind,
                    item,
                    item["score_evidence"],
                    f"{name}: {item['score_percent']}% dei punti contro {item['rest_score_percent']}% nelle altre "
                    f"partite ({item['games']} partite)",
                )
    for item in data["repeated_mistakes"]:
        if item["wrong_in_games"] >= 3:
            played = ", ".join(f"{san} ({n})" for san, n in item["played"].items())
            add(
                "repeated",
                item,
                "count",
                f"Stessa posizione sbagliata in {item['wrong_in_games']} partite su {item['reached_in_games']}: "
                f"giocate {played}, migliore {item['best']}. FEN: {item['fen']}",
            )
    # Pedoni e materiale sono descrizioni generiche: qui conta il motivo preciso più frequente.
    specific = [item for item in data["motifs"] if not item["code"].startswith(("pawn", "material"))]
    if specific and specific[0]["games"] * 4 >= total:
        item = specific[0]
        add(
            "motifs",
            item,
            "count",
            f"Motivo tattico più frequente: {item['label']}, {item['count']} volte in {item['games']} partite su {total}",
        )
    advantage = data["advantages"]
    if advantage["games_with_advantage"] >= SMALL_GAMES and advantage["not_won"] * 4 >= advantage["games_with_advantage"]:
        add(
            "advantages",
            advantage,
            "count",
            f"Vantaggi sprecati: {advantage['not_won']} partite non vinte su {advantage['games_with_advantage']} "
            f"in cui avevi almeno il {WINNING:.0f}% di probabilità di vittoria",
        )
    order = ("solid", "hint", "count")
    return sorted(found, key=lambda item: order.index(item["evidence"])) if total >= SMALL_REPORT else []


def build(games: list[GameRecord], pending: int) -> tuple[str, dict[str, Any]]:
    by_game = {game.id: played_moves(game) for game in games}
    by_game = {game_id: moves for game_id, moves in by_game.items() if moves}
    moves = [move for found in by_game.values() for move in found]
    results = Counter(game.result for game in games)
    playable = [move for move in moves if move.playable]
    serious = sum(move.serious for move in playable)
    dates = [game.played_at for game in games]
    analysis = games[0].analysis or {}
    data: dict[str, Any] = {
        "username": games[0].username,
        "games": len(games),
        "not_analyzed": pending,
        "from": datetime.fromtimestamp(min(dates), UTC).strftime("%Y-%m-%d"),
        "to": datetime.fromtimestamp(max(dates), UTC).strftime("%Y-%m-%d"),
        "wins": results["win"],
        "draws": results["draw"],
        "losses": results["loss"],
        "moves": len(moves),
        "playable_moves": len(playable),
        "errors": serious,
        "errors_per_100_moves": round(100 * serious / len(playable), 1) if playable else 0.0,
        "engine": analysis.get("engine"),
        "colors": _by_game(by_game, lambda game: view.COLORS[game.user_color]),
        "opponents": _by_game(by_game, _rating_label),
        "openings": _by_game(by_game, _opening_label)[:8],
        "phases": _by_move(moves, lambda move: view.PHASES[move.phase], view.PHASES.values()),
        "clock": _by_move(moves, _clock_label, CLOCK),
        "pace": _by_move(moves, _pace_label, PACE),
        "motifs": _motifs(moves),
        "advantages": _advantages(games),
        "repeated_mistakes": _repeated(moves),
    }
    data["weaknesses"] = _weaknesses(data, len(games))
    for key in ("colors", "opponents", "openings", "phases", "clock", "pace"):
        for item in data[key]:
            del item["examples"]  # bastano quelli delle debolezze: il resto appesantisce la chat
    return _text(data), data


def _example_text(example: dict[str, Any]) -> str:
    place = f"{example['game_id']} ply {example['ply']}"
    if "move" not in example:
        return f"{place} (fino al {example['best_win_percent']}%, {view.RESULTS[example['result']]}: {example['termination']})"
    return f"{place} ({example['move']}, migliore {example['best']}, {example['win_before']}% → {example['win_after']}%)"


def _group_text(item: dict[str, Any]) -> str:
    parts = [f"{item['games']} partite"]
    if "wins" in item:
        parts.append(
            f"{item['wins']}V {item['draws']}P {item['losses']}S, {item['score_percent']}% dei punti "
            f"[{EVIDENCE[item['score_evidence']]}]"
        )
    parts.append(
        f"{item['errors_per_100_moves']} errori ogni 100 mosse su {item['moves']} [{EVIDENCE[item['error_evidence']]}]"
    )
    return f"- {item['label']}: " + "; ".join(parts)


def _text(data: dict[str, Any]) -> str:
    lines = [
        f"Report di {data['username']}: {data['games']} partite analizzate, dal {data['from']} al {data['to']}.",
        f"Risultati: {data['wins']} vittorie, {data['draws']} patte, {data['losses']} sconfitte. "
        f"{data['errors']} errori (gravi e non) in {data['playable_moves']} mosse in cui era possibile sbagliare: {data['errors_per_100_moves']} ogni 100.",
    ]
    if data["not_analyzed"]:
        lines.append(f"Partite non ancora analizzate, escluse: {data['not_analyzed']}.")
    lines += ["", "DEBOLEZZE PRINCIPALI, dalla più solida:"]
    if data["games"] < SMALL_REPORT:
        lines.append(f"Non proposte: servono almeno {SMALL_REPORT} partite, qui sono {data['games']}.")
    elif not data["weaknesses"]:
        lines.append("Nessuna differenza supera la soglia di indizio.")
    for number, item in enumerate(data["weaknesses"], 1):
        lines.append(f"{number}. [{EVIDENCE[item['evidence']]}] {item['text']}")
        lines += [f"   Esempio: {_example_text(example)}" for example in item["examples"]]
    sections = {
        "COLORE": "colors",
        "FORZA DEGLI AVVERSARI": "opponents",
        "APERTURE PIÙ GIOCATE": "openings",
        "FASE": "phases",
        "TEMPO RIMASTO PRIMA DELLA MOSSA (dopo l'apertura)": "clock",
        "TEMPO USATO PER LA MOSSA (dopo l'apertura)": "pace",
    }
    for title, key in sections.items():
        lines += ["", f"{title}:"]
        lines += [_group_text(item) for item in data[key]] or ["- dati non disponibili"]
    lines += ["", "MOTIVI TATTICI (un errore può averne più di uno):"]
    lines += [
        f"- {item['label']}: {item['count']} volte in {item['games']} partite. Esempio: {_example_text(item['examples'][0])}"
        for item in data["motifs"]
    ] or ["- nessuno riconosciuto"]
    advantage = data["advantages"]
    lines += [
        "",
        f"VANTAGGI: almeno il {WINNING:.0f}% di probabilità di vittoria in {advantage['games_with_advantage']} partite, "
        f"di cui {advantage['not_won']} non vinte.",
        *(f"- {_example_text(example)}" for example in advantage["examples"]),
        "",
        "STESSA POSIZIONE SBAGLIATA PIÙ VOLTE:",
        *(
            f"- {item['wrong_in_games']} partite su {item['reached_in_games']}: giocate "
            f"{', '.join(f'{san} ({n})' for san, n in item['played'].items())}; migliore {item['best']} "
            f"({item['best_line']}). FEN: {item['fen']}"
            for item in data["repeated_mistakes"]
        ),
    ]
    if not data["repeated_mistakes"]:
        lines.append("- nessuna")
    lines += [
        "",
        f"Fonte: {data['engine']} e conteggi del server. Un errore è una mossa che costa almeno 10 punti di probabilità "
        f"di vittoria. 'Dato solido' e 'indizio' misurano quanto è improbabile che la differenza sia un caso, non la "
        f"causa. I confronti sono tra le partite dell'utente, non con altri giocatori. Sotto {SMALL_GAMES} partite il campione è piccolo. Non fare altri conteggi: riporta questi, sempre con "
        f"il numero di partite. Per mostrare un esempio chiama review_game con game_id e ply.",
    ]
    return "\n".join(lines)
