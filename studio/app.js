import { Chess } from "./lib/chess.js";
import { Chessground } from "./lib/chessground.min.js";
import { Engine, START } from "./engine.js";
import { Coach } from "./coach.js";
import { FREE, Library } from "./library.js";

const $ = (id) => document.getElementById(id);
const FIG = { K: "♔", Q: "♕", R: "♖", B: "♗", N: "♘" };
const fig = (san) => san.replace(/[KQRBN]/g, (letter) => FIG[letter]);
const PIECES = { p: ["un pedone", 1], n: ["un cavallo", 3], b: ["un alfiere", 3], r: ["una torre", 5], q: ["la donna", 9] };
const LABELS = { inaccuracy: ["imprecisione", "meh"], mistake: ["errore", "bad"], blunder: ["errore grave", "bad"] };
const COLOR = { w: "il Bianco", b: "il Nero" };
const upper = (text) => text[0].toUpperCase() + text.slice(1);
const other = (color) => (color === "w" ? "b" : "w");
const side = (win, color) => (color === "w" ? win : 100 - win);

const store = {
  memory: {},
  get(key, fallback) {
    let text = null;
    try { text = localStorage.getItem(`lollochess:${key}`); } catch { /* vietato */ }
    try { return JSON.parse(this.memory[key] ?? text) ?? fallback; } catch { return fallback; }
  },
  set(key, value) {
    const text = JSON.stringify(value);
    this.memory[key] = text;
    try { localStorage.setItem(`lollochess:${key}`, text); } catch { /* spazio finito o vietato: resta fino alla chiusura */ }
  },
  clear() {
    this.memory = {};
    try { for (const key of Object.keys(localStorage)) if (key.startsWith("lollochess:")) localStorage.removeItem(key); } catch { /* vietato */ }
  },
};

// ---- posizioni e varianti ----

/** Gioca una mossa (SAN o UCI) e descrive la posizione ottenuta; null se non è legale. */
function step(fen, move) {
  const chess = new Chess(fen);
  try {
    const uci = /^[a-h][1-8][a-h][1-8][qrbn]?$/.test(move);
    const done = chess.move(uci ? { from: move.slice(0, 2), to: move.slice(2, 4), promotion: move[4] } : move);
    return node(chess, done);
  } catch { return null; }
}
function node(chess, done) {
  return { fen: chess.fen(), san: done?.san, uci: done && done.from + done.to + (done.promotion ?? ""), color: done?.color, captured: done?.captured };
}
function walk(fen, moves, limit = 12) {
  const steps = [];
  for (const move of moves.slice(0, limit)) {
    const next = step(steps.at(-1)?.fen ?? fen, move);
    if (!next) break;
    steps.push(next);
  }
  return steps;
}
const sans = (text) => (text ?? "").split(/\s+/).filter((word) => word && !/^\d+\.+$/.test(word));
const label = (fenBefore, san) => {
  const [, turn, , , , number] = fenBefore.split(" ");
  return `${number}${turn === "w" ? "." : "…"} ${fig(san)}`;
};
const material = (fen) => [...fen.split(" ")[0]].reduce((sum, c) => {
  const piece = PIECES[c.toLowerCase()];
  return piece ? sum + (c === c.toLowerCase() ? -piece[1] : piece[1]) : sum;
}, 0);
/** Materiale guadagnato da `color` lungo la variante, misurato dove le catture si fermano. */
function gain(fen, steps, color) {
  let last = -1;
  steps.slice(0, 8).forEach((s, i, all) => { if (!all[i + 1]?.captured && !s.captured) last = i; });
  if (last < 0) return 0;
  const delta = material(steps[last].fen) - material(fen);
  return color === "w" ? delta : -delta;
}

// ---- stato ----

const state = { game: null, main: [], ply: 0, branch: [], cur: 0, demo: null, flipped: false, notes: null, now: null };
const engine = new Engine("lib/stockfish-19-lite-single.js");
let job = null; // interrompe l'analisi della posizione precedente
const here = () => (state.cur ? state.branch[state.cur - 1] : state.main[state.ply]);
const before = () => (state.cur > 1 ? state.branch[state.cur - 2] : state.cur === 1 ? state.main[state.ply] : state.ply ? state.main[state.ply - 1] : null);
const myColor = () => (state.game?.user_color === "black" ? "b" : "w");
const place = () => ({ game: state.game.game_id, ply: state.ply, moves: state.branch.slice(0, state.cur).map((n) => n.uci) });

