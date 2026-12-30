"""Command-line entry point: ``python -m pulseboard``."""

from __future__ import annotations

import argparse

import uvicorn

from pulseboard.app import create_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pulseboard", description="PulseBoard uptime monitor")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on")
    parser.add_argument("--port", type=int, default=8000, help="port to listen on")
    parser.add_argument("--db", default="pulseboard.db", help="SQLite database file")
    args = parser.parse_args(argv)
    uvicorn.run(create_app(args.db), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
