import { App, applyDocumentTheme, applyHostStyleVariables } from "@modelcontextprotocol/ext-apps";
import type { McpUiHostContext } from "@modelcontextprotocol/ext-apps";
import { Chessground } from "@lichess-org/chessground";
import type { DrawShape } from "@lichess-org/chessground/draw";
import type { Key } from "@lichess-org/chessground/types";
import "@lichess-org/chessground/assets/chessground.base.css";
import "@lichess-org/chessground/assets/chessground.brown.css";
import "@lichess-org/chessground/assets/chessground.cburnett.css";
import type { Analysis, Answer, Color, Game, Live, Moment, Position, PuzzleQuestion } from "./data";
import "./style.css";

type ToolResult = Awaited<ReturnType<App["callServerTool"]>>;

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const title = $("title");
const evaluation = $("eval");
const detail = $("detail");
const moveList = $("moves");
const message = $("message");
const input = $<HTMLInputElement>("move-input");
const submit = $<HTMLButtonElement>("move-submit");
const back = $<HTMLButtonElement>("back");
const tell = $<HTMLButtonElement>("tell");
const promotion = $("promotion");

let game: Game | null = null;
/** Posizione mostrata: 0 è l'inizio, n è dopo la semimossa n. */
let index = 0;
/** Posizione passata ad analyze_position, quando non c'è una partita. */
let root: Analysis | null = null;
/** Mosse di prova fatte a partire dalla posizione mostrata. */
let trial: Analysis[] = [];
/** Serie di puzzle: `answer` è l'esito mostrato, null finché si deve ancora rispondere. */
let session: { items: PuzzleQuestion[]; at: number; answer: Answer | null; solved: number } | null = null;
let live: Live | null = null;
let resigning = false;
let busy = false;
let contextTimer: number | undefined;

const ground = Chessground($("board"), {
  movable: { free: false, showDests: true, events: { after: onBoardMove } },
  premovable: { enabled: false },
  drawable: { brushes: brushes() },
});
const app = new App({ name: "LolloChess", version: "0.5.0" }, {}, { autoResize: true });

function brushes() {
  const brush = (key: string, color: string) => ({ key, color, opacity: 0.85, lineWidth: 10 });
  return {
    green: brush("g", "#15781b"),
    red: brush("r", "#a02020"),
    blue: brush("b", "#003088"),
    yellow: brush("y", "#c98200"),
  };
}

function say(text: string, error = false) {
  message.textContent = text;
  message.classList.toggle("error", error);
}

function textOf(result: ToolResult): string {
  return result.content.map((block) => (block.type === "text" ? block.text : "")).join("\n");
}

async function call<T>(name: string, args: Record<string, unknown>): Promise<T> {
  const result = await app.callServerTool({ name, arguments: args });
  if (result.isError || !result.structuredContent) throw new Error(textOf(result) || "Risposta vuota dal server");
  return result.structuredContent as T;
}

const colorName = (color: Color) => (color === "white" ? "Bianco" : "Nero");
const puzzle = (): PuzzleQuestion | null => session?.items[session.at] ?? null;

const current = (): Position | null => trial.at(-1) ?? game?.positions[index] ?? root;

/** L'errore da commentare: quello che parte da questa posizione o quello appena giocato. */
function momentHere(): Moment | undefined {
  if (trial.length) return undefined;
  return game?.moments.find((m) => m.ply === index) ?? game?.moments.find((m) => m.ply === index - 1);
}

function arrow(uci: string, brush: string): DrawShape {
  return { orig: uci.slice(0, 2) as Key, dest: uci.slice(2, 4) as Key, brush };
}

function arrows(): DrawShape[] {
  const analysis = trial.at(-1) ?? (game ? null : root);
  if (analysis) return analysis.lines.slice(0, 1).map((line) => arrow(line.uci, "green"));
  const moment = game?.moments.find((m) => m.ply === index);
  if (moment) return [arrow(moment.played_uci, "red"), arrow(moment.best_uci, "green")];
  const best = game?.positions[index]?.best;
  return best ? [arrow(best, "green")] : [];
}