const brush = (key, color) => ({ key, color, opacity: 0.85, lineWidth: 10 });
const board = Chessground($("board"), {
  animation: { duration: matchMedia("(prefers-reduced-motion:reduce)").matches ? 0 : 200 },
  movable: { free: false, events: { after: (from, to) => onMove(from, to) } },
  draggable: { showGhost: true },
  drawable: {
    brushes: {
      green: brush("g", "#1f7a36"), red: brush("r", "#b3261e"), blue: brush("b", "#1f4fa8"), yellow: brush("y", "#c98200"),
      claude: brush("c", "#8a3fa0"),
      paleBlue: brush("pb", "#1f4fa8"), paleGreen: brush("pg", "#1f7a36"), paleRed: brush("pr", "#b3261e"), paleGrey: brush("pgr", "#555"),
    },
  },
});
const arrow = (uci, color) => ({ orig: uci.slice(0, 2), dest: uci.slice(2, 4) || undefined, brush: color });

function drawBoard(position, shapes) {
  const chess = new Chess(position.fen);
  const dests = new Map();
  for (const m of chess.moves({ verbose: true })) dests.set(m.from, [...(dests.get(m.from) ?? []), m.to]);
  const turn = chess.turn() === "w" ? "white" : "black";
  board.set({
    fen: position.fen, turnColor: turn, check: chess.isCheck() ? turn : false, orientation: state.flipped ? "black" : "white",
    lastMove: position.uci ? [position.uci.slice(0, 2), position.uci.slice(2, 4)] : undefined,
    movable: { color: turn, dests },
  });
  board.setAutoShapes(shapes);
}

// ---- commento del motore ----

/** Dati salvati dall'analisi completa, se la posizione è quella della partita. */
const saved = () => (!state.cur && state.game?.evals ? state.game.evals[state.ply] : null);

function judge(loss, isBest) {
  if (isBest) return ["la migliore", "good"];
  if (loss >= 15) return LABELS.blunder;
  if (loss >= 10) return LABELS.mistake;
  if (loss >= 5) return LABELS.inaccuracy;
  return loss < 2 ? ["ottima", "good"] : ["buona", "good"];
}

/** Trasforma i numeri del motore in fatti: tutto quello che si legge nel riquadro viene da qui. */
function explain(now, prev) {
  const position = here(), from = before();
  const chess = new Chess(position.fen);
  const facts = [], actions = [], shapes = [];
  const lines = (now?.lines ?? []).map((l) => ({ ...l, steps: walk(position.fen, l.pv, 8) })).filter((l) => l.steps.length);
  const moment = !state.cur && state.game?.moments?.find((m) => m.ply === state.ply - 1);
  let title = "Posizione di partenza", tone = "", verdict = null;
  const win = saved()?.[1] ?? now?.win ?? null;

  if (position.san && from) {
    const mover = position.color;
    const name = label(from.fen, position.san);
    const stored = saved() && state.game.evals[state.ply - 1];
    const was = stored ? stored[1] : prev?.win;
    const bestLine = moment ? walk(from.fen, sans(moment.best_line)) : prev?.lines[0] ? walk(from.fen, prev.lines[0].pv, 8) : [];
    const best = bestLine[0];
    title = name;
    if (was != null && win != null) {
      const loss = Math.max(0, side(was, mover) - side(win, mover));
      verdict = moment ? LABELS[moment.judgement] : stored && state.game.judgements[state.ply - 1] ? LABELS[state.game.judgements[state.ply - 1]] : judge(loss, best?.uci === position.uci);
      title = `${name}: ${verdict[0]}`;
      tone = verdict[1];
      const you = mover === myColor() ? "le tue probabilità di vittoria vanno" : `le probabilità di vittoria del ${mover === "w" ? "Bianco" : "Nero"} vanno`;
      if (loss >= 2) facts.push([`Con questa mossa ${you} dal ${side(was, mover).toFixed(0)}% al ${side(win, mover).toFixed(0)}%.`]);
      else {
        const whose = mover === myColor() ? "Le tue probabilità di vittoria" : `Le probabilità di vittoria del ${mover === "w" ? "Bianco" : "Nero"}`;
        facts.push([`${whose} restano intorno al ${side(win, mover).toFixed(0)}%.`]);
      }
      const bad = loss >= 5;
      if (bad) shapes.push(arrow(position.uci, "red"));
      if (best && best.uci !== position.uci && loss >= 2) {
        const won = gain(from.fen, bestLine, mover);
        facts.push([`Era meglio ${label(from.fen, best.san)}${won >= 1 ? `: la variante guadagna materiale (${won} ${won === 1 ? "punto" : "punti"})` : ""}.`, "var(--good)"]);
        shapes.push(arrow(best.uci, "green"));
        actions.push(["Mostra la mossa migliore", { base: "before", steps: bestLine }]);
      }
    }
    for (const m of moment?.motifs ?? []) facts.push([`${upper(m.label)}: ${m.detail}.`]);
  }

  if (chess.isCheckmate()) { title = `${title.split(":")[0]}: scacco matto`; tone = "good"; facts.length = 0; }
  else if (chess.isStalemate()) facts.push(["Stallo: la partita è patta."]);
  else if (chess.isDraw()) facts.push(["Posizione patta."]);
  else if (lines.length) {
    const [top] = lines;
    const mine = chess.turn() === myColor();
    const reply = position.san && !mine;
    const color = reply ? "blue" : "green";
    const first = top.steps[0];
    const won = gain(position.fen, top.steps, chess.turn());
    let text = reply ? `La risposta più forte è ${label(position.fen, first.san)}` : `Adesso la mossa migliore è ${label(position.fen, first.san)}`;
    if (first.captured) text += `, che cattura ${PIECES[first.captured][0]}`;
    if (top.mate) text += `: matto in ${Math.abs(top.mate)} per ${top.mate > 0 ? COLOR.w : COLOR.b}`;
    else if (won >= 1) text += `. Seguendo la variante, ${COLOR[chess.turn()]} guadagna ${won} ${won === 1 ? "punto" : "punti"} di materiale`;
    facts.push([`${text}.`, reply ? "var(--reply)" : "var(--good)"]);
    shapes.push(arrow(first.uci, color));
    actions.push([reply ? "Mostra che cosa succede" : "Mostra il seguito", { base: "here", steps: top.steps }]);
    if (lines[1] && Math.abs(lines[1].win - top.win) >= 15) facts.push([`È quasi obbligata: la seconda scelta, ${fig(lines[1].steps[0].san)}, vale molto meno.`]);
    if (!chess.isCheck()) actions.push(["Che cosa minaccia?", "threat"]);
  }
  return { title, tone, facts, actions, shapes, lines, win, text: saved()?.[0] ?? now?.text, depth: now?.depth ?? 0, by: now?.by };
}

