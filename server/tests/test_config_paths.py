"""Where the setup wizard writes the Claude Desktop config on Windows (pure unit test)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from qi_mcp.setup import CONFIG_NAME, claude_config_paths  # noqa: E402

failed = 0


def check(ok, label):
    global failed
    print(("PASS " if ok else "FAIL ") + label)
    failed += not ok


with tempfile.TemporaryDirectory() as t:
    local, roaming = os.path.join(t, "Local"), os.path.join(t, "Roaming")
    env = {"LOCALAPPDATA": local, "APPDATA": roaming}
    classic = os.path.join(roaming, "Claude", CONFIG_NAME)
    check(claude_config_paths("win32", env) == [classic], "classic install: %APPDATA%\\Claude")

    os.makedirs(os.path.join(roaming, "Claude"))
    msix = os.path.join(local, "Claude-Data", "claude_pzs8sxrjxfjjc")
    os.makedirs(msix)
    check(claude_config_paths("win32", env) == [os.path.join(msix, CONFIG_NAME)],
          "packaged install: %LOCALAPPDATA%\\Claude-Data\\claude_<id> wins over the classic folder")

    pk = os.path.join(local, "Packages", "Claude_abc", "LocalCache", "Roaming", "Claude")
    os.makedirs(pk)
    got = claude_config_paths("win32", env)
    check(got == [os.path.join(msix, CONFIG_NAME), os.path.join(pk, CONFIG_NAME)], "every packaged data folder is written")
    check(classic not in got, "classic folder is skipped when a packaged one exists")

    open(os.path.join(local, "Claude-Data", "claude_file"), "w").close()
    check(len(claude_config_paths("win32", env)) == 2, "a file matching the pattern is not mistaken for a folder")

check(claude_config_paths("darwin", {})[0].endswith(os.path.join("Application Support", "Claude", CONFIG_NAME)), "macOS path unchanged")

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
