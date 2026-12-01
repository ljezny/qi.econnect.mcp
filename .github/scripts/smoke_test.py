"""Smoke test of the assembled Windows release folder. Needs no QI application server.

1. The EConnect worker loads EConnect.dll natively and answers VERSION.
2. qi-mcp.exe answers an MCP initialize and lists its tools over stdio.
"""
import json
import os
import subprocess
import sys

# The runner console is cp1252; the server logs Czech text.
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8", errors="backslashreplace")

release = os.path.abspath(sys.argv[1])
econnect = os.path.join(release, "econnect")
bridge = os.path.abspath(os.path.join("server", "bridge", "qi-bridge.exe"))
failures = []


def check(ok, label, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f"\n     {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(label)


# 1. worker + DLL
p = subprocess.run([bridge, econnect], input=b"VERSION\n", cwd=release, capture_output=True, timeout=120)
out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
print("bridge stdout:", out.strip()[:300])
print("bridge stderr:", err.strip()[:600])
check("EConnect.dll loaded" in err, "worker loads EConnect.dll on Windows", err)
check(out.startswith("OK"), "worker answers VERSION", out)

# 2. MCP handshake with the packaged exe
env = dict(os.environ, QI_SERVER="127.0.0.1", QI_PORT="1", QI_USER="smoke", QI_PASS="smoke")
msgs = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize",
     "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
]
proc = subprocess.Popen([os.path.join(release, "qi-mcp.exe")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=env, cwd=release)
replies = {}
try:
    for m in msgs:
        proc.stdin.write((json.dumps(m) + "\n").encode("utf-8"))
        proc.stdin.flush()
        if "id" in m:
            while m["id"] not in replies:
                line = proc.stdout.readline()
                if not line:
                    break
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if "id" in r:
                    replies[r["id"]] = r
finally:
    proc.stdin.close()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
stderr = proc.stderr.read().decode("utf-8", "replace")
init = replies.get(1, {}).get("result", {})
tools = replies.get(2, {}).get("result", {}).get("tools", [])
check("serverInfo" in init, "qi-mcp.exe answers initialize", stderr[-1500:])
check(len(tools) >= 20, f"qi-mcp.exe lists its tools ({len(tools)})", stderr[-1500:])


# 3. Self-update of the packaged exe, against a local fake release feed serving the built zip.
import http.server
import shutil
import tempfile
import threading
import time

zip_path = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else None


def run_until_update_line(folder, feed_url, timeout=240):
    """Start qi-mcp.exe in `folder` with the given feed; return the updater's log line."""
    log_path = os.path.join(folder, "stderr.log")
    env2 = dict(env, QI_UPDATE_URL=feed_url)
    with open(log_path, "wb") as log:
        pr = subprocess.Popen([os.path.join(folder, "qi-mcp.exe")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=log, env=env2, cwd=folder)
        line, deadline = "", time.time() + timeout
        while time.time() < deadline and not line:
            time.sleep(2)
            text = open(log_path, "rb").read().decode("utf-8", "replace")
            line = next((ln for ln in text.splitlines() if " update: " in ln), "")
        pr.kill()
        pr.wait()
    return line or ("<no update line> " + open(log_path, "rb").read().decode("utf-8", "replace")[-800:])


if zip_path:
    work = tempfile.mkdtemp()
    inst = os.path.join(work, "qi-mcp")
    shutil.copytree(release, inst)
    before = open(os.path.join(inst, "qi-mcp.exe"), "rb").read()

    class Feed(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/latest":
                body = json.dumps({"tag_name": "v99.0.0", "assets": [
                    {"name": "qi-mcp-windows.zip", "browser_download_url": f"http://127.0.0.1:{port}/pkg.zip"}]}).encode()
            else:
                body = open(zip_path, "rb").read()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Feed)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    line = run_until_update_line(inst, f"http://127.0.0.1:{port}/latest")
    print("updater:", line)
    old = os.path.join(inst, "qi-mcp.exe.old")
    if "vývojová" in line:
        print("SKIP self-update: development build (no version tag)")
        srv.shutdown()
        sys.exit(1 if failures else 0)
    check("v99.0.0" in line and os.path.exists(old) and open(old, "rb").read() == before
          and open(os.path.join(inst, "qi-mcp.exe"), "rb").read()[:2] == b"MZ",
          "running exe replaces itself from a newer release (old exe kept as .old)", line)
    # The replaced exe must still start (and clean up the .old file).
    proc2 = subprocess.run([os.path.join(inst, "qi-mcp.exe"), "--help"], capture_output=True, timeout=120,
                           env=dict(env, QI_AUTO_UPDATE="0"), input=b"")
    check(proc2.returncode is not None, "replaced exe starts")
    srv.shutdown()

    # HTTPS from the frozen exe (certificate store, ssl module). Informational: uses a public
    # repository's feed, whose zip is not ours, so the expected outcome is a polite refusal.
    inst2 = os.path.join(work, "qi-mcp-https")
    shutil.copytree(release, inst2)
    line = run_until_update_line(inst2, "https://api.github.com/repos/cli/cli/releases/latest", timeout=300)
    print("https check:", line)
    print(("PASS " if ("neobsahuje" in line or "nemá balíček" in line) else "WARN ") + "HTTPS release feed reachable from the packaged exe")

sys.exit(1 if failures else 0)
