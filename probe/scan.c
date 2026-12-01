// Scan a range of DSIDs "<n>,<u>" for existence; for each hit open it empty and print its field list.
// Build: x86_64-w64-mingw32-gcc -O1 -municode -o scan.exe scan.c
// Run:   scan.exe <server> <port> <from> <to> <u>      (QI_USER / QI_PASS from environment)
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <wchar.h>
typedef int (*fn_connect)(const wchar_t *, const wchar_t *, const wchar_t *, const wchar_t *);
typedef int (*fn_void)(void);
typedef intptr_t (*fn_createds)(const wchar_t *);
typedef int (*fn_ds)(intptr_t);
typedef int (*fn_ds_get)(intptr_t, const wchar_t *, wchar_t *, int);
int wmain(int argc, wchar_t **argv) {
    SetConsoleOutputCP(CP_UTF8);
    if (argc < 6) return 2;
    HMODULE dll = LoadLibraryW(L"EConnect.dll");
    if (!dll) return 2;
    fn_connect Connect = (fn_connect)GetProcAddress(dll, "Connect");
    fn_void Disconnect = (fn_void)GetProcAddress(dll, "Disconnect");
    fn_createds CreateDS = (fn_createds)GetProcAddress(dll, "CreateDS");
    fn_ds DSOpenEmpty = (fn_ds)GetProcAddress(dll, "DSOpenEmpty"), DSClose = (fn_ds)GetProcAddress(dll, "DSClose"),
          DSDestroy = (fn_ds)GetProcAddress(dll, "DSDestroy");
    fn_ds_get DSGetParam = (fn_ds_get)GetProcAddress(dll, "DSGetParam");
    fn_ds DSOpen = (fn_ds)GetProcAddress(dll, "DSOpen"), DSRecordCount = (fn_ds)GetProcAddress(dll, "DSRecordCount");
    int (*DSSetParam)(intptr_t, const wchar_t *, const wchar_t *, int) = (void *)GetProcAddress(dll, "DSSetParam");
    wchar_t spec[256] = {0};
    GetEnvironmentVariableW(L"QI_SPECWHERE", spec, 255);
    wchar_t user[256] = {0}, pass[256] = {0};
    GetEnvironmentVariableW(L"QI_USER", user, 255);
    GetEnvironmentVariableW(L"QI_PASS", pass, 255);
    if (Connect(argv[1], argv[2], user, pass) != 1) { printf("connect failed\n"); return 1; }
    int from = _wtoi(argv[3]), to = _wtoi(argv[4]);
    static wchar_t fields[65536];
    static char utf8[262144];
    for (int i = from; i <= to; i++) {
        wchar_t id[64];
        swprintf(id, 64, L"%d,%ls", i, argv[5]);
        intptr_t ds = CreateDS(id);
        if (ds == -1 || ds == 0) continue;
        int n = -1;
        if (spec[0]) {
            // Report only slices that contain the given row ID(s).
            int cnt = -1;
            if (DSSetParam(ds, L"SPECWHERE", spec, (int)wcslen(spec)) >= 0 && DSOpen(ds) >= 0) {
                cnt = DSRecordCount(ds);
                DSClose(ds);
            }
            if (cnt > 0) { printf("%d,%ls\tcontains %d\n", i, argv[5], cnt); fflush(stdout); }
            DSDestroy(ds);
            continue;
        }
        if (DSOpenEmpty(ds) >= 0) {
            n = DSGetParam(ds, L"FIELDLIST", fields, 65535);
            if (n >= 0) fields[n] = 0;
            DSClose(ds);
        }
        if (n < 0) fields[0] = 0;
        for (wchar_t *p = fields; *p; p++) if (*p == L'\r') *p = L' '; else if (*p == L'\n') *p = L' ';
        WideCharToMultiByte(CP_UTF8, 0, fields, -1, utf8, sizeof utf8, NULL, NULL);
        printf("%d,%ls\t%s\n", i, argv[5], n < 0 ? "<cannot open>" : utf8);
        fflush(stdout);
        DSDestroy(ds);
    }
    Disconnect();
    return 0;
}
