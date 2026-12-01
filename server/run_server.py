"""Launcher for Claude Desktop: python run_server.py (works from any working directory)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from qi_mcp.server import main  # noqa: E402

main()
