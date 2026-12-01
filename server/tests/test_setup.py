#!/usr/bin/env python3
"""Tests of `run_server.py --setup` in non-interactive mode against the real dev server.

Writes only to a temporary config file (never the real Claude Desktop config).
Needs QI_SERVER / QI_PORT / QI_USER / QI_PASS in the environment.
"""
import glob
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = os.path.join(ROOT, ".venv", "bin", "python")
failures = []


def check(cond, what):
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    if not cond:
        failures.append(what)


def setup(cfg, password_var, extra_env):
    cmd = [PY, os.path.join(ROOT, "run_server.py"), "--setup", "--server", os.environ["QI_SERVER"],
           "--port", os.environ["QI_PORT"], "--user", os.environ["QI_USER"], "--password-env", password_var,
           "--config-path", cfg, "--no-pause"]
    env = dict(os.environ, **extra_env)
    r = subprocess.run(cmd, capture_output=True, env=env, stdin=subprocess.DEVNULL, timeout=120)
    return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8", "replace")


def main():
    tmp = tempfile.mkdtemp(prefix="qi-setup-test-")
    cfg = os.path.join(tmp, "claude_desktop_config.json")
    other = {"command": "/usr/bin/true", "args": ["x"], "env": {"A": "b"}}
    original = {"mcpServers": {"other": other}, "globalShortcut": "Ctrl+Space"}
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump(original, f)

    rc, out, err = setup(cfg, "QI_TEST_PASS", {"QI_TEST_PASS": os.environ["QI_PASS"]})
    print(out)
    check(rc == 0, f"setup with correct credentials exits 0 (rc={rc})")
    check(os.environ["QI_PASS"] not in out, "password not printed")
    data = json.load(open(cfg, encoding="utf-8"))
    check(data["mcpServers"].get("other") == other, "other mcpServers entry preserved")
    check(data.get("globalShortcut") == "Ctrl+Space", "other top-level settings preserved")
    qi = data["mcpServers"].get("qi", {})
    check(qi.get("command") == PY and qi.get("args") == [os.path.join(ROOT, "run_server.py")],
          "qi entry command = venv python + run_server.py")
    e = qi.get("env", {})
    check(e.get("QI_SERVER") == os.environ["QI_SERVER"] and e.get("QI_PORT") == os.environ["QI_PORT"]
          and e.get("QI_USER") == os.environ["QI_USER"] and e.get("QI_PASS") == os.environ["QI_PASS"],
          "qi entry env has server/port/user/password")
    check("QI_ECONNECT_DIR" not in e, "QI_ECONNECT_DIR omitted when default")
    backups = glob.glob(cfg + ".backup-*")
    check(len(backups) == 1 and json.load(open(backups[0], encoding="utf-8")) == original,
          "timestamped backup of the original file created")

    before = open(cfg, encoding="utf-8").read()
    rc, out, err = setup(cfg, "QI_TEST_PASS", {"QI_TEST_PASS": "wrong-password"})
    print(out)
    check(rc != 0, f"wrong password -> non-zero exit (rc={rc})")
    check("Přihlášení se nezdařilo" in out and "Incorrect password" in out,
          "wrong password -> failure reported with the server's own text")
    check(open(cfg, encoding="utf-8").read() == before, "config untouched after failed login")

    new_cfg = os.path.join(tmp, "new", "sub", "claude_desktop_config.json")
    rc, out, err = setup(new_cfg, "QI_TEST_PASS", {"QI_TEST_PASS": os.environ["QI_PASS"]})
    check(rc == 0 and json.load(open(new_cfg, encoding="utf-8"))["mcpServers"]["qi"]["env"]["QI_USER"] == os.environ["QI_USER"],
          "missing config file and folders are created")

    print("\nALL PASSED" if not failures else f"\n{len(failures)} FAILED: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
