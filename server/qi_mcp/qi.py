"""QI domain layer on top of the bridge: metadata lookups, data reads and guarded writes.

Everything that talks to EConnect goes through QI.run(), which holds the bridge lock for
the whole operation (EConnect is single-threaded and has one session per process) and
restarts the bridge once if it died during a read-only operation.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field

from . import dfm
from .bridge import Bridge, BridgeDied, QIError

log = logging.getLogger("qi_mcp.qi")

ID_RE = re.compile(r"^\s*(-?\d+)\s*,\s*(-?\d+)\s*$")
KEY_FIELD_RE = re.compile(r"(^|\.)(ic|u)(_[ab])?$")
RICH_RE = re.compile(r"^-?\d+#<!DBEx_Format")

PASSWORD_FIELD = "645,0"  # 909,0 "Heslo": password hashes, never returned or written
MASKED = "<skryto>"

TYPE_BINARY = "6"
TYPE_RICH = "13"


# Largest binary value written through EConnect; verified byte-exact up to this size, flaky above ~150 kB.
MAX_BINARY_WRITE = 100 * 1024


RUN_MACROS = os.environ.get("QI_RUN_MACROS", "1").strip().lower() not in ("0", "no", "false", "ne")


class UsageError(Exception):
    """A problem with the tool arguments, detected before anything was sent to QI."""


def parse_id(value: str, what: str = "ID") -> tuple[int, int]:
    m = ID_RE.match(str(value))
    if not m:
        raise UsageError(f"{what} musí mít tvar \"ic,u\" (např. \"3687,10\"), dostal jsem {value!r}.")
    return int(m.group(1)), int(m.group(2))


def norm_id(value: str, what: str = "ID") -> str:
    ic, u = parse_id(value, what)
    return f"{ic},{u}"


def sql_str(s: str) -> str:
    """Quote a string literal for a QI FILTER expression."""
    return "'" + str(s).replace("'", "''") + "'"


def like(field: str, text: str) -> str:
    return f'"{field}" like {sql_str("%" + text + "%")}'


def key_filter(rec_id: str, prefix: str = "") -> str:
    ic, u = parse_id(rec_id)
    return f'"{prefix}ic" = {ic} and "{prefix}u" = {u}'


def side_filter(rec_id: str, side: str) -> str:
    ic, u = parse_id(rec_id)
    return f'"ic_{side}" = {ic} and "u_{side}" = {u}'


def params_text(params: dict[str, str] | None) -> str | None:
    if not params:
        return None
    return "\r\n".join(f"{k}={v}" for k, v in params.items())


@dataclass
class FieldMeta:
    number: str
    name: str = ""
    type_code: str = ""
    description: str = ""
    source_class: str = ""
    enum_texts: list[str] = field(default_factory=list)
    enum_values: list[str] = field(default_factory=list)

    def enum_map(self) -> dict[str, str] | None:
        if self.enum_values and len(self.enum_values) == len(self.enum_texts):
            return dict(zip(self.enum_values, self.enum_texts))
        return None


class QI:
    def __init__(self, bridge: Bridge):
        self.b = bridge
        self._fields: dict[str, dict[str, FieldMeta]] = {}
        self._type_legend: dict[str, str] | None = None
        self._login: tuple[int, str | None] | None = None  # (generation, "ic,u")
        self._element_types: dict[str, str] | None = None  # Delphi class -> element type "ic,u"

    # ------------------------------------------------------------ execution
    def run(self, fn, retry: bool):
        """Run fn() with the bridge lock held. Read-only operations are retried once
        after a bridge restart; writes are never retried automatically."""
        with self.b.lock:
            try:
                self.b.ensure()
                return fn()
            except BridgeDied as e:
                log.warning("bridge died during the operation: %s", e)
                self.b.close()
                if not retry:
                    raise
                self.b.ensure()
                return fn()

    @contextmanager
    def dataset(self, dsid: str, flt: str | None = None, orderby: str | None = None,
                params: str | None = None, empty: bool = False):
        h = self.b.create(dsid)
        try:
            # EConnect opens data sets with NOMACROS=1, i.e. without the macros bound to the slice
            # (before/after save, open …). Those macros keep QI's logic consistent (e.g. a new form
            # gets its root slice link, profile and tree entry), so they run unless QI_RUN_MACROS=0.
            self.b.set_param(h, "NOMACROS", "0" if RUN_MACROS else "1")
            if params:
                self.b.set_param(h, "PARAMS", params)
            if flt:
                self.b.set_param(h, "FILTER", flt)
            if orderby:
                self.b.set_param(h, "ORDERBY", orderby)
            self.b.ds("OPENEMPTY" if empty else "OPEN", h)
            yield h
        finally:
            try:
                self.b.ds("DESTROY", h)
            except QIError as e:  # do not mask the original error
                log.warning("DSDestroy failed: %s", e)

    def fieldlist(self, h: int) -> list[str]:
        return [f for f in self.b.get_param(h, "FIELDLIST").split("\r\n") if f]

    def query(self, dsid: str, flt: str | None = None, fields: list[str] | None = None,
              start: int = 0, count: int = 1_000_000, orderby: str | None = None,
              params: str | None = None, binary: set[str] = frozenset()):
        """Open, read rows, close. Returns (fieldlist, rows, total)."""
        with self.dataset(dsid, flt, orderby, params) as h:
            fl = self.fieldlist(h)
            rows, total = self.b.rows(h, start, count, fields or fl, binary)
            return fl, rows, total

    # ------------------------------------------------------------ metadata
    def slice_fields(self, dsid: str) -> dict[str, FieldMeta]:
        """Fields of a slice from 906,0 (cached per process)."""
        dsid = norm_id(dsid)
        if dsid in self._fields:
            return self._fields[dsid]
        ic, u = parse_id(dsid)
        # 906,0 needs CubeDimIC / CubeDimU (2132692,9 / 2132694,9) to be present; any value works.
        _, rows, _ = self.query(
            "906,0",
            flt=f'"11987765,10.ic" = {ic} and "11987765,10.u" = {u}',
            fields=["ic", "u", "634,0", "672,0", "2649,0", "11987771,10", "637,0", "26161835,10"],
            params=f"2132692,9={ic}\r\n2132694,9={u}",
        )
        meta = {}
        for r in rows:
            num = f"{r['ic']},{r['u']}"
            meta[num] = FieldMeta(
                number=num, name=r["634,0"], type_code=r["672,0"], description=r["2649,0"],
                source_class=r["11987771,10"],
                enum_texts=[t for t in r["637,0"].split(",")] if r["637,0"] else [],
                enum_values=[t for t in r["26161835,10"].split(",")] if r["26161835,10"] else [],
            )
        self._fields[dsid] = meta
        return meta

    def type_legend(self) -> dict[str, str]:
        """Data-type code -> name, from the enum of field 602,0 ("Datový typ atributu")."""
        if self._type_legend is None:
            _, rows, _ = self.query("906,0", flt='"ic" = 602 and "u" = 0', fields=["637,0", "26161835,10"],
                                    params="2132692,9=901\r\n2132694,9=0")
            legend = {}
            if rows:
                texts, values = rows[0]["637,0"].split(","), rows[0]["26161835,10"].split(",")
                if len(texts) == len(values):
                    legend = dict(zip(values, texts))
            self._type_legend = legend
        return self._type_legend

    def type_name(self, code: str) -> str:
        if not code:
            return ""
        name = self.type_legend().get(code)
        return f"{code} ({name})" if name else code

    def login_account(self) -> str | None:
        """ic,u of the logged-in login account (909,0 row whose 644,0 = QI_USER)."""
        if self._login and self._login[0] == self.b.generation:
            return self._login[1]
        _, rows, _ = self.query("909,0", flt=f'"644,0" = {sql_str(self.b.user)}', fields=["ic", "u", "644,0"])
        acc = next((f"{r['ic']},{r['u']}" for r in rows if r["644,0"].lower() == self.b.user.lower()), None)
        self._login = (self.b.generation, acc)
        return acc

    def single_value_names(self, dsid: str, ids: list[str], name_field: str) -> dict[str, str]:
        """Look up names of several records of a slice in one query."""
        ids = sorted(set(i for i in ids if ID_RE.match(i)))
        out = {}
        for k in range(0, len(ids), 100):
            chunk = ids[k : k + 100]
            flt = " or ".join(f"({key_filter(i)})" for i in chunk)
            _, rows, _ = self.query(dsid, flt=flt, fields=["ic", "u", name_field])
            out.update({f"{r['ic']},{r['u']}": r[name_field] for r in rows})
        return out

    # ------------------------------------------------------------ row formatting
    def label(self, meta: dict[str, FieldMeta], f: str) -> str:
        m = meta.get(f)
        return f"{m.name} [{f}]" if m and m.name else f

    @staticmethod
    def is_secret(meta: dict[str, FieldMeta], f: str) -> bool:
        """Password fields: 645,0 always, plus any slice field whose name starts with "Heslo"."""
        m = meta.get(f)
        return f == PASSWORD_FIELD or bool(m and m.name.strip().lower().startswith("heslo"))

    @staticmethod
    def is_rich(m: FieldMeta | None, v) -> bool:
        if m and (m.type_code == TYPE_RICH or m.name.strip().lower().endswith("(značky)")):
            return True
        return isinstance(v, str) and bool(RICH_RE.match(v))

    def format_row(self, row: dict, meta: dict[str, FieldMeta], include_keys: bool, include_rich: bool,
                   include_empty: bool, decode_enums: bool) -> dict:
        out = {}
        if "ic" in row and "u" in row:
            out["_id"] = f"{row['ic']},{row['u']}"
        for f, v in row.items():
            m = meta.get(f)
            if self.is_secret(meta, f):
                out[self.label(meta, f)] = MASKED
                continue
            if not include_keys and KEY_FIELD_RE.search(f):
                continue
            if not include_rich and self.is_rich(m, v):
                continue
            if len(v) == 0 and not include_empty:
                continue
            if isinstance(v, (bytes, bytearray)):
                out[self.label(meta, f)] = f"<binární data, {len(v)} B – načti nástrojem qi_get_binary_field>"
                continue
            key = self.label(meta, f)
            out[key] = v
            if decode_enums and m and v != "":
                em = m.enum_map()
                if em and v in em:
                    out[key + " (význam)"] = em[v]
        return out

    def binary_fields(self, meta: dict[str, FieldMeta], fl: list[str]) -> set[str]:
        return {f for f in fl if (m := meta.get(f)) and m.type_code == TYPE_BINARY}

    # ------------------------------------------------------------ generic reads
    def read(self, dsid: str, flt=None, orderby=None, params=None, fields=None, limit=50, offset=0,
             include_keys=False, include_rich=False, include_empty=False, decode_enums=True,
             char_budget=150_000):
        dsid = norm_id(dsid, "slice_id")
        meta = self.slice_fields(dsid)
        with self.dataset(dsid, flt, orderby, params) as h:
            fl = self.fieldlist(h)
            if fields:
                unknown = [f for f in fields if f not in fl]
                if unknown:
                    raise UsageError(f"Tyto údaje datový řez {dsid} nemá: {', '.join(unknown)}. "
                                     f"Seznam údajů vrací qi_describe_slice.")
                want = [f for f in ("ic", "u") if f in fl and f not in fields] + list(fields)
                include_empty = True
            else:
                want = fl
            binary = self.binary_fields(meta, want)
            # Binary values are only reported by size here; fetch them as bytes so the
            # size is right (the text variant of the getter mangles binary data).
            raw, total = self.b.rows(h, offset, limit, want, binary)
        rows, used, stopped = [], 0, None
        for r in raw:
            fr = self.format_row(r, meta, include_keys, include_rich, include_empty, decode_enums)
            size = len(str(fr))
            if rows and used + size > char_budget:
                stopped = len(rows)
                break
            rows.append(fr)
            used += size
        returned = len(rows)
        res = {
            "slice_id": dsid,
            "total_records": total,
            "offset": offset,
            "returned_records": returned,
            "records": rows,
        }
        if offset + returned < total:
            res["next_offset"] = offset + returned
        notes = []
        if stopped is not None:
            notes.append(f"Vráceno jen {returned} z {len(raw)} požadovaných záznamů, aby výsledek nepřesáhl "
                         f"~{char_budget} znaků. Hodnoty NEJSOU zkracovány. Pokračuj s offset={offset + returned} "
                         f"nebo zúž výběr parametrem fields.")
        elif offset + returned < total:
            notes.append(f"Další záznamy: offset={offset + returned} (celkem {total}).")
        if not include_empty:
            notes.append("Prázdné hodnoty jsou vynechány (include_empty=true je zobrazí).")
        if not include_keys:
            notes.append("Klíčové sloupce ic/u/ic_a/... jsou vynechány kromě _id (include_keys=true je zobrazí).")
        if not include_rich:
            notes.append("Formátované texty (Značky, <!DBEx_Format) jsou vynechány (include_rich_text=true je zobrazí).")
        res["notes"] = notes
        return res

    def get_record(self, dsid: str, rec_id: str, params=None, include_keys=True, include_rich=False,
                   include_empty=False, decode_enums=True):
        dsid, rec_id = norm_id(dsid, "slice_id"), norm_id(rec_id, "record_id")
        meta = self.slice_fields(dsid)
        with self.dataset(dsid, key_filter(rec_id), None, params) as h:
            fl = self.fieldlist(h)
            if not self.b.goto(h, rec_id):
                return None
            # The key filter leaves exactly this record in the slice.
            raw, _ = self.b.rows(h, 0, 1, fl, self.binary_fields(meta, fl))
        if not raw:
            return None
        return self.format_row(raw[0], meta, include_keys, include_rich, include_empty, decode_enums)

    def get_binary(self, dsid: str, rec_id: str, fld: str, params=None) -> bytes | None:
        dsid, rec_id = norm_id(dsid, "slice_id"), norm_id(rec_id, "record_id")
        if self.is_secret(self.slice_fields(dsid), fld):
            raise UsageError(f"Údaj {fld} je heslo a z bezpečnostních důvodů se nevrací.")
        with self.dataset(dsid, key_filter(rec_id), None, params) as h:
            if not self.b.goto(h, rec_id):
                return None
            return self.b.get_bytes(h, fld)

    def eval_expr(self, dsid: str, expr: str, rec_id: str | None = None, params=None) -> str:
        dsid = norm_id(dsid, "slice_id")
        if PASSWORD_FIELD in expr:
            raise UsageError(f"Výraz nesmí odkazovat na údaj {PASSWORD_FIELD} (heslo).")
        flt = key_filter(rec_id) if rec_id else None
        with self.dataset(dsid, flt, None, params) as h:
            if rec_id and not self.b.goto(h, norm_id(rec_id)):
                raise UsageError(f"Záznam {rec_id} v datovém řezu {dsid} neexistuje.")
            return self.b.eval(h, expr)

    # ------------------------------------------------------------ writes
    def write(self, dsid: str, mode: str, rec_id: str | None = None, values: dict[str, str] | None = None,
              binary_values: dict[str, bytes] | None = None, params=None,
              expected: dict[str, str] | None = None, expected_binary: dict[str, bytes] | None = None,
              verify: bool = True):
        """One closed unit of work: StartTran, change one record, Post, Commit.
        On any error: DSCancel + RollbackTran, then the ORIGINAL error is re-raised as
        WriteFailed (carrying the verbatim QIError and the cleanup outcome)."""
        dsid = norm_id(dsid, "slice_id")
        values, binary_values = values or {}, binary_values or {}
        for f in list(values) + list(binary_values):
            if f == PASSWORD_FIELD:
                raise UsageError(f"Zápis do údaje {PASSWORD_FIELD} (heslo) není povolen.")
        for f, v in binary_values.items():
            if len(v) > MAX_BINARY_WRITE:
                raise UsageError(
                    f"Binární hodnota údaje {f} má {len(v)} B. Zápis binárních dat přes EConnect je ověřený "
                    f"jen do {MAX_BINARY_WRITE} B; u větších hodnot se choval nespolehlivě, proto ho server "
                    "odmítá. Nic nebylo zapsáno. Větší hodnotu ulož makrem (SetDBAtrBinValue).")
        if mode in ("update", "delete"):
            rec_id = norm_id(rec_id, "record_id")
        steps: list[str] = []
        with self.dataset(dsid, key_filter(rec_id) if rec_id else None, None, params, empty=(mode == "insert")) as h:
            fl = self.fieldlist(h)
            unknown = [f for f in list(values) + list(binary_values) if f not in fl]
            if unknown:
                raise UsageError(f"Tyto údaje datový řez {dsid} nemá: {', '.join(unknown)}.")
            if mode != "insert":
                if not self.b.goto(h, rec_id):
                    raise UsageError(f"Záznam {rec_id} v datovém řezu {dsid} neexistuje.")
                # Optimistic guard: compare current values before changing anything.
                for f, exp in (expected or {}).items():
                    cur = self.b.get(h, f)
                    if cur != exp:
                        raise UsageError(f"Aktuální hodnota údaje {f} se liší od expected_values – nic nebylo "
                                         f"zapsáno. Aktuální hodnota: {cur!r}")
                for f, exp in (expected_binary or {}).items():
                    cur = self.b.get_bytes(h, f)
                    if cur != exp:
                        raise UsageError(f"Aktuální binární hodnota údaje {f} se liší od očekávané "
                                         f"(sha256 {hashlib.sha256(cur).hexdigest()}) – nic nebylo zapsáno.")
            in_tran = False
            try:
                if RUN_MACROS:
                    # The slice's own macros manage the transaction (QI starts it on insert in a
                    # before-save macro and commits it in an after-save macro); a transaction opened
                    # here would make them fail with "Transaction is already started".
                    steps.append("transakci řídí makra datového řezu (NOMACROS=0)")
                else:
                    self.b.call("STARTTRAN")
                    in_tran = True
                    steps.append("StartTran")
                if mode == "insert":
                    self.b.ds("APPEND", h)
                    steps.append("DSAppend")
                elif mode == "update":
                    self.b.ds("EDIT", h)
                    steps.append("DSEdit")
                if mode in ("insert", "update"):
                    for f, v in values.items():
                        self.b.set(h, f, v)
                        steps.append(f"DSSetFieldANSIValue({f})")
                    for f, v in binary_values.items():
                        self.b.set_bytes(h, f, v)
                        steps.append(f"DSSetFieldANSIValue({f}, binárně {len(v)} B)")
                    self.b.ds("POST", h)
                    steps.append("DSPost")
                    new_id = f"{self.b.get(h, 'ic')},{self.b.get(h, 'u')}" if "ic" in fl else rec_id
                    if binary_values:
                        # Binary data must be proven intact BEFORE the commit: read it back from the
                        # server through a second data set, still inside the transaction.
                        bad = []
                        with self.dataset(dsid, key_filter(new_id), None, params) as h2:
                            found = self.b.goto(h2, new_id)
                            for f, v in binary_values.items():
                                got = self.b.get_bytes(h2, f) if found else None
                                if got != v:
                                    bad.append(f"{f} (zapsáno {len(v)} B, přečteno "
                                               f"{'záznam nenalezen' if got is None else str(len(got)) + ' B'})")
                        steps.append("kontrolní čtení binárních údajů před CommitTran")
                        if bad:
                            if in_tran:
                                self.b.call("ROLLBACK")
                                in_tran = False
                            else:
                                try:
                                    self.b.call("ROLLBACK")
                                except QIError:
                                    raise UsageError(
                                        "POZOR: binární data po uložení neodpovídají zapsaným a makra datového řezu "
                                        "už změnu potvrdila – záznam je uložen poškozený, obnov ho. Údaje: " + "; ".join(bad))
                            raise UsageError(
                                "Binární data po uložení neodpovídají zapsaným – transakce byla vrácena "
                                "(RollbackTran), nic nebylo uloženo. Údaje: " + "; ".join(bad))
                else:
                    self.b.ds("DELETE", h)
                    steps.append("DSDelete")
                    new_id = rec_id
                if in_tran:
                    self.b.call("COMMIT")
                    in_tran = False
                    steps.append("CommitTran")
                else:
                    # Close a transaction a macro may have left open; none open is the normal case.
                    try:
                        self.b.call("COMMIT")
                        steps.append("CommitTran (transakce otevřená makrem)")
                    except QIError:
                        pass
            except QIError as err:
                # The error is already captured (verbatim) in err; now undo everything.
                cleanup = []
                try:
                    self.b.ds("CANCEL", h)
                    cleanup.append("DSCancel: OK")
                except QIError as e2:
                    cleanup.append(f"DSCancel selhal: [{e2.code}] {e2.text}")
                try:
                    self.b.call("ROLLBACK")
                    cleanup.append("RollbackTran: OK")
                except QIError as e2:
                    if in_tran:
                        cleanup.append(f"RollbackTran selhal: [{e2.code}] {e2.text}")
                    else:
                        cleanup.append("RollbackTran: žádná otevřená transakce")
                raise WriteFailed(err, steps, cleanup)
            result = {"record_id": new_id, "steps": steps}
            if verify and mode != "delete" and new_id:
                # Read back what the server stored.
                try:
                    self.b.ds("REFRESH", h)
                    if self.b.goto(h, new_id):
                        rb = {f: self.b.get(h, f) for f in values}
                        diff = {f: rb[f] for f in values if rb[f] != values[f]}
                        bdiff = [f for f, v in binary_values.items() if self.b.get_bytes(h, f) != v]
                        result["readback"] = "shodné se zapsanými hodnotami" if not diff and not bdiff else {
                            "rozdílné_hodnoty_po_uložení": diff, "rozdílná_binární_pole": bdiff}
                    else:
                        result["readback"] = "záznam po DSRefresh není v otevřeném řezu (filtr/parametry) – ověř čtením"
                except QIError as e:
                    result["readback"] = f"ověření selhalo: [{e.code}] {e.text}"
            return result

    # ------------------------------------------------------------ layouts
    def element_types(self) -> dict[str, str]:
        """Delphi class name -> construction element type id (slice 14649,10, field 36512,10)."""
        if self._element_types is None:
            _, rows, _ = self.query(ELEMENT_TYPES_SLICE, fields=["ic", "u", "36512,10"])
            self._element_types = {r["36512,10"]: f"{r['ic']},{r['u']}" for r in rows if r.get("36512,10")}
        return self._element_types

    def layout_elements(self, layout_id: str) -> tuple[list[dict], dict[str, str]]:
        """Construction elements of a layout: (rows with _id/type/class, element id -> parent element id)."""
        layout_id = norm_id(layout_id, "layout_id")
        names = {v: k for k, v in self.element_types().items()}
        _, rows, _ = self.query(ELEMENTS_SLICE, flt=side_filter(layout_id, "a"))
        out, embeds = [], {}
        for r in rows:
            eid, typ = f"{r['ic']},{r['u']}", f"{r['ic_b']},{r['u_b']}"
            item = {"_id": eid, "type": typ, "class": names.get(typ, ""), "dfm_name": f"eiv_{r['ic']}_{r['u']}"}
            if r.get(f"{EMBED}.ic_a"):
                parent = f"{r[EMBED + '.ic_a']},{r[EMBED + '.u_a']}"
                embeds[eid] = parent
                item["parent"] = parent
                item["order"] = r.get(EMBED_ORDER, "")
            out.append(item)
        return out, embeds

    def element_exists(self, element_id: str) -> bool:
        _, rows, _ = self.query(ELEMENTS_SLICE, flt=key_filter(element_id), fields=["ic"])
        return bool(rows)

    def add_form_element(self, layout_id: str, component_class: str, parent_element_id: str | None,
                         order: int) -> dict:
        """Create a construction element (and its embedding under the parent element)."""
        layout_id = norm_id(layout_id, "layout_id")
        types = self.element_types()
        typ = types.get(component_class)
        if not typ:
            raise UsageError(f"Pro třídu {component_class!r} neexistuje typ konstrukčního prvku (14649,10, údaj "
                             f"36512,10). Známé třídy: {', '.join(sorted(t for t in types if t))}.")
        if not needs_element(component_class) and component_class != "TFDyna":
            raise UsageError(f"Komponenty {component_class} (datové a tiskové) konstrukční prvek nemají.")
        if self.get_layout(layout_id) is None:
            raise UsageError(f"Vzhled {layout_id} v 915,0 neexistuje.")
        elements, _ = self.layout_elements(layout_id)
        is_root = component_class == "TFDyna"
        if is_root:
            existing = [e for e in elements if e["class"] == "TFDyna"]
            if existing:
                raise UsageError(f"Vzhled {layout_id} už kořenový prvek má: {existing[0]['_id']}.")
        else:
            if not parent_element_id:
                raise UsageError("parent_element_id je povinné: id prvku nadřazené komponenty (u komponenty přímo "
                                 "na formuláři je to kořenový prvek = RootElementID).")
            parent_element_id = norm_id(parent_element_id, "parent_element_id")
            if parent_element_id not in {e["_id"] for e in elements}:
                raise UsageError(f"Prvek {parent_element_id} není konstrukční prvek vzhledu {layout_id}.")
        lic, lu = layout_id.split(",")
        tic, tu = typ.split(",")
        res = self.write(ELEMENTS_SLICE, "insert", None, {"ic_a": lic, "u_a": lu, "ic_b": tic, "u_b": tu})
        eid = res["record_id"]
        steps = list(res["steps"])
        if not is_root:
            pic, pu = parent_element_id.split(",")
            r2 = self.write(ELEMENTS_SLICE, "update", eid,
                            {EMBED + ".ic_a": pic, EMBED + ".u_a": pu, EMBED_ORDER: str(order)})
            steps += r2["steps"]
        ic, u = eid.split(",")
        return {"element_id": eid, "component_class": component_class, "type": typ,
                "dfm_name": None if is_root else f"eiv_{ic}_{u}",
                "parent_element_id": None if is_root else parent_element_id, "steps": steps}

    def get_layout(self, layout_id: str):
        layout_id = norm_id(layout_id, "layout_id")
        with self.dataset("915,0", key_filter(layout_id)) as h:
            if not self.b.goto(h, layout_id):
                return None
            name, typ = self.b.get(h, "684,0"), self.b.get(h, "683,0")
            data = self.b.get_bytes(h, "685,0")
        return name, typ, data


# ------------------------------------------------------------ form construction elements
# Every visual component of a form layout (class 126,0) is backed by a "construction element"
# record (class 189233,10 = relation layout 126,0 -> element type 34478,10, slice 194882,10).
# The form itself is the root element (type TFDyna); its id is the DFM property RootElementID.
# A component is named eiv_<ic>_<u> after its element, and each element is embedded under the
# element of its parent component (relation 189234,10, joined in 194882,10 as 194893,10;
# order in 210332,10). Data components (TAppDataSet, TDataSource, TDSMemVars) and print
# (QuickReport) components have no elements. Verified on all form layouts of the dev server.
ELEMENTS_SLICE = "194882,10"
ELEMENT_TYPES_SLICE = "14649,10"
EMBED = "194893,10"          # joined embedding relation 189234,10 in ELEMENTS_SLICE
EMBED_ORDER = "210332,10"
NO_ELEMENT_CLASSES = {"TAppDataSet", "TDataSource", "TDSMemVars"}
EIV_RE = re.compile(r"eiv_(\d+)_(\d+)")


def needs_element(cls: str, known_types=None) -> bool:
    """Visual form components need an element; helper objects of other components (chart series,
    tools …) are not element types at all, so only classes listed in 14649,10 count."""
    if cls in NO_ELEMENT_CLASSES or cls.startswith(("TQR", "TExQR", "TQuickRep")):
        return False
    return known_types is None or cls in known_types


def element_problems(root, elements: list[dict], embeds: dict[str, str], known_types=None,
                     exists_elsewhere=None) -> list[str]:
    """Check a parsed TFDyna layout against its construction elements.
    elements: rows of ELEMENTS_SLICE for the layout (with keys); embeds: element id -> parent id."""
    probs = []
    by_id = {e["_id"]: e for e in elements}
    root_id = next((v.value for n, v in root.props if n == "RootElementID"), None)
    if not root_id:
        probs.append("chybí vlastnost RootElementID (id kořenového konstrukčního prvku typu TFDyna)")
    elif root_id not in by_id and not (exists_elsewhere and exists_elsewhere(root_id)):
        probs.append(f"RootElementID = '{root_id}' není konstrukční prvek tohoto vzhledu")

    def walk(obj, parent_eid):
        for ch in obj.children:
            eid = parent_eid
            if needs_element(ch.cls, known_types):
                m = EIV_RE.fullmatch(ch.name)
                if not m:
                    probs.append(f"prvek {ch.name}: {ch.cls} nemá jméno eiv_<ic>_<u> podle svého konstrukčního prvku")
                else:
                    eid = f"{m.group(1)},{m.group(2)}"
                    if eid not in by_id:
                        # Derived variants reuse the elements of their base layout.
                        if not (exists_elsewhere and exists_elsewhere(eid)):
                            probs.append(f"prvek {ch.name}: konstrukční prvek {eid} u tohoto vzhledu neexistuje")
                    elif parent_eid and embeds.get(eid) != parent_eid:
                        probs.append(f"prvek {ch.name}: konstrukční prvek {eid} není včleněn pod {parent_eid} "
                                     f"(je pod {embeds.get(eid) or 'ničím'})")
            walk(ch, eid)

    # Embedding is checked only for elements of this layout (base-layout elements are not loaded).
    walk(root, root_id if root_id in by_id else None)
    return probs


class WriteFailed(Exception):
    def __init__(self, err: QIError, steps: list[str], cleanup: list[str]):
        self.err, self.steps, self.cleanup = err, steps, cleanup
        super().__init__(str(err))


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dfm_from_binary(data: bytes) -> str:
    return dfm.binary_to_text(data)


def dfm_to_binary(text: str) -> bytes:
    return dfm.text_to_binary(text)