function paragraph(...parts: (string | [string])[]): HTMLElement {
  const element = document.createElement("p");
  for (const part of parts) {
    if (typeof part === "string") element.append(part);
    else {
      const strong = document.createElement("strong");
      strong.textContent = part[0];
      element.append(strong);
    }
  }
  return element;
}

function renderDetail() {
  const analysis = trial.at(-1) ?? (game ? null : root);
  if (analysis) {
    const tried = trial.map((step) => step.san).join(" ");
    detail.replaceChildren(
      ...(tried ? [paragraph(["Mosse di prova: "], tried)] : []),
      ...(analysis.finished ? [paragraph("La partita finisce qui.")] : []),
      ...analysis.lines.map((line) => paragraph([`${line.move} (${line.eval}) `], line.line)),
    );
    return;
  }
  const moment = momentHere();
  if (!moment) {
    detail.replaceChildren(...(game && index === 0 && game.opening ? [paragraph(`Apertura: ${game.opening}`)] : []));
    return;
  }
  detail.replaceChildren(
    paragraph([`${moment.move}: ${moment.judgement_label}`]),
    paragraph(`Da ${moment.eval_before} a ${moment.eval_after}. Le tue probabilità di vittoria: ${moment.win_before}% → ${moment.win_after}%.`),
    paragraph(["Migliore: "], moment.best_line),
    ...(moment.punishing_line ? [paragraph(["Dopo la tua mossa: "], moment.punishing_line)] : []),
    ...moment.motifs.map((motif) => paragraph([`${motif.label}: `], motif.detail)),
  );
}

function renderLive() {
  if (!live) return;
  const { result, moves, opponent, user_color: mine } = live;
  const open = !result && !busy && promotion.hidden;
  ground.set({
    fen: live.fen,
    turnColor: live.turn,
    check: live.check,
    lastMove: live.uci ? [live.uci.slice(0, 2) as Key, live.uci.slice(2, 4) as Key] : [],
    movable: { color: open ? mine : undefined, dests: new Map(Object.entries(live.dests) as [Key, Key[]][]) },
  });
  title.textContent = `Partita contro ${opponent}, livello ${live.level}`;
  const outcomes = { win: "Hai vinto", loss: "Hai perso", draw: "Patta" };
  const last = moves.length && live.turn === mine ? `${opponent} ha giocato ${moves.at(-1)}. ` : "";
  evaluation.textContent = result ? `${outcomes[result]}: ${live.termination}.` : `${last}Tocca a te, con il ${colorName(mine)}.`;
  const numbered = moves.map((san, ply) => (ply % 2 === 0 ? `${ply / 2 + 1}. ${san}` : san)).join(" ");
  detail.replaceChildren(...(numbered ? [paragraph(["Mosse: "], numbered)] : []));
  input.disabled = submit.disabled = !open;
  tell.disabled = busy;
  tell.textContent = result ? "Rivedi la partita" : "Commenta la partita";
  const resign = $<HTMLButtonElement>("resign");
  resign.disabled = busy;
  resign.hidden = !!result;
  resign.textContent = resigning ? "Confermi l'abbandono?" : "Abbandona";
}

async function playLive(move: string): Promise<boolean> {
  if (!live || busy) return false;
  const { game_id, ply } = live;
  busy = true;
  resigning = false;
  render();
  say("L'avversario pensa…");
  let accepted = false;
  try {
    live = await call<Live>("board_move", { game_id, move, expected_ply: ply });
    accepted = true;
    say("");
  } catch (error) {
    say((error as Error).message, true);
    // Forse si è mosso da un'altra scacchiera o dalla chat: vale lo stato del server.
    live = await call<Live>("board_state", { game_id }).catch(() => live);
    if (live!.ply !== ply) say("Mossa non giocata: la partita era andata avanti altrove. Ora la scacchiera è aggiornata.", true);
  }
  busy = false;
  render();
  shareLater();
  return accepted;
}

