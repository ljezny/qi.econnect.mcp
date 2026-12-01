// qi-bridge: long-lived Windows worker that owns the single EConnect.dll connection.
//
// It runs under Wine, reads one request per line on stdin and writes one response per
// line on stdout. The library is single-threaded and has no connection handle, so the
// whole process is one logged-in session and requests are processed strictly in order.
//
// Request:   CMD arg arg ...           (tokens separated by one space, line ends with \n)
// Response:  OK tok tok ...            or
//            ERR <code> <text> <context>
//
// Token encoding (both directions):
//   - integers are plain decimal in responses; in requests they are written "i<decimal>"
//   - text is hex of UTF-16LE (lossless, no conversion inside the bridge)
//   - bytes (binary field values) are hex of the raw bytes
//   - "-" is the empty string / empty byte sequence
// The ERR text is the complete GetLastErrTextW() result, never shortened; context names
// the call that failed. Errors are captured immediately after the failing call, before
// any cleanup call could overwrite them.
//
// Build: x86_64-w64-mingw32-gcc -O2 -municode -o qi-bridge.exe qi-bridge.c
// Run:   qi-bridge.exe [<directory with EConnect.dll>]
//        Without the argument (Wine on macOS) the cwd must be the EConnect directory;
//        with it (native Windows) the DLL and its OpenSSL dependencies load from there.
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

typedef intptr_t H;

// ------------------------------------------------------------------ DLL entry points
static HMODULE dll;
static int (*pConnectW)(const wchar_t *, const wchar_t *, const wchar_t *, const wchar_t *);
static int (*pDisconnect)(void);
static H (*pCreateDSW)(const wchar_t *);
static int (*pDSDestroy)(H), (*pDSOpen)(H), (*pDSOpenEmpty)(H), (*pDSClose)(H), (*pDSActive)(H);
static int (*pDSFirst)(H), (*pDSLast)(H), (*pDSNext)(H), (*pDSPrior)(H);
static int (*pDSEOF)(H), (*pDSBOF)(H), (*pDSIsEmpty)(H), (*pDSRecordCount)(H), (*pDSRecNo)(H);
static int (*pDSInsert)(H), (*pDSAppend)(H), (*pDSDuplicateRow)(H), (*pDSEdit)(H), (*pDSPost)(H);
static int (*pDSCancel)(H), (*pDSDelete)(H), (*pDSRefresh)(H), (*pDSGetRecAccessType)(H);
static int (*pDSSetParamW)(H, const wchar_t *, const wchar_t *, int);
static int (*pDSGetParamW)(H, const wchar_t *, wchar_t *, int);
static int (*pDSGetFieldANSIValueW)(H, const wchar_t *, wchar_t *, int);
static int (*pDSGetFieldValueW)(H, const wchar_t *, wchar_t *, int);
static int (*pDSSetFieldANSIValueW)(H, const wchar_t *, const wchar_t *, int);
static int (*pDSGetFieldANSIValueA)(H, const char *, char *, int);
static int (*pDSSetFieldANSIValueA)(H, const char *, const char *, int);
static int (*pDSGetFieldAccessTypeW)(H, const wchar_t *);
static int (*pDSGotoRowW)(H, const wchar_t *);
static int (*pDSEvalExprW)(H, const wchar_t *, wchar_t *, int);
static int (*pCallMacroASW)(const wchar_t *, const wchar_t *, int, wchar_t *, int);
static int (*pStartTran)(void), (*pCommitTran)(void), (*pRollbackTran)(void);
static int (*pGetLastErr)(void);
static int (*pGetLastErrTextW)(wchar_t *, int);
static int (*pGetEconnectVersion)(wchar_t *, int);

static FILE *proto;  // the protocol channel (the original stdout)

static void die(const char *msg) {
    fprintf(stderr, "qi-bridge: %s\n", msg);
    fflush(stderr);
    exit(3);
}

static FARPROC need(const char *name) {
    FARPROC p = GetProcAddress(dll, name);
    if (!p) {
        fprintf(stderr, "qi-bridge: missing export %s\n", name);
        exit(3);
    }
    return p;
}

