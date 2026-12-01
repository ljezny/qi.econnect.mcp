// Minimal EConnect.dll probe: load the DLL, read its version, optionally
// connect to the QI application server and read one data slice.
//
// Build: x86_64-w64-mingw32-gcc -O1 -municode -o probe.exe probe.c
// Run (from the directory holding EConnect.dll so its dependencies resolve):
//   probe.exe                         -> load + version only
//   probe.exe <server> <port>         -> connect using QI_USER / QI_PASS env vars
//   probe.exe <server> <port> <DSID>  -> also open the data slice and dump the first rows
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <wchar.h>

typedef int (*fn_connect)(const wchar_t *, const wchar_t *, const wchar_t *, const wchar_t *);
typedef int (*fn_void)(void);
typedef int (*fn_buf)(wchar_t *, int);
typedef intptr_t (*fn_createds)(const wchar_t *);
typedef int (*fn_ds)(intptr_t);
typedef int (*fn_ds_get)(intptr_t, const wchar_t *, wchar_t *, int);

static HMODULE dll;
static fn_buf GetLastErrText;

static FARPROC need(const char *name) {
    FARPROC p = GetProcAddress(dll, name);
    if (!p) fprintf(stderr, "missing export: %s\n", name);
    return p;
}

static void print_w(const char *label, const wchar_t *s) {
    char utf8[8192];
    WideCharToMultiByte(CP_UTF8, 0, s, -1, utf8, sizeof utf8, NULL, NULL);
    printf("%s%s\n", label, utf8);
}

static void last_error(const char *what) {
    wchar_t buf[2048] = {0};
    if (GetLastErrText) GetLastErrText(buf, 2047);
    printf("%s failed\n", what);
    print_w("  error: ", buf);
}

int wmain(int argc, wchar_t **argv) {
    SetConsoleOutputCP(CP_UTF8);
    dll = LoadLibraryW(L"EConnect.dll");
    if (!dll) {
        printf("LoadLibrary failed, Windows error %lu\n", GetLastError());
        return 2;
    }
    printf("EConnect.dll loaded\n");

    GetLastErrText = (fn_buf)need("GetLastErrText");

    // Undocumented export; signature is a guess (buffer + size). Extra register
    // arguments are harmless on x64 if it actually takes none.
    FARPROC ver = need("GetEconnectVersion");
    if (ver) {
        wchar_t vbuf[256] = {0};
        intptr_t r = ((intptr_t (*)(wchar_t *, int))ver)(vbuf, 255);
        printf("GetEconnectVersion returned %lld (0x%llx)\n", (long long)r, (unsigned long long)r);
        if (vbuf[0]) print_w("  buffer: ", vbuf);
    }

    if (argc < 3) return 0;

    wchar_t user[256] = {0}, pass[256] = {0};
    GetEnvironmentVariableW(L"QI_USER", user, 255);
    GetEnvironmentVariableW(L"QI_PASS", pass, 255);
    if (!user[0]) {
        printf("QI_USER is not set; skipping Connect\n");
        return 0;
    }

    fn_connect Connect = (fn_connect)need("Connect");
    fn_void Disconnect = (fn_void)need("Disconnect");
    if (!Connect || !Disconnect) return 2;

    int rc = Connect(argv[1], argv[2], user, pass);
    printf("Connect returned %d\n", rc);
    if (rc == 0) { printf("  wrong user name or password\n"); return 1; }
    if (rc < 0) { last_error("Connect"); return 1; }

    if (argc >= 4) {
        fn_createds CreateDS = (fn_createds)need("CreateDS");
        fn_ds DSOpen = (fn_ds)need("DSOpen"), DSClose = (fn_ds)need("DSClose"),
              DSDestroy = (fn_ds)need("DSDestroy"), DSRecordCount = (fn_ds)need("DSRecordCount"),
              DSNext = (fn_ds)need("DSNext"), DSEOF = (fn_ds)need("DSEOF");
        fn_ds_get DSGetParam = (fn_ds_get)need("DSGetParam"),
                  DSGetField = (fn_ds_get)need("DSGetFieldANSIValue");

        intptr_t ds = CreateDS(argv[3]);
        if (ds == -1 || ds == 0) {
            last_error("CreateDS");
        } else if (DSOpen(ds) < 0) {
            last_error("DSOpen");
            DSDestroy(ds);
        } else {
            printf("record count: %d\n", DSRecordCount(ds));
            static wchar_t fields[65536];
            int n = DSGetParam(ds, L"FIELDLIST", fields, 65535);
            if (n < 0) last_error("DSGetParam(FIELDLIST)");
            else print_w("fields:\n", fields);

            // Dump up to 3 rows, non-empty fields only.
            // DSEOF reports 1 already on the last row, so test it after printing.
            for (int row = 0; row < 3 && DSRecordCount(ds) > 0; row++) {
                printf("row %d:\n", row + 1);
                wchar_t *ctx = NULL, copy[65536];
                wcscpy(copy, fields);
                int shown = 0;
                for (wchar_t *f = wcstok(copy, L"\r\n", &ctx); f;
                     f = wcstok(NULL, L"\r\n", &ctx), shown++) {
                    wchar_t val[4096] = {0};
                    char name[512];
                    WideCharToMultiByte(CP_UTF8, 0, f, -1, name, sizeof name, NULL, NULL);
                    if (DSGetField(ds, f, val, 4095) < 0) { printf("  %s = <error>\n", name); continue; }
                    if (!val[0]) continue;
                    printf("  %s = ", name);
                    print_w("", val);
                }
                if (DSEOF(ds) != 0 || DSNext(ds) < 0) break;
            }
            DSClose(ds);
            DSDestroy(ds);
        }
    }

    Disconnect();
    printf("disconnected\n");
    return 0;
}
