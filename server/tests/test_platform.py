#!/usr/bin/env python3
"""Unit-style checks of how the bridge process is launched on each platform (no QI needed).

Run: .venv/bin/python tests/test_platform.py
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from qi_mcp import bridge as br  # noqa: E402

WINE_VARS = ("WINEPREFIX", "WINEARCH", "WINEDEBUG", "MVK_CONFIG_LOG_LEVEL", "WINEDLLOVERRIDES")


def fake_econnect_dir():
    d = tempfile.mkdtemp(prefix="econnect-")
    open(os.path.join(d, "EConnect.dll"), "wb").close()
    return d


def test_windows_native():
    os.environ["QI_PASS"] = "secret"
    qi_dir = fake_econnect_dir()
    b = br.Bridge("srv", "42444", "u", "p", econnect_dir=qi_dir, platform="win32",
                  bridge_exe=r"C:\x\qi-bridge.exe")
    assert b.native
    cmd = b.command()
    assert cmd[0] == r"C:\x\qi-bridge.exe", cmd
    assert "wine" not in " ".join(cmd).lower(), cmd
    assert cmd[1] == os.path.abspath(qi_dir), cmd  # DLL directory passed to the bridge
    env = b._env()
    assert not any(k in env and env[k] != os.environ.get(k) for k in WINE_VARS), "Wine variables must not be set"
    assert "QI_PASS" not in env
    kw = b.popen_kwargs()
    assert kw["cwd"] == os.path.abspath(qi_dir)
    assert kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    print("PASS windows: direct start, DLL dir argument, no Wine env, no password in env, no console window")


def test_windows_default_dir_and_missing_dll():
    # Release layout: <folder of qi-mcp.exe>\econnect
    sys.frozen, real_exe = True, sys.executable
    sys.executable = os.path.join(os.sep, "opt", "release", "qi-mcp.exe")
    try:
        assert br.default_econnect_dir("win32") == os.path.join(os.sep, "opt", "release", "econnect")
    finally:
        del sys.frozen
        sys.executable = real_exe
    missing = os.path.join(tempfile.mkdtemp(), "econnect")
    try:
        br.Bridge("srv", "1", "u", "p", econnect_dir=missing, platform="win32")
    except ValueError as e:
        assert missing in str(e) and "EConnect.dll" in str(e) and "nebyla nalezena" in str(e), str(e)
        print("PASS windows: default econnect dir next to the exe; missing DLL -> Czech message with the path")
        return
    raise AssertionError("expected ValueError")


def test_posix_wine():
    b = br.Bridge("srv", "42444", "u", "p", platform="darwin")
    assert not b.native
    cmd = b.command()
    assert cmd[0] == b.wine and cmd[1].endswith(os.path.join("bridge", "qi-bridge.exe")), cmd
    env = b._env()
    assert env["WINEARCH"] == "win64" and env["WINEDEBUG"] == "-all" and env["WINEPREFIX"] == b.wineprefix
    assert "QI_PASS" not in env
    kw = b.popen_kwargs()
    assert kw["cwd"] == br.DEFAULT_ECONNECT_DIR_POSIX and "creationflags" not in kw
    print("PASS posix: Wine launcher, Wine env, cwd = EConnect dir")


def test_frozen_bridge_path():
    sys._MEIPASS = os.path.join(os.sep, "tmp", "_MEI123")
    try:
        assert br.default_bridge_exe() == os.path.join(sys._MEIPASS, "bridge", "qi-bridge.exe")
    finally:
        del sys._MEIPASS
    print("PASS frozen: qi-bridge.exe resolved inside the PyInstaller bundle")


if __name__ == "__main__":
    test_windows_native()
    test_windows_default_dir_and_missing_dll()
    test_posix_wine()
    test_frozen_bridge_path()
    print("ALL PASSED")
