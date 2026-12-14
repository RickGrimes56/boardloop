"""Cursor starts this file. It puts the repo root on the path, then speaks MCP."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from boardloop.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main(["mcp", *sys.argv[1:]])
