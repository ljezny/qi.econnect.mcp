"""Unit tests (no QI server needed) for named entries, password references, read-only mode
and the update lock."""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from qi_mcp import credentials, setup, updater  # noqa: E402

failed = 0


def check(ok, label):
    global failed
    print(("PASS " if ok else "FAIL ") + label)
    failed += not ok


# ---------------------------------------------------------------- credentials.resolve
def reader_ok(target):
    return ("honza", "tajne") if target == "QI-MCP/qi-11460" else None


pw, src = credentials.resolve({"QI_PASS": "plain", "QI_PASS_REF": "wincred:QI-MCP/qi-11460"}, reader_ok)
check(pw == "plain" and "QI_PASS" in src, "QI_PASS má přednost před QI_PASS_REF")

pw, src = credentials.resolve({"QI_PASS_REF": "wincred:QI-MCP/qi-11460"}, reader_ok)
check(pw == "tajne" and "QI-MCP/qi-11460" in src and "tajne" not in src, "heslo ze Správce pověření, zdroj bez hesla")

for env, label in [({}, "chybí obojí"),
                   ({"QI_PASS_REF": "wincred:QI-MCP/neni"}, "pověření neexistuje"),
                   ({"QI_PASS_REF": "keychain:x"}, "nepodporované úložiště"),
                   ({"QI_PASS_REF": "wincred:"}, "prázdný cíl")]:
    try:
        credentials.resolve(env, reader_ok)
        check(False, f"chyba: {label}")
    except credentials.CredentialError as e:
        check("tajne" not in str(e), f"chyba: {label} -> {e}")

check(credentials.ref_for("qi-11460") == "wincred:QI-MCP/qi-11460", "odkaz podle názvu položky")
check(credentials.valid_name("qi-11460") and credentials.valid_name("qi") and not credentials.valid_name("qi 1")
      and not credentials.valid_name("") and not credentials.valid_name("../x"), "kontrola názvu položky")

# ---------------------------------------------------------------- setup.build_entry / write_config
e = setup.build_entry("dev.qi.adaptica.cz", "33444", "honza", None, None,
                      name="qi-11460", password_ref="wincred:QI-MCP/qi-11460")
env = e["env"]
check("QI_PASS" not in env and env["QI_PASS_REF"] == "wincred:QI-MCP/qi-11460", "položka s odkazem nemá QI_PASS")
check(env["QI_AUTO_UPDATE"] == "0" and env["QI_PROFILE"] == "qi-11460", "další položka: bez aktualizace, s profilem")
check("QI_MODE" not in env, "režim dev se nezapisuje")

e0 = setup.build_entry("dev.qi.adaptica.cz", "42444", "honza", "heslo", None)
check(e0["env"].get("QI_PASS") == "heslo" and "QI_AUTO_UPDATE" not in e0["env"] and "QI_PROFILE" not in e0["env"],
      "výchozí položka qi beze změny chování")

ero = setup.build_entry("x", "1", "u", None, None, name="qi-prod", password_ref="wincred:QI-MCP/qi-prod", mode="readonly")
check(ero["env"]["QI_MODE"] == "readonly", "režim readonly se zapíše")

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "claude_desktop_config.json")
    json.dump({"mcpServers": {"qi": e0, "jiny": {"command": "x"}}, "preferences": {"a": 1}},
              open(path, "w", encoding="utf-8"))
    backup = setup.write_config(path, e, "qi-11460")
    data = json.load(open(path, encoding="utf-8"))
    check(set(data["mcpServers"]) == {"qi", "jiny", "qi-11460"}, "nová položka přidána, ostatní zachovány")
    check(data["mcpServers"]["qi"] == e0 and data["preferences"] == {"a": 1}, "položka qi a další obsah beze změny")
    check(backup and os.path.exists(backup), "záloha vytvořena")

# ---------------------------------------------------------------- updater lock
with tempfile.TemporaryDirectory() as tmp:
    l1 = updater.acquire_lock(tmp)
    check(l1 is not None, "první instance získá zámek")
    check(updater.acquire_lock(tmp) is None, "druhá instance zámek nedostane")
    updater.release_lock(l1)
    check(updater.acquire_lock(tmp) is not None, "po uvolnění jde zámek znovu získat")
    lock = os.path.join(tmp, updater.LOCK_NAME)
    old = time.time() - updater.LOCK_STALE_S - 10
    os.utime(lock, (old, old))
    check(updater.acquire_lock(tmp) is not None, "starý zámek po pádu instance se převezme")

# ---------------------------------------------------------------- read-only mode (server module import)
code = (
    "import sys; sys.path.insert(0, %r)\n"
    "try:\n"
    "    from qi_mcp import server\n"
    "except Exception as e:\n"
    "    print('SKIP', type(e).__name__, e); raise SystemExit(0)\n"
    "r = server.call_write(lambda qi: 1/0)\n"
    "t = r.content[0].text\n"
    "print('OK' if ('jen pro čtení' in t and server.PROFILE['název']=='qi-ro') else 'BAD: ' + t)\n"
) % os.path.join(HERE, "..")
out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                     env={**os.environ, "QI_MODE": "readonly", "QI_PROFILE": "qi-ro"}).stdout.strip()
if out.startswith("SKIP"):
    print("SKIP režim readonly (balíček mcp není nainstalován):", out)
else:
    check(out == "OK", f"readonly: zápisový nástroj odmítne bez kontaktu s QI ({out})")
code2 = code.replace("'jen pro čtení' in t", "'jen pro čtení' in t and False or server.MODE=='readonly'")
out2 = subprocess.run([sys.executable, "-c", code2], capture_output=True, text=True, encoding="utf-8",
                      env={**os.environ, "QI_MODE": "neco", "QI_PROFILE": "qi-ro"}).stdout.strip()
if not out2.startswith("SKIP"):
    check(out2 == "OK", "neznámá hodnota QI_MODE = bezpečně readonly")

print("\n" + ("VŠE OK" if not failed else f"CHYB: {failed}"))
sys.exit(1 if failed else 0)