/** Che cosa giocherebbe l'avversario se chi muove passasse. */
async function threat() {
  const parts = here().fen.split(" ");
  const mover = parts[1];
  parts[1] = other(mover); parts[3] = "-";
  const fen = parts.join(" ");
  let result;
  try { result = await analyse(fen, { ms: 700, lines: 1 }); } catch { return; }
  const steps = walk(fen, result.lines[0]?.pv ?? [], 5);
  if (!steps.length) return;
  const won = gain(fen, steps, parts[1]);
  const isThreat = won >= 1 || steps[0].captured || (result.mate && (result.mate > 0) === (parts[1] === "w"));
  const p = document.createElement("p");
  p.dataset.c = ""; p.style.setProperty("--c", "var(--threat)");
  p.textContent = isThreat
    ? `Se ${COLOR[mover]} non facesse niente, ${COLOR[parts[1]]} giocherebbe ${fig(steps[0].san)}${steps[0].captured ? ` e catturerebbe ${PIECES[steps[0].captured][0]}` : ""}${won >= 1 ? `, guadagnando ${won} ${won === 1 ? "punto" : "punti"} di materiale` : ""}.`
    : `Nessuna minaccia immediata. L'idea del ${parts[1] === "w" ? "Bianco" : "Nero"} sarebbe ${fig(steps[0].san)}.`;
  $("facts").querySelector("[data-threat]")?.remove();
  p.dataset.threat = "";
  $("facts").append(p);
  board.setAutoShapes([...(state.now?.shapes ?? []).filter((s) => s.brush === "red"), arrow(steps[0].uci, "yellow")]);
}

// Il motore della pagina; se non parte, quello di LolloChess sul computer.
let pageEngine = true;
async function analyse(fen, options = {}) {
  if (new Chess(fen).isGameOver()) {
    const chess = new Chess(fen);
    const mate = chess.isCheckmate();
    return { text: mate ? "#" : "=", win: mate ? (chess.turn() === "w" ? 0 : 100) : 50, lines: [], depth: 0, by: "regole degli scacchi" };
  }
  if (pageEngine) {
    try { return await engine.analyse(fen, options); } catch (error) {
      if (error.name === "AbortError") throw error;
      pageEngine = false;
    }
  }
  const result = await library.position(fen, options.signal);
  options.onInfo?.(result);
  return result;
}

