#!/usr/bin/env python3
"""End-to-end test through the real MCP stdio protocol (initialize -> tools/list -> tools/call).

Spawns `<venv python> run_server.py` exactly as Claude Desktop would and talks raw JSON-RPC.
Needs QI_SERVER / QI_PORT / QI_USER / QI_PASS in the environment.

The only write attempted is saving layout 6565398,10 (a foreign record), which the server
must refuse with MessageID 12825,0; afterwards the layout is compared byte-for-byte with
the backup.
"""
import base64
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = os.path.join(ROOT, ".venv", "bin", "python")
BACKUP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backup", "915_6565398_10.original.bin")

failures = []


def check(cond, what):
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    if not cond:
        failures.append(what)


class Client:
    def __init__(self):
        # QI_E2E_EXE: test a frozen build (PyInstaller) instead of the source tree.
        cmd = [os.environ["QI_E2E_EXE"]] if os.environ.get("QI_E2E_EXE") else [PY, os.path.join(ROOT, "run_server.py")]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=open(os.path.join(HERE, "server-stderr.log"), "wb"))
        self.n = 0

    def send(self, msg):
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()

    def request(self, method, params=None):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("server closed stdout")
            msg = json.loads(line)
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(f"JSON-RPC error: {msg['error']}")
                return msg["result"]

    def tool(self, name, **args):
        t = time.time()
        r = self.request("tools/call", {"name": name, "arguments": args})
        texts = [c["text"] for c in r["content"] if c["type"] == "text"]
        print(f"  -> {name}({json.dumps(args, ensure_ascii=False)[:120]}) {time.time() - t:.1f}s"
              f" isError={r.get('isError', False)}", flush=True)
        return r.get("isError", False), texts

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=20)


