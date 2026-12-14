"""boardloop serve | mcp | doctor | build | flash | serial | loop | status"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from boardloop.engine import Engine
from boardloop.report import exit_code, format_report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="boardloop")
    parser.add_argument(
        "command",
        choices=("serve", "mcp", "doctor", "build", "flash", "serial", "loop", "status"),
    )
    parser.add_argument("--root", default=os.environ.get("BOARDLOOP_ROOT") or ".")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BOARDLOOP_PORT", "8741")))
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "serve":
        from boardloop.server import serve

        serve(root, args.port)
        return
    if args.command == "mcp":
        os.environ["BOARDLOOP_ROOT"] = str(root)
        os.environ["BOARDLOOP_PORT"] = str(args.port)
        from boardloop.mcp import serve_stdio

        serve_stdio()
        return
    engine = Engine(root)
    if args.command == "status":
        sys.stdout.write(format_report(engine.snapshot()))
        return
    run_id = engine.start(args.command, "cli")
    state = engine.wait(run_id)
    sys.stdout.write(format_report(state))
    raise SystemExit(exit_code(state))


if __name__ == "__main__":
    main()
