"""La pagina di studio in Chromium. Il ponte verso il server è quello vero; Claude e il download sono simulati."""

import functools
import http.server
import json
import os
import threading
from pathlib import Path

import pytest
from mcp import Client
from playwright.async_api import async_playwright, expect

STUDIO = Path(__file__).parents[1] / "studio"
BRIDGE = """
window.claude = { use: async (name) => {
  if (name === "mcp") return { callTool: async (server, tool, input) => {
    const answer = await window.bridge(server, tool, input);
    if (answer.refused) throw answer.refused;
    if (answer.error) throw { code: "tool_error", result: { content: [{ text: answer.error }] } };
    return { structuredContent: answer.data };
  } };
  if (name === "sample") return Object.assign(async (messages, options) => {
    window.asked = messages.at(-1).content;
    await options.tools[0].execute({ variante: 1 });
    return { text: window.reply };
  }, { limits: async () => ({ tools: { maxCount: 4 } }) });
  return null;
} };
"""


@pytest.fixture
def site():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(STUDIO)))
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{web.server_port}/"
    web.shutdown()


@pytest.fixture
async def studio(server, site):
    async with Client(server) as client, async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        page = await browser.new_page(viewport={"width": 1200, "height": 800})
        page.calls, page.problems, page.refusals = [], [], []
        page.on("pageerror", lambda e: page.problems.append(str(e)))

        async def bridge(name, tool, arguments):
            assert name == "host:LolloChess"
            page.calls.append((tool, arguments))
            if tool == "get_game_moves" and page.refusals:
                return {"refused": page.refusals.pop(0)}
            if tool == "import_games":  # il vero import userebbe la rete
                tool, arguments = "get_import_status", {}
            result = await client.call_tool(tool, arguments)
            return {"error": result.content[0].text} if result.is_error else {"data": result.structured_content}

        await page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(site) else r.abort())
        await page.expose_function("bridge", bridge)
        await page.add_init_script(BRIDGE)
        await page.goto(site)
        await expect(page.locator("#lines .line")).to_have_count(3, timeout=30_000)
        yield page
        await browser.close()


async def move(page, start, end):
    box = await page.locator("cg-board").bounding_box()
    for square in (start, end):
        x, y = "abcdefgh".index(square[0]), 8 - int(square[1])
        if await page.locator(".cg-wrap.orientation-black").count():
            x, y = 7 - x, 7 - y
        await page.mouse.click(box["x"] + (x + 0.5) * box["width"] / 8, box["y"] + (y + 0.5) * box["height"] / 8)


async def import_as(page, username, platform="lichess"):
    await page.click("#options")
    await page.select_option("#platform", platform)
    await page.fill("#username", username)
    await page.click("#save")
    await expect(page.locator("#refresh")).to_be_enabled(timeout=20_000)


def test_no_games_are_shipped():
    assert not list(STUDIO.rglob("*.pgn")) and not list(STUDIO.rglob("games*"))
    declared = json.loads((STUDIO / "capabilities.json").read_text())["mcp"]["servers"][0]
    source = (STUDIO / "library.js").read_text()
    assert declared["server"] in source and all(f'"{tool}"' in source for tool in declared["tools"])


async def test_starts_empty_and_asks_nothing_of_the_computer(studio):
    await expect(studio.locator("#welcome")).to_be_visible()
    await expect(studio.locator("#game option")).to_have_text(["Scacchiera libera"])
    assert studio.calls == [] and studio.problems == []


async def test_moves_tried_on_the_free_board(studio):
    await move(studio, "f2", "f3")
    await expect(studio.locator("#verdict")).to_contain_text("1. f3", timeout=10_000)
    await move(studio, "e7", "e5")
    await move(studio, "g2", "g4")
    await expect(studio.locator("#verdict")).to_have_text("2. g4: errore grave", timeout=10_000)
    await expect(studio.locator("#facts")).to_contain_text("matto in 1")
    await studio.click("#back")
    await expect(studio.locator("#verdict")).to_contain_text("1… e5")
    await studio.click("#next")
    await studio.click("text=Mostra che cosa succede")
    await expect(studio.locator("#path .chip.on")).to_contain_text("h4#", timeout=5_000)
    await studio.click("text=✕ Torna alla mia posizione")
    await expect(studio.locator("#verdict")).to_have_text("2. g4: errore grave")
    assert studio.problems == []


