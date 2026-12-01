"""Repair the seven 'Drůbež' form layouts through the QI MCP server.

For each layout: make sure it has construction elements (root = form 36603,10, grid = 36647,10,
grid embedded under root), then write RootElementID and the eiv_<ic>_<u> grid name into the DFM.
Every step goes through MCP tools; each write is its own transaction. Stops at the first error.
"""
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server", "tests"))
os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
from mcp_e2e import Client  # noqa: E402

LAYOUTS = ["3112949", "3112934", "3112948", "3112950", "3112951", "3112952", "3112953"]
U = "11241"
FORM_TYPE, GRID_TYPE = ("36603", "10"), ("36647", "10")

c = Client()
c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "fix", "version": "0"}})
c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})


def tool(name, **args):
    err, texts = c.tool(name, **args)
    if err:
        print(texts[0])
        sys.exit(f"STOP: {name} failed")
    return texts


def elements(layout):
    t = tool("qi_read_data", slice_id="194882,10", filter=f'"ic_a" = {layout} and "u_a" = {U}', include_keys=True)
    return json.loads(t[0])["records"]


for L in LAYOUTS:
    lid = f"{L},{U}"
    print(f"\n##### layout {lid}")
    els = elements(L)
    root = next((r for r in els if (r["ic_b"], r["u_b"]) == FORM_TYPE), None)
    grid = next((r for r in els if (r["ic_b"], r["u_b"]) == GRID_TYPE), None)
    if not root:
        rid = json.loads(tool("qi_insert_record", slice_id="194882,10",
                              values={"ic_a": L, "u_a": U, "ic_b": FORM_TYPE[0], "u_b": FORM_TYPE[1]})[0])["record_id"]
        print("root created", rid)
    else:
        rid = root["_id"]
        print("root exists", rid)
    if not grid:
        gid = json.loads(tool("qi_insert_record", slice_id="194882,10",
                              values={"ic_a": L, "u_a": U, "ic_b": GRID_TYPE[0], "u_b": GRID_TYPE[1]})[0])["record_id"]
        print("grid created", gid)
        grid = {}
    else:
        gid = grid["_id"]
        print("grid exists", gid)
    r_ic, r_u = rid.split(",")
    if grid.get("194893,10.ic_a") != r_ic:
        tool("qi_update_record", slice_id="194882,10", record_id=gid,
             values={"194893,10.ic_a": r_ic, "194893,10.u_a": r_u, "210332,10": "0"})
        print("grid embedded under root")
    els = elements(L)
    g = next(r for r in els if r["_id"] == gid)
    assert g.get("194893,10.ic_a") == r_ic and g.get("194893,10.ic_b") == gid.split(",")[0], g

    # DFM: RootElementID + grid name
    t = tool("qi_get_layout", layout_id=lid)
    meta = json.loads(t[0])
    text = t[1] if len(t) > 1 else t[0][t[0].index("object "):]
    g_ic, g_u = gid.split(",")
    new = text
    if "RootElementID" not in new:
        new, n = re.subn(r"^(  OldCreateOrder = \w+\n)", rf"\1  RootElementID = '{rid}'\n", new, count=1, flags=re.M)
        assert n == 1, "OldCreateOrder line not found"
    old_name = re.search(r"^  object (\w+): TExDBGrid$", new, re.M).group(1)
    eiv = f"eiv_{g_ic}_{g_u}"
    if old_name != eiv:
        new = re.sub(rf"^  object {old_name}: TExDBGrid$", f"  object {eiv}: TExDBGrid", new, count=1, flags=re.M)
    if new == text:
        print("DFM already correct")
        continue
    r = json.loads(tool("qi_save_layout", layout_id=lid, dfm_text=new, expected_sha256=meta["sha256"])[0])
    print("layout saved:", r.get("result"), r.get("readback"), r.get("size_bytes"))

c.close()
print("\nDONE")