async function study() {
  job?.abort();
  job = new AbortController();
  const { signal } = job;
  const position = here(), from = before();
  let prev = null, now = null;
  const show = () => { if (!signal.aborted) { state.now = explain(now, prev); drawComment(); } };
  show();
  try {
    const known = saved() && state.game.moments?.some((m) => m.ply === state.ply - 1);
    if (from && !known) { prev = await analyse(from.fen, { ms: 500, signal }); show(); }
    now = await analyse(position.fen, { ms: 1800, signal, onInfo: (info) => { now = info; show(); } });
    show();
  } catch (error) {
    if (error.name === "AbortError") return;
    $("source").textContent = "Il motore non è partito: ricarica la pagina, oppure aprila nell'app Claude del computer con LolloChess installato.";
  }
}

// ---- disegno ----

function chip(text, onClick, on) {
  const button = document.createElement("button");
  button.type = "button"; button.className = `chip${on ? " on" : ""}`; button.textContent = text;
  button.addEventListener("click", onClick);
  return button;
}
/** Una variante come mosse cliccabili: ognuna mostra la posizione sulla scacchiera. */
function lineChips(base, steps) {
  return steps.map((s, i) => {
    const fen = i ? steps[i - 1].fen : base.fen;
    const text = i === 0 || s.color === "w" ? label(fen, s.san) : fig(s.san);
    return chip(text, () => showDemo({ base, steps, at: i + 1 }), state.demo?.steps[state.demo.at - 1] === s);
  });
}
const baseHere = () => ({ ...place(), fen: here().fen });
const baseBefore = () => {
  const p = place();
  if (p.moves.length) p.moves.pop(); else p.ply -= 1;
  return { ...p, fen: before().fen };
};

function drawComment() {
  const { title, tone, facts, actions, lines, shapes, win, text, depth, by } = state.now;
  if (!state.demo) {
    drawBoard(here(), $("hints").checked ? shapes : []);
    drawGauge(win);
  }
  $("verdict").textContent = title;
  $("verdict").className = tone;
  const oldThreat = $("facts").querySelector("[data-threat]");
  $("facts").replaceChildren(...facts.map(([words, color]) => {
    const p = document.createElement("p");
    p.textContent = words;
    if (color) { p.dataset.c = ""; p.style.setProperty("--c", color); }
    return p;
  }));
  if (oldThreat && oldThreat.dataset.fen === here().fen) $("facts").append(oldThreat);
  $("acts").replaceChildren(...actions.map(([name, what]) => {
    const button = document.createElement("button");
    button.type = "button"; button.textContent = what === "threat" ? name : `▶ ${name}`;
    button.addEventListener("click", () => (what === "threat" ? threat() : playDemo({ base: what.base === "here" ? baseHere() : baseBefore(), steps: what.steps })));
    return button;
  }));
  const base = baseHere();
  $("lines").replaceChildren(...lines.map((l) => {
    const row = document.createElement("div");
    row.className = "line";
    const value = document.createElement("b");
    value.textContent = l.text;
    row.append(value, ...lineChips(base, l.steps));
    return row;
  }));
  $("source").textContent = lines.length
    ? `${saved() ? "Giudizio dall'analisi della partita; varianti da" : "Valutazione di"} ${by}, profondità ${depth}. ${text ?? ""} visto dal Bianco.`
    : by === "regole degli scacchi" ? "" : "Il motore sta pensando…";
  drawPath();
}

function drawPath() {
  const box = $("path");
  const game = state.game;
  if (state.demo) {
    const { demo } = state;
    box.replaceChildren(
      chip(demo.timer ? "⏸ Pausa" : "▶ Rivedi", () => (demo.timer ? pauseDemo() : playDemo({ ...demo, at: 0 }))),
      ...lineChips(demo.base, demo.steps),
      chip("Prova da qui", () => adoptDemo()),
      chip("✕ Torna alla mia posizione", () => endDemo()),
    );
  } else if (state.branch.length) {
    const root = state.main[state.ply];
    box.replaceChildren(
      "Le tue prove:",
      ...state.branch.map((n, i) => {
        const fen = i ? state.branch[i - 1].fen : root.fen;
        return chip(i === 0 || n.color === "w" ? label(fen, n.san) : fig(n.san), () => { state.cur = i + 1; moved(); }, state.cur === i + 1);
      }),
      chip("✕ Torna alla partita", () => { state.branch = []; state.cur = 0; moved(); }),
    );
  } else {
    box.textContent = game?.uci?.length ? `Mossa ${Math.ceil(state.ply / 2)} di ${Math.ceil(game.uci.length / 2)}. Muovi un pezzo per provare un'idea.` : "Muovi i pezzi per provare un'idea.";
  }
}

