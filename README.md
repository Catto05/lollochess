# LolloChess

Un coach di scacchi che gira sul tuo computer, dentro Claude. Importa le tue partite da Chess.com o Lichess, le analizza con Stockfish e ti fa vedere gli errori sulla scacchiera. **Stockfish calcola, Claude spiega.**

*A local chess coach for Claude Desktop: it imports your Chess.com or Lichess games, analyses them with Stockfish on your computer and lets Claude explain the engine's lines. Interface and docs are in Italian.*

![La pagina di studio: scacchiera con frecce a sinistra, commento del motore e chat a destra](docs/studio.png)

> **Prima versione.** È stata usata solo in Claude Desktop su Windows. Su Mac dovrebbe funzionare, ma nessuno l'ha ancora provata. Il codice non ha avuto una revisione di sicurezza indipendente.

## Che cosa fa

- **Rivede le partite** su una scacchiera, con gli errori e la mossa che era meglio.
- **Trova le tue debolezze** ricorrenti: aperture, fasi della partita, gestione del tempo.
- **Crea puzzle** dalle posizioni in cui hai sbagliato.
- **Gioca contro di te** al tuo livello con [Maia-3](https://github.com/CSSLab/maia3), una rete che imita le mosse umane.
- **Pagina di studio**: provi mosse, vai avanti e indietro e il commento del motore cambia subito.

## Ognuno ha i propri dati

Questo repository non contiene partite. Chi installa LolloChess parte da zero, scrive il proprio username e importa le proprie. Le partite restano sul suo computer: non esiste un server comune e nessun utente vede i dati di un altro. I dettagli, compreso che cosa arriva a Claude, sono in [Privacy e sicurezza](docs/privacy-e-sicurezza.md).

## Installazione

Serve [Claude Desktop](https://claude.com/download) su Windows o Mac.

1. Scarica il file `.mcpb` dalla pagina **Releases** di questo repository.
2. In Claude Desktop apri **Impostazioni > Estensioni > Impostazioni avanzate > Installa estensione** e scegli il file.
3. Chiudi del tutto Claude (anche dall'area di notifica) e riaprilo.
4. Scrivi in chat: «Importa le mie ultime 50 partite da Chess.com, sono `il-tuo-username`».

Il primo avvio scarica le dipendenze Python. Il primo import scarica Stockfish 19 (circa 80 MB su Windows) e la prima partita contro Maia i suoi pesi (21 MB). LolloChess controlla l'impronta SHA-256 di entrambi prima di usarli.

Il campo facoltativo "Contatto" viene inviato a Chess.com e Lichess insieme alle richieste, come consiglia Chess.com. Puoi lasciarlo vuoto.

Per la scacchiera grande con commenti e chat nella stessa schermata, apri la [pagina di studio vuota](https://claude.ai/artifact/GoSNB94MzRkm7Eo7AMKy8E) in Claude Desktop, scegli **Duplica** dal menu del titolo e poi, nella tua copia, **Installa come app**. I passaggi completi sono in [Creare la pagina di studio](docs/pagina-di-studio.md).

## Che cosa chiedere

- «Analizza la mia ultima partita»
- «Perché continuo a perdere?»
- «Fammi vedere le sconfitte con il Nero»
- «Dammi puzzle basati sulle mie debolezze»
- «Gioca contro di me al mio livello»
- «E se qui avessi giocato Cf3?»

Sulla scacchiera puoi scorrere le mosse anche con le frecce della tastiera, saltare da un errore all'altro, provare alternative e premere **Spiegamelo**.

## Usarlo con altri modelli

LolloChess è un server [MCP](https://modelcontextprotocol.io) locale: funziona con qualsiasi programma che sappia avviarne uno (*stdio*), quindi anche con GPT, Gemini o un modello che gira sul tuo computer. Il file `.mcpb` serve solo a Claude Desktop. Per gli altri si usa il codice.

1. Installa [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Scarica questo repository (**Code > Download ZIP**, oppure `git clone`) in una cartella che non sposterai.
3. Apri un terminale in quella cartella ed esegui `uv sync --frozen`. Scarica le dipendenze, così il primo avvio non supera il tempo massimo del programma.
4. Aggiungi il server al programma che usi, sostituendo il percorso con il tuo.

**LM Studio, Cursor, Gemini CLI** e gli altri che usano il formato `mcpServers`. In LM Studio il file si apre da **Program > Install > Edit mcp.json**, in Gemini CLI è `~/.gemini/settings.json`:

```json
{
  "mcpServers": {
    "lollochess": {
      "command": "uv",
      "args": ["run", "--frozen", "--directory", "C:/percorso/lollochess", "src/server.py"]
    }
  }
}
```

**App ChatGPT per computer, Codex CLI e la sua estensione per editor** condividono `~/.codex/config.toml`:

```toml
[mcp_servers.lollochess]
command = "uv"
args = ["run", "--frozen", "--directory", "C:/percorso/lollochess", "src/server.py"]
startup_timeout_sec = 60
```

**VS Code**: segui la [guida ai server MCP](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration) con lo stesso comando e gli stessi argomenti.

Poi riavvia il programma e chiedi, per esempio: «Importa le mie ultime 50 partite da Chess.com, sono `il-tuo-username`».

Che cosa cambia rispetto a Claude:

- **Scacchiera in chat**: compare solo nei programmi che supportano [MCP Apps](https://modelcontextprotocol.io/extensions/client-matrix). Negli altri ricevi le stesse analisi come testo, e puzzle e partite si giocano scrivendo le mosse.
- **Pagina di studio**: è un artefatto di Claude, quindi altrove non c'è.
- **Siti web**: ChatGPT o Gemini aperti nel browser non possono avviare un server sul tuo computer.
- **Modello**: deve saper usare gli strumenti (*tool calling*). I modelli locali piccoli possono sbagliare strumento o ignorare le regole. Se il tuo suggerisce mosse di testa sua, scrivigli: «Usa solo mosse e valutazioni restituite da LolloChess».
- **Privacy**: le analisi richieste in chat arrivano al fornitore del modello che scegli. Con un modello locale restano sul tuo computer.

Le partite importate sono in comune con Claude Desktop, se usi entrambi sullo stesso computer. Il server è stato provato con un client MCP generico, non con ognuno di questi programmi: se una configurazione non funziona, apri una segnalazione.

## Se qualcosa non va

| Problema | Che cosa fare |
| --- | --- |
| I tool di LolloChess non compaiono | Chiudi del tutto Claude e riaprilo. Il primo avvio può richiedere qualche minuto. |
| «Sto scaricando Stockfish» | Succede solo la prima volta: riprova dopo un minuto. |
| Username non trovato | Usa quello che compare nell'indirizzo del tuo profilo, non il nome visualizzato. |
| Su Windows il pulsante che scrive in chat smette di funzionare | Riavvia Claude: è un [problema noto](https://github.com/anthropics/claude-ai-mcp/issues/1438) dopo una sessione Code. |
| Altro | Guarda `lollochess.log` nella cartella `.lollochess` del tuo utente, poi apri una segnalazione. Togli prima i dati che non vuoi rendere pubblici. |

## Documentazione

- [Creare la pagina di studio](docs/pagina-di-studio.md)
- [Privacy e sicurezza](docs/privacy-e-sicurezza.md)
- [Come funziona](docs/come-funziona.md): analisi, soglie, report, puzzle e limiti
- [Contribuire](CONTRIBUTING.md)
- [Licenze](docs/licenze.md)
- [Novità](CHANGELOG.md)

## Licenza

GPL-3.0-or-later, tranne `src/lollochess/maia.py` che è AGPL-3.0. Vedi [Licenze](docs/licenze.md).
