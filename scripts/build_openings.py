"""Genera src/lollochess/openings.json dai file TSV di lichess-org/chess-openings (CC0).

Uso: python scripts/build_openings.py CARTELLA_CON_I_TSV
"""

import csv
import io
import json
import sys
from pathlib import Path

import chess.pgn

names = {}
for path in sorted(Path(sys.argv[1]).glob("[a-e].tsv")):
    with path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file, delimiter="\t"):
            board = chess.pgn.read_game(io.StringIO(row["pgn"])).end().board()
            names[board.epd()] = [row["eco"], row["name"]]
target = Path(__file__).parents[1] / "src" / "lollochess" / "openings.json"
target.write_text(json.dumps(names, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(len(names), "posizioni")