def main():
    c = Client()
    init = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "e2e-test", "version": "1"}})
    print("server:", init["serverInfo"], "protocol:", init["protocolVersion"])
    check("virtuální vývojář" in init.get("instructions", ""), "initialize returns Czech instructions")
    c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    tools = c.request("tools/list")["tools"]
    names = {t["name"]: t for t in tools}
    print("tools:", len(tools), sorted(names))
    check(names["qi_read_data"]["annotations"]["readOnlyHint"] is True, "qi_read_data is readOnlyHint")
    check(names["qi_delete_record"]["annotations"]["destructiveHint"] is True, "qi_delete_record is destructiveHint")

    e, t = c.tool("qi_session_info")
    info = json.loads(t[0])
    print("  ", info)
    check(not e and info["econnect_version"] == "117.29", "session info, EConnect 117.29")
    check(re.fullmatch(r"\d+,\d+", info["login_account_id_909"] or "") is not None, "login account of the user resolved from 909,0")

    e, t = c.tool("qi_search_slices", text="Osoby", limit=500)
    ids = [s["slice_id"] for s in json.loads(t[0])["slices"]]
    check(not e and "3687,10" in ids, "slice search 'Osoby' includes 3687,10")

    e, t = c.tool("qi_read_data", slice_id="3687,10", limit=2)
    d = json.loads(t[0])
    print("   first record:", json.dumps(d["records"][0], ensure_ascii=False)[:300])
    check(not e and d["total_records"] == 136, f"read 3687,10 -> total_records {d.get('total_records')} == 136")
    check(d.get("next_offset") == 2, "paging: next_offset reported")

    e, t = c.tool("qi_get_record", slice_id="3687,10", record_id="1100,0", include_empty=True)
    rec = json.loads(t[0])["record"]
    print("   3687,10 secret fields:", {k: v for k, v in rec.items() if "Heslo" in k})
    check(not e and all(v == "<skryto>" for k, v in rec.items() if k.startswith("Heslo")), "password fields in 3687,10 masked")

    e, t = c.tool("qi_describe_slice", slice_id="12616,10")
    d = json.loads(t[0])
    fields = {f["field"]: f for f in d["fields"]}
    print(f"   12616,10: {len(fields)} fields, 34173,10 = {fields.get('34173,10')}, params={d['parameters']}, forms={len(d['used_by_forms'])}")
    check(not e and 190 <= len(fields) <= 210, f"describe slice 12616,10 -> {len(fields)} fields (~198)")
    check(fields.get("34173,10", {}).get("name") == "Obchodní partner", "field 34173,10 is 'Obchodní partner'")

    e, t = c.tool("qi_describe_slice", slice_id="906,0")
    d = json.loads(t[0])
    print("   906,0 parameters:", d["parameters"])
    check(any(p["param"] == "2132692,9" and p["name"] == "CubeDimIC" for p in d["parameters"]), "906,0 parameter CubeDimIC listed")

    e, t = c.tool("qi_describe_class", class_id="101,0")
    d = json.loads(t[0])
    print("   class:", json.dumps(d["class"], ensure_ascii=False)[:200], "| attrs:", len(d["attributes"]),
          "| relations:", len(d["relations"]), "| slices:", d["slices_using_class"]["total"])
    check(not e and d["class"].get("Název třídy [611,0]", d["class"].get("611,0")) == "Definice interních tříd",
          "class 101,0 is 'Definice interních tříd'")

    e, t = c.tool("qi_search_classes", text="Osoby", limit=5)
    check(not e and json.loads(t[0])["total"] > 0, "class search works")

    e, t = c.tool("qi_describe_slice", slice_id="3687,10")
    forms = json.loads(t[0])["used_by_forms"]
    print("   forms using 3687,10:", forms)
    check(any(f["form_id"] == "5960,10" and f["name"] == "Osoby" for f in forms), "forms using 3687,10 include Osoby (5960,10)")

    e, t = c.tool("qi_describe_form", form_id="5960,10")
    d = json.loads(t[0])
    print("   layouts:", d["layouts"], "| slices:", len(d["slices"]))
    check(any(l["layout_id"] == "6565398,10" for l in d["layouts"]), "form 5960,10 lists layout 6565398,10")

    e, t = c.tool("qi_search_forms", text="Osoby", limit=5)
    check(not e and json.loads(t[0])["total"] > 0, "form search works")

    e, t = c.tool("qi_get_layout", layout_id="6565398,10")
    meta, text = json.loads(t[0]), t[1]
    print("   layout meta:", meta, "| DFM head:", text.splitlines()[:6])
    check(not e and text.startswith("object F5960_10: TFDyna"), "layout DFM starts with 'object F5960_10: TFDyna'")
    check("  Caption = 'Osoby'" in text.splitlines()[:40], "layout has Caption = 'Osoby'")
    original_sha = meta["sha256"]

    e, t = c.tool("qi_get_macro", macro_id="8453,0")
    print("   macro source head:", t[1][:60].replace("\r\n", "|"))
    check(not e and t[1].startswith("procedure(F: TForm);"), "macro 8453,0 source starts with 'procedure(F: TForm);'")

    e, t = c.tool("qi_search_macros", text="TExcelWorkBook", limit=3)
    d = json.loads(t[0])
    print("   macro search total:", d["total"], "first:", json.dumps(d["macros"][:1], ensure_ascii=False)[:250])
    check(not e and d["total"] > 0, "macro source search works")

    e, t = c.tool("qi_search_macro_reference", text="TExcelWorkBook.Close")
    d = json.loads(t[0])
    print("   reference:", json.dumps(d["entries"][:2], ensure_ascii=False)[:250])
    check(not e and any(x["name"] == "TExcelWorkBook.Close procedure" for x in d["entries"]), "macro reference search")

    e, t = c.tool("qi_read_data", slice_id="909,0", filter="\"644,0\" = '%s'" % os.environ["QI_USER"], fields=["644,0", "645,0"])
    print("   909,0:", t[0][:300])
    check(not e and "<skryto>" in t[0] and "=" not in json.loads(t[0])["records"][0].get("Heslo [645,0]", "<skryto>").replace("<skryto>", ""),
          "password field 645,0 masked")

    e, t = c.tool("qi_eval_expr", slice_id="904,0", expression="1+1")
    check(not e and json.loads(t[0])["result"] == "2", "eval 1+1 = 2")

    # Error path: server errors arrive complete.
    e, t = c.tool("qi_read_data", slice_id="902,0", filter="ic = 1")
    print("   bad filter error:\n" + t[0])
    check(e and "Unknown identifier" in t[0] and "Detail message" in t[0], "bad filter -> verbatim SQLParse error")

    # Saving the identical bytes changes nothing, so the server accepts it even for a foreign
    # record (with the old byte-corrupting write this used to be refused as a modification).
    e, t = c.tool("qi_save_layout", layout_id="6565398,10", dfm_text=text, expected_sha256=original_sha)
    print("   save unchanged layout ->\n" + t[0])
    check(not e and json.loads(t[0]).get("sha256") == original_sha
          and "kontrolní čtení binárních údajů před CommitTran" in json.loads(t[0]).get("steps", []),
          "unchanged layout save is a verified no-op (read back before commit)")
    changed = text.replace("  Caption = 'Osoby'", "  Caption = 'Osoby MCP test'", 1)
    e, t2 = c.tool("qi_save_layout", layout_id="6565398,10", dfm_text=changed)
    print("   save changed-caption layout ->\n" + t2[0])
    check(e and "12825,0" in t2[0], "changed-caption layout save refused with 12825,0")

    e, t = c.tool("qi_get_binary_field", slice_id="915,0", record_id="6565398,10", field="685,0")
    data = base64.b64decode(json.loads(t[0])["base64"])
    check(data == open(BACKUP, "rb").read(), f"layout 6565398,10 byte-identical to backup ({len(data)} B)")

    # Kill the Wine worker: the next call must transparently restart and log in again.
    subprocess.run(["pkill", "-f", "qi-bridge.exe"])
    time.sleep(1)
    e, t = c.tool("qi_read_data", slice_id="3687,10", limit=1)
    check(not e and json.loads(t[0])["total_records"] == 136, "after killing the bridge, the next read restarts it and succeeds")

    c.close()
    print()
    print("ALL PASSED" if not failures else f"{len(failures)} FAILED: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
