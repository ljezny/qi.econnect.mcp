"""Smoke test of the assembled Windows release folder. Needs no QI application server.

1. The EConnect worker loads EConnect.dll natively and answers VERSION.
2. qi-mcp.exe answers an MCP initialize and lists its tools over stdio.
"""
import json
import os
import subprocess
import sys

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

sys.exit(1 if failures else 0)