#define LOAD(var, name) do { FARPROC p_ = need(name); memcpy(&(var), &p_, sizeof p_); } while (0)

// dir == NULL: rely on the normal search order (cwd is searched; used under Wine).
// dir != NULL: load <dir>\EConnect.dll by full path and put <dir> on the DLL search path
// so its OpenSSL dependencies come from the same QI installation (native Windows).
static void load_dll(const wchar_t *dir) {
    if (dir && dir[0]) {
        static wchar_t path[32768];
        size_t n = wcslen(dir);
        if (n + 16 >= sizeof path / sizeof path[0]) die("EConnect directory path too long");
        wcscpy(path, dir);
        if (path[n - 1] != L'\\' && path[n - 1] != L'/') wcscat(path, L"\\");
        wcscat(path, L"EConnect.dll");
        SetDllDirectoryW(dir);
        dll = LoadLibraryExW(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
        if (!dll) {
            fprintf(stderr, "qi-bridge: LoadLibrary(%ls) failed, Windows error %lu\n", path, GetLastError());
            exit(3);
        }
    } else {
        dll = LoadLibraryW(L"EConnect.dll");
        if (!dll) {
            fprintf(stderr, "qi-bridge: LoadLibrary(EConnect.dll) failed, Windows error %lu\n", GetLastError());
            exit(3);
        }
    }
    LOAD(pConnectW, "ConnectW");
    LOAD(pDisconnect, "Disconnect");
    LOAD(pCreateDSW, "CreateDSW");
    LOAD(pDSDestroy, "DSDestroy");
    LOAD(pDSOpen, "DSOpen");
    LOAD(pDSOpenEmpty, "DSOpenEmpty");
    LOAD(pDSClose, "DSClose");
    LOAD(pDSActive, "DSActive");
    LOAD(pDSFirst, "DSFirst");
    LOAD(pDSLast, "DSLast");
    LOAD(pDSNext, "DSNext");
    LOAD(pDSPrior, "DSPrior");
    LOAD(pDSEOF, "DSEOF");
    LOAD(pDSBOF, "DSBOF");
    LOAD(pDSIsEmpty, "DSIsEmpty");
    LOAD(pDSRecordCount, "DSRecordCount");
    LOAD(pDSRecNo, "DSRecNo");
    LOAD(pDSInsert, "DSInsert");
    LOAD(pDSAppend, "DSAppend");
    LOAD(pDSDuplicateRow, "DSDuplicateRow");
    LOAD(pDSEdit, "DSEdit");
    LOAD(pDSPost, "DSPost");
    LOAD(pDSCancel, "DSCancel");
    LOAD(pDSDelete, "DSDelete");
    LOAD(pDSRefresh, "DSRefresh");
    LOAD(pDSGetRecAccessType, "DSGetRecAccessType");
    LOAD(pDSSetParamW, "DSSetParamW");
    LOAD(pDSGetParamW, "DSGetParamW");
    LOAD(pDSGetFieldANSIValueW, "DSGetFieldANSIValueW");
    LOAD(pDSGetFieldValueW, "DSGetFieldValueW");
    LOAD(pDSSetFieldANSIValueW, "DSSetFieldANSIValueW");
    LOAD(pDSGetFieldANSIValueA, "DSGetFieldANSIValueA");
    LOAD(pDSSetFieldANSIValueA, "DSSetFieldANSIValueA");
    LOAD(pDSGetFieldAccessTypeW, "DSGetFieldAccessTypeW");
    LOAD(pDSGotoRowW, "DSGotoRowW");
    LOAD(pDSEvalExprW, "DSEvalExprW");
    LOAD(pCallMacroASW, "CallMacroASW");
    LOAD(pStartTran, "StartTran");
    LOAD(pCommitTran, "CommitTran");
    LOAD(pRollbackTran, "RollbackTran");
    LOAD(pGetLastErr, "GetLastErr");
    LOAD(pGetLastErrTextW, "GetLastErrTextW");
    LOAD(pGetEconnectVersion, "GetEconnectVersion");
}

// ------------------------------------------------------------------ growable buffers
typedef struct {
    char *p;
    size_t len, cap;
} Buf;

static void buf_reserve(Buf *b, size_t extra) {
    if (b->len + extra <= b->cap) return;
    size_t cap = b->cap ? b->cap : 4096;
    while (cap < b->len + extra) cap *= 2;
    b->p = realloc(b->p, cap);
    if (!b->p) die("out of memory");
    b->cap = cap;
}

static void buf_put(Buf *b, const void *data, size_t n) {
    buf_reserve(b, n);
    memcpy(b->p + b->len, data, n);
    b->len += n;
}

static void buf_str(Buf *b, const char *s) { buf_put(b, s, strlen(s)); }

static const char HEX[] = "0123456789abcdef";

// Append one token (preceded by a space): hex of n bytes, or "-" when empty.
static void tok_bytes(Buf *b, const void *data, size_t n) {
    buf_put(b, " ", 1);
    if (n == 0) {
        buf_put(b, "-", 1);
        return;
    }
    buf_reserve(b, n * 2);
    const unsigned char *s = data;
    char *o = b->p + b->len;
    for (size_t i = 0; i < n; i++) {
        o[2 * i] = HEX[s[i] >> 4];
        o[2 * i + 1] = HEX[s[i] & 15];
    }
    b->len += n * 2;
}

static void tok_wtext(Buf *b, const wchar_t *s, size_t nchars) { tok_bytes(b, s, nchars * sizeof(wchar_t)); }

static void tok_int(Buf *b, long long v) {
    char t[32];
    snprintf(t, sizeof t, " %lld", v);
    buf_str(b, t);
}

// Response under construction.
static Buf resp;

static void send_response(void) {
    buf_put(&resp, "\n", 1);
    fwrite(resp.p, 1, resp.len, proto);
    fflush(proto);
    resp.len = 0;
}

// Wide-character scratch buffer used for getter results; grows on demand.
static wchar_t *wbuf;
static int wcap;

static void wbuf_ensure(int cap) {
    if (wcap >= cap) return;
    free(wbuf);
    wbuf = malloc((size_t)cap * sizeof(wchar_t));
    if (!wbuf) die("out of memory");
    wcap = cap;
}

static char *abuf;
static int acap;

static void abuf_ensure(int cap) {
    if (acap >= cap) return;
    free(abuf);
    abuf = malloc((size_t)cap);
    if (!abuf) die("out of memory");
    acap = cap;
}

// ------------------------------------------------------------------ errors
// Build "ERR <code> <text> <context>" from the library's last error. The text buffer is
// grown until the whole message fits, so nothing is ever cut off.
static void reply_error(const char *context) {
    int code = pGetLastErr();
    static wchar_t *e;
    static int ecap;
    int n = 0;
    for (int cap = 1 << 16;; cap *= 4) {
        if (ecap < cap) {
            free(e);
            e = malloc((size_t)cap * sizeof(wchar_t));
            if (!e) die("out of memory");
            ecap = cap;
        }
        n = pGetLastErrTextW(e, cap);
        if (n < 0) n = 0;
        if (n < cap - 1 || cap >= (1 << 26)) break;
    }
    if (n > ecap) n = ecap;
    resp.len = 0;
    buf_str(&resp, "ERR");
    tok_int(&resp, code);
    tok_wtext(&resp, e, (size_t)n);
    tok_bytes(&resp, context, strlen(context));
}

// Protocol-level problem (bad request), not a library error. Code -1000.
static void reply_proto_error(const char *msg) {
    resp.len = 0;
    buf_str(&resp, "ERR -1000");
    tok_bytes(&resp, msg, strlen(msg));  // ASCII, sent as raw bytes
    tok_bytes(&resp, "bridge", 6);
}

static void reply_ok(void) {
    resp.len = 0;
    buf_str(&resp, "OK");
}

// True when every byte value survives ANSI code page -> UTF-16 -> ANSI code page unchanged
// (single-byte code pages such as 1250/1252 do; UTF-8 or double-byte ones do not).
static int acp_roundtrips(void) {
    static int cached = -1;
    if (cached < 0) {
        char in[256], out[256];
        wchar_t w[256];
        for (int i = 0; i < 256; i++) in[i] = (char)i;
        cached = MultiByteToWideChar(CP_ACP, 0, in, 256, w, 256) == 256 &&
                 WideCharToMultiByte(CP_ACP, 0, w, 256, out, 256, NULL, NULL) == 256 &&
                 memcmp(in, out, 256) == 0;
    }
    return cached;
}

// ------------------------------------------------------------------ request parsing
#define MAXARGS 16
typedef struct {
    char *data;  // decoded bytes followed by two NUL bytes (usable as wchar_t* / char*)
    size_t len;  // number of decoded bytes
} Arg;

static Arg args[MAXARGS];
static int nargs;

static int hexval(int c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

// Decode a token in place: "-" -> empty, otherwise hex. Returns 0 on bad hex.
static int decode_token(char *tok, Arg *a) {
    size_t n = strlen(tok);
    a->data = tok;
    if (n == 1 && tok[0] == '-') {
        tok[0] = tok[1] = 0;
        a->len = 0;
        return 1;
    }
    if (n % 2) return 0;
    for (size_t i = 0; i < n / 2; i++) {
        int hi = hexval(tok[2 * i]), lo = hexval(tok[2 * i + 1]);
        if (hi < 0 || lo < 0) return 0;
        tok[i] = (char)(hi * 16 + lo);
    }
    a->len = n / 2;
    // Hex is twice as long as the bytes, so there is room for the two terminating NULs.
    tok[a->len] = 0;
    tok[a->len + 1] = 0;
    return 1;
}

static const wchar_t *W(int i) { return (const wchar_t *)args[i].data; }
static int WLEN(int i) { return (int)(args[i].len / sizeof(wchar_t)); }

static H HANDLE_ARG(int i) {
    // Handles travel as decimal; args were hex-decoded, so read the original text.
    return (H)_strtoi64(args[i].data, NULL, 10);
}

// Wide -> ANSI (for the A-variant field name); field names are ASCII in practice.
static char *to_ansi(const wchar_t *w) {
    static char out[4096];
    int n = WideCharToMultiByte(CP_ACP, 0, w, -1, out, sizeof out, NULL, NULL);
    if (n <= 0) out[0] = 0;
    return out;
}

// ------------------------------------------------------------------ getters
// Call an idempotent wide getter, growing the buffer until the value fits.
// Returns the length in wchar_t, or -1 on library error.
typedef int (*wgetter)(void *ctx, wchar_t *buf, int cap);

static int fetch_w(wgetter g, void *ctx) {
    int cap = wcap > 0 ? wcap : (1 << 16);
    for (;;) {
        wbuf_ensure(cap);
        int n = g(ctx, wbuf, wcap);
        if (n < 0) return -1;
        // The library returns the number of characters written; when it fills the
        // whole buffer the value may have been cut, so retry with a bigger one.
        if (n < wcap - 1) return n;
        if (wcap >= (1 << 28)) return n;
        cap = wcap * 4;
    }
}

typedef struct {
    H h;
    const wchar_t *name;
} GetCtx;

static int g_field(void *c, wchar_t *b, int n) { GetCtx *x = c; return pDSGetFieldANSIValueW(x->h, x->name, b, n); }
static int g_fieldval(void *c, wchar_t *b, int n) { GetCtx *x = c; return pDSGetFieldValueW(x->h, x->name, b, n); }
static int g_param(void *c, wchar_t *b, int n) { GetCtx *x = c; return pDSGetParamW(x->h, x->name, b, n); }
static int g_eval(void *c, wchar_t *b, int n) { GetCtx *x = c; return pDSEvalExprW(x->h, x->name, b, n); }

// Raw bytes of a field through the A variant (binary data such as form layouts).
static int fetch_a(H h, const char *field) {
    int cap = acap > 0 ? acap : (1 << 20);
    for (;;) {
        abuf_ensure(cap);
        int n = pDSGetFieldANSIValueA(h, field, abuf, acap);
        if (n < 0) return -1;
        if (n < acap - 1) return n;
        if (acap >= (1 << 29)) return n;
        cap = acap * 4;
    }
}

// ------------------------------------------------------------------ commands
static int want(int n) {
    if (nargs != n) {
        reply_proto_error("wrong number of arguments");
        return 0;
    }
    return 1;
}

// Simple int-returning dataset calls: -1 means error.
static void ds_int_call(int (*fn)(H), const char *ctx) {
    if (!want(1)) return;
    int r = fn(HANDLE_ARG(0));
    if (r == -1) {
        reply_error(ctx);
        return;
    }
    reply_ok();
    tok_int(&resp, r);
}

static void void_int_call(int (*fn)(void), const char *ctx) {
    if (!want(0)) return;
    int r = fn();
    if (r == -1) {
        reply_error(ctx);
        return;
    }
    reply_ok();
    tok_int(&resp, r);
}

static void cmd_rows(void) {
    // ROWS <h> <start> <count> <fields: text, CRLF separated; a leading '#' = raw bytes>
    // Positions on row <start> (0-based), returns: OK <rows-returned> <total> then for
    // each row one token per field.
    if (!want(4)) return;
    H h = HANDLE_ARG(0);
    int start = atoi(args[1].data), count = atoi(args[2].data);
    int total = pDSRecordCount(h);
    if (total < 0) {
        reply_error("DSRecordCount");
        return;
    }
    // Split field list.
    static wchar_t *names[8192];
    static int binary[8192];
    int nf = 0;
    wchar_t *list = (wchar_t *)args[3].data;
    int ll = WLEN(3);
    for (int i = 0; i <= ll;) {
        int j = i;
        while (j < ll && list[j] != L'\r' && list[j] != L'\n') j++;
        if (j > i && nf < 8192) {
            list[j] = 0;
            binary[nf] = list[i] == L'#';
            names[nf] = list + i + (binary[nf] ? 1 : 0);
            nf++;
        }
        i = j + 1;
    }
    Buf out = {0};
    int returned = 0;
    if (start < total && count > 0) {
        if (pDSFirst(h) == -1) {
            reply_error("DSFirst");
            return;
        }
        for (int i = 0; i < start; i++)
            if (pDSNext(h) == -1) {
                reply_error("DSNext");
                free(out.p);
                return;
            }
        for (int r = start; r < total && returned < count; r++) {
            for (int f = 0; f < nf; f++) {
                if (binary[f]) {
                    int n = fetch_a(h, to_ansi(names[f]));
                    if (n < 0) {
                        reply_error("DSGetFieldANSIValueA");
                        free(out.p);
                        return;
                    }
                    tok_bytes(&out, abuf, (size_t)n);
                } else {
                    GetCtx c = {h, names[f]};
                    int n = fetch_w(g_field, &c);
                    if (n < 0) {
                        reply_error("DSGetFieldANSIValueW");
                        free(out.p);
                        return;
                    }
                    tok_wtext(&out, wbuf, (size_t)n);
                }
            }
            returned++;
            // DSEOF reports 1 already on the last row, so step by count instead.
            if (r + 1 < total && returned < count && pDSNext(h) == -1) {
                reply_error("DSNext");
                free(out.p);
                return;
            }
        }
    }
    reply_ok();
    tok_int(&resp, returned);
    tok_int(&resp, total);
    if (out.len) buf_put(&resp, out.p, out.len);
    free(out.p);
}

static void dispatch(const char *cmd) {
    if (!strcmp(cmd, "PING")) {
        reply_ok();
        buf_str(&resp, " PONG");
    } else if (!strcmp(cmd, "VERSION")) {
        wchar_t v[256] = {0};
        pGetEconnectVersion(v, 255);
        reply_ok();
        tok_wtext(&resp, v, wcsnlen(v, 255));
    } else if (!strcmp(cmd, "CONNECT")) {
        // CONNECT <server> <port> <user> <password>; returns OK 1, or for bad credentials
        // "OK0 <code> <text> <context>" carrying the library's last error text (may be "-")
        if (!want(4)) return;
        int r = pConnectW(W(0), W(1), W(2), W(3));
        SecureZeroMemory(args[3].data, args[3].len);
        if (r == -1) {
            reply_error("Connect");
            return;
        }
        if (r == 0) {
            // Rejected login: also return whatever error text the library has (may be empty).
            reply_error("Connect");
            memcpy(resp.p, "OK0", 3);  // "ERR <code> <text> <ctx>" -> "OK0 <code> <text> <ctx>"
            return;
        }
        reply_ok();
        tok_int(&resp, r);
    } else if (!strcmp(cmd, "DISCONNECT")) {
        void_int_call(pDisconnect, "Disconnect");
    } else if (!strcmp(cmd, "CREATEDS")) {
        if (!want(1)) return;
        H h = pCreateDSW(W(0));
        if (h == -1 || h == 0) {
            reply_error("CreateDS");
            return;
        }
        reply_ok();
        tok_int(&resp, (long long)h);
    } else if (!strcmp(cmd, "DESTROY")) ds_int_call(pDSDestroy, "DSDestroy");
    else if (!strcmp(cmd, "OPEN")) ds_int_call(pDSOpen, "DSOpen");
    else if (!strcmp(cmd, "OPENEMPTY")) ds_int_call(pDSOpenEmpty, "DSOpenEmpty");
    else if (!strcmp(cmd, "CLOSE")) ds_int_call(pDSClose, "DSClose");
    else if (!strcmp(cmd, "ACTIVE")) ds_int_call(pDSActive, "DSActive");
    else if (!strcmp(cmd, "FIRST")) ds_int_call(pDSFirst, "DSFirst");
    else if (!strcmp(cmd, "LAST")) ds_int_call(pDSLast, "DSLast");
    else if (!strcmp(cmd, "NEXT")) ds_int_call(pDSNext, "DSNext");
    else if (!strcmp(cmd, "PRIOR")) ds_int_call(pDSPrior, "DSPrior");
    else if (!strcmp(cmd, "EOF")) ds_int_call(pDSEOF, "DSEOF");
    else if (!strcmp(cmd, "BOF")) ds_int_call(pDSBOF, "DSBOF");
    else if (!strcmp(cmd, "ISEMPTY")) ds_int_call(pDSIsEmpty, "DSIsEmpty");
    else if (!strcmp(cmd, "COUNT")) ds_int_call(pDSRecordCount, "DSRecordCount");
    else if (!strcmp(cmd, "RECNO")) ds_int_call(pDSRecNo, "DSRecNo");
    else if (!strcmp(cmd, "INSERT")) ds_int_call(pDSInsert, "DSInsert");
    else if (!strcmp(cmd, "APPEND")) ds_int_call(pDSAppend, "DSAppend");
    else if (!strcmp(cmd, "DUPLICATE")) ds_int_call(pDSDuplicateRow, "DSDuplicateRow");
    else if (!strcmp(cmd, "EDIT")) ds_int_call(pDSEdit, "DSEdit");
    else if (!strcmp(cmd, "POST")) ds_int_call(pDSPost, "DSPost");
    else if (!strcmp(cmd, "CANCEL")) ds_int_call(pDSCancel, "DSCancel");
    else if (!strcmp(cmd, "DELETE")) ds_int_call(pDSDelete, "DSDelete");
    else if (!strcmp(cmd, "REFRESH")) ds_int_call(pDSRefresh, "DSRefresh");
    else if (!strcmp(cmd, "RECACCESS")) ds_int_call(pDSGetRecAccessType, "DSGetRecAccessType");
    else if (!strcmp(cmd, "STARTTRAN")) void_int_call(pStartTran, "StartTran");
    else if (!strcmp(cmd, "COMMIT")) void_int_call(pCommitTran, "CommitTran");
    else if (!strcmp(cmd, "ROLLBACK")) void_int_call(pRollbackTran, "RollbackTran");
    else if (!strcmp(cmd, "SETPARAM")) {
        // SETPARAM <h> <name> <value>
        if (!want(3)) return;
        if (pDSSetParamW(HANDLE_ARG(0), W(1), W(2), WLEN(2)) == -1) {
            reply_error("DSSetParam");
            return;
        }
        reply_ok();
    } else if (!strcmp(cmd, "GETPARAM") || !strcmp(cmd, "GET") || !strcmp(cmd, "GETDISPLAY") ||
               !strcmp(cmd, "EVAL")) {
        // GETPARAM <h> <name> | GET <h> <field> | GETDISPLAY <h> <field> | EVAL <h> <expr>
        if (!want(2)) return;
        GetCtx c = {HANDLE_ARG(0), W(1)};
        wgetter g = !strcmp(cmd, "GETPARAM") ? g_param : !strcmp(cmd, "GET") ? g_field
                  : !strcmp(cmd, "EVAL") ? g_eval : g_fieldval;
        int n = fetch_w(g, &c);
        if (n < 0) {
            reply_error(!strcmp(cmd, "GETPARAM") ? "DSGetParam" : !strcmp(cmd, "EVAL") ? "DSEvalExpr"
                        : !strcmp(cmd, "GET") ? "DSGetFieldANSIValue" : "DSGetFieldValue");
            return;
        }
        reply_ok();
        tok_wtext(&resp, wbuf, (size_t)n);
    } else if (!strcmp(cmd, "GETB")) {
        // GETB <h> <field>  -> raw bytes via the A variant
        if (!want(2)) return;
        int n = fetch_a(HANDLE_ARG(0), to_ansi(W(1)));
        if (n < 0) {
            reply_error("DSGetFieldANSIValueA");
            return;
        }
        reply_ok();
        tok_bytes(&resp, abuf, (size_t)n);
    } else if (!strcmp(cmd, "SET")) {
        // SET <h> <field> <text>
        if (!want(3)) return;
        if (pDSSetFieldANSIValueW(HANDLE_ARG(0), W(1), W(2), WLEN(2)) == -1) {
            reply_error("DSSetFieldANSIValue");
            return;
        }
        reply_ok();
    } else if (!strcmp(cmd, "SETB")) {
        // SETB <h> <field> <bytes>
        // DSSetFieldANSIValueA is unusable for binary data: it cuts the value at the first NUL
        // byte and the rest of the declared size is filled with whatever follows in memory.
        // What works (verified byte-exact, NUL bytes included): the Unicode variant, with each
        // byte decoded through the process ANSI code page - the library converts it back.
        if (!want(3)) return;
        if (!acp_roundtrips()) {
            reply_proto_error("binary write refused: the process ANSI code page does not map all 256 byte values one-to-one, so the bytes would be altered");
            return;
        }
        int n = (int)args[2].len;
        wchar_t *w = malloc(((size_t)n + 1) * sizeof(wchar_t));
        if (!w) die("out of memory");
        int wn = n ? MultiByteToWideChar(CP_ACP, 0, args[2].data, n, w, n) : 0;
        if (wn != n) {
            free(w);
            reply_proto_error("binary write refused: ANSI code page conversion changed the length");
            return;
        }
        w[n] = 0;
        int r = pDSSetFieldANSIValueW(HANDLE_ARG(0), W(1), w, n);
        free(w);
        if (r == -1) {
            reply_error("DSSetFieldANSIValue (binary)");
            return;
        }
        reply_ok();
    } else if (!strcmp(cmd, "FIELDACCESS")) {
        if (!want(2)) return;
        int r = pDSGetFieldAccessTypeW(HANDLE_ARG(0), W(1));
        if (r == -1) {
            reply_error("DSGetFieldAccessType");
            return;
        }
        reply_ok();
        tok_int(&resp, r);
    } else if (!strcmp(cmd, "GOTO")) {
        // GOTO <h> <"ic,u">  -> OK 1 (found) / OK 0 (not found)
        if (!want(2)) return;
        int r = pDSGotoRowW(HANDLE_ARG(0), W(1));
        if (r == -1) {
            reply_error("DSGotoRow");
            return;
        }
        reply_ok();
        tok_int(&resp, r);
    } else if (!strcmp(cmd, "MACRO")) {
        // MACRO <macro id> <param>  -> OK <result text> <truncated 0/1>
        // Not retried with a bigger buffer: that would run the macro a second time.
        if (!want(2)) return;
        int cap = 1 << 23;
        wbuf_ensure(cap);
        int n = pCallMacroASW(W(0), W(1), WLEN(1), wbuf, wcap);
        if (n == -1) {
            reply_error("CallMacroAS");
            return;
        }
        if (n < 0) n = 0;
        int truncated = n >= wcap - 1;
        if (n > wcap) n = wcap;
        reply_ok();
        tok_wtext(&resp, wbuf, (size_t)n);
        tok_int(&resp, truncated);
    } else if (!strcmp(cmd, "ROWS")) {
        cmd_rows();
    } else {
        reply_proto_error("unknown command");
    }
}

// ------------------------------------------------------------------ main loop
static char *line;
static size_t line_cap;

// Read one line (without the terminator) from stdin; returns 0 at end of input.
static int read_line(void) {
    size_t len = 0;
    int c;
    while ((c = getchar()) != EOF) {
        if (c == '\n') break;
        if (len + 2 >= line_cap) {
            line_cap = line_cap ? line_cap * 2 : 1 << 16;
            line = realloc(line, line_cap);
            if (!line) die("out of memory");
        }
        line[len++] = (char)c;
    }
    if (c == EOF && len == 0) return 0;
    if (!line) {
        line_cap = 16;
        line = malloc(line_cap);
    }
    if (len && line[len - 1] == '\r') len--;
    line[len] = 0;
    return 1;
}

int wmain(int argc, wchar_t **argv) {
    // Keep the protocol channel private: duplicate stdout for ourselves and point the
    // process's stdout at stderr, so nothing the DLL might print can corrupt responses.
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    int fd = _dup(_fileno(stdout));
    if (fd < 0) die("cannot duplicate stdout");
    proto = _fdopen(fd, "wb");
    if (!proto) die("cannot open protocol channel");
    _dup2(_fileno(stderr), _fileno(stdout));
    SetStdHandle(STD_OUTPUT_HANDLE, GetStdHandle(STD_ERROR_HANDLE));
    setvbuf(stdin, NULL, _IOFBF, 1 << 16);

    load_dll(argc > 1 ? argv[1] : NULL);
    fprintf(stderr, "qi-bridge: EConnect.dll loaded\n");
    fflush(stderr);

    while (read_line()) {
        // Tokenize.
        char *save = NULL;
        char *cmd = strtok_r(line, " ", &save);
        if (!cmd) continue;
        nargs = 0;
        int bad = 0;
        for (char *t = strtok_r(NULL, " ", &save); t; t = strtok_r(NULL, " ", &save)) {
            if (nargs >= MAXARGS) {
                bad = 1;
                break;
            }
            // Integer arguments (handles, counts) are sent as "i<decimal>"; 'i' is not a
            // hex digit, so they can never be confused with hex-encoded data.
            if (t[0] == 'i') {
                args[nargs].data = t + 1;
                args[nargs].len = strlen(t + 1);
                nargs++;
                continue;
            }
            if (!decode_token(t, &args[nargs])) {
                bad = 1;
                break;
            }
            nargs++;
        }
        if (bad) reply_proto_error("malformed request");
        else if (!strcmp(cmd, "QUIT")) {
            reply_ok();
            send_response();
            break;
        } else dispatch(cmd);
        send_response();
    }
    return 0;
}
