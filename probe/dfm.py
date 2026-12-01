#!/usr/bin/env python3
"""Lossless converter between Delphi binary DFM (TPF0) and DFM text.

  dfm.py totext <in.bin> [out.txt]
  dfm.py tobin  <in.txt> <out.bin>
  dfm.py roundtrip <dir>      # convert every *.bin to text and back, compare bytes

The text is ordinary Delphi DFM text (object/end, Prop = value) written as UTF-8.
Where the binary uses an encoding the Delphi writer would not choose by default,
the value carries a "!x" hint so that converting back is byte-exact:
  !s !l !u !w   string stored as short / long / UTF-8 / wide string
  !a            ANSI (cp1250) string; #N inside it is a raw byte
  !i8 !i16 !i32 !i64   integer stored wider than necessary
  !ext:<hex>    80-bit float that is not exactly a double
"""
import math
import os
import re
import struct
import sys

VA_NULL, VA_LIST, VA_INT8, VA_INT16, VA_INT32, VA_EXTENDED, VA_STRING, VA_IDENT = range(8)
VA_FALSE, VA_TRUE, VA_BINARY, VA_SET, VA_LSTRING, VA_NIL, VA_COLLECTION, VA_SINGLE = range(8, 16)
VA_CURRENCY, VA_DATE, VA_WSTRING, VA_INT64, VA_UTF8STRING, VA_DOUBLE = range(16, 22)

FF_INHERITED, FF_CHILDPOS, FF_INLINE = 1, 2, 4
ANSI = "cp1250"


class DfmError(Exception):
    pass


# ---------------------------------------------------------------- values (in-memory model)
class Obj:
    def __init__(self, flags, pos, cls, name):
        self.flags, self.pos, self.cls, self.name = flags, pos, cls, name
        self.props, self.children = [], []


class Val:
    """kind: int|float|str|ident|bool|nil|null|binary|set|list|collection; hint: forced encoding or None."""

    def __init__(self, kind, value, hint=None):
        self.kind, self.value, self.hint = kind, value, hint


# ---------------------------------------------------------------- binary reader
class Reader:
    def __init__(self, data):
        self.d, self.p = data, 0

    def byte(self):
        b = self.d[self.p]
        self.p += 1
        return b

    def take(self, n):
        if self.p + n > len(self.d):
            raise DfmError("unexpected end of data")
        b = self.d[self.p : self.p + n]
        self.p += n
        return b

    def shortstr(self):
        return self.take(self.byte())

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]


def min_int_type(v):
    if -128 <= v <= 127:
        return VA_INT8
    if -32768 <= v <= 32767:
        return VA_INT16
    if -(2**31) <= v <= 2**31 - 1:
        return VA_INT32
    return VA_INT64


def canonical_str_type(s):
    """Encoding the Delphi TWriter picks for a string."""
    utf8 = s.encode("utf-8", "surrogatepass")
    units = len(s.encode("utf-16-le", "surrogatepass")) // 2
    if units == 0:
        return VA_STRING
    if len(utf8) < units * 2:
        if len(utf8) == units:
            return VA_STRING if len(utf8) <= 255 else VA_LSTRING
        return VA_UTF8STRING
    return VA_WSTRING


def ext_to_float(raw):
    """80-bit extended -> Python float if exactly representable, else None."""
    mant, se = struct.unpack("<QH", raw)
    sign, exp = se >> 15, se & 0x7FFF
    if exp == 0 and mant == 0:
        return -0.0 if sign else 0.0
    if exp == 0x7FFF or exp == 0 or not (mant >> 63) or (mant & 0x7FF):
        return None
    try:
        f = math.ldexp(mant >> 11, exp - 16383 - 52)
    except OverflowError:
        return None
    if math.isinf(f) or f == 0.0 or float_to_ext(-f if sign else f) != raw:
        return None
    return -f if sign else f