function drawGauge(win) {
  const value = win ?? 50;
  $("gauge").classList.toggle("flip", state.flipped);
  $("gauge").firstElementChild.style.height = `${value}%`;
}

function drawPlayers() {
  const g = state.game;
  const name = (color) => (g[color] ? `${color === "white" ? "Bianco" : "Nero"}: ${g[color]}${g[`${color}_rating`] ? ` (${g[`${color}_rating`]})` : ""}` : "");
  $("top").textContent = name(state.flipped ? "white" : "black");
  $("bottom").textContent = name(state.flipped ? "black" : "white");
}

function drawGraph() {
  const svg = $("graph"), evals = state.game?.evals;
  svg.replaceChildren();
  svg.style.visibility = evals?.length > 1 ? "" : "hidden";
  if (!(evals?.length > 1)) return;
  const w = svg.clientWidth, h = svg.clientHeight;
  if (!w || !h) return;
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  const mine = myColor();
  const x = (i) => 6 + (i / (evals.length - 1)) * (w - 12), y = (i) => 5 + (1 - side(evals[i][1], mine) / 100) * (h - 10);
  const add = (tag, attributes) => {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attributes)) el.setAttribute(k, v);
    svg.append(el);
  };
  add("line", { x1: 0, x2: w, y1: h / 2, y2: h / 2, stroke: "var(--line)" });
  add("line", { x1: x(state.ply), x2: x(state.ply), y1: 0, y2: h, stroke: "var(--key)", "stroke-width": 2 });
  add("polyline", { points: evals.map((_, i) => `${x(i)},${y(i)}`).join(" "), fill: "none", stroke: "var(--soft)", "stroke-width": 1.5 });
  for (const ply of errors()) add("circle", { cx: x(ply), cy: y(ply), r: 4, fill: "var(--bad)" });
}

// ---- movimenti ----

/** Semimosse dopo le quali l'utente ha appena sbagliato. */
const errors = () => (state.game?.judgements ?? []).flatMap((j, i) => (j && (!state.game.user_color || (i % 2 === 0) === (myColor() === "w")) ? [i + 1] : []));

function moved() {
  stopDemo();
  $("facts").querySelector("[data-threat]")?.remove();
  $("back").disabled = $("first").disabled = !state.ply && !state.cur;
  $("next").disabled = $("last").disabled = state.cur >= state.branch.length && (state.branch.length > 0 || state.ply >= state.main.length - 1);
  $("error").disabled = !errors().length;
  drawGraph();
  study();
}
function back() {
  if (state.demo) return stepDemo(-1);
  if (state.cur) state.cur -= 1;
  else if (state.ply) { state.ply -= 1; state.branch = []; }
  else return;
  moved();
}
function forward() {
  if (state.demo) return stepDemo(1);
  if (state.cur < state.branch.length) state.cur += 1;
  else if (!state.branch.length && state.ply < state.main.length - 1) state.ply += 1;
  else return;
  moved();
}
function go(ply) { state.ply = Math.max(0, Math.min(ply, state.main.length - 1)); state.branch = []; state.cur = 0; moved(); }

async function onMove(from, to) {
  const base = state.demo ? state.demo.steps[state.demo.at - 1] ?? state.demo.base : here();
  let promotion = "";
  if (new Chess(base.fen).moves({ verbose: true }).some((m) => m.from === from && m.to === to && m.promotion)) {
    promotion = await choosePromotion(new Chess(base.fen).turn());
  }
  const next = step(base.fen, from + to + promotion);
  if (!next) return moved();
  if (state.demo) adoptDemo(false);
  if (!state.cur && !state.branch.length && state.main[state.ply + 1]?.uci === next.uci) state.ply += 1;
  else { state.branch = [...state.branch.slice(0, state.cur), next]; state.cur = state.branch.length; }
  moved();
}
function choosePromotion(color) {
  return new Promise((resolve) => {
    const box = $("promo");
    box.replaceChildren(...["q", "r", "b", "n"].map((piece) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = { w: { q: "♕", r: "♖", b: "♗", n: "♘" }, b: { q: "♛", r: "♜", b: "♝", n: "♞" } }[color][piece];
      button.setAttribute("aria-label", { q: "Donna", r: "Torre", b: "Alfiere", n: "Cavallo" }[piece]);
      button.addEventListener("click", () => { box.hidden = true; resolve(piece); });
      return button;
    }));
    box.hidden = false;
  });
}

// ---- varianti animate ----