function renderPuzzle() {
  const question = puzzle();
  if (!session || !question) return;
  const { answer, items, at } = session;
  const open = answer === null && !busy && promotion.hidden;
  const shown = answer?.fen ? { fen: answer.fen, check: !!answer.check } : question;
  ground.set({
    fen: shown.fen,
    turnColor: question.turn,
    check: shown.check,
    lastMove: answer?.uci ? [answer.uci.slice(0, 2) as Key, answer.uci.slice(2, 4) as Key] : [],
    movable: {
      color: open ? question.turn : undefined,
      dests: new Map(Object.entries(question.dests) as [Key, Key[]][]),
    },
  });
  const solution = answer?.solution;
  ground.setAutoShapes(solution && !answer.correct ? [arrow(solution.best_uci, "green")] : []);
  title.textContent = `Puzzle ${at + 1} di ${items.length}, dalla tua partita contro ${question.opponent} (${question.date})`;
  evaluation.textContent = !answer
    ? `Trova la mossa migliore per il ${colorName(question.turn)}.`
    : answer.correct
      ? `Giusto: ${answer.move} è la mossa migliore.`
      : answer.move
        ? `${answer.move} non è la mossa migliore.`
        : `La soluzione era ${solution?.best}.`;
  const parts: HTMLElement[] = [];
  if (answer && !solution && answer.win !== undefined) {
    parts.push(paragraph(`Dopo ${answer.move} le tue probabilità di vittoria sono ${answer.win}%.`));
    if (answer.reply) parts.push(paragraph(["Risposta dell'avversario: "], answer.reply));
  }
  if (solution) {
    parts.push(
      paragraph(["Variante: "], solution.best_line),
      paragraph(`Probabilità di vittoria: ${solution.win_before}%. Con la seconda mossa migliore: ${solution.second_best_win}%.`),
      paragraph(["In partita avevi giocato: "], `${solution.played} (${solution.win_after}%)`),
      ...solution.motifs.map((motif) => paragraph([`${motif.label}: `], motif.detail)),
    );
  }
  if (answer) parts.push(paragraph(answer.next));
  detail.replaceChildren(...parts);
  input.disabled = submit.disabled = !open;
  $("retry").hidden = !answer || !!solution;
  $("reveal").hidden = !!solution;
  const next = $<HTMLButtonElement>("next-puzzle");
  next.disabled = busy || at === items.length - 1;
  $<HTMLButtonElement>("retry").disabled = $<HTMLButtonElement>("reveal").disabled = busy;
  tell.disabled = busy;
  tell.textContent = solution ? "Spiegamelo" : "Chiedi un indizio";
}

/** Invia una mossa, oppure chiede la soluzione se manca. */
async function answerPuzzle(move?: string): Promise<boolean> {
  const question = puzzle();
  if (!session || !question || busy) return false;
  const here = session;
  busy = true;
  render();
  say(move ? "Controllo la risposta…" : "");
  let accepted = false;
  try {
    const answer = await call<Answer>("board_answer", { puzzle_id: question.puzzle_id, ...(move ? { move } : {}) });
    accepted = true;
    if (answer.correct) here.solved += 1;
    if (session === here) here.answer = answer;
    say("");
    shareLater();
  } catch (error) {
    say((error as Error).message, true);
  }
  busy = false;
  render();
  return accepted;
}

function goToPuzzle(at: number) {
  if (!session || busy || at >= session.items.length) return;
  closePromotion();
  session.at = at;
  session.answer = null;
  ground.set({ orientation: session.items[at]!.turn });
  say("");
  render();
  shareLater();
}

function renderBar(position: Position) {
  const bar = $("bar");
  bar.classList.toggle("flipped", ground.state.orientation === "black");
  bar.setAttribute("aria-label", `Probabilità di vittoria del Bianco: ${position.win_white}%`);
  $("bar-white").style.height = `${position.win_white}%`;
}