def float_to_ext(f):
    if f == 0.0:
        return struct.pack("<QH", 0, 0x8000 if math.copysign(1, f) < 0 else 0)
    sign = 0x8000 if f < 0 else 0
    m, e = math.frexp(abs(f))  # abs(f) = m * 2**e, 0.5 <= m < 1
    mant = int(m * (1 << 64))
    return struct.pack("<QH", mant, sign | (e - 1 + 16383))


STR_HINT = {VA_STRING: "s", VA_LSTRING: "l", VA_UTF8STRING: "u", VA_WSTRING: "w"}
INT_HINT = {VA_INT8: "i8", VA_INT16: "i16", VA_INT32: "i32", VA_INT64: "i64"}


def read_int(r, t):
    if t == VA_INT8:
        return struct.unpack("<b", r.take(1))[0]
    if t == VA_INT16:
        return struct.unpack("<h", r.take(2))[0]
    if t == VA_INT32:
        return struct.unpack("<i", r.take(4))[0]
    return struct.unpack("<q", r.take(8))[0]


def read_value(r):
    t = r.byte()
    if t in (VA_INT8, VA_INT16, VA_INT32, VA_INT64):
        v = read_int(r, t)
        return Val("int", v, None if min_int_type(v) == t else INT_HINT[t])
    if t == VA_EXTENDED:
        raw = r.take(10)
        f = ext_to_float(raw)
        return Val("float", f) if f is not None else Val("float", raw, "ext")
    if t in (VA_STRING, VA_LSTRING):
        raw = r.take(r.byte() if t == VA_STRING else r.u32())
        if all(b < 0x80 for b in raw):
            s = raw.decode("ascii")
            return Val("str", s, None if canonical_str_type(s) == t else STR_HINT[t])
        return Val("str", raw, "a" if t == VA_STRING else "al")
    if t == VA_UTF8STRING:
        s = r.take(r.u32()).decode("utf-8", "surrogatepass")
        return Val("str", s, None if canonical_str_type(s) == t else "u")
    if t == VA_WSTRING:
        s = r.take(r.u32() * 2).decode("utf-16-le", "surrogatepass")
        return Val("str", s, None if canonical_str_type(s) == t else "w")
    if t == VA_IDENT:
        return Val("ident", r.shortstr().decode("utf-8"))
    if t == VA_FALSE:
        return Val("bool", False)
    if t == VA_TRUE:
        return Val("bool", True)
    if t == VA_NIL:
        return Val("nil", None)
    if t == VA_NULL:
        return Val("null", None)
    if t == VA_BINARY:
        return Val("binary", r.take(r.u32()))
    if t == VA_SET:
        items = []
        while True:
            s = r.shortstr()
            if not s:
                break
            items.append(s.decode("utf-8"))
        return Val("set", items)
    if t == VA_LIST:
        items = []
        while r.d[r.p] != VA_NULL:
            items.append(read_value(r))
        r.byte()
        return Val("list", items)
    if t == VA_COLLECTION:
        items = []
        while r.d[r.p] != VA_NULL:
            order = None
            if r.d[r.p] in (VA_INT8, VA_INT16, VA_INT32):
                ot = r.byte()
                order = read_int(r, ot)
                if min_int_type(order) != ot:
                    raise DfmError("non-minimal collection item order")
            if r.byte() != VA_LIST:
                raise DfmError("collection item does not start with a list marker")
            items.append((order, read_props(r)))
        r.byte()
        return Val("collection", items)
    if t == VA_SINGLE:
        return Val("single", r.take(4))
    if t == VA_CURRENCY:
        return Val("currency", struct.unpack("<q", r.take(8))[0])
    if t == VA_DATE:
        return Val("date", r.take(8))
    if t == VA_DOUBLE:
        return Val("double", r.take(8))
    raise DfmError(f"unknown value type {t} at offset {r.p - 1}")


def read_props(r):
    props = []
    while True:
        name = r.shortstr()
        if not name:
            return props
        props.append((name.decode("utf-8"), read_value(r)))


