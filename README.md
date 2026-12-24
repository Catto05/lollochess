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

Per la scacchiera grande con commenti e chat nella stessa schermata, segui [Creare la pagina di studio](docs/pagina-di-studio.md).

## Che cosa chiedere

- «Analizza la mia ultima partita»
- «Perché continuo a perdere?»
- «Fammi vedere le sconfitte con il Nero»
- «Dammi puzzle basati sulle mie debolezze»
- «Gioca contro di me al mio livello»
- «E se qui avessi giocato Cf3?»

Sulla scacchiera puoi scorrere le mosse anche con le frecce della tastiera, saltare da un errore all'altro, provare alternative e premere **Spiegamelo**.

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
