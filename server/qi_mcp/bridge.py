"""Client for qi-bridge.exe (the EConnect worker).

On macOS/Linux the worker runs under Wine; on Windows (sys.platform == "win32") it is
started directly, with the QI client installation folder as its DLL directory.

One bridge process = one logged-in EConnect session. All calls are serialized by a lock.
The protocol is described at the top of bridge/qi-bridge.c.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time

log = logging.getLogger("qi_mcp.bridge")

HERE = os.path.dirname(os.path.abspath(__file__))
# Default EConnect location for the macOS development setup; on Windows QI_ECONNECT_DIR
# (the QI client installation folder) must be given explicitly.
# Development layout: EConnect_pack next to the server folder (set QI_ECONNECT_DIR to override).
DEFAULT_ECONNECT_DIR_POSIX = os.path.join(os.path.dirname(os.path.dirname(HERE)), "EConnect_pack")


def is_native_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform) == "win32"


def app_dir() -> str:
    """Folder of the running program: the exe's folder when frozen, else the server folder."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(HERE)


def default_econnect_dir(platform: str | None = None) -> str:
    """Windows release layout: qi-mcp.exe next to a folder econnect\\ holding EConnect.dll
    and its OpenSSL DLLs. macOS development setup: the EConnect_pack folder."""
    if is_native_windows(platform):
        return os.path.join(app_dir(), "econnect")
    return DEFAULT_ECONNECT_DIR_POSIX


