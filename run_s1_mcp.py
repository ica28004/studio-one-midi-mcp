"""Entrypoint script for launching the Studio One MIDI MCP server over stdio."""

from pathlib import Path
import sys

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from s1_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
