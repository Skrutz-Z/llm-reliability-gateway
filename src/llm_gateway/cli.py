"""Command line: ask, serve, simulate."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .config import load_gateway
from .gateway import GatewayError
from .types import Request


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llm-gateway", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("ask", help="send one prompt and show every attempt")
    ask.add_argument("prompt")
    ask.add_argument("--max-tokens", type=int, default=4096)
    ask.add_argument("--schema", type=Path, help="JSON Schema file the answer must satisfy")
    serve = commands.add_parser("serve", help="run the HTTP server on localhost")
    serve.add_argument("--port", type=int, default=8080)
    for sub in (ask, serve):
        sub.add_argument("--config", type=Path, default=Path("gateway.yaml"))
    simulate = commands.add_parser("simulate", help="run the chaos benchmark")
    simulate.add_argument("--seeds", type=int, default=5)
    simulate.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    if args.command == "simulate":
        from .simulate import report

        text = report(args.seeds)
        print(text)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
        return 0

    try:
        gateway = load_gateway(args.config)
        schema = None
        if args.command == "ask" and args.schema:
            schema = json.loads(args.schema.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # includes ConfigError and JSON errors
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.command == "serve":
        import uvicorn

        from .server import build_app

        uvicorn.run(build_app(gateway), host="127.0.0.1", port=args.port)
        return 0

    request = Request(args.prompt, max_tokens=args.max_tokens, schema=schema)
    try:
        print(json.dumps(asdict(asyncio.run(gateway.complete(request))), indent=2))
        return 0
    except GatewayError as exc:
        print(f"{exc.kind}: {exc}", file=sys.stderr)
        for attempt in exc.attempts:
            print(f"  {attempt.provider}: {attempt.outcome} {attempt.detail}", file=sys.stderr)
        return 1
