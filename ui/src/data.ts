// Forma dei dati restituiti dal server (src/lollochess/view.py).
import type { Key } from "@lichess-org/chessground/types";

export type Color = "white" | "black";

/** Una posizione mostrabile, della partita o di una mossa di prova. */
export interface Position {
  fen: string;
  turn: Color;
  check: boolean;
  dests: Record<string, Key[]>;
  uci?: string | null;
  san?: string | null;
  eval: string;
  win_white: number;
  depth: number | null;
}

export interface GamePosition extends Position {
  best: string | null;
  judgement: string | null;
}

export interface Analysis extends Position {
  view: "position";
  finished: boolean;
  lines: { move: string; uci: string; line: string; eval: string; win_mover: number }[];
}

export interface Moment {
  ply: number;
  move: string;
  judgement: string;
  judgement_label: string;
  played: string;
  played_uci: string;
  best: string;
  best_uci: string;
  best_line: string;
  punishing_line: string;
  eval_before: string;
  eval_after: string;
  win_before: number;
  win_after: number;
  motifs: { code: string; label: string; detail: string }[];
}

export interface PuzzleQuestion {
  puzzle_id: string;
  fen: string;
  turn: Color;
  check: boolean;
  dests: Record<string, Key[]>;
  opponent: string;
  date: string;
}

export interface Solution {
  best: string;
  best_uci: string;
  best_line: string;
  played: string;
  punishing_line: string;
  eval_before: string;
  win_before: number;
  win_after: number;
  second_best_win: number;
  motifs: { code: string; label: string; detail: string }[];
  game_id: string;
  ply: number;
}

export interface Answer {
  correct: boolean;
  next: string;
  move?: string;
  uci?: string;
  fen?: string;
  check?: boolean;
  win?: number;
  reply?: string;
  solution?: Solution;
}

/** Partita contro l'avversario: una copia di ciò che ha salvato il server. */
export interface Live {
  view: "live";
  game_id: string;
  user_color: Color;
  opponent: string;
  level: string;
  fen: string;
  turn: Color;
  check: boolean;
  dests: Record<string, Key[]>;
  uci: string | null;
  moves: string[];
  ply: number;
  result: "win" | "loss" | "draw" | null;
  termination: string | null;
  summary: string;
}

export interface Game {
  game_id: string;
  title: string;
  opening: string | null;
  user_color: Color;
  positions: GamePosition[];
  moments: Moment[];
}
