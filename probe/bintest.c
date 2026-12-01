// Test how binary data survives DSSetFieldANSIValue variants. Everything happens inside a
// transaction on a NEW record of slice 915,0 and is ALWAYS rolled back - nothing is kept.
// Build: x86_64-w64-mingw32-gcc -O1 -municode -o bintest.exe bintest.c
// Run:   bintest.exe <server> <port> <file.bin>      (QI_USER / QI_PASS from the environment)
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
typedef intptr_t H;
static HMODULE dll;
static int (*ErrText)(wchar_t *, int);
static FARPROC need(const char *n) { FARPROC p = GetProcAddress(dll, n); if (!p) { fprintf(stderr, "missing %s\n", n); exit(2); } return p; }
static void err(const char *what) {
    static wchar_t e[1 << 16]; static char u[1 << 18];
    int n = ErrText(e, 65535); e[n > 0 ? n : 0] = 0;
    WideCharToMultiByte(CP_UTF8, 0, e, -1, u, sizeof u, NULL, NULL);
    printf("  %s FAILED: %s\n", what, u);
}
int wmain(int argc, wchar_t **argv) {
    if (argc < 4) return 2;
    dll = LoadLibraryW(L"EConnect.dll"); if (!dll) return 2;
    int (*Connect)(const wchar_t *, const wchar_t *, const wchar_t *, const wchar_t *) = (void *)need("Connect");
    int (*Disconnect)(void) = (void *)need("Disconnect");
    int (*StartTran)(void) = (void *)need("StartTran"), (*RollbackTran)(void) = (void *)need("RollbackTran");
    H (*CreateDS)(const wchar_t *) = (void *)need("CreateDS");
    int (*DSOpen)(H) = (void *)need("DSOpen"), (*DSOpenEmpty)(H) = (void *)need("DSOpenEmpty"), (*DSAppend)(H) = (void *)need("DSAppend"),
        (*DSPost)(H) = (void *)need("DSPost"), (*DSCancel)(H) = (void *)need("DSCancel"), (*DSDestroy)(H) = (void *)need("DSDestroy"),
        (*DSRecordCount)(H) = (void *)need("DSRecordCount");
    int (*SetParam)(H, const wchar_t *, const wchar_t *, int) = (void *)need("DSSetParam");
    int (*SetW)(H, const wchar_t *, const wchar_t *, int) = (void *)need("DSSetFieldANSIValueW");
    int (*SetA)(H, const char *, const char *, int) = (void *)need("DSSetFieldANSIValueA");
    int (*GetA)(H, const char *, char *, int) = (void *)need("DSGetFieldANSIValueA");
    ErrText = (void *)need("GetLastErrText");

    FILE *f = _wfopen(argv[3], L"rb"); if (!f) { printf("cannot read input\n"); return 2; }
    static unsigned char data[8 << 20]; int len = (int)fread(data, 1, sizeof data, f); fclose(f);
    int first_nul = -1; for (int i = 0; i < len; i++) if (!data[i]) { first_nul = i; break; }
    printf("input: %d bytes, first NUL byte at offset %d\n", len, first_nul);

    wchar_t user[256] = {0}, pass[256] = {0};
    GetEnvironmentVariableW(L"QI_USER", user, 255); GetEnvironmentVariableW(L"QI_PASS", pass, 255);
    if (Connect(argv[1], argv[2], user, pass) != 1) { printf("connect failed\n"); return 1; }
    if (StartTran() < 0) { err("StartTran"); Disconnect(); return 1; }

    static wchar_t wide[8 << 20]; for (int i = 0; i < len; i++) wide[i] = data[i];   // one UTF-16 unit per byte
    static char back[16 << 20];
    static wchar_t acp[8 << 20]; int acplen = MultiByteToWideChar(CP_ACP, 0, (const char *)data, len, acp, 8 << 20);
    printf("process ANSI code page: %u; ACP-decoded length %d units\n", GetACP(), acplen);
    const wchar_t *names[3] = {L"MCP bintest A (rollback)", L"MCP bintest W (rollback)", L"MCP bintest ACP (rollback)"};
    const char *labels[3] = {"DSSetFieldANSIValueA(raw bytes)", "DSSetFieldANSIValueW(one UTF-16 unit per byte)", "DSSetFieldANSIValueW(bytes decoded with the ANSI code page)"};
    wchar_t only[8] = {0}; GetEnvironmentVariableW(L"QI_METHOD", only, 7);   // run a single method: 0, 1 or 2
    for (int m = 0; m < 3; m++) {
        if (only[0] && _wtoi(only) != m) continue;
        printf("method %s:\n", labels[m]);
        H ds = CreateDS(L"915,0");
        if (ds <= 0 || DSOpenEmpty(ds) < 0) { err("open empty 915,0"); continue; }
        if (DSAppend(ds) < 0) { err("DSAppend"); DSDestroy(ds); continue; }
        if (SetW(ds, L"684,0", names[m], (int)wcslen(names[m])) < 0) { err("set name"); DSCancel(ds); DSDestroy(ds); continue; }
        int r = m == 0 ? SetA(ds, "685,0", (const char *)data, len) : m == 1 ? SetW(ds, L"685,0", wide, len) : SetW(ds, L"685,0", acp, acplen);
        if (r < 0) { err("set binary"); DSCancel(ds); DSDestroy(ds); continue; }
        if (DSPost(ds) < 0) { err("DSPost"); DSCancel(ds); DSDestroy(ds); continue; }
        // Read it back from the server through a second data set.
        H rd = CreateDS(L"915,0");
        if (rd <= 0) { err("CreateDS for read-back"); DSDestroy(ds); continue; }
        wchar_t flt[256]; swprintf(flt, 256, L"\"684,0\" = '%ls'", names[m]);
        SetParam(rd, L"FILTER", flt, (int)wcslen(flt));
        if (DSOpen(rd) < 0) { err("reopen"); DSDestroy(rd); DSDestroy(ds); continue; }
        int cnt = DSRecordCount(rd);
        int n = cnt > 0 ? GetA(rd, "685,0", back, sizeof back) : -2;
        int diff = -1; for (int i = 0; i < len && i < n; i++) if ((unsigned char)back[i] != data[i]) { diff = i; break; }
        printf("  posted; records found %d; read back %d bytes; %s", cnt, n,
               (n == len && diff < 0) ? "IDENTICAL\n" : "DIFFERENT");
        if (!(n == len && diff < 0)) {
            int d = diff < 0 ? (n < len ? n : len) : diff, nd = 0;
            for (int i = 0; i < len && i < n; i++) nd += (unsigned char)back[i] != data[i];
            printf(" (first differing offset %d: wrote %02x, got %02x; %d bytes differ in total)\n", d, data[d], (unsigned char)back[d], nd);
        }
        DSDestroy(rd); DSDestroy(ds);
    }
    printf("RollbackTran: %s\n", RollbackTran() < 0 ? "FAILED" : "ok");
    // Confirm nothing was kept.
    H chk = CreateDS(L"915,0");
    const wchar_t *flt = L"\"684,0\" like 'MCP bintest%'";
    SetParam(chk, L"FILTER", flt, (int)wcslen(flt));
    if (DSOpen(chk) >= 0) printf("test records left after rollback: %d\n", DSRecordCount(chk)); else err("check open");
    DSDestroy(chk);
    Disconnect();
    return 0;
}
