# Creare la pagina di studio

La pagina di studio è un artefatto di Claude, senza partite dentro. **Ognuno usa la propria copia, installata come app**: Claude permette di usare un'estensione del computer solo al proprietario della pagina, e solo quando la pagina è installata come app. Con il link di un altro, o nella finestra normale di Claude, la scacchiera funziona ma non puoi importare le partite.

## Che cosa serve

- LolloChess installato in Claude Desktop (vedi [README](../README.md)).
- Una versione aggiornata di Claude Desktop, che permetta di [installare gli artefatti come app](https://support.claude.com/en/articles/18516354-install-an-artifact-as-an-app).

## Con il link della pagina vuota

1. Apri la [pagina di studio vuota](https://claude.ai/artifact/GoSNB94MzRkm7Eo7AMKy8E) in Claude Desktop e scegli **Duplica** dal menu del titolo. La copia è privata: la vedi solo tu.
2. Nella copia, apri il menu del titolo e scegli **Installa come app** (se non c'è, guarda sotto **Dettagli**).
3. Apri l'app dal menu Start, nella cartella **Claude Apps**. Lascia aperto anche Claude.
4. Premi **Inizia**, scegli il sito e scrivi il tuo username.
5. Accetta le richieste di permesso: una serve a usare LolloChess, l'altra a far rispondere Claude nella chat.

Provato su Windows. Su Mac i passaggi dovrebbero essere gli stessi, ma non è stato provato.

## Senza link, dai file

Serve un piano Claude a pagamento: gli artefatti creati da Claude Code [richiedono Pro o superiore](https://code.claude.com/docs/en/artifacts#availability).

1. Scarica `lollochess-studio-….zip` dalla pagina **Releases** ed estrailo. In alternativa usa la cartella `studio` di questo repository.
2. In Claude Desktop apri una sessione **Code** in quella cartella.
3. Incolla questa richiesta:

   ```text
   Crea un artefatto privato intitolato "LolloChess studio" con i file di questa cartella.
   Pubblicali così come sono, senza modificarli e mantenendo i percorsi (compresa la cartella lib);
   la pagina è index.html. Dichiara esattamente le capacità scritte in capabilities.json.
   Non aggiungere partite o altri dati.
   ```

4. Prosegui dal punto 2 qui sopra: installa la pagina come app.

Questa seconda strada segue la documentazione di Claude, ma non è ancora stata provata da un altro utente. Se un passaggio è diverso, apri una segnalazione.

## Uso

| Vuoi | Fai |
| --- | --- |
| Aggiungere le partite appena giocate | **Importa nuove** |
| Provare un'idea | Muovi un pezzo: il giudizio cambia subito |
| Andare avanti e indietro, anche tra le prove | ◀ ▶ o le frecce della tastiera |
| Vedere che cosa intende il motore | **Mostra**, oppure una mossa delle varianti |
| Continuare da una variante | **Prova da qui** |
| Studiare una partita di altri | **Opzioni**, poi incolla il PGN |
| Cambiare username o cancellare i dati | **Opzioni** |

Le frecce: rossa l'errore, verde la mossa migliore, blu la risposta dell'avversario, gialla la minaccia.

Se apri la pagina nel browser o nella finestra normale di Claude, scacchiera e motore funzionano ma l'importazione no.

## Aggiornamento

La tua copia non si aggiorna da sola. Duplica di nuovo la pagina vuota e reimporta le partite: LolloChess le ha già analizzate, quindi è veloce. Se l'hai creata dai file, scarica la nuova versione e chiedi a Claude di aggiornare **lo stesso** artefatto, indicandone il link.
