"""Form construction elements through MCP, on the poultry forms of the dev database (read-only except a
no-op save; every refused call is checked to write nothing)."""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from mcp_e2e import Client
c = Client()
c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "chk", "version": "0"}})
c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
failed = []
def ok(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond: failed.append(label)
e, t = c.tool("qi_describe_form", form_id="3112937,11241")
d = json.loads(t[0]); lay = d["layouts"]
print(json.dumps(lay, ensure_ascii=False)[:600])
ok(len(lay) == 1 and {x["class"] for x in lay[0]["elements"]} == {"TFDyna", "TExDBGrid"}, "describe_form shows Slepice layout with root + grid elements")
e, t = c.tool("qi_describe_form", form_id="3112936,11241")
ok(len(json.loads(t[0])["layouts"]) == 1, "Hejna layout listed")
e, t = c.tool("qi_get_layout", layout_id="3112949,11241")
meta, text = json.loads(t[0]), t[1]
ok("RootElementID = '3113088,11241'" in text and "object eiv_3113089_11241: TExDBGrid" in text, "Slepice DFM has RootElementID and eiv grid name")
e, t = c.tool("qi_save_layout", layout_id="3112949,11241", dfm_text=text, expected_sha256=meta["sha256"])
ok(not e, "unchanged Slepice layout passes the element check (no-op save)")
bad = text.replace("  RootElementID = '3113088,11241'\n", "").replace("eiv_3113089_11241", "Grid1")
e, t = c.tool("qi_save_layout", layout_id="3112949,11241", dfm_text=bad)
print(t[0][:700])
ok(e and "NEBYL uložen" in t[0] and "RootElementID" in t[0] and "Grid1" in t[0], "broken DFM refused before writing")
e, t = c.tool("qi_get_layout", layout_id="3112949,11241")
ok(json.loads(t[0])["sha256"] == meta["sha256"], "layout unchanged after refused save")
e, t = c.tool("qi_add_form_element", layout_id="3112949,11241", component_class="TExLabel")
ok(e and "parent_element_id je povinné" in t[0], "add element without parent refused (nothing written)")
e, t = c.tool("qi_add_form_element", layout_id="3112949,11241", component_class="TFDyna")
ok(e and "už kořenový prvek má" in t[0], "second root refused")
e, t = c.tool("qi_add_form_element", layout_id="3112949,11241", component_class="TNeexistuje", parent_element_id="3113088,11241")
ok(e and "neexistuje typ" in t[0], "unknown class refused")
e, t = c.tool("qi_describe_form", form_id="5960,10")
ok(not e and len(json.loads(t[0])["layouts"]) >= 2, "foreign form Osoby still described")
c.close()
print("\nALL PASSED" if not failed else f"\n{len(failed)} FAILED")
sys.exit(1 if failed else 0)
