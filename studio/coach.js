// La chat. Solo Stockfish suggerisce mosse: Claude riceve le sue varianti e le mette in parole.
const $ = (id) => document.getElementById(id);
const RULES = `Metti in parole semplici le analisi di Stockfish per un giocatore amatoriale. Rispondi in italiano, dandogli del tu.
Regole:
- Non sei tu a giocare: mosse, consigli, minacce, piani e valutazioni vengono SOLO dai dati di Stockfish qui sotto. Non proporre e non nominare nessuna mossa che non c'è, nemmeno come esempio, e non dare giudizi tuoi sulla posizione.
- Se i dati non bastano per rispondere, dillo e invita a provare la mossa sulla scacchiera, così Stockfish la valuta.
- Spiega l'idea che si vede nelle varianti: che cosa viene attaccato, catturato o lasciato indifeso. Niente elenchi di numeri.
- Al massimo 90 parole, testo semplice senza markdown. Scrivi le mosse come nei dati (Nf3, Bxc6, O-O).
- Se una variante aiuta a capire, chiama mostra una volta con il suo numero: la scacchiera la anima mentre lui legge.`;
const MOVE = /\b(?:[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h]x[a-h][1-8]|[a-h][18]=[QRBN]|O-O(?:-O)?)/g;
const PAWN = /(?:\d+\.+\s*|(?:gioc|sping|avanz|muov)\S*\s+(?:il pedone |un pedone )?(?:in |a )?|(?:meglio|dopo|con|prova|considera)\s+)([a-h][1-8])\b/gi;

