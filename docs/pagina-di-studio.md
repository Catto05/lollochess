# Creare la pagina di studio

La pagina di studio è un artefatto di Claude. **Ognuno usa la propria copia**: Claude permette a una pagina di usare un'estensione locale solo al proprietario della pagina, quindi con il link di un altro la scacchiera funziona ma non puoi importare le tue partite.

La copia si fa con **Duplica**, nel menu del titolo della pagina: è privata e non contiene partite. Se chi ti ha parlato di LolloChess ti ha dato il link della pagina vuota, aprilo, duplicala e passa al punto 4 qui sotto. Altrimenti puoi crearla dai file.

## Che cosa serve

- LolloChess installato in Claude Desktop (vedi [README](../README.md)).
- Un piano Claude a pagamento: gli artefatti creati da Claude Code [richiedono Pro o superiore](https://code.claude.com/docs/en/artifacts#availability).

## Creazione dai file

1. Scarica `lollochess-studio-….zip` dalla pagina **Releases** ed estrailo. In alternativa usa la cartella `studio` di questo repository.
2. In Claude Desktop apri una sessione **Code** in quella cartella.
3. Incolla questa richiesta:

   ```text
   Crea un artefatto privato intitolato "LolloChess studio" con i file di questa cartella.
   Pubblicali così come sono, senza modificarli e mantenendo i percorsi (compresa la cartella lib);
   la pagina è index.html. Dichiara esattamente le capacità scritte in capabilities.json.
   Non aggiungere partite o altri dati.
   ```

4. Apri l'artefatto **nell'app Claude**, premi **Inizia**, scegli il sito e scrivi il tuo username.
5. Accetta le richieste di permesso: una serve a usare LolloChess, l'altra a far rispondere Claude nella chat.

Questa procedura è stata scritta seguendo la documentazione di Claude, ma non è ancora stata provata da un altro utente. Se un passaggio è diverso, apri una segnalazione.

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

Se apri la pagina in un browser normale, scacchiera e motore funzionano ma l'importazione no.

## Aggiornamento

Scarica la nuova versione e chiedi a Claude di aggiornare **lo stesso** artefatto, indicandone il link. Le partite salvate nel browser restano.