function showDemo(demo) {
  stopDemo();
  state.demo = { ...demo, timer: null };
  drawDemo();
}
function playDemo(demo) {
  showDemo({ ...demo, at: 0 });
  const current = state.demo;
  const tick = () => {
    if (state.demo !== current) return;
    if (current.at >= current.steps.length) { current.timer = null; return drawPath(); }
    current.at += 1;
    current.timer = setTimeout(tick, 1100);
    drawDemo();
  };
  current.timer = setTimeout(tick, 600);
  drawPath();
}
function drawDemo() {
  const { base, steps, at, arrows } = state.demo;
  const next = steps[at];
  const shapes = (at ? [] : arrows ?? []).map((a) => arrow(a, "claude"));
  if (next) shapes.push(arrow(next.uci, next.color === myColor() ? "green" : "blue"));
  drawBoard(at ? steps[at - 1] : base, shapes);
  drawPath();
}
function pauseDemo() { clearTimeout(state.demo?.timer); if (state.demo) state.demo.timer = null; drawPath(); }
function stopDemo() { clearTimeout(state.demo?.timer); state.demo = null; }
function stepDemo(by) {
  pauseDemo();
  state.demo.at = Math.max(0, Math.min(state.demo.steps.length, state.demo.at + by));
  drawDemo();
}
function endDemo() { stopDemo(); if (state.now) drawComment(); }
/** La variante mostrata diventa una prova dell'utente, da cui può continuare. */
function adoptDemo(redraw = true) {
  const { base, steps, at } = state.demo;
  stopDemo();
  jump(base, false);
  state.branch = [...state.branch, ...steps.slice(0, at)];
  state.cur = state.branch.length;
  if (redraw) moved();
}
function jump(where, redraw = true) {
  state.ply = where.ply;
  state.branch = walk(state.main[where.ply].fen, where.moves, 200);
  state.cur = state.branch.length;
  if (redraw) moved();
}

// ---- partite ----

const library = new Library(store);

function openGame(game, ply) {
  state.game = game;
  state.main = [{ fen: game.start ?? START }, ...walk(game.start ?? START, game.uci, 2000)];
  state.flipped = game.user_color === "black";
  state.branch = []; state.cur = 0;
  $("game").value = game.game_id;
  store.set("last", game.game_id);
  drawPlayers();
  coach.open(game.game_id);
  go(ply ?? errors()[0] ?? 0);
  if (!game.evals && game.uci.length) judgeGame(game);
}

/** Passata veloce su una partita incollata, con un secondo motore per non rallentare la scacchiera. */
async function judgeGame(game) {
  const helper = new Engine("lib/stockfish-19-lite-single.js");
  const evals = [];
  const positions = state.main;
  try {
    for (const [i, position] of positions.entries()) {
      if (state.game !== game) return;
      $("status").textContent = `Analizzo la partita: ${i + 1} di ${positions.length} posizioni`;
      const over = new Chess(position.fen).isGameOver();
      const r = over ? await analyse(position.fen) : await helper.analyse(position.fen, { ms: 250, depth: 14, lines: 1 });
      evals.push([r.text, Math.round(r.win * 10) / 10]);
    }
    game.evals = evals;
    game.judgements = evals.slice(1).map(([, win], i) => {
      const loss = i % 2 === 0 ? evals[i][1] - win : win - evals[i][1];
      return loss >= 15 ? "blunder" : loss >= 10 ? "mistake" : loss >= 5 ? "inaccuracy" : null;
    });
    library.keep();
    $("status").textContent = "Partita analizzata: ora puoi usare «Prossimo errore».";
    if (state.game === game) moved();
  } catch { $("status").textContent = "L'analisi dell'intera partita non è riuscita; i commenti sulla singola mossa funzionano lo stesso."; }
  finally { helper.worker?.terminate(); }
}

function drawGames() {
  const results = { win: "vinta", loss: "persa", draw: "patta" };
  $("welcome").hidden = library.games.length > 0;
  $("game").replaceChildren(...[...library.games, FREE].map((g) => {
    const option = document.createElement("option");
    if (g === FREE) { option.value = g.game_id; option.textContent = g.opening; return option; }
    const foe = g.user_color === "white" ? g.black : g.user_color === "black" ? g.white : `${g.white} - ${g.black}`;
    const title = g.user_color ? `contro ${foe}` : foe;
    option.value = g.game_id;
    option.textContent = [g.date?.split("-").reverse().join("/"), title, results[g.result], g.opening].filter(Boolean).join(", ");
    return option;
  }));
  if (state.game) $("game").value = state.game.game_id;
}