/** Toglie le frasi che nominano mosse assenti dai dati di Stockfish. */
export function onlyEngineMoves(text, allowed) {
  let removed = 0;
  // Il punto dei numeri di mossa ("12. Nf3") non chiude una frase.
  const kept = text.split(/(?<=(?<!\d)[.!?…])(?=\s)|(?<=\d{3}[.!?])(?=\s)|(?<=[a-h][1-8][+#]?[.!?])(?=\s)|(?=\n)/).filter((sentence) => {
    const named = [...sentence.matchAll(MOVE)].map((m) => m[0]).concat([...sentence.matchAll(PAWN)].map((m) => m[1]));
    const fine = named.every((move) => allowed.has(move));
    if (!fine) removed += 1;
    return fine;
  });
  return { text: kept.join("").trim(), removed };
}
const ERRORS = {
  not_granted: "Per rispondere qui la pagina deve poter usare Claude: ricaricala e accetta la richiesta. I commenti del motore funzionano comunque.",
  sampling_disabled: "Claude non è disponibile per questo account da questa pagina. I commenti del motore funzionano comunque.",
  rate_limited: "Hai raggiunto il limite di utilizzo per ora: riprova più tardi.",
  session_expired: "Accedi di nuovo a Claude e riprova.",
  refused: "Claude non ha risposto a questa domanda: prova a scriverla in un altro modo.",
};

export class Coach {
  constructor(app) {
    this.app = app;
    this.sample = window.claude?.use ? window.claude.use("sample").catch(() => null) : Promise.resolve(null);
    $("send").onclick = () => (this.running ? this.running.abort() : this.ask($("question").value));
    $("question").onkeydown = (event) => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!this.running) this.ask(event.target.value); } };
    $("question").oninput = (event) => { event.target.style.height = "auto"; event.target.style.height = `${event.target.scrollHeight + 2}px`; };
    for (const button of document.querySelectorAll("#presets button")) button.onclick = () => this.ask(button.dataset.q);
  }
  open(id) {
    this.running?.abort();
    this.id = id;
    this.messages = this.app.store.get(`chat:${id}`, []);
    this.draw();
  }
  save() { this.app.store.set(`chat:${this.id}`, this.messages.slice(-30)); }

  async ask(question) {
    question = question.trim();
    if (!question || this.running) return;
    const { app } = this;
    const id = this.id;
    const mine = { from: "tu", text: question, at: app.place(), title: app.title() };
    const reply = { from: "claude", text: "Ci penso…", at: mine.at, title: mine.title };
    const history = this.messages.filter((m) => !m.failed).slice(-6).map((m) => ({ role: m.from === "tu" ? "user" : "assistant", content: `[${m.title}] ${m.text}` }));
    this.messages.push(mine, reply);
    $("question").value = ""; $("question").style.height = "";
    const control = (this.running = new AbortController());
    $("send").textContent = "Ferma";
    this.draw(true);
    try {
      const sample = await this.sample;
      if (!sample) throw { code: "sampling_disabled" };
      const limits = await sample.limits().catch(() => ({}));
      const { text: facts, lines, allowed } = await app.facts(question);
      if (control.signal.aborted) throw { code: "cancelled" };
      const clean = (raw) => onlyEngineMoves(raw, allowed);
      const tools = [{
        name: "mostra",
        description: "Anima sulla scacchiera dell'utente una delle varianti numerate di Stockfish. Restituisce ok.",
        inputSchema: { type: "object", properties: { variante: { type: "integer", description: "Numero della variante nei dati" } }, required: ["variante"] },
        execute: ({ variante }) => {
          const demo = lines[Number(variante) - 1];
          if (!demo) throw new Error("Variante inesistente");
          reply.demo = demo;
          if (this.id === id && this.here(mine.at)) app.playDemo(demo);
          return "ok";
        },
      }];
      const content = `Dati di Stockfish sulla posizione che l'utente sta guardando:\n${facts}\n\nDomanda: ${question}`;
      const { text } = await sample([{ role: "user", content: RULES }, ...history, { role: "user", content }], {
        cache: false, signal: control.signal, ...(limits.tools ? { tools } : {}),
        onText: ({ text: so }) => { reply.text = clean(so).text || "Ci penso…"; if (this.id === id) this.drawText(reply); },
      });
      const checked = clean(text);
      reply.text = checked.text || "Per questa domanda i dati di Stockfish non bastano: prova la mossa sulla scacchiera e guarda il suo giudizio.";
      reply.removed = checked.removed;
    } catch (error) {
      reply.failed = true;
      reply.text = error.code === "cancelled" ? "Interrotto." : ERRORS[error.code] ?? "Claude non ha risposto: riprova tra poco.";
      if (!error.code) console.error(error);
    }
    this.running = null;
    $("send").textContent = "Chiedi";
    if (this.id === id) { this.save(); this.draw(true); }
  }
  here(at) { return JSON.stringify(at) === JSON.stringify(this.app.place()); }
  drawText(message) {
    const p = $("chat").querySelector(`[data-n="${this.messages.indexOf(message)}"] p`);
    if (p) { p.textContent = this.pretty(message); this.scroll(); }
  }
  pretty(m) { return m.from === "claude" ? m.text.replace(/\b([KQRBN])(?=[a-h]?[1-8]?x?[a-h][1-8])/g, (piece) => this.app.fig(piece)) : m.text; }
  scroll() { $("chat").lastElementChild?.scrollIntoView({ block: "nearest" }); }
  draw(follow) {
    const { app } = this;
    $("chat").replaceChildren(...this.messages.map((m, n) => {
      const box = document.createElement("article");
      box.className = `msg ${m.from}`; box.dataset.n = n;
      const head = document.createElement("header");
      const go = document.createElement("button");
      go.type = "button"; go.className = "chip"; go.textContent = m.title; go.title = "Vai a questa posizione";
      go.onclick = () => app.jump(m.at);
      head.append(m.from === "tu" ? "Tu su" : "Claude spiega", go);
      const p = document.createElement("p");
      p.textContent = this.pretty(m);
      box.append(head, p);
      if (m.removed) {
        const note = document.createElement("small");
        note.textContent = "Ho tolto una parte della risposta: citava mosse che Stockfish non ha calcolato.";
        box.append(note);
      }
      if (m.demo) {
        const row = document.createElement("div");
        row.className = "line";
        const play = document.createElement("button");
        play.type = "button"; play.className = "chip"; play.textContent = "▶ Mostra";
        play.onclick = () => { app.jump(m.at); app.playDemo(m.demo); };
        row.append(play, ...app.lineChips(m.demo.base, m.demo.steps));
        box.append(row);
      }
      return box;
    }));
    if (follow) this.scroll();
  }
}
