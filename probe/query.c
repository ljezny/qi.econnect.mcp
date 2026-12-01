// Generic EConnect data-slice reader for exploration.
//
// Build: x86_64-w64-mingw32-gcc -O1 -municode -o query.exe query.c
// Run from the directory holding EConnect.dll:
//   query.exe <server> <port> <DSID>
// Environment:
//   QI_USER, QI_PASS   credentials
//   QI_FILTER          optional FILTER parameter
//   QI_ORDERBY         optional ORDERBY parameter
//   QI_PARAMS          optional slice parameters, "name=value|name=value"
//   QI_FIELDS          optional ';'-separated field names (default: all non-empty)
//   QI_MAX             max rows to print (default 20)
//   QI_FIELDLIST=1     print the slice's field list
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

typedef int (*fn_connect)(const wchar_t *, const wchar_t *, const wchar_t *, const wchar_t *);
typedef int (*fn_void)(void);
typedef int (*fn_buf)(wchar_t *, int);
typedef intptr_t (*fn_createds)(const wchar_t *);
typedef int (*fn_ds)(intptr_t);
typedef int (*fn_ds_get)(intptr_t, const wchar_t *, wchar_t *, int);
typedef int (*fn_ds_set)(intptr_t, const wchar_t *, const wchar_t *, int);

#define VAL_MAX 16384
#define LIST_MAX 262144

static HMODULE dll;
static fn_buf GetLastErrText;

static FARPROC need(const char *name) {
    FARPROC p = GetProcAddress(dll, name);
    if (!p) { fprintf(stderr, "missing export: %s\n", name); exit(2); }
    return p;
}

static void put_w(const wchar_t *s, int limit) {
    static char utf8[VAL_MAX * 4];
    static wchar_t cut[VAL_MAX];
    int n = (int)wcslen(s);
    if (limit > 0 && n > limit) n = limit;
    wcsncpy(cut, s, n);
    cut[n] = 0;
    for (int i = 0; i < n; i++)
        if (cut[i] == L'\r' || cut[i] == L'\n' || cut[i] == L'\t') cut[i] = L' ';
    WideCharToMultiByte(CP_UTF8, 0, cut, -1, utf8, sizeof utf8, NULL, NULL);
    fputs(utf8, stdout);
}

static void fail(const char *what) {
    static wchar_t buf[4096];
    buf[0] = 0;
    GetLastErrText(buf, 4095);
    printf("%s failed: ", what);
    put_w(buf, 0);
    printf("\n");
}

static wchar_t *env(const wchar_t *name) {
    static wchar_t bufs[8][8192];
    static int next;
    wchar_t *b = bufs[next++ % 8];
    b[0] = 0;
    GetEnvironmentVariableW(name, b, 8191);
    return b;
}