def read_object(r):
    flags, pos = 0, None
    if r.d[r.p] & 0xF0 == 0xF0:
        flags = r.byte() & 0x0F
        if flags == 0 or flags & 8:
            raise DfmError("unsupported object prefix")
        if flags & FF_CHILDPOS:
            t = r.byte()
            if t not in (VA_INT8, VA_INT16, VA_INT32):
                raise DfmError("bad child position")
            pos = read_int(r, t)
            if min_int_type(pos) != t:
                raise DfmError("non-minimal child position")
    o = Obj(flags, pos, r.shortstr().decode("utf-8"), r.shortstr().decode("utf-8"))
    o.props = read_props(r)
    while r.d[r.p] != 0:
        o.children.append(read_object(r))
    r.byte()
    return o


def parse_binary(data):
    if data[:4] != b"TPF0":
        raise DfmError("not a TPF0 stream")
    r = Reader(data)
    r.p = 4
    root = read_object(r)
    return root, data[r.p :]


# ---------------------------------------------------------------- binary writer
def w_short(out, b):
    if len(b) > 255:
        raise DfmError("identifier longer than 255 bytes")
    out.append(len(b))
    out += b


def w_int(out, v, t=None):
    t = t or min_int_type(v)
    out.append(t)
    out += struct.pack({VA_INT8: "<b", VA_INT16: "<h", VA_INT32: "<i", VA_INT64: "<q"}[t], v)


HINT_INT = {v: k for k, v in INT_HINT.items()}
HINT_STR = {"s": VA_STRING, "l": VA_LSTRING, "u": VA_UTF8STRING, "w": VA_WSTRING}