async function sync(importNew) {
  if (!library.profile) return importNew ? openBox() : undefined;
  $("refresh").disabled = true;
  const say = (text) => { $("status").textContent = text; };
  try {
    const added = await library.sync({ importNew, say });
    if (added.length) { drawGames(); if (importNew) openGame(added[0]); }
    if (importNew) say(added.length ? `${added.length === 1 ? "Aggiunta 1 partita nuova" : `Aggiunte ${added.length} partite nuove`}.` : "Nessuna partita nuova: sei già aggiornato.");
    else if (added.length) say(added.length === 1 ? "Trovata 1 partita nuova in LolloChess." : `Trovate ${added.length} partite nuove in LolloChess.`);
  } catch (error) {
    if (error.added?.length) { drawGames(); if (importNew) openGame(error.added[0]); }
    if (importNew) say(error.message);
  }
  $("refresh").disabled = false;
}

function openPgn(text) {
  const chess = new Chess();
  const clean = text.trim();
  if (/^[^\s]+\/[^\s]+ [wb] /.test(clean)) {
    chess.load(clean);
    return { game_id: `fen-${Date.now()}`, white: "", black: "", opening: "Posizione incollata", start: chess.fen(), uci: [] };
  }
  chess.loadPgn(clean);
  const h = chess.getHeaders();
  const moves = chess.history({ verbose: true });
  if (!moves.length) throw new Error("vuota");
  const me = library.profile?.username.toLowerCase();
  const color = h.White?.toLowerCase() === me ? "white" : h.Black?.toLowerCase() === me ? "black" : undefined;
  const named = (name) => (name && name !== "?" ? name : "sconosciuto");
  const winner = { "1-0": "white", "0-1": "black" }[h.Result];
  return {
    game_id: `pgn-${Date.now()}`, white: named(h.White), black: named(h.Black), white_rating: h.WhiteElo, black_rating: h.BlackElo,
    date: /^\d{4}\.\d\d\.\d\d$/.test(h.Date) ? h.Date.replaceAll(".", "-") : undefined, user_color: color,
    result: h.Result === "1/2-1/2" ? "draw" : winner && color ? (winner === color ? "win" : "loss") : undefined,
    opening: h.Opening, start: moves[0].before === START ? undefined : moves[0].before, uci: moves.map((m) => m.from + m.to + (m.promotion ?? "")),
  };
}

// ---- Claude ----

