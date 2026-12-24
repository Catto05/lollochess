"""La scacchiera vera, in Chromium, collegata al server vero via stdio.

L'host è quello minimo di tests/host: non è Claude Desktop.
"""

import os
from pathlib import Path

import pytest
from mcp import Client
from playwright.async_api import async_playwright, expect

from .helpers import STOCKFISH

pytestmark = pytest.mark.skipif(not STOCKFISH, reason="LOLLOCHESS_STOCKFISH non impostato")
HOST_JS = Path(__file__).parent / "host" / "dist" / "host.js"


class Session:
    def __init__(self, client, page):
        self.client, self.page = client, page
        self.frame = page.frame_locator("iframe")
        self.errors = []
        page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(str(e)))

    async def server_tool(self, name, args):
        result = await self.client.call_tool(name, args)
        return result.model_dump(by_alias=True, exclude_none=True, mode="json")

    async def review(self, options=None, **args):
        result = await self.client.call_tool("review_game", args)
        await self.mount(result, options)
        await expect(self.frame.locator("#title")).to_contain_text("Bruno (1500) - Anna (1480)")

    async def position(self, fen, options=None):
        await self.mount(await self.client.call_tool("analyze_position", {"fen": fen}), options)
        await expect(self.frame.locator("#title")).to_have_text("Analisi della posizione")

    async def mount(self, result, options=None):
        html = (await self.client.read_resource("ui://lollochess/board.html")).contents[0].text
        await self.page.evaluate(
            "([h, r, o]) => window.mount(h, r, o)",
            [html, result.model_dump(by_alias=True, exclude_none=True, mode="json"), options or {}],
        )

    async def square(self, name, flipped=False):
        box = await self.frame.locator("cg-board").bounding_box()
        col, row = "abcdefgh".index(name[0]), 8 - int(name[1])
        if flipped:
            col, row = 7 - col, 7 - row
        return box["x"] + (col + 0.5) * box["width"] / 8, box["y"] + (row + 0.5) * box["height"] / 8

    async def click_move(self, start, end, flipped=False):
        await self.page.mouse.click(*await self.square(start, flipped))
        await self.page.mouse.click(*await self.square(end, flipped))

    async def drag(self, start, end, flipped=False):
        await self.page.mouse.move(*await self.square(start, flipped))
        await self.page.mouse.down()
        await self.page.mouse.move(*await self.square(end, flipped), steps=8)
        await self.page.mouse.up()

    async def shows(self, piece, square, flipped=False):
        """Il pezzo disegnato è davvero al centro della casa, ad animazione finita."""
        await self.page.wait_for_timeout(400)
        x, y = await self.square(square, flipped)
        boxes = [await p.bounding_box() for p in await self.frame.locator(f"piece.{piece}").all()]
        assert any(abs(b["x"] + b["width"] / 2 - x) < 3 and abs(b["y"] + b["height"] / 2 - y) < 3 for b in boxes)

    async def tried(self, text):
        await expect(self.frame.locator("#detail")).to_contain_text(f"Mosse di prova: {text}", timeout=10_000)


@pytest.fixture
async def ui(server):
    if not HOST_JS.exists():
        pytest.skip("manca l'host di prova: npm run build:test-host in ui/")
    async with Client(server) as client, async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        page = await browser.new_page(viewport={"width": 720, "height": 950})
        session = Session(client, page)
        await page.expose_function("serverTool", session.server_tool)
        await page.set_content("<body style='margin:0'></body>")
        await page.add_script_tag(path=HOST_JS)
        yield session
        await browser.close()


async def test_review_opens_on_the_first_error_from_the_users_side(seeded, ui):
    await ui.review()
    detail = ui.frame.locator("#detail")
    await expect(detail).to_contain_text("Migliore:")
    await ui.shows("black.king", "e8", flipped=True)
    await expect(ui.frame.locator("svg.cg-shapes line, svg.cg-shapes g line")).to_have_count(2)
    seen = await detail.inner_text()
    await ui.frame.get_by_role("button", name="Prossimo errore").click()
    await expect(detail).not_to_have_text(seen)
    assert ui.errors == []


async def test_review_opens_on_the_requested_ply(seeded, ui):
    await ui.review(ply=7)
    await expect(ui.frame.locator('#moves button[aria-current="true"]')).to_contain_text("4. Nd5")
    await expect(ui.frame.locator("#detail")).to_contain_text("4... b5: errore grave")


