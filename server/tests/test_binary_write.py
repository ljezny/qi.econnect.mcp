"""Binary field writes survive byte-exact - tested WITHOUT leaving anything in the database.

Each case appends a new record to slice 915,0 (form layouts) inside a transaction, posts it,
reads the binary field back from the server through a second data set, and then ALWAYS rolls
the transaction back. Finally it checks that no test record is left.

Run:  QI_SERVER=… QI_PORT=… QI_USER=… QI_PASS=… .venv/bin/python tests/test_binary_write.py [layout.bin …]
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from qi_mcp.bridge import Bridge, QIError  # noqa: E402

NAME = "MCP binary write test (rollback)"
SLICE, F_NAME, F_DATA = "915,0", "684,0", "685,0"

cases = {
    "every byte value": b"TPF0" + bytes(range(256)) * 4,
    "leading NUL byte": b"\x00TPF0" + bytes(range(1, 256)),
    "long run of NUL bytes": b"TPF0" + b"\x00" * 3000 + bytes(range(256)) * 40,
    "64 kB random": b"TPF0" + os.urandom(64 * 1024),
    "100 kB random": b"TPF0" + os.urandom(100 * 1024),
}
for path in sys.argv[1:]:
    cases[f"file {os.path.basename(path)}"] = open(path, "rb").read()

env = os.environ
b = Bridge(env["QI_SERVER"], env.get("QI_PORT", "42444"), env["QI_USER"], env["QI_PASS"],
           econnect_dir=env.get("QI_ECONNECT_DIR"))
failed = 0


def left_over() -> int:
    h = b.create(SLICE)
    try:
        b.set_param(h, "FILTER", f'"{F_NAME}" = \'{NAME}\'')
        b.ds("OPEN", h)
        return b.ds("COUNT", h)
    finally:
        b.ds("DESTROY", h)


try:
    b.ensure()
    for label, data in cases.items():
        b.call("STARTTRAN")
        try:
            h = b.create(SLICE)
            b.ds("OPENEMPTY", h)
            b.ds("APPEND", h)
            b.set(h, F_NAME, NAME)
            b.set_bytes(h, F_DATA, data)
            b.ds("POST", h)
            h2 = b.create(SLICE)
            b.set_param(h2, "FILTER", f'"{F_NAME}" = \'{NAME}\'')
            b.ds("OPEN", h2)
            got = b.get_bytes(h2, F_DATA) if b.ds("COUNT", h2) > 0 else None
            ok = got == data
            detail = "" if ok else (" record not found" if got is None else
                                    f" read {len(got)} B, first difference at "
                                    f"{next((i for i, (x, y) in enumerate(zip(got, data)) if x != y), min(len(got), len(data)))}")
        except QIError as e:
            ok, detail = False, f" {e}"
        finally:
            try:
                b.call("ROLLBACK")
            except QIError as e:
                print(f"     RollbackTran failed: {e}")
                failed += 1
        print(f"{'PASS' if ok else 'FAIL'} {label} ({len(data)} B){detail}")
        failed += not ok
    n = left_over()
    print(f"{'PASS' if n == 0 else 'FAIL'} no test record left after rollback ({n})")
    failed += n != 0
finally:
    b.close()

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
