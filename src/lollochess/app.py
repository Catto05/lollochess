"""Server MCP: tool per Claude e tool riservati alla scacchiera."""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Annotated, Any, Literal

import chess
import chess.engine
import httpx2
from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from . import engine as stockfish
from . import live, puzzles, ratings, report, view
from .analysis import analyse_game
from .db import Database, GameFilter, GameRecord, data_dir
from .jobs import Runner
from .opponent import Opponents
from .sources import VERSION, Interrupted, valid_username

BOARD_URI = "ui://lollochess/board.html"
BOARD_HTML = Path(__file__).with_name("board.html")

INSTRUCTIONS = """\
LolloChess importa e analizza le partite di scacchi dell'utente. Regola fondamentale:
tu spieghi, il motore calcola.
- Ogni valutazione, mossa consigliata, variante o giudizio su una mossa ("buona", "passiva",
  "perde un pedone") deve venire dal risultato di un tool di LolloChess in questa conversazione.
- Se l'utente chiede di una mossa o posizione che non è nei risultati, chiama analyze_position
  con quel FEN prima di rispondere. Se il tool non risponde, di' che non puoi valutarla.
- Non proseguire una variante oltre le mosse restituite e non inventare motivi tattici.
- Puoi spiegare con parole tue idee e principi generali, collegandoli ai dati ricevuti.
- Le valutazioni sono viste dal Bianco: +1.20 favorisce il Bianco, #-3 è matto del Nero in 3.
- Per domande generali ("perché continuo a perdere?", "qual è il mio punto debole?") chiama
  get_player_report. Conteggi, percentuali e confronti tra gruppi di partite vengono solo da lì:
  non ricavarli tu da list_games o dalle partite aperte.
- Di' sempre su quante partite si basa un'affermazione. Ciò che il report segna come "indizio" o
  "campione piccolo" va presentato così, non come una conclusione.
- Nei puzzle non rivelare la soluzione prima che l'utente risponda o la chieda.
- Nelle partite contro l'avversario (start_game) le mosse dell'avversario le sceglie il server, quelle
  dell'utente le sceglie l'utente: non inventare né le une né le altre. L'utente può muovere sulla
  scacchiera senza scriverti: prima di commentare chiama get_game_state.
- Se dai consigli di studio, collegali a una debolezza del report e a una partita di esempio.
"""

log = logging.getLogger("lollochess")

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


class ToolFailure(Exception):
    """Errore atteso, da riferire all'utente così com'è."""


def parse_board(fen: str) -> chess.Board:
    try:
        board = chess.Board(fen.strip())
    except ValueError as exc:
        raise ToolFailure(f"FEN non valido: {exc}") from exc
    if not board.is_valid():
        raise ToolFailure("Il FEN descrive una posizione impossibile.")
    return board


def parse_move(board: chess.Board, text: str) -> chess.Move:
    """Accetta UCI (e2e4, e7e8q) o SAN (e4, Nf3, O-O, e8=Q)."""
    text = text.strip()
    try:
        move = chess.Move.from_uci(text.lower())
        if board.is_legal(move):
            return move
    except ValueError:
        pass
    try:
        move = board.parse_san(text)
    except ValueError:
        move = chess.Move.null()
    if not move:  # parse_san accetta anche "--", la mossa nulla
        raise ToolFailure(f"Mossa non legale o non riconosciuta in questa posizione: {text!r}")
    return move


def _configure_log(path: Path) -> None:
    # stdout appartiene al protocollo MCP: il log va solo su file.
    logging.getLogger("httpx2").setLevel(logging.WARNING)  # scriverebbe ogni indirizzo per intero
    if not log.handlers:
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s pid=%(process)d %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False


def _respond(action: Callable[[], tuple[str, dict[str, Any]]]) -> CallToolResult:
    try:
        text, data = action()
    except (ToolFailure, stockfish.EngineError) as exc:
        return CallToolResult(
            content=[TextContent(type="text", text=str(exc))],
            structured_content={"error": str(exc)},
            is_error=True,
        )
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=data)


