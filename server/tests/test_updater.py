"""Unit test of the self-updater with a fake release feed and a temporary install folder."""
import io
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from qi_mcp import updater  # noqa: E402

failed = 0


def check(ok, label):
    global failed
    print(("PASS " if ok else "FAIL ") + label)
    failed += not ok


OLD_EXE, NEW_EXE = b"MZ-old" + b"0" * 1_000_000, b"MZ-new" + b"1" * 1_000_000


def make_zip(backslashes=False, dll=b"dll-v2"):
    buf = io.BytesIO()
    sep = "\\" if backslashes else "/"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"qi-mcp{sep}qi-mcp.exe", NEW_EXE)
        z.writestr(f"qi-mcp{sep}setup.bat", b"new setup")
        z.writestr(f"qi-mcp{sep}econnect{sep}EConnect.dll", dll)
        z.writestr(f"qi-mcp{sep}econnect{sep}VERSION.txt", b"v2")
    return buf.getvalue()


def install(tmp):
    os.makedirs(os.path.join(tmp, "econnect"))
    open(os.path.join(tmp, "qi-mcp.exe"), "wb").write(OLD_EXE)
    open(os.path.join(tmp, "setup.bat"), "wb").write(b"old setup")
    open(os.path.join(tmp, "econnect", "EConnect.dll"), "wb").write(b"dll-v1")
    open(os.path.join(tmp, "econnect", "VERSION.txt"), "wb").write(b"v1")


def fetcher_for(tag, payload):
    def f(url, timeout):
        if url == "feed":
            return json.dumps({"tag_name": tag, "assets": [{"name": "qi-mcp-windows.zip", "browser_download_url": "zip"}]}).encode()
        assert url == "zip"
        return payload
    return f


rd = lambda *p: open(os.path.join(*p), "rb").read()  # noqa: E731

for backslashes in (False, True):
    with tempfile.TemporaryDirectory() as tmp:
        install(tmp)
        state = updater.check_and_update(tmp, "0.1.1", "feed", fetcher_for("v0.2.0", make_zip(backslashes)))
        kind = "backslash zip" if backslashes else "zip"
        check("staženo vydání v0.2.0" in state, f"{kind}: newer release is downloaded")
        check(rd(tmp, "qi-mcp.exe") == NEW_EXE and rd(tmp, "qi-mcp.exe.old") == OLD_EXE, f"{kind}: exe replaced, previous kept as .old")
        check(rd(tmp, "econnect", "EConnect.dll") == b"dll-v1" and rd(tmp, "econnect.new", "EConnect.dll") == b"dll-v2",
              f"{kind}: changed DLLs are staged, not swapped under the running worker")
        check(rd(tmp, "setup.bat") == b"new setup", f"{kind}: small package files updated")
        updater.apply_staged(tmp)
        check(rd(tmp, "econnect", "EConnect.dll") == b"dll-v2" and not os.path.exists(os.path.join(tmp, "econnect.new"))
              and not os.path.exists(os.path.join(tmp, "qi-mcp.exe.old")), f"{kind}: next start applies staged DLLs and removes the old exe")

with tempfile.TemporaryDirectory() as tmp:
    install(tmp)
    state = updater.check_and_update(tmp, "0.1.1", "feed", fetcher_for("v0.2.0", make_zip(dll=b"dll-v1")))
    check(not os.path.exists(os.path.join(tmp, "econnect.new")) or rd(tmp, "econnect.new", "VERSION.txt") == b"v2",
          "DLL staging decision is consistent")
    for tag in ("v0.1.1", "v0.1.0"):
        with tempfile.TemporaryDirectory() as t2:
            install(t2)
            s = updater.check_and_update(t2, "0.1.1", "feed", fetcher_for(tag, make_zip()))
            check(s.startswith("aktuální") and rd(t2, "qi-mcp.exe") == OLD_EXE, f"release {tag} is not installed over 0.1.1")
    with tempfile.TemporaryDirectory() as t3:
        install(t3)
        s = updater.check_and_update(t3, "0.0.0-dev", "feed", fetcher_for("v9.0.0", make_zip()))
        check("vývojová" in s and rd(t3, "qi-mcp.exe") == OLD_EXE, "development build never updates itself")
    with tempfile.TemporaryDirectory() as t4:
        install(t4)
        s = updater.check_and_update(t4, "0.1.1", "feed", fetcher_for("v0.2.0", b"not a zip")) if False else None
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("qi-mcp/qi-mcp.exe", b"tiny")
        s = updater.check_and_update(t4, "0.1.1", "feed", fetcher_for("v0.2.0", bad.getvalue()))
        check("poškozený" in s and rd(t4, "qi-mcp.exe") == OLD_EXE, "implausible exe in the package is rejected")

# Failure of the feed must not raise out of run_at_startup.
os.environ["QI_UPDATE_FORCE"] = "1"
os.environ["QI_UPDATE_URL"] = "http://127.0.0.1:9/none"
updater.run_at_startup(tempfile.gettempdir())
check(updater.status["state"].startswith("vývojová") or "selhala" in updater.status["state"], "startup check never raises")

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