function renderControls(position: Position | null) {
  const playable = position !== null && !busy && Object.keys(position.dests).length > 0;
  input.disabled = submit.disabled = !playable;
  tell.disabled = position === null || busy;
  back.hidden = trial.length === 0;
  back.disabled = busy;
  if (!game) return;
  $<HTMLButtonElement>("first").disabled = $<HTMLButtonElement>("previous").disabled = index === 0 && !trial.length;
  $<HTMLButtonElement>("next").disabled = $<HTMLButtonElement>("last").disabled = index === game.positions.length - 1;
  $<HTMLButtonElement>("next-moment").disabled = game.moments.length === 0;
  moveList.querySelectorAll("button").forEach((button, ply) => {
    const active = ply === index - 1;
    button.setAttribute("aria-current", String(active));
    // Scorre solo l'elenco: scrollIntoView sposterebbe anche la chat.
    if (active) moveList.scrollTop = button.offsetTop - moveList.offsetTop - moveList.clientHeight / 2;
  });
}

function render() {
  if (session) return renderPuzzle();
  if (live) return renderLive();
  const position = current();
  renderControls(position);
  if (!position) return;
  const playable = !busy && promotion.hidden;
  ground.set({
    fen: position.fen,
    turnColor: position.turn,
    check: position.check,
    lastMove: position.uci ? [position.uci.slice(0, 2) as Key, position.uci.slice(2, 4) as Key] : [],
    movable: {
      color: playable ? position.turn : undefined,
      dests: new Map(Object.entries(position.dests) as [Key, Key[]][]),
    },
  });
  ground.setAutoShapes(arrows());
  renderBar(position);
  const source = position.depth === null ? "" : `, profondità ${position.depth}`;
  evaluation.textContent = `Valutazione ${position.eval}${source}. Tocca al ${colorName(position.turn)}.`;
  renderDetail();
}

function describePuzzle(): string {
  const question = puzzle()!;
  const answer = session!.answer;
  const outcome = !answer
    ? "senza risposta: non rivelare la soluzione"
    : answer.correct
      ? `risolto con ${answer.move}`
      : answer.solution
        ? `soluzione mostrata: ${answer.solution.best}`
        : `risposta sbagliata ${answer.move}, può riprovare: non rivelare la soluzione`;
  return `puzzle ${question.puzzle_id} (${session!.at + 1} di ${session!.items.length}), ${outcome}. FEN: ${question.fen}. Risolti in questa serie: ${session!.solved}.`;
}

function describe(): string {
  if (session) return describePuzzle();
  if (live) return live.summary;
  const position = current()!;
  const where = game ? `Partita ${game.game_id}, posizione dopo ${index} semimosse` : "Posizione analizzata";
  const tried = trial.length ? `, poi le mosse di prova ${trial.map((step) => step.san).join(" ")}` : "";
  return `${where}${tried}. FEN: ${position.fen}. Valutazione di Stockfish: ${position.eval} (vista dal Bianco).`;
}

/** Fa sapere a Claude che cosa sta guardando l'utente, senza inviare un aggiornamento a ogni tasto. */
function shareLater() {
  if (!app.getHostCapabilities()?.updateModelContext) return;
  clearTimeout(contextTimer);
  contextTimer = window.setTimeout(() => {
    const text = `L'utente sta guardando sulla scacchiera LolloChess: ${describe()}`;
    app.updateModelContext({ content: [{ type: "text", text }] }).catch(() => {});
  }, 600);
}

function go(target: number) {
  if (!game || busy) return;
  closePromotion();
  trial = [];
  index = Math.max(0, Math.min(game.positions.length - 1, target));
  say("");
  render();
  shareLater();
}

function nextMoment() {
  if (!game?.moments.length) return;
  const from = trial.length ? index - 1 : index;
  go((game.moments.find((moment) => moment.ply > from) ?? game.moments[0]!).ply);
}

