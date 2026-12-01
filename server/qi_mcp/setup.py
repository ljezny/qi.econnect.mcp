"""Interactive / scripted setup: verify the QI login and register the server in Claude Desktop.

  qi-mcp.exe --setup                       (Windows release; asks in Czech)
  python run_server.py --setup             (any OS)
  ... --setup --server HOST --port 42444 --user NAME --password-env VAR [--econnect-dir DIR]
             [--config-path FILE] [--no-pause]   (non-interactive, e.g. for tests)

User-facing text is Czech; the password is never printed.
"""
from __future__ import annotations

import argparse
import datetime
import getpass
import json
import logging
import os
import shutil
import sys
import tempfile

from .bridge import Bridge, QIError, app_dir, default_econnect_dir
from .qi import QI

DEFAULT_PORT = "42444"


def claude_config_path() -> str:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(base, "Claude", "claude_desktop_config.json")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Claude/claude_desktop_config.json")
    return os.path.expanduser("~/.config/Claude/claude_desktop_config.json")


def server_command() -> tuple[str, list[str]]:
    """How Claude Desktop should start this server: the exe itself, or python + run_server.py."""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable), []
    return os.path.abspath(sys.executable), [os.path.join(app_dir(), "run_server.py")]


def build_entry(server: str, port: str, user: str, password: str, econnect_dir: str | None) -> dict:
    command, args = server_command()
    env = {"QI_SERVER": server, "QI_PORT": str(port), "QI_USER": user, "QI_PASS": password}
    if econnect_dir and os.path.abspath(econnect_dir) != os.path.abspath(default_econnect_dir()):
        env["QI_ECONNECT_DIR"] = os.path.abspath(econnect_dir)
    if sys.platform != "win32":
        # Claude Desktop on macOS starts servers with a minimal PATH; Wine lives in Homebrew.
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        if os.environ.get("QI_WINEPREFIX"):
            env["QI_WINEPREFIX"] = os.environ["QI_WINEPREFIX"]
    return {"command": command, "args": args, "env": env}


def verify(server: str, port: str, user: str, password: str, econnect_dir: str | None):
    """Start the bridge and log in. Returns (version, login account) or raises."""
    b = Bridge(server, port, user, password, econnect_dir=econnect_dir,
               wineprefix=os.environ.get("QI_WINEPREFIX"))
    try:
        qi = QI(b)
        account = qi.run(qi.login_account, retry=False)
        return b.version, account
    finally:
        b.close()


def write_config(path: str, entry: dict) -> str | None:
    """Merge mcpServers.qi into the Claude Desktop config. Returns the backup path (or None
    when there was no file yet). Refuses to touch a file that is not valid JSON."""
    data, backup = {}, None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        if raw.strip():
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                raise SystemExit(f"Soubor {path} není platný JSON ({e}); nic jsem nezměnil. Opravte ho ručně.")
            if not isinstance(data, dict):
                raise SystemExit(f"Soubor {path} neobsahuje JSON objekt; nic jsem nezměnil.")
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = f"{path}.backup-{stamp}"
        shutil.copy2(path, backup)
    else:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers
    servers["qi"] = entry
    # Write atomically next to the target so a crash never leaves a half-written config.
    fd, tmp = tempfile.mkstemp(prefix=".claude_desktop_config.", dir=os.path.dirname(os.path.abspath(path)))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return backup


def ask(prompt: str, default: str | None = None) -> str:
    while True:
        v = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
        if v:
            return v
        if default:
            return default
        print("  Hodnota je povinná.")


def pause():
    if sys.platform == "win32" and sys.stdin.isatty():
        print("\nStiskněte libovolnou klávesu pro ukončení…")
        try:
            import msvcrt
            msvcrt.getch()
        except Exception:
            input()


def run(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="qi-mcp --setup", description="Nastavení QI MCP serveru pro Claude Desktop")
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("--server")
    ap.add_argument("--port")
    ap.add_argument("--user")
    ap.add_argument("--password-env", help="jméno proměnné prostředí s heslem (neinteraktivní režim)")
    ap.add_argument("--econnect-dir")
    ap.add_argument("--config-path", help="cílový konfigurační soubor Claude Desktop (výchozí podle OS)")
    ap.add_argument("--no-pause", action="store_true")
    a = ap.parse_args(argv)
    interactive = not (a.server and a.user and a.password_env)
    # Keep the console readable for the user: only warnings from our own loggers.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    logging.getLogger("qi_mcp").setLevel(logging.WARNING)

    print("Nastavení QI MCP serveru pro Claude Desktop\n")
    server, port, user = a.server, a.port or DEFAULT_PORT, a.user
    password = os.environ.get(a.password_env, "") if a.password_env else None
    if a.password_env and not password:
        print(f"Proměnná prostředí {a.password_env} s heslem není nastavená.")
        return 2
    while True:
        if interactive:
            server = ask("Adresa aplikačního serveru QI (IP nebo název)", server)
            port = ask("Port", port or DEFAULT_PORT)
            user = ask("Uživatelské jméno", user)
            password = getpass.getpass("Heslo (nezobrazuje se): ")
        print(f"\nOvěřuji přihlášení k {server}:{port} jako {user} …")
        try:
            version, account = verify(server, port, user, password, a.econnect_dir)
            print(f"Přihlášení v pořádku. Verze EConnect.dll: {version}. "
                  f"Přihlašovací účet (909,0): {account or 'nenalezen'}.")
            break
        except ValueError as e:  # EConnect.dll not found
            print(f"\n{e}")
            return 3
        except QIError as e:
            print("\nPřihlášení se nezdařilo.")
            print(f"Volání: {e.context}\nKód (GetLastErr): {e.code}\nText chyby (beze změny, jak ho vrátil EConnect):\n{e.text}")
        except Exception as e:
            print(f"\nPřihlášení se nezdařilo: {type(e).__name__}: {e}")
        if not interactive:
            return 2
        if input("\nZadat údaje znovu? [a/n]: ").strip().lower() not in ("a", "ano", "y", "yes"):
            return 2

    path = a.config_path or claude_config_path()
    entry = build_entry(server, port, user, password, a.econnect_dir)
    backup = write_config(path, entry)
    shown = json.loads(json.dumps(entry))
    shown["env"]["QI_PASS"] = "********"
    print(f"\nZapsáno do {path} (položka mcpServers.qi; ostatní obsah zachován):")
    print(json.dumps({"qi": shown}, ensure_ascii=False, indent=2))
    if backup:
        print(f"Záloha původního souboru: {backup}")
    print("Pozn.: heslo je v tomto souboru uloženo jako prostý text.")
    print("\nHotovo. Claude Desktop úplně ukončete (i z ikony v systémové liště / menu) a spusťte znovu.")
    return 0


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    try:
        rc = run(argv)
    except KeyboardInterrupt:
        print("\nPřerušeno.")
        rc = 130
    if "--no-pause" not in argv:
        pause()
    return rc