def create_server(home: Path | None = None, client: httpx2.Client | None = None) -> MCPServer:
    home = home or data_dir()
    db = Database(home / "lollochess.db")
    _configure_log(home / "lollochess.log")
    client = client or httpx2.Client(timeout=httpx2.Timeout(30, read=60))
    installer = stockfish.Installer(home / "engine", client)
    runner = Runner(db, installer, client)
    positions = stockfish.PositionEngine(installer)
    book = puzzles.PuzzleBook(db)
    live_games = live.LiveGames(db)
    opponents = Opponents(home / "maia", client, positions)
    closing = threading.Event()
    reviews: dict[str, threading.Thread] = {}

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        runner.start()
        try:
            yield
        finally:
            closing.set()
            runner.close()
            positions.close()

    def analyse_live(game: live.LiveGame) -> None:
        """Analizza una partita finita contro l'avversario, in un processo a parte."""
        try:
            engine = stockfish.start(installer.ensure(), background=True)
            try:
                live_games.save_analysis(game.id, analyse_game(engine, game.record(), closing))
            finally:
                engine.close()
        except Interrupted:
            pass  # riparte quando si chiede di rivederla
        except (stockfish.EngineError, chess.engine.EngineError) as exc:
            log.warning("analisi di %s non riuscita: %s", game.id, exc)

    def start_review(game: live.LiveGame) -> None:
        running = reviews.get(game.id)
        if game.moves and (running is None or not running.is_alive()):
            reviews[game.id] = threading.Thread(target=analyse_live, args=(game,), daemon=True)
            reviews[game.id].start()

    def analyzed_live_game(game_id: str) -> GameRecord:
        game = live_games.find(game_id)
        if game is None:
            raise ToolFailure(f"Nessuna partita con id {game_id!r}.")
        if not game.result:
            raise ToolFailure("Questa partita è ancora in corso: si può rivedere quando finisce.")
        if not game.moves:
            raise ToolFailure("La partita è finita prima della prima mossa: non c'è nulla da rivedere.")
        if game.analysis is None:
            start_review(game)
            reviews[game.id].join(20)
            game = live_games.find(game_id)
        if game is None or game.analysis is None:
            raise ToolFailure("Sto ancora analizzando la partita appena finita: riprova tra qualche secondo.")
        return game.record()

    def analyzed_game(game_id: str) -> GameRecord:
        if game_id.strip().startswith("live-"):
            return analyzed_live_game(game_id.strip())
        game = db.game(game_id.strip())
        if game is None:
            raise ToolFailure(
                "Nessuna partita importata: usa prima import_games."
                if game_id == "last"
                else f"Nessuna partita con id {game_id!r}: cercala con list_games."
            )
        if game.analysis_error:
            raise ToolFailure(f"L'analisi della partita {game.id} non è riuscita. Ripeti import_games per riprovare.")
        if game.analysis is None:
            raise ToolFailure(f"La partita {game.id} non è ancora analizzata: controlla get_import_status.")
        return game

    apps = Apps()

    @apps.tool(resource_uri=BOARD_URI, visibility=["model"], title="Rivedi una partita", annotations=READ_ONLY)
    def review_game(
        game_id: Annotated[str, Field(description='Id da list_games, oppure "last" per la più recente')] = "last",
        ply: Annotated[
            int | None, Field(ge=0, description="Momento su cui aprire la scacchiera, per esempio da get_player_report")
        ] = None,
    ) -> CallToolResult:
        """Mostra una partita su una scacchiera navigabile e restituisce i momenti critici dell'utente:
        FEN, mossa giocata, mossa migliore, varianti, valutazioni prima e dopo, motivi tattici."""
        return _respond(lambda: view.review(analyzed_game(game_id), ply))

    def analysed_position(board: chess.Board, depth: int, seconds: float) -> tuple[str, dict[str, Any]]:
        result, engine = positions.analyse(board, depth=depth, seconds=seconds)
        return view.position(board, result, engine)

    @apps.tool(resource_uri=BOARD_URI, visibility=["model"], title="Analizza una posizione", annotations=READ_ONLY)
    def analyze_position(
        fen: Annotated[str, Field(description="Posizione completa in formato FEN")],
        move: Annotated[
            str | None, Field(description="Mossa facoltativa da giocare prima di analizzare, in SAN o UCI")
        ] = None,
    ) -> CallToolResult:
        """Valuta una posizione con Stockfish, mostra la scacchiera e restituisce le tre mosse migliori con le varianti.
        Con `move` valuta la posizione dopo quella mossa: serve per rispondere a "e se avessi giocato...?"."""

        def action() -> tuple[str, dict[str, Any]]:
            board = parse_board(fen)
            if move:
                board.push(parse_move(board, move))
            return analysed_position(board, 20, 10)

        return _respond(action)

    @apps.tool(
        resource_uri=BOARD_URI,
        visibility=["model"],
        title="Puzzle dai tuoi errori",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
    )
    def get_puzzles(
        theme: Annotated[
            Literal[
                "mate", "fork", "pin", "free_piece", "win_material", "defense", "keep_advantage",
                "opening", "middlegame", "endgame",
            ]
            | None,
            Field(description="Tema o fase; se manca, un misto delle debolezze più frequenti"),
        ] = None,
        count: Annotated[int, Field(ge=1, le=20)] = 5,
        username: Annotated[str | None, Field(description="Serve solo se sono stati importati più giocatori")] = None,
    ) -> CallToolResult:  # fmt: skip
        """Mostra sulla scacchiera puzzle nati dagli errori dell'utente nelle sue partite.
        Prima ripropone quelli sbagliati in passato quando è ora, poi ne aggiunge di nuovi."""

        def action() -> tuple[str, dict[str, Any]]:
            players = book.players()
            if not players:
                raise ToolFailure("Nessuna partita importata: usa prima import_games.")
            if username is None and len(players) > 1:
                raise ToolFailure(f"Ci sono partite di più giocatori: {', '.join(players)}. Indica username.")
            player = (username or players[0]).strip().lower()
            book.sync()
            chosen, info = book.choose(player, theme, count, time.time())
            items = [puzzles.question(puzzle, game) for puzzle in chosen if (game := db.game(puzzle.game_id))]
            return puzzles.chosen_text(items, info, player, theme), {"view": "puzzles", "puzzles": items, **info}

        return _respond(action)

    @apps.tool(
        resource_uri=BOARD_URI,
        visibility=["app"],
        title="Risposta dalla scacchiera",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
    )
    def board_answer(puzzle_id: str, move: str | None = None) -> CallToolResult:
        """Riservato alla scacchiera: come answer_puzzle."""
        return _respond(lambda: check_answer(puzzle_id, move))

    def check_answer(puzzle_id: str, move: str | None) -> tuple[str, dict[str, Any]]:
        puzzle = book.find(puzzle_id.strip())
        game = db.game(puzzle.game_id) if puzzle else None
        if puzzle is None or game is None or game.analysis is None:
            raise ToolFailure(f"Nessun puzzle con id {puzzle_id!r}: usa get_puzzles.")
        board = view.boards(game)[puzzle.ply]
        facts = puzzles.facts_of(puzzle, game)
        solution = {
            key: facts[key]
            for key in ("best", "best_uci", "best_line", "played", "punishing_line", "eval_before")
            + ("win_before", "win_after", "second_best_win", "motifs")
        } | {"game_id": game.id, "ply": puzzle.ply}
        data: dict[str, Any] = {"view": "answer", "puzzle_id": puzzle.id}
        if move is None:
            state = book.record(puzzle, None, False)
            text = puzzles.solved_text(puzzle, facts, state, "Soluzione mostrata: il puzzle conta come non risolto.")
            return text, {**data, "correct": False, "solution": solution, "next": puzzles.next_text(state)}
        parsed = parse_move(board, move)
        san = board.san(parsed)
        board.push(parsed)
        data |= {"move": san, "uci": parsed.uci(), "fen": board.fen(), "check": board.is_check()}
        if parsed.uci() == facts["best_uci"]:
            state = book.record(puzzle, parsed.uci(), True)
            text = puzzles.solved_text(puzzle, facts, state, f"Giusto: {san} è la mossa migliore.")
            return text, {**data, "correct": True, "solution": solution, "next": puzzles.next_text(state)}
        state = book.record(puzzle, parsed.uci(), False)
        data |= {"correct": False, "next": puzzles.next_text(state)}
        lines = [f"Sbagliato: {san} non è la mossa migliore."]
        try:
            result, _ = positions.analyse(board, depth=18, seconds=4)
        except stockfish.EngineError:
            pass  # la risposta resta valida anche senza la confutazione
        else:
            win = round(result["evaluation"].win(not board.turn), 1)
            reply = view.san_line(board, result["lines"][0]["moves"]) if result["lines"] else ""
            data |= {"win": win, "reply": reply}
            lines.append(
                f"Dopo {san} la probabilità di vittoria è {win}%, con la mossa migliore era {facts['win_before']}%."
                + (f" Risposta dell'avversario: {reply}" if reply else "")
            )
        lines.append(
            f"{data['next']} L'utente può riprovare: non rivelare la soluzione, a meno che la chieda. "
            "In quel caso chiama answer_puzzle senza mossa."
        )
        return "\n".join(lines), data

    @apps.tool(resource_uri=BOARD_URI, visibility=["app"], title="Dati per la scacchiera", annotations=READ_ONLY)
    def board_game(game_id: str) -> CallToolResult:
        """Riservato alla scacchiera: tutte le posizioni di una partita analizzata."""
        return _respond(lambda: ("Dati per la scacchiera.", view.review_board(analyzed_game(game_id))))

    @apps.tool(resource_uri=BOARD_URI, visibility=["app"], title="Mossa di prova", annotations=READ_ONLY)
    def board_explore(fen: str, move: str) -> CallToolResult:
        """Riservato alla scacchiera: verifica una mossa di prova e valuta la posizione ottenuta."""

        def action() -> tuple[str, dict[str, Any]]:
            board = parse_board(fen)
            parsed = parse_move(board, move)
            san = board.san(parsed)
            board.push(parsed)
            text, data = analysed_position(board, 18, 4)
            return text, {**data, "san": san, "uci": parsed.uci()}

        return _respond(action)

    playing = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    def live_game(game_id: str) -> live.LiveGame:
        game = live_games.find(game_id.strip())
        if game is None:
            raise ToolFailure("Nessuna partita in corso con questo id: usa start_game.")
        return game

    def reply(game: live.LiveGame, board: chess.Board) -> str:
        """Fa muovere l'avversario e dice che cosa è successo."""
        opponent = opponents.get(game.opponent)
        notice = ""
        if game.opponent == "maia" and opponent.name != game.opponent_name:
            game.opponent, game.opponent_name = "stockfish", opponent.name
            notice = f" Maia-3 non è disponibile ({opponents.problem or 'non è ancora pronta'}): continua {opponent.name}."
        move = opponent.choose(board, game.elo)
        if not board.is_legal(move):
            raise ToolFailure("L'avversario ha proposto una mossa non valida: riprova.")
        label = view.move_label(board.ply(), board.san(move))
        board.push(move)
        game.moves.append(move.uci())
        return f"Risposta di {game.opponent_name}: {label}.{notice}"

    def assess(board: chess.Board) -> dict[str, Any] | None:
        try:
            return positions.analyse(board, depth=14, seconds=0.5)[0]
        except stockfish.EngineError:
            return None  # si può giocare anche senza giudizio sulle mosse

    def make_move(game_id: str, move: str, expected_ply: int) -> tuple[str, dict[str, Any]]:
        game = live_game(game_id)
        if game.result:
            raise ToolFailure(f"La partita {game.id} è già finita.")
        if expected_ply != game.ply:
            raise ToolFailure(
                f"La partita è andata avanti: ora ha {game.ply} semimosse, non {expected_ply}. "
                "Mossa non giocata. Controlla la posizione con get_game_state."
            )
        if move.strip().lower() in ("abbandona", "abbandono", "resign"):
            game.result, game.termination, game.note = "loss", "abbandono", None
        else:
            board = game.board()
            parsed = parse_move(board, move)
            before = board.copy()
            board.push(parsed)
            game.moves.append(parsed.uci())
            game.note = live.move_note(before, parsed, assess(before), assess(board))
            game.finish(board)
            if not game.result:
                game.note += "\n" + reply(game, board)
                game.finish(board)
        if not live_games.save(game, expected_ply):
            raise ToolFailure("Un'altra mossa è arrivata prima di questa. Controlla la posizione con get_game_state.")
        if game.result:
            start_review(game)
        return live.state(game)

    @apps.tool(resource_uri=BOARD_URI, visibility=["model"], title="Gioca contro di me", annotations=playing)
    def start_game(
        color: Annotated[Literal["white", "black", "random"], Field(description="Colore dell'utente")] = "random",
        rating: Annotated[
            int | None,
            Field(ge=100, le=3000, description="Livello voluto, sulla scala del sito dell'utente; se manca, il suo"),
        ] = None,
        username: Annotated[str | None, Field(description="Serve solo se sono stati importati più giocatori")] = None,
    ) -> CallToolResult:
        """Inizia una partita sulla scacchiera contro Maia-3, che gioca come una persona del livello dell'utente.
        Il livello è stimato dalle partite importate e convertito tra le scale di Chess.com e Lichess."""

        def action() -> tuple[str, dict[str, Any]]:
            players = book.players()
            if username is None and len(players) > 1:
                raise ToolFailure(f"Ci sono partite di più giocatori: {', '.join(players)}. Indica username.")
            player = (username or (players[0] if players else "utente")).strip().lower()
            level = ratings.estimate(db, player, rating)
            if level is None:
                raise ToolFailure(
                    "Non conosco il livello dell'utente: importa le sue partite con import_games "
                    "oppure indica rating, sulla scala rapid di Chess.com."
                )
            if not opponents.prepare(20):
                raise ToolFailure("Sto scaricando Maia-3 (21 MB), serve solo la prima volta. Riprova tra un minuto.")
            opponent = opponents.get("maia")
            side = random.choice(("white", "black")) if color == "random" else color
            game = live.LiveGame(
                live.new_id(), player, side, "maia" if opponents.loaded else "stockfish", opponent.name,
                level.lichess_blitz, level.text,
            )  # fmt: skip
            if side == "black":
                game.note = reply(game, game.board())
            live_games.create(game)
            lead = (
                f"Partita iniziata. Livello {'scelto' if rating else 'stimato'}: {level.text}, "
                f"circa {level.lichess_blitz} sulla scala Lichess blitz usata da Maia-3 (stima, non una misura)."
            )
            if not opponents.loaded:
                lead += f" Maia-3 non è disponibile ({opponents.problem}): gioca {opponent.name}, meno simile a una persona."
            return live.state(game, lead)

        return _respond(action)

    @apps.tool(resource_uri=BOARD_URI, visibility=["model"], title="Gioca una mossa", annotations=playing)
    def play_move(
        game_id: Annotated[str, Field(description="Id restituito da start_game")],
        move: Annotated[str, Field(description="Mossa detta dall'utente, in SAN o UCI, oppure \"abbandona\"")],
        expected_ply: Annotated[
            int, Field(ge=0, description="Semimosse già giocate secondo l'ultimo risultato: evita le mosse doppie")
        ],
    ) -> CallToolResult:
        """Gioca la mossa che l'utente ha scritto in chat, la valuta e restituisce la risposta dell'avversario."""
        return _respond(lambda: make_move(game_id, move, expected_ply))

    @apps.tool(resource_uri=BOARD_URI, visibility=["app"], title="Mossa dalla scacchiera", annotations=playing)
    def board_move(game_id: str, move: str, expected_ply: int) -> CallToolResult:
        """Riservato alla scacchiera: come play_move."""
        return _respond(lambda: make_move(game_id, move, expected_ply))

    @apps.tool(resource_uri=BOARD_URI, visibility=["app"], title="Stato per la scacchiera", annotations=READ_ONLY)
    def board_state(game_id: str) -> CallToolResult:
        """Riservato alla scacchiera: come get_game_state."""
        return _respond(lambda: live.state(live_game(game_id)))

    apps.add_html_resource(
        BOARD_URI,
        BOARD_HTML.read_text(encoding="utf-8"),
        name="board",
        title="Scacchiera LolloChess",
        prefers_border=False,
    )

    server: MCPServer[Any] = MCPServer(
        "lollochess", version=VERSION, instructions=INSTRUCTIONS, extensions=[apps], lifespan=lifespan
    )

    @server.tool(
        title="Importa partite",
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
        ),
    )
    def import_games(
        platform: Annotated[Literal["chesscom", "lichess"], Field(description="Sito su cui gioca l'utente")],
        username: Annotated[str, Field(description="Username pubblico su quel sito")],
        count: Annotated[int, Field(ge=1, le=500, description="Quante partite recenti")] = 50,
    ) -> CallToolResult:
        """Scarica le partite più recenti e le analizza con Stockfish in background. Restituisce subito un job_id.
        Le partite già analizzate non vengono rifatte. Se l'utente non ha detto il sito, chiediglielo."""

        def action() -> tuple[str, dict[str, Any]]:
            if not valid_username(username.strip()):
                raise ToolFailure("Username non valido: servono da 2 a 30 lettere, numeri, trattini o trattini bassi.")
            job, new = db.create_job(platform, username.strip(), count)
            runner.wake.set()
            text, data = view.job_status(job)
            start = "Import avviato." if new else "Questo import è già in corso."
            return f"{start} job_id: {job.id}\n{text}", data

        return _respond(action)

    @server.tool(title="Stato dell'import", annotations=READ_ONLY)
    def get_import_status(
        job_id: Annotated[str, Field(description='Id restituito da import_games, oppure "last"')] = "last",
    ) -> CallToolResult:
        """Dice a che punto è un import e, alla fine, il tempo di analisi misurato."""

        def action() -> tuple[str, dict[str, Any]]:
            job = db.job(job_id.strip())
            if job is None:
                raise ToolFailure("Nessun import trovato: usa prima import_games.")
            return view.job_status(job)

        return _respond(action)

    @server.tool(title="Elenca le partite", annotations=READ_ONLY)
    def list_games(
        username: str | None = None,
        platform: Literal["chesscom", "lichess"] | None = None,
        color: Annotated[Literal["white", "black"] | None, Field(description="Colore dell'utente")] = None,
        result: Annotated[Literal["win", "loss", "draw"] | None, Field(description="Risultato dell'utente")] = None,
        time_class: Annotated[
            str | None, Field(description="Per esempio bullet, blitz, rapid, daily, classical")
        ] = None,
        opening: Annotated[str | None, Field(description="Parte del nome inglese o codice ECO")] = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        offset: Annotated[int, Field(ge=0, description="Quante partite saltare, per le pagine successive")] = 0,
    ) -> CallToolResult:
        """Elenca le partite importate, dalla più recente, con risultato, apertura e numero di errori."""

        def action() -> tuple[str, dict[str, Any]]:
            where = GameFilter(username, platform, color, result, time_class, opening)
            total, games = db.list_games(where, limit, offset)
            return view.game_list(total, games, where, offset)

        return _respond(action)

    @server.tool(title="Mosse di una partita", annotations=READ_ONLY)
    def get_game_moves(
        game_id: Annotated[str, Field(description="Id da list_games")],
    ) -> CallToolResult:
        """Tutte le mosse e le valutazioni di una partita analizzata, per la pagina "LolloChess studio".
        Per commentare una partita in chat usa invece review_game."""

        def action() -> tuple[str, dict[str, Any]]:
            data = view.study_game(analyzed_game(game_id))
            return f"Partita {data['game_id']}: {len(data['uci'])} semimosse con valutazione.", data

        return _respond(action)

    @server.tool(
        title="Rispondi a un puzzle",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
    )
    def answer_puzzle(
        puzzle_id: Annotated[str, Field(description="Id restituito da get_puzzles")],
        move: Annotated[
            str | None, Field(description="Mossa dell'utente in SAN o UCI; se manca, mostra la soluzione")
        ] = None,
    ) -> CallToolResult:
        """Verifica la risposta che l'utente scrive in chat a un puzzle e salva il tentativo.
        Senza mossa rivela la soluzione: fallo solo se l'utente si arrende o la chiede."""
        return _respond(lambda: check_answer(puzzle_id, move))

    @server.tool(title="Stato della partita", annotations=READ_ONLY)
    def get_game_state(
        game_id: Annotated[str, Field(description='Id restituito da start_game, oppure "last"')] = "last",
    ) -> CallToolResult:
        """Legge la partita in corso contro l'avversario, comprese le mosse fatte sulla scacchiera.
        Chiamalo prima di commentare la posizione: l'utente può aver mosso senza scriverlo."""
        return _respond(lambda: live.state(live_game(game_id)))

    @server.tool(title="Report delle debolezze", annotations=READ_ONLY)
    def get_player_report(
        username: Annotated[str | None, Field(description="Serve solo se sono stati importati più giocatori")] = None,
        platform: Literal["chesscom", "lichess"] | None = None,
        time_class: Annotated[str | None, Field(description="Per esempio blitz o rapid; se manca, tutte")] = None,
        last: Annotated[int, Field(ge=1, le=500, description="Quante partite recenti considerare")] = 50,
    ) -> CallToolResult:
        """Risponde a "perché continuo a perdere?": debolezze aggregate per fase, apertura, colore, tempo rimasto,
        motivi tattici e vantaggi sprecati, con numero di partite, solidità del dato e partite di esempio."""

        def action() -> tuple[str, dict[str, Any]]:
            where = GameFilter(username, platform, time_class=time_class)
            games = db.list_games(where, last, 0)[1]
            players = sorted({(game.platform, game.username) for game in games})
            if len(players) > 1:
                names = ", ".join(f"{name} ({view.SITES[site]})" for site, name in players)
                raise ToolFailure(f"Ci sono partite di più giocatori: {names}. Indica username e platform.")
            analysed = [game for game in games if game.analysis]
            if not analysed:
                raise ToolFailure("Nessuna partita analizzata con questi filtri: usa import_games o get_import_status.")
            return report.build(analysed, len(games) - len(analysed))

        return _respond(action)

    return server