int wmain(int argc, wchar_t **argv) {
    SetConsoleOutputCP(CP_UTF8);
    if (argc < 4) { fprintf(stderr, "usage: query.exe <server> <port> <DSID>\n"); return 2; }
    dll = LoadLibraryW(L"EConnect.dll");
    if (!dll) { printf("LoadLibrary failed, Windows error %lu\n", GetLastError()); return 2; }
    GetLastErrText = (fn_buf)need("GetLastErrText");

    fn_connect Connect = (fn_connect)need("Connect");
    fn_void Disconnect = (fn_void)need("Disconnect");
    fn_createds CreateDS = (fn_createds)need("CreateDS");
    fn_ds DSOpen = (fn_ds)need("DSOpen"), DSClose = (fn_ds)need("DSClose"),
          DSDestroy = (fn_ds)need("DSDestroy"), DSRecordCount = (fn_ds)need("DSRecordCount"),
          DSNext = (fn_ds)need("DSNext"), DSEOF = (fn_ds)need("DSEOF");
    fn_ds_get DSGetParam = (fn_ds_get)need("DSGetParam"),
              DSGetField = (fn_ds_get)need("DSGetFieldANSIValue");
    fn_ds_set DSSetParam = (fn_ds_set)need("DSSetParam");

    wchar_t *user = env(L"QI_USER"), *pass = env(L"QI_PASS"), *filter = env(L"QI_FILTER"),
            *orderby = env(L"QI_ORDERBY"), *want = env(L"QI_FIELDS"), *maxs = env(L"QI_MAX");
    int max_rows = maxs[0] ? _wtoi(maxs) : 20;
    wchar_t wbuf[16] = {0};
    GetEnvironmentVariableW(L"QI_WIDTH", wbuf, 15);
    int width = wbuf[0] ? _wtoi(wbuf) : 400; // max characters printed per value
    wchar_t flist_flag[8] = {0};
    GetEnvironmentVariableW(L"QI_FIELDLIST", flist_flag, 7);

    int rc = Connect(argv[1], argv[2], user, pass);
    if (rc == 0) { printf("wrong user name or password\n"); return 1; }
    if (rc < 0) { fail("Connect"); return 1; }

    int status = 0;
    intptr_t ds = CreateDS(argv[3]);
    if (ds == -1 || ds == 0) { fail("CreateDS"); Disconnect(); return 1; }

    if (filter[0] && DSSetParam(ds, L"FILTER", filter, (int)wcslen(filter)) < 0) { fail("FILTER"); status = 1; }
    if (orderby[0] && DSSetParam(ds, L"ORDERBY", orderby, (int)wcslen(orderby)) < 0) { fail("ORDERBY"); status = 1; }

    // QI_PARAMS: "name=value" pairs separated by '|', sent as CRLF-separated PARAMS.
    wchar_t *params = env(L"QI_PARAMS");
    if (params[0]) {
        static wchar_t crlf[16384];
        int o = 0;
        for (wchar_t *c = params; *c; c++) {
            if (*c == L'|') { crlf[o++] = L'\r'; crlf[o++] = L'\n'; } else crlf[o++] = *c;
        }
        crlf[o] = 0;
        if (DSSetParam(ds, L"PARAMS", crlf, o) < 0) { fail("PARAMS"); status = 1; }
    }
    if (status == 0 && DSOpen(ds) < 0) { fail("DSOpen"); status = 1; }
    if (status == 0) {
        int total = DSRecordCount(ds);
        printf("records: %d\n", total);

        static wchar_t fields[LIST_MAX], work[LIST_MAX];
        fields[0] = 0;
        int fl = DSGetParam(ds, L"FIELDLIST", fields, LIST_MAX - 1);
        if (fl < 0) { fail("FIELDLIST"); fl = 0; }
        fields[fl] = 0;
        if (flist_flag[0] == L'1') {
            wcscpy(work, fields);
            printf("fields: ");
            put_w(work, 0);
            printf("\n");
        }

        const wchar_t *source = want[0] ? want : fields;
        const wchar_t *delims = want[0] ? L";" : L"\r\n";
        static wchar_t val[VAL_MAX];
        for (int row = 0; row < max_rows && row < total; row++) {
            printf("--- row %d\n", row + 1);
            wchar_t *ctx = NULL;
            wcscpy(work, source);
            for (wchar_t *f = wcstok(work, delims, &ctx); f; f = wcstok(NULL, delims, &ctx)) {
                val[0] = 0;
                int n = DSGetField(ds, f, val, VAL_MAX - 1);
                if (n < 0) { put_w(f, 0); printf(" = <error>\n"); continue; }
                if (n < VAL_MAX) val[n] = 0; // the DLL returns the length and does not terminate
                if (!val[0] && !want[0]) continue;
                put_w(f, 0);
                printf(" = ");
                put_w(val, width);
                printf("\n");
            }
            // DSEOF reports 1 already on the last row.
            if (DSEOF(ds) != 0 || DSNext(ds) < 0) break;
        }
        DSClose(ds);
    }
    DSDestroy(ds);
    Disconnect();
    return status;
}