async def test_navigation_with_buttons_keyboard_and_list(seeded, ui):
    await ui.review()
    current = ui.frame.locator('#moves button[aria-current="true"]')
    await ui.frame.get_by_role("button", name="Fine partita").click()
    await expect(current).to_have_text("Nxf6")
    await ui.page.keyboard.press("ArrowLeft")
    await expect(current).to_contain_text("5. Nxf6+")
    await ui.page.keyboard.press("Home")
    await expect(current).to_have_count(0)
    await ui.page.keyboard.press("ArrowRight")
    await expect(current).to_have_text("1. e4")
    await ui.shows("white.pawn", "e4", flipped=True)
    await ui.frame.locator("#moves button").nth(7).click()
    await expect(ui.frame.locator("#detail")).to_contain_text("4... b5: errore grave")
    await expect(ui.frame.locator("#detail")).to_contain_text("pezzo in presa")


async def test_trying_a_move_and_going_back(seeded, ui):
    await ui.review()
    await ui.page.keyboard.press("Tab")
    await ui.frame.get_by_role("button", name="Inizio partita").click()
    await ui.drag("d2", "d4", flipped=True)
    await ui.tried("d4")
    await ui.click_move("d7", "d5", flipped=True)
    await ui.tried("d4 d5")
    await ui.page.wait_for_timeout(700)
    context = await ui.page.evaluate("window.log.contexts.at(-1).content[0].text")
    assert "mosse di prova d4 d5" in context and "FEN: rnbqkbnr/ppp1pppp" in context
    await ui.frame.get_by_role("button", name="Annulla le prove").click()
    await expect(ui.frame.locator("#detail")).to_contain_text("Apertura:")
    await ui.shows("white.pawn", "d2", flipped=True)


async def test_explain_button_names_the_moment(seeded, ui):
    await ui.review()
    await ui.frame.locator("#moves button").nth(7).click()
    await ui.frame.get_by_role("button", name="Spiegamelo").click()
    await expect(ui.frame.locator("#message")).to_have_text("Messaggio inviato in chat.")
    message = await ui.page.evaluate("window.log.messages[0].content[0].text")
    assert message.startswith("Spiegami 4... b5 nella partita lichess-abcd1234-b")


