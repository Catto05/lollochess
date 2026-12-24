"""Punto di ingresso dell'estensione: avvia il server MCP su stdio."""

from lollochess.app import create_server

if __name__ == "__main__":
    create_server().run()