def write_value(out, v):
    k = v.kind
    if k == "int":
        w_int(out, v.value, HINT_INT.get(v.hint))
    elif k == "float":
        out.append(VA_EXTENDED)
        out += v.value if v.hint == "ext" else float_to_ext(v.value)
    elif k == "str":
        if v.hint in ("a", "al"):
            raw, t = v.value, VA_STRING if v.hint == "a" else VA_LSTRING
        else:
            t = HINT_STR.get(v.hint) or canonical_str_type(v.value)
            if t == VA_WSTRING:
                raw = v.value.encode("utf-16-le", "surrogatepass")
                out.append(t)
                out += struct.pack("<I", len(raw) // 2) + raw
                return
            raw = v.value.encode("utf-8", "surrogatepass")
        out.append(t)
        if t == VA_STRING:
            w_short(out, raw)
        else:
            out += struct.pack("<I", len(raw)) + raw
    elif k == "ident":
        out.append(VA_IDENT)
        w_short(out, v.value.encode("utf-8"))
    elif k == "bool":
        out.append(VA_TRUE if v.value else VA_FALSE)
    elif k == "nil":
        out.append(VA_NIL)
    elif k == "null":
        out.append(VA_NULL)
    elif k == "binary":
        out.append(VA_BINARY)
        out += struct.pack("<I", len(v.value)) + v.value
    elif k == "set":
        out.append(VA_SET)
        for s in v.value:
            w_short(out, s.encode("utf-8"))
        out.append(0)
    elif k == "list":
        out.append(VA_LIST)
        for item in v.value:
            write_value(out, item)
        out.append(VA_NULL)
    elif k == "collection":
        out.append(VA_COLLECTION)
        for order, props in v.value:
            if order is not None:
                w_int(out, order)
            out.append(VA_LIST)
            write_props(out, props)
        out.append(VA_NULL)
    elif k == "single":
        out.append(VA_SINGLE)
        out += v.value
    elif k == "currency":
        out.append(VA_CURRENCY)
        out += struct.pack("<q", v.value)
    elif k == "date":
        out.append(VA_DATE)
        out += v.value
    elif k == "double":
        out.append(VA_DOUBLE)
        out += v.value
    else:
        raise DfmError(f"cannot write value kind {k}")


def write_props(out, props):
    for name, val in props:
        w_short(out, name.encode("utf-8"))
        write_value(out, val)
    out.append(0)


def write_object(out, o):
    if o.flags:
        out.append(0xF0 | o.flags)
        if o.flags & FF_CHILDPOS:
            w_int(out, o.pos)
    w_short(out, o.cls.encode("utf-8"))
    w_short(out, o.name.encode("utf-8"))
    write_props(out, o.props)
    for c in o.children:
        write_object(out, c)
    out.append(0)


def to_binary(root, trailer=b""):
    out = bytearray(b"TPF0")
    write_object(out, root)
    return bytes(out) + trailer


# ---------------------------------------------------------------- text writer
def quote_units(units, raw_bytes=False):
    """units: list of ints (UTF-16 code units, or raw bytes). Printable ones go in quotes, the rest as #N."""
    if not units:
        return "''"
    parts, run = [], []

    def flush():
        if run:
            parts.append("'" + "".join(run).replace("'", "''") + "'")
            run.clear()

    i = 0
    while i < len(units):
        u = units[i]
        ch = None
        if raw_bytes:
            if 0x20 <= u < 0x7F:
                ch = chr(u)
        elif 0xD800 <= u <= 0xDBFF and i + 1 < len(units) and 0xDC00 <= units[i + 1] <= 0xDFFF:
            ch = chr(0x10000 + ((u - 0xD800) << 10) + (units[i + 1] - 0xDC00))
            i += 1
        elif u >= 0x20 and u != 0x7F and not (0x80 <= u <= 0x9F) and not (0xD800 <= u <= 0xDFFF) and u not in (0x2028, 0x2029, 0xFEFF):
            ch = chr(u)
        if ch is None:
            flush()
            parts.append(f"#{u}")
        else:
            run.append(ch)
        i += 1
    flush()
    return "".join(parts)


def str_units(s):
    raw = s.encode("utf-16-le", "surrogatepass")
    return list(struct.unpack(f"<{len(raw) // 2}H", raw))


def fmt_value(v, ind):
    k, pad = v.kind, "  " * ind
    if k == "int":
        return (f"!{v.hint} " if v.hint else "") + str(v.value)
    if k == "float":
        if v.hint == "ext":
            return "!ext:" + v.value.hex()
        s = repr(v.value)
        return s if any(c in s for c in ".en") else s + ".0"
    if k == "str":
        if v.hint in ("a", "al"):
            return f"!{v.hint} " + quote_units(list(v.value), raw_bytes=True)
        return (f"!{v.hint} " if v.hint else "") + quote_units(str_units(v.value))
    if k == "ident":
        return v.value
    if k == "bool":
        return "True" if v.value else "False"
    if k == "nil":
        return "nil"
    if k == "null":
        return "Null"
    if k == "binary":
        h = v.value.hex().upper()
        if len(h) <= 64:
            return "{" + h + "}"
        lines = [h[i : i + 64] for i in range(0, len(h), 64)]
        return "{\n" + "\n".join(pad + "  " + ln for ln in lines) + "}"
    if k == "set":
        return "[" + ", ".join(v.value) + "]"
    if k == "list":
        if not v.value:
            return "()"
        return "(\n" + "\n".join(pad + "  " + fmt_value(i, ind + 1) for i in v.value) + ")"
    if k == "collection":
        if not v.value:
            return "<>"
        lines = []
        for order, props in v.value:
            lines.append(pad + "  item" + (f" [{order}]" if order is not None else ""))
            for name, val in props:
                lines.append(pad + "    " + name + " = " + fmt_value(val, ind + 2))
            lines.append(pad + "  end")
        return "<\n" + "\n".join(lines) + ">"
    if k == "single":
        return "!single:" + v.value.hex()
    if k == "currency":
        return f"!currency:{v.value}"
    if k == "date":
        return "!date:" + v.value.hex()
    if k == "double":
        return "!double:" + v.value.hex()
    raise DfmError(k)


def fmt_object(o, ind, lines):
    pad = "  " * ind
    kw = "inline" if o.flags & FF_INLINE else "inherited" if o.flags & FF_INHERITED else "object"
    if (o.flags & FF_INLINE) and (o.flags & FF_INHERITED):
        kw = "inline inherited"
    head = f"{pad}{kw} " + (f"{o.name}: {o.cls}" if o.name else o.cls)
    if o.flags & FF_CHILDPOS:
        head += f" [{o.pos}]"
    lines.append(head)
    for name, val in o.props:
        lines.append(f"{pad}  {name} = {fmt_value(val, ind + 1)}")
    for c in o.children:
        fmt_object(c, ind + 1, lines)
    lines.append(pad + "end")


def to_text(root, trailer=b""):
    lines = []
    fmt_object(root, 0, lines)
    if trailer:
        lines.append("!trailer:" + trailer.hex())
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- text parser
TOKEN = re.compile(
    r"""\s*(?:
      (?P<hint>![A-Za-z0-9]+(?::[0-9A-Fa-f-]+)?)
    | (?P<str>(?:'(?:[^'\r\n]|'')*'|\#\d+)(?:(?:\s*\+\s*)?(?:'(?:[^'\r\n]|'')*'|\#\d+))*)
    | (?P<num>[-+]?(?:\$[0-9A-Fa-f]+|\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|inf|nan))
    | (?P<id>[^\W\d][\w.]*)
    | (?P<sym>[=:()\[\]<>{},])
    )""",
    re.X,
)
STR_PART = re.compile(r"'((?:[^'\r\n]|'')*)'|#(\d+)")


class Parser:
    def __init__(self, text):
        self.t, self.p = text, 0
        self.tok = None
        self.next()

    def next(self):
        m = TOKEN.match(self.t, self.p)
        if not m:
            if self.t[self.p :].strip() == "":
                self.tok = ("eof", "")
                self.p = len(self.t)
                return
            line = self.t.count("\n", 0, self.p) + 1
            raise DfmError(f"unexpected text at line {line}: {self.t[self.p:self.p + 40].strip()!r}")
        self.p = m.end()
        self.tok = (m.lastgroup, m.group(m.lastgroup))

    def expect(self, kind, value=None):
        k, v = self.tok
        if k != kind or (value is not None and v != value):
            line = self.t.count("\n", 0, self.p) + 1
            raise DfmError(f"line {line}: expected {value or kind}, found {v!r}")
        self.next()
        return v

    def is_sym(self, s):
        return self.tok == ("sym", s)

    def parse_string(self, text, raw_bytes):
        if raw_bytes:
            out = bytearray()
            for q, n in STR_PART.findall(text):
                out += bytes([int(n)]) if n else q.replace("''", "'").encode("ascii")
            return bytes(out)
        units = []
        for q, n in STR_PART.findall(text):
            units += [int(n)] if n else str_units(q.replace("''", "'"))
        return struct.pack(f"<{len(units)}H", *units).decode("utf-16-le", "surrogatepass")

    def value(self):
        k, v = self.tok
        if k == "hint":
            name, _, arg = v[1:].partition(":")
            self.next()
            if name == "ext":
                return Val("float", bytes.fromhex(arg), "ext")
            if name in ("single", "date", "double"):
                return Val(name, bytes.fromhex(arg))
            if name == "currency":
                return Val("currency", int(arg))
            if name in HINT_INT:
                return Val("int", int(self.expect("num"), 0), name)
            if name in ("a", "al"):
                return Val("str", self.parse_string(self.expect("str"), True), name)
            if name in HINT_STR:
                return Val("str", self.parse_string(self.expect("str"), False), name)
            raise DfmError(f"unknown hint !{name}")
        if k == "str":
            self.next()
            return Val("str", self.parse_string(v, False))
        if k == "num":
            self.next()
            if v.lstrip("+-").startswith("$"):
                return Val("int", int(v.replace("$", "0x"), 16))
            if any(c in v for c in ".eEn"):
                return Val("float", float(v))
            return Val("int", int(v))
        if k == "id":
            self.next()
            low = v.lower()
            if low == "true":
                return Val("bool", True)
            if low == "false":
                return Val("bool", False)
            if low == "nil":
                return Val("nil", None)
            if low == "null":
                return Val("null", None)
            return Val("ident", v)
        if self.is_sym("{"):
            end = self.t.index("}", self.p)
            raw = bytes.fromhex(re.sub(r"\s+", "", self.t[self.p : end]))
            self.p = end + 1
            self.next()
            return Val("binary", raw)
        if self.is_sym("["):
            self.next()
            items = []
            while not self.is_sym("]"):
                items.append(self.expect("id"))
                if self.is_sym(","):
                    self.next()
            self.next()
            return Val("set", items)
        if self.is_sym("("):
            self.next()
            items = []
            while not self.is_sym(")"):
                items.append(self.value())
            self.next()
            return Val("list", items)
        if self.is_sym("<"):
            self.next()
            items = []
            while not self.is_sym(">"):
                self.expect("id", "item")
                order = None
                if self.is_sym("["):
                    self.next()
                    order = int(self.expect("num"))
                    self.expect("sym", "]")
                props = []
                while self.tok != ("id", "end"):
                    name = self.expect("id")
                    self.expect("sym", "=")
                    props.append((name, self.value()))
                self.next()
                items.append((order, props))
            self.next()
            return Val("collection", items)
        raise DfmError(f"unexpected token {v!r}")

    def obj(self):
        kw = self.expect("id").lower()
        flags = {"object": 0, "inherited": FF_INHERITED, "inline": FF_INLINE}.get(kw)
        if flags is None:
            raise DfmError(f"expected object/inherited/inline, found {kw!r}")
        if kw == "inline" and self.tok == ("id", "inherited"):
            self.next()
            flags |= FF_INHERITED
        first = self.expect("id")
        if self.is_sym(":"):
            self.next()
            name, cls = first, self.expect("id")
        else:
            name, cls = "", first
        pos = None
        if self.is_sym("["):
            self.next()
            pos = int(self.expect("num"))
            self.expect("sym", "]")
            flags |= FF_CHILDPOS
        o = Obj(flags, pos, cls, name)
        while True:
            k, v = self.tok
            if k == "id" and v.lower() == "end":
                self.next()
                return o
            if k == "id" and v.lower() in ("object", "inherited", "inline"):
                o.children.append(self.obj())
                continue
            name = self.expect("id")
            self.expect("sym", "=")
            o.props.append((name, self.value()))


def parse_text(text):
    p = Parser(text)
    root = p.obj()
    trailer = b""
    if p.tok[0] == "hint" and p.tok[1].startswith("!trailer:"):
        trailer = bytes.fromhex(p.tok[1][9:])
        p.next()
    if p.tok[0] != "eof":
        raise DfmError(f"unexpected content after the root object: {p.tok[1]!r}")
    return root, trailer


# ---------------------------------------------------------------- public helpers
def binary_to_text(data):
    return to_text(*parse_binary(data))


def text_to_binary(text):
    return to_binary(*parse_text(text))


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "totext":
        text = binary_to_text(open(sys.argv[2], "rb").read())
        if len(sys.argv) > 3:
            open(sys.argv[3], "w", encoding="utf-8").write(text)
        else:
            sys.stdout.write(text)
    elif cmd == "tobin":
        open(sys.argv[3], "wb").write(text_to_binary(open(sys.argv[2], encoding="utf-8").read()))
    elif cmd == "roundtrip":
        ok, bad, errors = 0, 0, {}
        names = sorted(n for n in os.listdir(sys.argv[2]) if n.endswith(".bin"))
        for n in names:
            data = open(os.path.join(sys.argv[2], n), "rb").read()
            try:
                back = text_to_binary(binary_to_text(data))
                if back == data:
                    ok += 1
                    continue
                msg = "bytes differ after round trip"
            except Exception as e:  # report every failure kind
                msg = f"{type(e).__name__}: {e}"
            bad += 1
            key = re.sub(r"\d+", "N", msg)[:80]
            errors.setdefault(key, []).append(n)
        print(f"files {len(names)}, byte-exact {ok}, failed {bad}")
        for key, files in sorted(errors.items(), key=lambda kv: -len(kv[1])):
            print(f"  {len(files):5}  {key}   e.g. {files[0]}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
