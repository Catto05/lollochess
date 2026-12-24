// Stockfish 19 (rete ridotta) in un worker, con ripiego sul LolloChess installato nel computer.
export const START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

// Stessa formula di Lichess usata dall'estensione: probabilità di vittoria dai centipedoni.
export const winOf = (cp) => 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * Math.max(-1000, Math.min(1000, cp)))) - 1);

const toWhite = (kind, value, white) => {
  const v = white ? value : -value;
  if (kind === "mate") {
    // "mate 0" vuol dire che chi muove è già sotto matto
    const up = value === 0 ? !white : v > 0;
    return { text: value === 0 ? "#" : `#${v}`, win: up ? 100 : 0, mate: v };
  }
  return { text: `${v >= 0 ? "+" : "−"}${(Math.abs(v) / 100).toFixed(1)}`, win: winOf(v), cp: v };
};

class Search {
  constructor(job) { Object.assign(this, job); }
}

export class Engine {
  constructor(url) {
    this.queue = [];
    this.cache = new Map();
    this.ready = new Promise((resolve, reject) => {
      try { this.worker = new Worker(url); } catch (error) { reject(error); return; }
      this.worker.onerror = (event) => reject(new Error(event.message || "motore non avviato"));
      setTimeout(() => reject(new Error("motore non avviato in tempo")), 25000);
      this.worker.onmessage = ({ data }) => {
        const text = String(data);
        if (text === "uciok") { this.send("setoption name Hash value 32"); this.send("isready"); }
        else if (text === "readyok") resolve();
        else this.read(text);
      };
      this.send("uci");
    });
    this.ready.catch(() => {});
  }
  send(text) { this.worker.postMessage(text); }

  /** Analizza una posizione. `signal` la interrompe; `onInfo` riceve i risultati parziali. */
  async analyse(fen, { ms = 1200, depth = 20, lines = 3, signal, onInfo } = {}) {
    const key = `${fen}|${lines}`;
    const known = this.cache.get(key);
    if (known && (known.ms >= ms || known.depth >= depth)) { onInfo?.(known); return known; }
    await this.ready;
    if (signal?.aborted) throw new DOMException("", "AbortError");
    return new Promise((resolve, reject) => {
      const job = new Search({ fen, key, ms, depth, lines, onInfo, resolve, reject, found: [], seen: 0 });
      signal?.addEventListener("abort", () => {
        if (job === this.job) { job.stopped = true; this.send("stop"); }
        else this.queue = this.queue.filter((other) => other !== job);
        reject(new DOMException("", "AbortError"));
      });
      this.queue.push(job);
      this.pump();
    });
  }
  pump() {
    if (this.job || !this.queue.length) return;
    const job = (this.job = this.queue.shift());
    this.send(`setoption name MultiPV value ${job.lines}`);
    this.send(`position fen ${job.fen}`);
    this.send(`go depth ${job.depth} movetime ${job.ms}`);
  }
  read(text) {
    const job = this.job;
    if (!job) return;
    if (text.startsWith("info ") && !text.includes("bound") && /\bscore\b/.test(text)) {
      const [, kind, value] = text.match(/score (cp|mate) (-?\d+)/);
      const depth = Number(text.match(/\bdepth (\d+)/)[1]);
      const index = Number(text.match(/multipv (\d+)/)?.[1] ?? 1) - 1;
      const pv = text.match(/ pv (.+)$/)?.[1].trim().split(" ") ?? [];
      job.found[index] = { ...toWhite(kind, Number(value), job.fen.split(" ")[1] === "w"), pv, depth };
      if (!job.stopped && depth >= 8 && index === 0 && depth > job.seen) { job.seen = depth; job.onInfo?.(this.result(job)); }
    } else if (text.startsWith("bestmove")) {
      this.job = null;
      if (!job.stopped) {
        const result = this.result(job);
        this.cache.set(job.key, result);
        if (this.cache.size > 600) this.cache.delete(this.cache.keys().next().value);
        job.resolve(result);
      }
      this.pump();
    }
  }
  result(job) {
    const lines = job.found.filter(Boolean);
    const [top] = lines;
    return { text: top?.text ?? "=", win: top?.win ?? 50, mate: top?.mate, depth: top?.depth ?? 0, ms: job.ms, lines, by: "Stockfish 19 in questa pagina" };
  }
}
