"""Scale di punteggio diverse: tutto viene riportato a quella di Lichess blitz, su cui è addestrato Maia-3.

Le corrispondenze vengono dal confronto di ChessGoals (luglio 2026, giocatori con più punteggi noti):
sono valori tipici, metà dei giocatori sta entro circa 70 punti. Tra i valori si interpola, fuori si
prolunga la retta: sotto 815 rapid e 500 blitz di Chess.com la stima è quindi più incerta.
https://chessgoals.com/rating-comparison/
"""

from __future__ import annotations

from dataclasses import dataclass

from .db import Database, GameFilter
from .view import SITES

CHESSCOM_RAPID = ((815, 1090), (995, 1225), (1170, 1360), (1340, 1490), (1500, 1620), (1800, 1885), (1995, 2080))
CHESSCOM_BLITZ = ((500, 1090), (700, 1225), (900, 1360), (1100, 1490), (1300, 1620), (1700, 1885), (2000, 2080))
LICHESS_RAPID = ((1290, 1090), (1425, 1225), (1555, 1360), (1680, 1490), (1795, 1620), (2015, 1885), (2165, 2080))
SCALES = {
    ("chesscom", "rapid"): CHESSCOM_RAPID,
    ("chesscom", "daily"): CHESSCOM_RAPID,
    ("chesscom", "blitz"): CHESSCOM_BLITZ,
    ("chesscom", "bullet"): CHESSCOM_BLITZ,
    ("lichess", "rapid"): LICHESS_RAPID,
    ("lichess", "classical"): LICHESS_RAPID,
}
# I limiti dei dati con cui Maia-3 è stata addestrata.
LOWEST, HIGHEST = 600, 2600


@dataclass(frozen=True)
class Level:
    rating: int
    platform: str
    time_class: str
    lichess_blitz: int

    @property
    def text(self) -> str:
        return f"{self.rating} {SITES[self.platform]} {self.time_class}"


def to_lichess_blitz(rating: int, platform: str, time_class: str) -> int:
    points = SCALES.get((platform, time_class))
    value: float = rating
    if points:
        pairs = list(zip(points, points[1:], strict=False))
        low, high = next((pair for pair in pairs if rating <= pair[1][0]), pairs[-1])
        value = low[1] + (rating - low[0]) * (high[1] - low[1]) / (high[0] - low[0])
    return round(min(HIGHEST, max(LOWEST, value)))


def estimate(db: Database, username: str | None, rating: int | None) -> Level | None:
    """Livello dell'utente dalla partita più recente del tipo che gioca di più, tra le ultime 50.

    `rating` lo sostituisce, ma resta sulla stessa scala. Senza partite la scala è Chess.com rapid."""
    games = db.list_games(GameFilter(username=username), 50, 0)[1]
    rated = [(g, g.white_rating if g.user_color == "white" else g.black_rating) for g in games if g.rated is not False]
    known = [(g, value) for g, value in rated if value and g.time_class]
    if not known:
        if rating is None:
            return None
        return Level(rating, "chesscom", "rapid", to_lichess_blitz(rating, "chesscom", "rapid"))
    kinds = [(g.platform, g.time_class) for g, _ in known]
    platform, time_class = max(kinds, key=kinds.count)
    latest = next(value for g, value in known if (g.platform, g.time_class) == (platform, time_class))
    value = rating if rating is not None else latest
    return Level(value, platform, time_class, to_lichess_blitz(value, platform, time_class))
