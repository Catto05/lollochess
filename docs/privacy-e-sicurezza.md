# Privacy e sicurezza

## Dove stanno i dati

| Dato | Dove | Chi lo vede |
| --- | --- | --- |
| Partite, analisi, puzzle, partite contro Maia, log | Cartella `.lollochess` del tuo utente | Chi usa il tuo account del computer. Su Mac e Linux la cartella è leggibile solo da te. |
| Partite, username e chat nella pagina di studio | Memoria del browser o dell'app che usi | Chi usa quel browser. Non fanno parte della pagina: chi apre il suo link non li vede. |

Il progetto non ha un server, un account o statistiche d'uso. L'autore non riceve nulla.

Due persone che usano **lo stesso account del computer** condividono la cartella `.lollochess`. Per tenerle separate servono due account del computer.

## Che cosa esce dal computer

- **Chess.com o Lichess**: lo username cercato e, se lo hai compilato, il contatto. Le partite su quei siti sono già pubbliche per chi conosce lo username.
- **GitHub e Hugging Face**: il download di Stockfish e dei pesi di Maia-3.
- **Claude**: ciò che i tool restituiscono entra nella conversazione, quindi partite, nomi dei giocatori e valutazioni. Nella pagina di studio, quando fai una domanda, Claude riceve i nomi dei giocatori, la posizione, le mosse di prova, le varianti di Stockfish e gli ultimi messaggi. Per il resto valgono le [condizioni di Anthropic](https://www.anthropic.com/legal/privacy).
- **Un altro modello**, se usi LolloChess [fuori da Claude](../README.md#usarlo-con-altri-modelli): riceve le stesse informazioni e valgono le condizioni del suo fornitore. Un modello locale non le manda a nessuno.
- **Google Fonts**: la pagina di studio carica da lì il carattere del testo.

## Cancellare tutto

1. Nella pagina di studio: **Opzioni > Cancella tutto da questa pagina**.
2. Chiudi Claude ed elimina la cartella `.lollochess` (`C:\Users\nome\.lollochess` su Windows, `~/.lollochess` su Mac).
3. Le conversazioni e l'artefatto si eliminano da Claude.

## Che cosa è stato controllato

Il 24 dicembre 2026 il codice è stato controllato da Claude, su richiesta dell'autore. **Non è una revisione indipendente**: anche buona parte del codice è stata scritta con Claude.

- **Download**: Stockfish e Maia-3 hanno versione e impronta SHA-256 fissate; un file diverso viene rifiutato.
- **Pesi di Maia-3**: il formato di PyTorch può contenere codice. Il lettore accetta solo tensori e rifiuta ogni altra classe.
- **Rete**: gli username sono limitati a lettere, numeri e trattini; gli indirizzi di archivio restituiti da Chess.com devono appartenere a Chess.com.
- **Database**: i valori passano sempre come parametri, mai dentro il testo SQL.
- **Pagine**: nomi e testi esterni sono inseriti come testo, mai come HTML. Un test lo verifica.
- **Permessi**: la pagina di studio può usare solo i cinque tool elencati in `studio/capabilities.json`. Nessuno legge file o esegue comandi a scelta di chi chiama.
- **Dipendenze**: `pip-audit` e `npm audit` non segnalavano vulnerabilità note in quella data.

Il controllo ha portato a una correzione: su Mac e Linux la cartella dei dati era leggibile dagli altri utenti del computer.

Restano questi limiti:

- L'estensione gira con i permessi del tuo utente, come ogni estensione locale di Claude Desktop.
- Il database non è cifrato.
- I nomi dei giocatori e i PGN incollati arrivano a Claude come testo. Un PGN preparato apposta potrebbe provare a influenzarne le risposte.

Per segnalare un problema vedi [SECURITY.md](../SECURITY.md).