async function tryMove(move: string): Promise<boolean> {
  if (session) return answerPuzzle(move);
  if (live) return playLive(move);
  const position = current();
  if (!position || busy) return false;
  busy = true;
  renderControls(position);
  say("Stockfish valuta la mossa…");
  let accepted = false;
  try {
    trial.push(await call<Analysis>("board_explore", { fen: position.fen, move }));
    accepted = true;
    say("");
    shareLater();
  } catch (error) {
    say((error as Error).message, true);
  }
  busy = false;
  render();
  return accepted;
}

function onBoardMove(from: Key, to: Key) {
  const piece = ground.state.pieces.get(to);
  if (piece?.role === "pawn" && (to[1] === "8" || to[1] === "1")) askPromotion(from, to);
  else void tryMove(from + to);
}

function closePromotion() {
  promotion.hidden = true;
  promotion.replaceChildren();
}

function cancelPromotion() {
  closePromotion();
  render();
}

function askPromotion(from: Key, to: Key) {
  const choices: [string, string][] = [["q", "Donna"], ["r", "Torre"], ["b", "Alfiere"], ["n", "Cavallo"]];
  promotion.replaceChildren(
    ...choices.map(([letter, name]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = name;
      button.addEventListener("click", () => {
        closePromotion();
        void tryMove(from + to + letter);
      });
      return button;
    }),
  );
  promotion.hidden = false;
  promotion.querySelector("button")!.focus();
}

promotion.addEventListener("click", (event) => {
  if (event.target === promotion) cancelPromotion();
});

// Niente <form>: la sandbox dell'host può bloccarne l'invio (manca allow-forms).
async function submitTypedMove() {
  const move = input.value.trim();
  if (move && (await tryMove(move))) input.value = "";
  input.focus();
}
submit.addEventListener("click", () => void submitTypedMove());
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter") void submitTypedMove();
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !promotion.hidden) return cancelPromotion();
  if (event.target === input || !promotion.hidden || !game) return;
  const targets: Record<string, number> = {
    ArrowLeft: trial.length ? index : index - 1,
    ArrowRight: index + 1,
    Home: 0,
    End: game.positions.length - 1,
  };
  const target = targets[event.key];
  if (target === undefined) return;
  event.preventDefault();
  go(target);
});

$("first").addEventListener("click", () => go(0));
$("previous").addEventListener("click", () => go(trial.length ? index : index - 1));
$("next").addEventListener("click", () => go(index + 1));
$("last").addEventListener("click", () => go(Infinity));
$("next-moment").addEventListener("click", nextMoment);
$("flip").addEventListener("click", () => {
  ground.toggleOrientation();
  render();
});
back.addEventListener("click", () => {
  trial = [];
  say("");
  render();
  shareLater();
});

tell.addEventListener("click", async () => {
  const moment = momentHere();
  const solution = session?.answer?.solution;
  const text = session
    ? solution
      ? `Spiegami perché ${solution.best} è la mossa migliore nel puzzle ${puzzle()!.puzzle_id} (partita ${solution.game_id}, ply ${solution.ply}).`
      : `Dammi un indizio per il puzzle ${puzzle()!.puzzle_id} senza dirmi la mossa.`
    : live
      ? live.result
        ? `Rivediamo la partita ${live.game_id} con review_game: dove ho sbagliato?`
        : `Commenta la partita ${live.game_id} dopo ${live.ply} semimosse, senza dirmi che cosa giocare adesso. Leggi lo stato con get_game_state.`
      : moment && game
        ? `Spiegami ${moment.move} nella partita ${game.game_id}: perché è un problema e che cosa dovevo vedere?`
        : `Spiegami questa posizione usando analyze_position. ${describe()}`;
  try {
    const result = await app.sendMessage({ role: "user", content: [{ type: "text", text }] });
    say(result.isError ? "Claude ha rifiutato il messaggio: scrivi tu in chat." : "Messaggio inviato in chat.", !!result.isError);
  } catch (error) {
    say(`Messaggio non inviato (${(error as Error).message}): scrivi tu in chat.`, true);
  }
});