async def test_castling_and_illegal_drag(ui):
    await ui.position("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    await ui.drag("a1", "b2")
    await ui.shows("white.rook", "a1")
    await ui.click_move("e1", "g1")
    await ui.tried("O-O")
    await ui.shows("white.king", "g1")
    await ui.shows("white.rook", "f1")


async def test_en_passant(ui):
    await ui.position("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 2")
    await ui.drag("e5", "d6")
    await ui.tried("exd6")
    await expect(ui.frame.locator("piece.pawn.black")).to_have_count(0)


async def test_promotion_can_be_cancelled_then_chosen(ui):
    await ui.position("8/P6k/8/8/8/8/8/K7 w - - 0 1")
    await ui.click_move("a7", "a8")
    await expect(ui.frame.locator("#promotion")).to_be_visible()
    await ui.page.keyboard.press("Escape")
    await expect(ui.frame.locator("#promotion")).to_be_hidden()
    await ui.shows("white.pawn", "a7")
    await ui.click_move("a7", "a8")
    await ui.frame.get_by_role("button", name="Cavallo").click()
    await ui.tried("a8=N")


async def test_typed_moves_and_checkmate(ui):
    await ui.position("6k1/5ppp/8/8/8/8/8/K2R4 w - - 0 1")
    box = ui.frame.locator("#move-input")
    await box.fill("Rh8")
    await box.press("Enter")
    await expect(ui.frame.locator("#message")).to_contain_text("Mossa non legale")
    await box.fill("Rd8")
    await box.press("Enter")
    await ui.tried("Rd8#")
    await expect(ui.frame.locator("#eval")).to_contain_text("vince il Bianco")
    await expect(ui.frame.locator("#detail")).to_contain_text("La partita finisce qui.")


async def test_puzzle_wrong_retry_right(seeded_puzzle, ui):
    await ui.mount(await ui.client.call_tool("get_puzzles", {}))
    headline = ui.frame.locator("#eval")
    await expect(headline).to_have_text("Trova la mossa migliore per il Nero.")
    await expect(ui.frame.locator("svg.cg-shapes line")).to_have_count(0)
    await ui.click_move("h7", "h6", flipped=True)
    await expect(headline).to_have_text("h6 non è la mossa migliore.", timeout=10_000)
    await expect(ui.frame.locator("#detail")).to_contain_text("Risposta dell'avversario")
    await expect(ui.frame.locator("#detail")).not_to_contain_text("Nxe5")
    await ui.frame.get_by_role("button", name="Riprova").click()
    await ui.shows("black.pawn", "h7", flipped=True)
    await ui.drag("c6", "e5", flipped=True)
    await expect(headline).to_have_text("Giusto: Nxe5 è la mossa migliore.")
    await expect(ui.frame.locator("#detail")).to_contain_text("In partita avevi giocato: d6")
    await ui.page.wait_for_timeout(700)
    context = await ui.page.evaluate("window.log.contexts.at(-1).content[0].text")
    assert "risolto con Nxe5" in context
    if shots := os.environ.get("SCREENSHOTS"):
        await ui.page.screenshot(path=f"{shots}/puzzle.png")
    await ui.frame.get_by_role("button", name="Spiegamelo").click()
    await ui.page.wait_for_function("window.log.messages.length")
    message = await ui.page.evaluate("window.log.messages.at(-1).content[0].text")
    assert "Nxe5" in message and "ply 5" in message
    assert ui.errors == []


async def test_puzzle_solution_and_hint(seeded_puzzle, ui):
    await ui.mount(await ui.client.call_tool("get_puzzles", {}))
    await ui.frame.get_by_role("button", name="Chiedi un indizio").click()
    await ui.page.wait_for_function("window.log.messages.length")
    assert "senza dirmi la mossa" in await ui.page.evaluate("window.log.messages[0].content[0].text")
    await ui.frame.get_by_role("button", name="Mostra la soluzione").click()
    await expect(ui.frame.locator("#eval")).to_contain_text("La soluzione era")
    await expect(ui.frame.locator("svg.cg-shapes line")).to_have_count(1)
    await expect(ui.frame.locator("#move-input")).to_be_disabled()


async def test_no_puzzles(seeded, ui):
    await ui.mount(await ui.client.call_tool("get_puzzles", {"theme": "endgame"}))
    await expect(ui.frame.locator("#title")).to_have_text("Nessun puzzle da fare adesso")


async def test_live_game_on_the_board(ui, scripted):
    scripted.moves = ["e5", "Nc6", "d6"]
    result = await ui.client.call_tool("start_game", {"color": "white", "rating": 800})
    await ui.mount(result)
    headline = ui.frame.locator("#eval")
    await expect(headline).to_have_text("Tocca a te, con il Bianco.")
    await ui.click_move("e2", "e4")
    await expect(headline).to_have_text("Copione ha giocato e5. Tocca a te, con il Bianco.")
    await ui.shows("black.pawn", "e5")
    await ui.drag("g1", "f3")
    await expect(headline).to_contain_text("Copione ha giocato Nc6")
    # Una mossa scritta in chat rende vecchia questa scacchiera: la mossa non parte e lo stato si aggiorna.
    state = result.structured_content
    await ui.client.call_tool("play_move", {"game_id": state["game_id"], "move": "Bc4", "expected_ply": 4})
    await ui.click_move("a2", "a3")
    await expect(ui.frame.locator("#message")).to_contain_text("Mossa non giocata: la partita era andata avanti")
    await ui.shows("white.bishop", "c4")
    await expect(ui.frame.locator("#detail")).to_contain_text("3. Bc4 d6")
    await ui.page.wait_for_timeout(700)
    context = await ui.page.evaluate("window.log.contexts.at(-1).content[0].text")
    assert "3. Bc4 d6" in context and "expected_ply 6" in context
    if shots := os.environ.get("SCREENSHOTS"):
        await ui.page.screenshot(path=f"{shots}/live.png")
    await ui.frame.get_by_role("button", name="Abbandona").click()
    await ui.frame.get_by_role("button", name="Confermi l'abbandono?").click()
    await expect(headline).to_have_text("Hai perso: abbandono.")
    await ui.frame.get_by_role("button", name="Rivedi la partita").click()
    await ui.page.wait_for_function("window.log.messages.length")
    assert state["game_id"] in await ui.page.evaluate("window.log.messages[0].content[0].text")
    assert ui.errors == []


async def test_live_board_reopened_later_shows_the_current_state(ui, scripted):
    scripted.moves = ["e4", "Nf3"]
    old = await ui.client.call_tool("start_game", {"color": "black", "rating": 800})
    args = {"game_id": old.structured_content["game_id"], "move": "e5", "expected_ply": 1}
    await ui.client.call_tool("play_move", args)
    await ui.mount(old)
    await expect(ui.frame.locator("#eval")).to_contain_text("Copione ha giocato Nf3")
    await ui.shows("white.knight", "f3", flipped=True)


async def test_layouts(seeded, ui):
    await ui.page.set_viewport_size({"width": 320, "height": 950})
    await ui.review({"theme": "dark"})
    overflow = await ui.frame.locator("html").evaluate("e => e.scrollWidth - e.clientWidth")
    assert overflow == 0
    color = await ui.frame.locator("#title").evaluate("e => getComputedStyle(e).color")
    assert color == "rgb(239, 237, 232)"
    if shots := os.environ.get("SCREENSHOTS"):
        await ui.page.wait_for_timeout(400)
        await ui.page.screenshot(path=f"{shots}/dark-320.png")
        await ui.page.set_viewport_size({"width": 720, "height": 560})
        await ui.review({"theme": "light"})
        await ui.frame.locator("#moves button").nth(7).click()
        await ui.page.wait_for_timeout(400)
        await ui.page.screenshot(path=f"{shots}/light-720.png")