def default_bridge_exe() -> str:
    """qi-bridge.exe next to the package, or inside the PyInstaller bundle when frozen."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(HERE)
    return os.path.join(base, "bridge", "qi-bridge.exe")


class QIError(Exception):
    """An error reported by EConnect / the application server. `text` is verbatim."""

    def __init__(self, code: int, text: str, context: str):
        self.code, self.text, self.context = code, text, context
        super().__init__(f"{context}: [{code}] {text}")


class BridgeDied(Exception):
    """The worker process ended or the pipe broke; dataset handles are gone."""


# ---------------------------------------------------------------- token encoding
class Int(int):
    """Marks an integer request argument (sent as i<decimal>)."""


class Raw(bytes):
    """Marks a raw-bytes request argument (binary field values)."""


def enc(arg) -> str:
    if isinstance(arg, Int) or (isinstance(arg, int) and not isinstance(arg, bool)):
        return f"i{int(arg)}"
    if isinstance(arg, (bytes, bytearray)):
        return bytes(arg).hex() or "-"
    return str(arg).encode("utf-16-le", "surrogatepass").hex() or "-"


def dec_text(tok: str) -> str:
    return "" if tok == "-" else bytes.fromhex(tok).decode("utf-16-le", "surrogatepass")


def dec_bytes(tok: str) -> bytes:
    return b"" if tok == "-" else bytes.fromhex(tok)


# ---------------------------------------------------------------- the bridge
class Bridge:
    def __init__(self, server: str, port: str, user: str, password: str,
                 econnect_dir: str | None = None, wineprefix: str | None = None,
                 wine: str | None = None, bridge_exe: str | None = None, platform: str | None = None):
        self.server, self.port, self.user, self._password = server, str(port), user, password
        self.native = is_native_windows(platform)
        self.econnect_dir = os.path.abspath(econnect_dir or default_econnect_dir(platform))
        if not os.path.isfile(os.path.join(self.econnect_dir, "EConnect.dll")):
            raise ValueError(
                f"Knihovna EConnect.dll nebyla nalezena ve složce {self.econnect_dir}. "
                + ("Ve verzi pro Windows musí ležet ve složce econnect vedle qi-mcp.exe (spolu s knihovnami "
                   "OpenSSL libcrypto/libssl), nebo nastavte proměnnou QI_ECONNECT_DIR na složku, kde je "
                   "(typicky instalace klienta QI). Knihovna musí být 64bitová a stejné verze jako aplikační server."
                   if self.native else "Nastavte proměnnou QI_ECONNECT_DIR na složku s EConnect.dll."))
        self.wineprefix = wineprefix or os.path.join(os.path.expanduser("~"), ".wine-qi")
        self.wine = wine or os.environ.get("QI_WINE", "/opt/homebrew/bin/wine")
        self.bridge_exe = bridge_exe or os.environ.get("QI_BRIDGE_EXE") or default_bridge_exe()
        self.proc: subprocess.Popen | None = None
        self.lock = threading.RLock()
        self.version = ""
        self.generation = 0  # bumps on every (re)start; lets callers drop cached handles
        self.on_connect = None  # optional callback after a successful login

    # -- process management
    def command(self) -> list[str]:
        if self.native:
            # The bridge loads <dir>\EConnect.dll by full path and adds <dir> to the DLL
            # search path, so the OpenSSL dependencies resolve from the QI installation.
            return [self.bridge_exe, self.econnect_dir]
        # Under Wine the process cwd (the EConnect folder) is searched for the DLLs.
        return [self.wine, self.bridge_exe]

    def _env(self) -> dict:
        env = dict(os.environ)
        if not self.native:
            env.update({
                "WINEPREFIX": self.wineprefix,
                "WINEARCH": "win64",
                "WINEDEBUG": "-all",
                "MVK_CONFIG_LOG_LEVEL": "0",
                "WINEDLLOVERRIDES": "mscoree,mshtml=",
            })
        # The password goes over the pipe, never through the environment of the child.
        env.pop("QI_PASS", None)
        return env

    def popen_kwargs(self) -> dict:
        kw = dict(cwd=self.econnect_dir, env=self._env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                  stderr=subprocess.PIPE, bufsize=0)
        if self.native:
            # No console window for the worker when the server runs under Claude Desktop.
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return kw

    def _start(self):
        self.close()
        log.info("starting bridge %s(server %s:%s, user %s, EConnect dir %s)",
                 "natively " if self.native else "under Wine ", self.server, self.port, self.user, self.econnect_dir)
        self.proc = subprocess.Popen(self.command(), **self.popen_kwargs())
        threading.Thread(target=self._pump_stderr, args=(self.proc,), daemon=True).start()
        self.generation += 1
        t0 = time.time()
        self._raw("PING")
        self.version = dec_text(self._raw("VERSION")[0])
        r = self._raw("CONNECT", self.server, self.port, self.user, self._password)
        if r[0] != "1":
            self.close()
            # r = ["0"] from an older bridge, or [code, text, context] after "OK0".
            server_text = dec_text(r[2]) if len(r) >= 4 else ""
            code = int(r[1]) if len(r) >= 4 else 0
            raise QIError(code, server_text or "(EConnect nevrátil žádný text chyby.)",
                          "Connect vrátil 0 = odmítnuté přihlášení (chybné jméno nebo heslo)")
        log.info("connected (EConnect %s) in %.1fs", self.version, time.time() - t0)
        if self.on_connect:
            try:
                self.on_connect(self)
            except Exception:  # never fail the connection because of a post-login lookup
                log.exception("post-connect hook failed")

    @staticmethod
    def _pump_stderr(proc):
        for line in iter(proc.stderr.readline, b""):
            log.info("bridge: %s", line.decode("utf-8", "replace").rstrip())

    def close(self):
        p, self.proc = self.proc, None
        if not p:
            return
        try:
            if p.poll() is None:
                p.stdin.write(b"QUIT\n")
                p.stdin.flush()
                p.wait(timeout=5)
        except Exception:
            pass
        if p.poll() is None:
            p.kill()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure(self):
        with self.lock:
            if not self.alive():
                self._start()

    # -- calls
    def _raw(self, cmd: str, *args) -> list[str]:
        p = self.proc
        if p is None or p.poll() is not None:
            raise BridgeDied("bridge is not running")
        line = (" ".join([cmd] + [enc(a) for a in args]) + "\n").encode("ascii")
        try:
            p.stdin.write(line)
            p.stdin.flush()
            resp = p.stdout.readline()
        except (BrokenPipeError, OSError) as e:
            self.proc = None
            raise BridgeDied(str(e))
        if not resp:
            self.proc = None
            raise BridgeDied("bridge closed its output (process ended)")
        toks = resp.decode("ascii").rstrip("\r\n").split(" ")
        if toks[0] == "OK":
            return toks[1:]
        if toks[0] == "OK0":  # rejected login with the library's error text
            return ["0"] + toks[1:]
        if toks[0] == "ERR":
            code = int(toks[1])
            text = dec_text(toks[2]) if code != -1000 else dec_bytes(toks[2]).decode("ascii", "replace")
            raise QIError(code, text, dec_bytes(toks[3]).decode("ascii", "replace"))
        raise BridgeDied(f"unexpected response: {resp[:200]!r}")

    def call(self, cmd: str, *args) -> list[str]:
        with self.lock:
            self.ensure()
            return self._raw(cmd, *args)

    # -- convenience wrappers (each is one bridge request)
    def create(self, dsid: str) -> int:
        return int(self.call("CREATEDS", dsid)[0])

    def set_param(self, h: int, name: str, value: str):
        self.call("SETPARAM", Int(h), name, value)

    def get_param(self, h: int, name: str) -> str:
        return dec_text(self.call("GETPARAM", Int(h), name)[0])

    def ds(self, cmd: str, h: int) -> int:
        return int(self.call(cmd, Int(h))[0])

    def get(self, h: int, field: str) -> str:
        return dec_text(self.call("GET", Int(h), field)[0])

    def get_bytes(self, h: int, field: str) -> bytes:
        return dec_bytes(self.call("GETB", Int(h), field)[0])

    def set(self, h: int, field: str, value: str):
        self.call("SET", Int(h), field, value)

    def set_bytes(self, h: int, field: str, value: bytes):
        self.call("SETB", Int(h), field, Raw(value))

    def goto(self, h: int, rowid: str) -> bool:
        return self.call("GOTO", Int(h), rowid)[0] == "1"

    def eval(self, h: int, expr: str) -> str:
        return dec_text(self.call("EVAL", Int(h), expr)[0])

    def macro(self, macro_id: str, param: str) -> tuple[str, bool]:
        r = self.call("MACRO", macro_id, param)
        return dec_text(r[0]), r[1] == "1"

    def rows(self, h: int, start: int, count: int, fields: list[str], binary: set[str] = frozenset()):
        """Read up to `count` rows from row `start`; returns (rows as dicts, total)."""
        fields = [f for f in fields if f]
        spec = "\r\n".join(("#" + f) if f in binary else f for f in fields)
        r = self.call("ROWS", Int(h), Int(start), Int(count), spec)
        n, total = int(r[0]), int(r[1])
        vals = r[2:]
        out = []
        nf = len(fields)
        for i in range(n):
            row = {}
            for j, f in enumerate(fields):
                t = vals[i * nf + j]
                row[f] = dec_bytes(t) if f in binary else dec_text(t)
            out.append(row)
        return out, total