$("resign").addEventListener("click", () => {
  if (resigning) return void playLive("abbandona");
  resigning = true;
  render();
});
$("retry").addEventListener("click", () => goToPuzzle(session?.at ?? 0));
$("reveal").addEventListener("click", () => void answerPuzzle());
$("next-puzzle").addEventListener("click", () => goToPuzzle((session?.at ?? 0) + 1));

function renderMoves(loaded: Game) {
  moveList.replaceChildren(
    ...loaded.positions.slice(1).map((position, ply) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = ply % 2 === 0 ? `${ply / 2 + 1}. ${position.san}` : position.san!;
      const labels: Record<string, string> = { inaccuracy: "?!", mistake: "?", blunder: "??" };
      if (position.judgement) {
        button.classList.add(position.judgement);
        button.append(labels[position.judgement] ?? "");
      }
      button.addEventListener("click", () => go(ply + 1));
      item.append(button);
      return item;
    }),
  );
}

async function openGame(gameId: string, startPly?: number | null) {
  title.textContent = "Carico la partita…";
  const loaded = await call<Game>("board_game", { game_id: gameId });
  game = loaded;
  index = Math.min(startPly ?? loaded.moments[0]?.ply ?? 0, loaded.positions.length - 1);
  title.textContent = loaded.title;
  $("navigation").hidden = moveList.hidden = false;
  renderMoves(loaded);
  ground.set({ orientation: loaded.user_color });
}

app.ontoolresult = async (result) => {
  const data = result.structuredContent as { view?: string; game_id?: string; start_ply?: number | null } | undefined;
  try {
    if (result.isError || !data?.view) throw new Error(textOf(result) || "Risposta del server non riconosciuta.");
    game = root = session = live = null;
    trial = [];
    if (data.view === "review") await openGame(data.game_id!, data.start_ply);
    else if (data.view === "puzzles") {
      const items = (data as unknown as { puzzles: PuzzleQuestion[] }).puzzles;
      if (!items.length) {
        title.textContent = "Nessun puzzle da fare adesso";
        document.querySelector<HTMLElement>(".stage")!.hidden = document.querySelector<HTMLElement>(".side")!.hidden = true;
        return;
      }
      session = { items, at: 0, answer: null, solved: 0 };
      $("bar").hidden = true;
      $("puzzle-actions").hidden = false;
      $("move-label").textContent = "La tua mossa";
      goToPuzzle(0);
    } else if (data.view === "live") {
      // Il risultato può essere vecchio, se la conversazione viene riaperta: conta lo stato attuale.
      live = await call<Live>("board_state", { game_id: data.game_id! });
      $("bar").hidden = true;
      $("live-actions").hidden = false;
      $("move-label").textContent = "La tua mossa";
      submit.textContent = "Gioca";
      ground.set({ orientation: live.user_color });
    } else {
      root = data as Analysis;
      title.textContent = "Analisi della posizione";
      ground.set({ orientation: root.turn });
    }
    render();
    shareLater();
  } catch (error) {
    title.textContent = "Scacchiera non disponibile";
    say((error as Error).message, true);
  }
};

function applyContext(context: Partial<McpUiHostContext> | undefined) {
  if (context?.theme) applyDocumentTheme(context.theme);
  if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
}
app.onhostcontextchanged = applyContext;
app.ontoolcancelled = () => {
  title.textContent = "Richiesta annullata";
};

new ResizeObserver(() => ground.redrawAll()).observe($("board"));
render();
app.connect().then(
  () => {
    applyContext(app.getHostContext());
    if (!current() && !session && !live) title.textContent = "In attesa dei dati…";
  },
  (error: Error) => say(`Collegamento non riuscito: ${error.message}`, true),
);
