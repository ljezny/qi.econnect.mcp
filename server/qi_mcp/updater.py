"""Self-update of the packaged Windows release from GitHub releases.

Runs in a background thread at server start (frozen Windows exe only):
  1. apply a staged EConnect folder left by a previous run (before the worker loads the DLLs),
  2. remove the previous exe left over from the last update,
  3. ask GitHub for the latest release; if it is newer, download the zip, replace
     qi-mcp.exe in place (the running exe is renamed first, which Windows allows) and
     stage the new EConnect DLLs for the next start.
The new version is used from the next start of Claude Desktop. Nothing here may write to
stdout (that is the MCP channel) and no failure may stop the server.

Environment: QI_AUTO_UPDATE=0 turns it off; QI_UPDATE_URL overrides the release feed.
"""
import io
import json
import logging
import os
import re
import shutil
import sys
import urllib.request
import zipfile

from ._version import __version__

log = logging.getLogger("qi_mcp.updater")

FEED = "https://api.github.com/repos/ljezny/qi.econnect.mcp/releases/latest"
EXE = "qi-mcp.exe"
status = {"current": __version__, "state": "nezjišťováno"}


def parse_version(v: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", v.strip())
    return tuple(int(x) for x in m.groups()) if m else None


def fetch(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "qi-mcp-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def apply_staged(app: str) -> None:
    """Steps that must happen before the worker process loads EConnect.dll."""
    new_dir, cur_dir = os.path.join(app, "econnect.new"), os.path.join(app, "econnect")
    if os.path.isfile(os.path.join(new_dir, "EConnect.dll")):
        old_dir = os.path.join(app, "econnect.old")
        shutil.rmtree(old_dir, ignore_errors=True)
        if os.path.isdir(cur_dir):
            os.rename(cur_dir, old_dir)
        os.rename(new_dir, cur_dir)
        shutil.rmtree(old_dir, ignore_errors=True)
        log.info("EConnect folder replaced by the staged update")
    try:
        os.remove(os.path.join(app, EXE + ".old"))
    except OSError:
        pass


def check_and_update(app: str, current: str = __version__, feed: str | None = None, fetcher=fetch) -> str:
    """Returns a short Czech state text; also stored in `status` for qi_session_info."""
    cur = parse_version(current)
    if cur is None:
        return "vývojová verze – aktualizace se nehledají"
    rel = json.loads(fetcher(feed or os.environ.get("QI_UPDATE_URL") or FEED, 8))
    tag = rel.get("tag_name", "")
    latest = parse_version(tag)
    if latest is None:
        return f"poslední vydání má neznámé označení verze ({tag!r})"
    if latest <= cur:
        return f"aktuální (poslední vydání {tag})"
    asset = next((a for a in rel.get("assets", []) if a.get("name", "").endswith(".zip")), None)
    if not asset:
        return f"vydání {tag} nemá balíček ke stažení"
    data = fetcher(asset["browser_download_url"], 300)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        # Entry names normalised to forward slashes (some zip tools on Windows write backslashes).
        entries = {n.replace("\\", "/"): n for n in z.namelist()}
        names = list(entries)
        exe_name = next((n for n in names if n.endswith("/" + EXE) or n == EXE), None)
        if not exe_name:
            return f"balíček vydání {tag} neobsahuje {EXE}"
        root = exe_name[: -len(EXE)]
        read = lambda n: z.read(entries[n])  # noqa: E731
        new_exe = read(exe_name)
        if len(new_exe) < 1_000_000 or new_exe[:2] != b"MZ":
            return f"balíček vydání {tag} má poškozený {EXE}"
        # EConnect DLLs: stage them only when they differ from what is installed.
        dlls = {os.path.basename(n): read(n) for n in names
                if n.startswith(root + "econnect/") and not n.endswith("/")}
        cur_dir = os.path.join(app, "econnect")

        def same(name: str, content: bytes) -> bool:
            try:
                with open(os.path.join(cur_dir, name), "rb") as f:
                    return f.read() == content
            except OSError:
                return False

        if dlls and not all(same(n, c) for n, c in dlls.items()):
            stage = os.path.join(app, "econnect.new")
            shutil.rmtree(stage, ignore_errors=True)
            os.makedirs(stage)
            for n, c in dlls.items():
                with open(os.path.join(stage, n), "wb") as f:
                    f.write(c)
        # Other small files of the package (setup.bat, README).
        for n in names:
            base = n[len(root):]
            if n.startswith(root) and base and "/" not in base and base != EXE:
                with open(os.path.join(app, base), "wb") as f:
                    f.write(read(n))
    # Replace the exe: a running exe cannot be overwritten on Windows, but it can be renamed.
    exe_path, tmp, old = os.path.join(app, EXE), os.path.join(app, EXE + ".new"), os.path.join(app, EXE + ".old")
    with open(tmp, "wb") as f:
        f.write(new_exe)
    try:
        os.remove(old)
    except OSError:
        pass
    os.rename(exe_path, old)
    try:
        os.rename(tmp, exe_path)
    except OSError:
        os.rename(old, exe_path)  # put the working exe back
        raise
    return f"staženo vydání {tag} – použije se po úplném ukončení a novém spuštění Claude Desktop"


def run_at_startup(app: str) -> None:
    """Called once from main(); never raises."""
    if os.environ.get("QI_AUTO_UPDATE", "1").strip().lower() in ("0", "no", "false", "ne"):
        status["state"] = "vypnuto (QI_AUTO_UPDATE=0)"
        return
    if not (getattr(sys, "frozen", False) and sys.platform == "win32") and not os.environ.get("QI_UPDATE_FORCE"):
        status["state"] = "jen u vydání pro Windows"
        return
    lock = acquire_lock(app)
    if lock is None:
        status["state"] = "přeskočeno – aktualizaci právě provádí jiná instance serveru"
        log.info("update: %s", status["state"])
        return
    try:
        status["state"] = check_and_update(app)
    except Exception as e:  # network down, GitHub unreachable, disk problem: keep serving
        status["state"] = f"kontrola aktualizace selhala: {type(e).__name__}: {e}"
    finally:
        release_lock(lock)
    log.info("update: %s", status["state"])


LOCK_NAME = "qi-mcp.update.lock"
LOCK_STALE_S = 15 * 60


def acquire_lock(app: str, now: float | None = None) -> str | None:
    """Several server entries (e.g. qi and qi-11460) share one qi-mcp.exe and start together with
    Claude Desktop. Only one of them may check and replace the exe. Returns the lock path, or None
    when another instance holds a fresh lock. A lock older than LOCK_STALE_S is taken over."""
    import time
    path = os.path.join(app, LOCK_NAME)
    now = time.time() if now is None else now
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as f:
                f.write(f"{os.getpid()} {now}\n")
            return path
        except FileExistsError:
            try:
                if now - os.path.getmtime(path) < LOCK_STALE_S:
                    return None
                os.remove(path)  # stale lock of a crashed instance
            except OSError:
                return None
    return None


def release_lock(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
