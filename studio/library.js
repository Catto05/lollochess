// Le partite dell'utente: arrivano dal LolloChess installato nel suo computer e restano nel suo browser.
// La pagina non contiene partite: chi la pubblica o la condivide non condivide le proprie.
const HOST = "host:LolloChess";
const MAX = 300;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
export const FREE = { game_id: "libera", white: "", black: "", opening: "Scacchiera libera", uci: [] };

export class Library {
  constructor(store) {
    this.store = store;
    this.games = [];
    this.startWait = 3000;
    this.mcp = window.claude?.use ? window.claude.use("mcp").catch(() => null) : Promise.resolve(null);
  }
  /** Di chi sono le partite: { platform, username, count }, oppure null finché non lo dice. */
  get profile() { return this.store.get("profile", null); }
  set profile(value) { this.store.set("profile", value); }
  /** Ogni username ha il suo elenco: cambiandolo non si vedono le partite dell'altro. */
  get key() {
    const p = this.profile;
    return p ? `games:${p.platform}:${p.username.toLowerCase()}` : "games";
  }
  get(id) { return id === FREE.game_id ? FREE : this.games.find((g) => g.game_id === id); }
  load() { this.games = this.store.get(this.key, []); this.sort(); }
  sort() {
    // Prima le partite incollate, poi dalla più recente. Le partite dello stesso giorno restano nell'ordine di arrivo.
    const pasted = (g) => (/^(pgn|fen)-/.test(g.game_id) ? 1 : 0);
    this.games.sort((a, b) => pasted(b) - pasted(a) || (b.date ?? "").localeCompare(a.date ?? "") || (b.order ?? 0) - (a.order ?? 0));
  }
  add(...games) {
    const ids = new Set(games.map((g) => g.game_id));
    this.games = [...games, ...this.games.filter((g) => !ids.has(g.game_id))];
    this.sort();
    this.keep();
  }
  /** Salva nel browser; oltre il limite restano le partite più recenti. */
  keep() { this.games = this.games.slice(0, MAX); this.store.set(this.key, this.games); }

  async call(tool, input = {}, signal) {
    const mcp = await this.mcp;
    if (!mcp) throw Object.assign(new Error("Per importare serve una copia tua, installata come app: dal menu del titolo scegli Duplica, poi nella copia Installa come app."), { code: "no_host" });
    const ask = async () => {
      const result = await mcp.callTool(HOST, tool, input, { cache: false, signal });
      return result.structuredContent ?? result.payload;
    };
    try {
      for (let left = 2; ; left--) {
        try { return await ask(); } catch (error) {
          // Appena aperta l'app, LolloChess può essere ancora in avvio: la chiamata non è partita, si può ripetere.
          const starting = error.code === "server_not_connected" && tool !== "analyze_position";
          // Per il resto si ripetono solo le letture, una volta e solo se l'app dice che ha senso.
          const again = error.retryable && tool !== "import_games" && left === 2;
          if (!left || !(starting || again)) throw error;
          await wait(starting ? this.startWait : error.retryAfterMs ?? 1500);
        }
      }
    } catch (error) {
      if (error.code === "cancelled" && signal?.aborted) throw new DOMException("", "AbortError");
      const texts = {
        server_not_connected: "Da qui non raggiungo LolloChess. In Claude Desktop scegli Installa come app dal menu del titolo e apri la pagina da lì. Se è già installata, controlla che Claude sia aperto e l'estensione LolloChess attiva.",
        cancelled: "Importazione non autorizzata: premi di nuovo e accetta la richiesta dell'app.",
        not_in_manifest: "La pagina non ha il permesso di usare LolloChess: ricaricala e accetta la richiesta.",
        not_granted: "La pagina non ha il permesso di usare LolloChess: ricaricala e accetta la richiesta.",
      };
      const said = error.result?.structuredContent?.error ?? error.result?.content?.[0]?.text;
      const detail = [error.code, error.message].filter(Boolean).join(": ").slice(0, 300);
      const known = texts[error.code] && `${texts[error.code]} (${detail})`;
      throw Object.assign(new Error(said ?? known ?? `LolloChess non ha risposto a ${tool} (${detail}).`), { code: error.code });
    }
  }

  /** Allinea la pagina a LolloChess; con `importNew` prima scarica le partite appena giocate. */
  async sync({ importNew, say }) {
    const { platform, username, count } = this.profile;
    const key = this.key;
    if (importNew) {
      say("Chiedo le partite nuove…");
      let job = await this.call("import_games", { platform, username, count });
      for (let i = 0; i < 1200 && !["done", "failed"].includes(job.status); i++) {
        await wait(1500);
        job = await this.call("get_import_status", { job_id: job.job_id });
        const fresh = job.found - job.already_analyzed;
        say(job.phase === "analyzing" && fresh > 0 ? `Stockfish analizza le partite nuove: ${Math.max(0, job.analyzed - job.already_analyzed)} di ${fresh}` : "Scarico le partite…");
      }
      if (job.status !== "done") throw new Error(job.error ?? "L'importazione è ancora in corso: riprova tra poco.");
    }
    const listed = [];
    for (let total = 1; listed.length < Math.min(total, MAX); ) {
      const page = await this.call("list_games", { platform, username, limit: 50, offset: listed.length });
      total = page.total;
      if (!page.games.length) break;
      listed.push(...page.games);
    }
    const missing = listed.filter((g) => g.analyzed && !this.get(g.game_id));
    const added = [];
    let failure;
    for (const [i, game] of missing.entries()) {
      if (importNew) say(`Carico le partite: ${i + 1} di ${missing.length}`);
      let full;
      try { full = await this.call("get_game_moves", { game_id: game.game_id }); } catch (error) { failure = error; break; }
      if (this.key !== key) return []; // nel frattempo è cambiato username
      added.push({ ...full, order: Date.now() + missing.length - i });
    }
    // Le partite già arrivate restano anche se una non si carica: la volta dopo si riparte da lì.
    if (added.length) this.add(...added);
    if (failure) throw Object.assign(new Error(`Partite caricate: ${added.length} di ${missing.length}. ${failure.message}`), { added });
    return added;
  }

  /** Ripiego se il motore della pagina non parte: Stockfish del computer. */
  async position(fen, signal) {
    const data = await this.call("analyze_position", { fen }, signal);
    const sans = (text) => text.split(/\s+/).filter((word) => !/^\d+\.+$/.test(word));
    const white = data.turn === "white";
    const lines = data.lines.map((l) => ({ text: l.eval, win: white ? l.win_mover : 100 - l.win_mover, mate: Number(l.eval.match(/#(-?\d+)/)?.[1]) || undefined, pv: sans(l.line) }));
    return { text: data.eval, win: data.win_white, mate: lines[0]?.mate, depth: data.depth, lines, by: "Stockfish del tuo computer" };
  }
}
