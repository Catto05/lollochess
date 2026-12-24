# Come funziona

Regola di base: **Stockfish calcola, Claude spiega.** Mosse, valutazioni e varianti vengono sempre dal motore. Il server non chiama nessuna API di modelli linguistici.

```
Claude Desktop ──MCP su stdio──> server Python (src/lollochess)
                                   ├─ Chess.com / Lichess   partite pubbliche
                                   ├─ Stockfish 19          processo locale
                                   ├─ Maia-3                rete neurale, in NumPy
                                   └─ SQLite                ~/.lollochess
Pagina di studio ──ponte di Claude──> gli stessi tool del server
      └─ Stockfish 19 (rete ridotta) in WebAssembly, dentro la pagina
```

## Analisi

- Ogni processo Stockfish usa un thread. Sono la metà dei core logici, modificabili con `LOLLOCHESS_WORKERS`.
- Prima passata: tutte le posizioni a profondità 12. Seconda passata: profondità 18, solo sulle tue mosse che nella prima costano almeno 3 punti di probabilità di vittoria.
- Gli errori si misurano in punti di probabilità di vittoria persi, con la formula e le soglie di Lichess: imprecisione da 5, errore da 10, errore grave da 15. Così perdere 3 pedoni di vantaggio in una partita già vinta non conta come un errore grave.
- Gli errori dell'avversario vengono solo dalla prima passata.
- Sulle 50 partite rapid di prova l'analisi ha richiesto 77 secondi su un PC Windows e 286 su una macchina cloud con 4 core.
- Al termine `get_import_status` riporta il tempo di analisi misurato.

## Report

- Conta come errore una mossa che costa almeno 10 punti di probabilità di vittoria. Le percentuali escludono le mosse in cui non era possibile perderne tanti: una sola mossa legale o partita già persa.
- Ogni gruppo (colore, apertura, fase, tempo) è confrontato con il resto delle tue partite, non con altri giocatori. "Dato solido" vuol dire almeno 2,6 deviazioni standard, "indizio" almeno 1,6.
- Sotto 8 partite un gruppo è segnato come campione piccolo. Sotto 20 partite il report mostra i numeri ma non propone debolezze.
- Le mosse di una stessa partita non sono indipendenti e i confronti sono molti: anche un "dato solido" può essere un caso.
- Tempo rimasto e tempo per mossa si contano solo dopo l'apertura.

## Puzzle

- Vengono dalle tue partite analizzate: la posizione è quella prima della mossa che ti è costata almeno 5 punti a profondità 18.
- La posizione diventa un puzzle solo se la mossa migliore supera la seconda di almeno 10 punti di probabilità di vittoria e ti lascia almeno al 45%. Se due mosse sono quasi equivalenti, il puzzle non viene creato.
- Si chiede una sola mossa, quella migliore. Il resto della variante viene mostrato dopo.
- Un puzzle sbagliato, o di cui hai chiesto la soluzione, torna dopo un giorno. Se poi lo risolvi torna dopo 3, 7, 21 e 60 giorni; se lo sbagli di nuovo si ricomincia. Risolverlo subito dopo l'errore non sposta la data.
- Un puzzle risolto al primo colpo non viene riproposto.

## Partita contro Maia-3

- L'avversario è Maia-3 5M, una rete addestrata a prevedere le mosse umane su partite blitz di Lichess. La mossa viene estratta a sorte secondo le probabilità previste, quindi non è sempre la stessa.
- Il tuo livello è il punteggio dell'ultima partita del tipo che giochi di più. Viene convertito sulla scala Lichess blitz con la [tabella di ChessGoals](https://chessgoals.com/rating-comparison/) di luglio 2026. È una stima: metà dei giocatori sta entro circa 70 punti, e sotto 815 rapid o 500 blitz di Chess.com la tabella è prolungata in linea retta. Se l'avversario è troppo forte o debole, chiedi un altro livello.
- Lo stato sta nel server. Ogni mossa dichiara quante semimosse erano già state giocate, così un doppio clic o una scacchiera vecchia non muovono due volte.
- Dopo ogni mossa Claude riceve anche il giudizio di Stockfish sulla tua. Quando muovi sulla scacchiera lo legge con `get_game_state`.
- La partita finita si può rivedere con gli errori, ma non entra nel report né nei puzzle.
- Se Maia-3 non è disponibile gioca Stockfish a forza limitata, meno umano e non tarato sul tuo livello.
- Non ci sono orologio, offerta di patta o annullamento della mossa.

## Pagina di studio

- Il commento immediato viene da Stockfish 19 con rete ridotta, che gira nella pagina e pensa meno di due secondi per posizione. Sulle mosse della partita il giudizio è invece quello dell'analisi completa.
- Claude riceve le varianti di Stockfish già numerate e può solo spiegarle o farne animare una. La pagina toglie dalla risposta le frasi che nominano altre mosse.
- Quel filtro riconosce le mosse scritte in notazione. Un consiglio scritto a parole ("sposta il cavallo al centro") può sfuggirgli.

## Limiti

- Un errore che a profondità 12 sembra costare meno di 3 punti non viene approfondito.
- I motivi tattici vengono da regole semplici: pezzo in presa, forchetta, inchiodatura al re, matto e vantaggio sprecato. Negli altri casi il server dice solo se la variante perde o guadagna materiale. Un motivo può mancare; se nessuna regola scatta, il server lo dice.
- Le istruzioni chiedono a Claude di usare solo i dati del motore, ma nessun server può impedirgli di aggiungere altro.
- Varianti (Chess960 ecc.), posizioni iniziali non standard e partite sotto le 5 mosse che non finiscono con un matto vengono escluse.
- I nomi delle aperture sono in inglese.
- Su Windows, dopo l'uso di una sessione Code, il pulsante che scrive in chat può smettere di funzionare finché non riavvii Claude ([segnalazione](https://github.com/anthropics/claude-ai-mcp/issues/1438)).
