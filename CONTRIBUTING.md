# Contribuire

Segnalazioni e modifiche sono benvenute, soprattutto prove su Mac.

## Regole del progetto

- **Solo Stockfish suggerisce mosse.** Valutazioni, varianti e legalità vengono sempre dal codice, mai da un modello linguistico.
- **Mai dati di persone vere** nel repository: niente partite, username, database o log. Nei test usa nomi inventati e partite scritte apposta.
- Interfaccia, commenti e documenti sono in italiano.

## Ambiente

Servono [uv](https://docs.astral.sh/uv/) e Node.js.

```sh
cd ui && npm ci && npm run build && npm run build:test-host && cd ..
uv sync --group dev
uv run --group dev playwright install chromium
LOLLOCHESS_STOCKFISH=/percorso/stockfish LOLLOCHESS_MAIA=/percorso/maia3-5m.pt uv run --group dev pytest -n 3
```

Senza `LOLLOCHESS_STOCKFISH` o `LOLLOCHESS_MAIA` i test che li richiedono vengono saltati. Le API esterne sono simulate. Le due interfacce sono provate in Chromium con un host minimo, non in Claude Desktop.

## Struttura

| Cartella | Contenuto |
| --- | --- |
| `src/lollochess` | Server MCP. `app.py` contiene i tool, `board.html` è compilato da `ui`. |
| `ui` | Scacchiera mostrata in chat (TypeScript, Vite). |
| `studio` | Pagina di studio, senza compilazione. |
| `tests` | Test del server e delle interfacce. |

Dopo una modifica in `ui` ricompila e includi `board.html`. Per aggiungere un avversario basta una classe con `name` e `choose` in `src/lollochess/opponent.py`.

## Variabili d'ambiente

| Nome | Effetto |
| --- | --- |
| `LOLLOCHESS_HOME` | Cartella dei dati al posto di `~/.lollochess` |
| `LOLLOCHESS_WORKERS` | Numero di processi Stockfish |
| `LOLLOCHESS_STOCKFISH`, `LOLLOCHESS_MAIA` | File già scaricati da usare |
| `LOLLOCHESS_CONTACT` | Contatto inviato a Chess.com e Lichess |

## Rilascio

1. Aggiorna la versione in `manifest.json`, `pyproject.toml`, `src/lollochess/sources.py` e `ui/src/main.ts`, poi `CHANGELOG.md`.
2. In **Actions > Rilascio** premi **Run workflow**: GitHub prepara una bozza con estensione, pagina di studio e impronte.
3. Controlla la bozza in **Releases** e pubblicala: il tag nasce in quel momento.
