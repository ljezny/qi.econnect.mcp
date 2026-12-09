"""Interactive / scripted setup: verify the QI login and register the server in Claude Desktop.

  qi-mcp.exe --setup                       (Windows release; asks in Czech)
  python run_server.py --setup             (any OS)
  ... --setup --server HOST --port 42444 --user NAME --password-env VAR [--econnect-dir DIR]
             [--name qi-11460] [--store-password wincred|config] [--mode dev|readonly]
             [--config-path FILE] [--no-pause]   (non-interactive, e.g. for tests)

--name      name of the entry in mcpServers (default "qi"); several entries = several QI databases.
            Other entries are never touched.
--store-password
            wincred (default on Windows): the password goes to the Windows Credential Manager as generic
            credential "QI-MCP/<name>" and the config gets only QI_PASS_REF; config: plain QI_PASS (old way).
--mode      dev (default) or readonly (all writing tools refuse).
Entries other than "qi" get QI_AUTO_UPDATE=0 so that only one instance updates the shared exe.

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
import glob
import subprocess
import tempfile

from . import credentials
from .bridge import Bridge, QIError, app_dir, default_econnect_dir
from .qi import QI

DEFAULT_PORT = "42444"
DEFAULT_NAME = "qi"


CONFIG_NAME = "claude_desktop_config.json"


def claude_config_paths(platform: str | None = None, environ=None) -> list[str]:
    """Config files Claude Desktop reads on this machine, most specific first.

    Windows has two install kinds. The packaged (MSIX / Store) app keeps its data under
    %LOCALAPPDATA%\\Claude-Data\\claude_<id>\\ and ignores %APPDATA%\\Claude\\, which is what
    the classic installer uses. When a packaged data folder exists it is the one to write;
    the classic location is used only when no packaged folder is found."""
    platform, environ = platform or sys.platform, os.environ if environ is None else environ
    home = os.path.expanduser("~")
    if platform == "win32":
        local = environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        packaged = sorted(glob.glob(os.path.join(local, "Claude-Data", "claude_*")))
        packaged += sorted(glob.glob(os.path.join(local, "Packages", "Claude_*", "LocalCache", "Roaming", "Claude")))
        found = [os.path.join(d, CONFIG_NAME) for d in packaged if os.path.isdir(d)]
        if found:
            return found
        base = environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        return [os.path.join(base, "Claude", CONFIG_NAME)]
    if platform == "darwin":
        return [os.path.join(home, "Library", "Application Support", "Claude", CONFIG_NAME)]
    return [os.path.join(home, ".config", "Claude", CONFIG_NAME)]


def claude_is_running() -> bool:
    """Best effort: is the Claude Desktop app running? (It rewrites its config while open.)"""
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Claude.exe", "/FO", "CSV", "/NH"],
                                 capture_output=True, timeout=15).stdout.decode("utf-8", "replace")
            return "claude.exe" in out.lower()
        if sys.platform == "darwin":
            return subprocess.run(["pgrep", "-x", "Claude"], capture_output=True, timeout=15).returncode == 0
    except Exception:
        pass
    return False


def server_command() -> tuple[str, list[str]]:
    """How Claude Desktop should start this server: the exe itself, or python + run_server.py."""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable), []
    return os.path.abspath(sys.executable), [os.path.join(app_dir(), "run_server.py")]


def build_entry(server: str, port: str, user: str, password: str | None, econnect_dir: str | None,
                name: str = DEFAULT_NAME, password_ref: str | None = None, mode: str = "dev") -> dict:
    """Entry for mcpServers.<name>. Exactly one of password / password_ref is written."""
    command, args = server_command()
    env = {"QI_SERVER": server, "QI_PORT": str(port), "QI_USER": user}
    if password_ref:
        env["QI_PASS_REF"] = password_ref
    else:
        env["QI_PASS"] = password or ""
    if name != DEFAULT_NAME:
        env["QI_PROFILE"] = name
        # Several entries share one qi-mcp.exe; only the default entry may replace it.
        env["QI_AUTO_UPDATE"] = "0"
    if mode != "dev":
        env["QI_MODE"] = mode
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


def write_config(path: str, entry: dict, name: str = DEFAULT_NAME) -> str | None:
    """Merge mcpServers.<name> into the Claude Desktop config. Returns the backup path (or None
    when there was no file yet). Refuses to touch a file that is not valid JSON. Other entries
    are kept unchanged."""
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
    servers[name] = entry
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
    ap.add_argument("--name", default=None,
                    help="název položky v mcpServers (výchozí \"qi\"); pro další databázi např. qi-11460")
    ap.add_argument("--store-password", choices=("wincred", "config"), default=None,
                    help="kam uložit heslo: wincred = Správce pověření Windows (výchozí ve Windows), "
                         "config = prostý text v konfiguraci")
    ap.add_argument("--mode", choices=("dev", "readonly"), default=None,
                    help="dev = povolen zápis (výchozí), readonly = jen čtení")
    ap.add_argument("--no-pause", action="store_true")
    a = ap.parse_args(argv)
    interactive = not (a.server and a.user and a.password_env)
    # Keep the console readable for the user: only warnings from our own loggers.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    logging.getLogger("qi_mcp").setLevel(logging.WARNING)

    print("Nastavení QI MCP serveru pro Claude Desktop\n")
    server, port, user = a.server, a.port or DEFAULT_PORT, a.user
    name, mode = a.name, a.mode or "dev"
    store = a.store_password or ("wincred" if credentials.available() else "config")
    if store == "wincred" and not credentials.available():
        print("Správce pověření Windows je dostupný jen ve Windows; použijte --store-password config.")
        return 2
    if interactive and not name:
        name = ask("Název serveru v Claude Desktop (pro další databázi např. qi-11460)", DEFAULT_NAME)
    name = name or DEFAULT_NAME
    if not credentials.valid_name(name):
        print(f"Neplatný název {name!r}: povolena písmena bez diakritiky, číslice, '-', '_' a '.'.")
        return 2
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

    paths = [a.config_path] if a.config_path else claude_config_paths()
    # Claude Desktop rewrites its config while running, so an entry written now could be lost.
    while not a.config_path and claude_is_running():
        print("\nPOZOR: Claude Desktop právě běží. Běžící aplikace si konfigurační soubor sama přepisuje,"
              "\ntakže by zapsané nastavení mohla zahodit. Ukončete ji úplně (i z ikony v systémové liště).")
        if not interactive:
            print("Pokračuji i tak (neinteraktivní režim) – po zápisu Claude Desktop ukončete a spusťte znovu.")
            break
        if input("Po ukončení stiskněte Enter (nebo napište p pro pokračování i tak): ").strip().lower() == "p":
            break
    password_ref = None
    if store == "wincred":
        target = credentials.target_for(name)
        try:
            credentials.wincred_write(target, user, password)
        except credentials.CredentialError as e:
            print(f"\n{e}")
            return 2
        password_ref = credentials.ref_for(name)
        print(f"\nHeslo uloženo do Správce pověření Windows jako „{target}“ (v konfiguraci bude jen odkaz).")
    entry = build_entry(server, port, user, None if password_ref else password, a.econnect_dir,
                        name=name, password_ref=password_ref, mode=mode)
    shown = json.loads(json.dumps(entry))
    if "QI_PASS" in shown["env"]:
        shown["env"]["QI_PASS"] = "********"
    for path in paths:
        backup = write_config(path, entry, name)
        print(f"\nZapsáno do {path} (položka mcpServers.{name}; ostatní obsah zachován).")
        if backup:
            print(f"Záloha původního souboru: {backup}")
            if store == "wincred":
                print("  Pozn.: starší zálohy konfigurace mohou obsahovat hesla v prostém textu (QI_PASS) – "
                      "pokud je nepotřebujete, smažte je.")
    print("\nZapsaná položka:")
    print(json.dumps({name: shown}, ensure_ascii=False, indent=2))
    if not a.config_path and sys.platform == "win32":
        print("Kdyby se server qi v Claude Desktop neobjevil (Settings → Developer), otevřete tamtéž"
              "\n\"Edit Config\" a spusťte průvodce znovu s parametrem --config-path \"<cesta k tomu souboru>\".")
    if store == "config":
        print("Pozn.: heslo je v tomto souboru uloženo jako prostý text.")
    if name != DEFAULT_NAME:
        print(f"Položka {name} má vypnuté automatické aktualizace (QI_AUTO_UPDATE=0); aktualizuje ji položka "
              f"\"{DEFAULT_NAME}\", protože obě používají stejný qi-mcp.exe.")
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
