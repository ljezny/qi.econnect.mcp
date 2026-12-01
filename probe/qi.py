#!/usr/bin/env python3
"""Exploration helper around query.exe (EConnect under Wine).

  qi.py show <DSID> [--max N] [--filter F] [--orderby O] [--fields a;b] [--width N] [--all]
      Print records with field numbers translated to names (from slice 906,0).
  qi.py fields <DSID>
      Print the slice's fields: number, name, source class.

Credentials come from QI_USER / QI_PASS; server from QI_SERVER / QI_PORT.
"""
import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KEY_RE = re.compile(r"(^|\.)(ic|u)(_[ab])?$")


def run(dsid, max_rows=20, flt=None, orderby=None, fields=None, params=None):
    env = dict(os.environ, QI_MAX=str(max_rows))
    for name, value in (("QI_FILTER", flt), ("QI_ORDERBY", orderby), ("QI_FIELDS", fields), ("QI_PARAMS", params)):
        if value:
            env[name] = value
        else:
            env.pop(name, None)
    out = subprocess.run([os.path.join(HERE, "q.sh"), dsid], env=env, capture_output=True).stdout
    text = out.decode("utf-8", "replace").replace("\r", "")
    total, rows, cur = None, [], None
    for line in text.split("\n"):
        if line.startswith("records: "):
            total = int(line[9:])
        elif line.startswith("--- row"):
            cur = {}
            rows.append(cur)
        elif cur is not None and " = " in line:
            k, _, v = line.partition(" = ")
            cur[k] = v
        elif cur is not None and line.endswith(" ="):
            cur[line[:-2]] = ""
        elif "failed" in line:
            sys.exit(line)
    return total, rows


def field_names(dsid):
    ic, u = dsid.split(",")
    # 906,0 refuses to open without these two parameters; the values do not seem to restrict it.
    _, rows = run(
        "906,0",
        max_rows=5000,
        flt=f'"11987765,10.ic" = {ic} and "11987765,10.u" = {u}',
        fields="ic;u;634,0;672,0;11987771,10",
        params=f"2132692,9={ic}|2132694,9={u}",
    )
    return {f"{r['ic']},{r['u']}": (r.get("634,0", ""), r.get("11987771,10", ""), r.get("672,0", "")) for r in rows}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show")
    s.add_argument("dsid")
    s.add_argument("--max", type=int, default=3)
    s.add_argument("--filter")
    s.add_argument("--orderby")
    s.add_argument("--fields")
    s.add_argument("--width", type=int, default=100)
    s.add_argument("--all", action="store_true", help="include key columns and formatted-text fields")
    f = sub.add_parser("fields")
    f.add_argument("dsid")
    a = ap.parse_args()

    names = field_names(a.dsid)
    if a.cmd == "fields":
        for key, (name, cls, typ) in names.items():
            print(f"{key:<16}{name:<45}{cls:<35}typ {typ}")
        return
    total, rows = run(a.dsid, a.max, a.filter, a.orderby, a.fields)
    print(f"records: {total}")
    for i, row in enumerate(rows, 1):
        print(f"--- row {i}  key {row.get('ic')},{row.get('u')}")
        for k, v in row.items():
            if not a.all and (KEY_RE.search(k) or "<!DBEx" in v):
                continue
            if v == "" and not a.fields:
                continue
            print(f"  {k:<16}{names.get(k, ('',))[0][:36]:<38}{v[:a.width]}")


if __name__ == "__main__":
    main()