/** Le mosse legali nominate in una domanda, in notazione inglese o italiana. */
function askedMoves(question) {
  const legal = new Chess(here().fen).moves();
  const plain = new Map(legal.map((san) => [san.replace(/[+#]/g, ""), san]));
  const italian = { R: "K", D: "Q", T: "R", A: "B", C: "N" };
  const found = new Set();
  for (const [word] of question.matchAll(/\b(?:[KQRBNDTAC][a-h]?[1-8]?x?[a-h][1-8]|[a-h](?:x[a-h])?[1-8](?:=[QRBN])?|[O0]-[O0](?:-[O0])?)/g)) {
    const san = plain.get(word.replaceAll("0", "O")) ?? plain.get(word.replace(/^[RDTAC]/, (c) => italian[c]));
    if (san) found.add(san);
  }
  return [...found].slice(0, 3);
}

/** Tutto quello che Claude può usare: fatti e varianti numerate, solo di Stockfish. */
async function factsForClaude(question) {
  const g = state.game, from = before(), position = here(), at = baseHere();
  const atBefore = from && baseBefore();
  const tried = state.branch.slice(0, state.cur).map((s) => s.san);
  const asked = askedMoves(question);
  const now = await analyse(position.fen, { ms: 1200 });
  const prev = from ? await analyse(from.fen, { ms: 800 }) : null;
  const lines = [], rows = [];
  const add = (base, steps, title, value) => {
    if (!steps.length) return;
    lines.push({ base, steps });
    rows.push(`${lines.length}. ${title} (${value}): ${steps.map((s) => s.san).join(" ")}`);
  };
  for (const l of now.lines) add(at, walk(position.fen, l.pv, 8), "Dalla posizione attuale", l.text);
  if (prev?.lines[0]) add(atBefore, walk(from.fen, prev.lines[0].pv, 8), `Mossa migliore al posto di ${position.san}`, prev.lines[0].text);
  for (const san of asked) {
    const first = step(position.fen, san);
    const r = await analyse(first.fen, { ms: 800 });
    add(at, [first, ...walk(first.fen, r.lines[0]?.pv ?? [], 7)], `Se si gioca ${san}, la mossa chiesta dall'utente`, r.text);
  }
  const n = explain(now, prev);
  const text = [
    `${g.white ? `Partita: ${g.white} - ${g.black}. ` : ""}L'utente gioca con ${COLOR[myColor()]}.`,
    `FEN attuale: ${position.fen}`,
    position.san ? `Ultima mossa, ${state.cur ? "di prova" : "giocata in partita"}: ${position.san} (${COLOR[position.color]})` : "",
    tried.length ? `Mosse di prova dell'utente dalla partita: ${tried.join(" ")}` : "",
    `Giudizio: ${n.title}. ${n.facts.map(([t]) => t).join(" ")}`.replace(/[♔♕♖♗♘]/g, (c) => Object.keys(FIG).find((k) => FIG[k] === c)),
    `Varianti (valutazione vista dal Bianco):\n${rows.join("\n")}`,
  ].filter(Boolean).join("\n");
  const allowed = new Set([...lines.flatMap((l) => l.steps.map((s) => s.san)), ...tried, position.san].filter(Boolean).map((san) => san.replace(/[+#]/g, "")));
  return { text, lines, allowed };
}
const coach = new Coach({
  store, place, jump,
  title: () => (here().san ? label(before().fen, here().san) : "Posizione iniziale"),
  facts: factsForClaude, playDemo, lineChips, fig,
});

// ---- avvio ----

$("back").onclick = back;
$("next").onclick = forward;
$("first").onclick = () => go(0);
$("last").onclick = () => (state.branch.length ? ((state.cur = state.branch.length), moved()) : go(state.main.length - 1));
$("flip").onclick = () => { state.flipped = !state.flipped; drawPlayers(); if (state.demo) drawDemo(); else drawComment(); };
$("error").onclick = () => { const all = errors(); go(all.find((p) => p > state.ply) ?? all[0]); };
$("hints").onchange = () => state.now && drawComment();
$("game").onchange = () => openGame(library.get($("game").value));
$("graph").onclick = (event) => {
  const box = $("graph").getBoundingClientRect();
  go(Math.round(((event.clientX - box.left - 6) / (box.width - 12)) * (state.main.length - 1)));
};
$("refresh").onclick = () => sync(true);
$("options").onclick = $("begin").onclick = () => openBox();
$("close").onclick = () => $("box").close();
$("save").onclick = () => {
  const username = $("username").value.trim();
  if (!/^[\w-]{2,30}$/.test(username)) { $("boxerror").textContent = "Scrivi il tuo username: da 2 a 30 lettere, numeri, trattini o trattini bassi."; return; }
  library.profile = { platform: $("platform").value, username, count: Number($("count").value) };
  $("box").close();
  library.load();
  drawGames();
  openGame(library.games[0] ?? FREE);
  sync(true);
};
$("pgnok").onclick = () => {
  let game;
  try { game = openPgn($("pgn").value); } catch { $("boxerror").textContent = "Non riesco a leggere questa partita: controlla di aver copiato tutto il PGN."; return; }
  $("box").close(); $("pgn").value = "";
  library.add(game); drawGames(); openGame(game);
};
let sure = false; // la pagina non può aprire finestre di conferma: chiede un secondo tocco
$("wipe").onclick = () => {
  if (!sure) { sure = true; $("wipe").textContent = "Tocca di nuovo per cancellare"; return; }
  store.clear();
  $("box").close();
  library.load(); drawGames(); openGame(FREE);
  $("status").textContent = "Dati cancellati da questa pagina. Le partite restano in LolloChess sul computer.";
};
function openBox() {
  const p = library.profile;
  sure = false;
  $("wipe").textContent = "Cancella tutto da questa pagina";
  $("boxerror").textContent = "";
  $("platform").value = p?.platform ?? "chesscom";
  $("username").value = p?.username ?? "";
  $("count").value = String(p?.count ?? 50);
  $("box").showModal();
}
addEventListener("keydown", (event) => {
  if (/TEXTAREA|SELECT|INPUT/.test(event.target.tagName) || $("box").open) return;
  if (event.key === "ArrowLeft") back(); else if (event.key === "ArrowRight") forward(); else return;
  event.preventDefault();
});
const watch = new ResizeObserver(() => { drawGraph(); board.redrawAll(); });
watch.observe($("play"));

const hot = window.claude?.hot;
hot?.snapshot?.(() => ({ place: state.game && place(), draft: $("question").value }));
const start = async (kept = {}) => {
  library.load();
  drawGames();
  const game = library.get(kept.place?.game ?? store.get("last")) ?? library.games[0] ?? FREE;
  openGame(game);
  if (kept.place) jump(kept.place);
  if (kept.draft) $("question").value = kept.draft;
  sync(false);
};
if (hot?.ready) hot.ready(start); else start(hot?.data);