async def test_each_username_sees_only_its_own_games(seeded, studio):
    await import_as(studio, "Anna")
    assert studio.calls[0] == ("import_games", {"platform": "lichess", "username": "Anna", "count": 50})
    await expect(studio.locator("#game option")).to_have_count(2)
    await expect(studio.locator("#welcome")).to_be_hidden()
    await expect(studio.locator("#verdict")).to_contain_text("♕f6: imprecisione")
    await import_as(studio, "carla")
    await expect(studio.locator("#game option")).to_have_text(["Scacchiera libera"])
    assert all(args.get("username", "carla") == "carla" for tool, args in studio.calls[-1:] if tool == "list_games")
    await import_as(studio, "anna")
    await expect(studio.locator("#game option")).to_have_count(2)
    assert studio.problems == []


async def test_games_survive_a_reload_and_can_be_wiped(seeded, studio):
    await import_as(studio, "anna")
    await studio.reload()
    await expect(studio.locator("#game option")).to_have_count(2)
    await studio.click("#options")
    await studio.click("#wipe")
    await studio.click("#wipe")
    await expect(studio.locator("#welcome")).to_be_visible()
    assert await studio.evaluate("Object.keys(localStorage).filter((k) => k.startsWith('lollochess')).length") <= 1
    await studio.reload()
    await expect(studio.locator("#game option")).to_have_text(["Scacchiera libera"])


async def test_a_refused_game_shows_the_real_reason(seeded, studio):
    studio.refusals = [{"code": "blocked_by_policy", "message": "tool not offered"}]
    await import_as(studio, "anna")
    await expect(studio.locator("#status")).to_contain_text("blocked_by_policy: tool not offered")
    studio.refusals = [
        {"code": "server_not_connected", "message": "starting"},
        {"code": "server_not_connected", "message": "starting"},
    ]
    await studio.click("#refresh")
    await expect(studio.locator("#game option")).to_have_count(2, timeout=20_000)
    await studio.click("#options")
    await studio.click("#wipe")
    await studio.click("#wipe")
    studio.refusals = [{"code": "server_unavailable", "retryable": True, "retryAfterMs": 10}]
    await import_as(studio, "anna")
    await expect(studio.locator("#game option")).to_have_count(2)
    assert studio.problems == []


async def test_wrong_username_is_refused(studio):
    await import_as(studio, "../admin")
    await expect(studio.locator("#boxerror")).to_contain_text("username")
    assert studio.calls == []


async def test_answers_naming_other_moves_are_cut(studio):
    await studio.evaluate("window.reply = 'Gioca Qh8 subito. Guarda la variante di Stockfish.'")
    await studio.fill("#question", "E se gioco Cf3?")
    await studio.press("#question", "Enter")
    answer = studio.locator(".msg.claude")
    await expect(answer).to_contain_text("Ho tolto una parte", timeout=15_000)
    await expect(answer).to_contain_text("Guarda la variante di Stockfish.")
    await expect(answer).not_to_contain_text("Qh8")
    assert "Se si gioca Nf3, la mossa chiesta dall'utente" in await studio.evaluate("window.asked")


async def test_names_from_a_pgn_are_never_markup(studio):
    await studio.click("#options")
    await studio.fill("#pgn", '[White "<img src=x onerror=window.hacked=1>"]\n[Black "b"]\n\n1. f3 e5 2. g4 Qh4# 0-1')
    await studio.click("#pgnok")
    await expect(studio.locator("#status")).to_contain_text("Partita analizzata", timeout=20_000)
    await expect(studio.locator("#bottom")).to_contain_text("<img src=x")
    await studio.click("#error")  # l'errore di una partita incollata ha anche la mossa migliore
    await expect(studio.locator("#facts")).to_contain_text("Era meglio", timeout=10_000)
    assert await studio.evaluate("window.hacked") is None
