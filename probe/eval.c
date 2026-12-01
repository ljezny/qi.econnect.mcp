// Evaluate macro-language expressions through DSEvalExpr on an open data slice.
// Build: x86_64-w64-mingw32-gcc -O1 -municode -o eval.exe eval.c
// Run:   eval.exe <server> <port> <DSID> <expr> [<expr>...]   (QI_USER / QI_PASS from the environment)
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <wchar.h>
typedef int (*fn_connect)(const wchar_t *, const wchar_t *, const wchar_t *, const wchar_t *);
typedef int (*fn_get)(intptr_t, const wchar_t *, wchar_t *, int);
static void put(const wchar_t *s) { static char u[1 << 20]; WideCharToMultiByte(CP_UTF8, 0, s, -1, u, sizeof u, NULL, NULL); fputs(u, stdout); }
int wmain(int argc, wchar_t **argv) {
    if (argc < 5) return 2;
    HMODULE dll = LoadLibraryW(L"EConnect.dll"); if (!dll) return 2;
    fn_connect Connect = (fn_connect)GetProcAddress(dll, "Connect");
    int (*Disconnect)(void) = (void *)GetProcAddress(dll, "Disconnect");
    intptr_t (*CreateDS)(const wchar_t *) = (void *)GetProcAddress(dll, "CreateDS");
    int (*DSOpen)(intptr_t) = (void *)GetProcAddress(dll, "DSOpen");
    int (*DSDestroy)(intptr_t) = (void *)GetProcAddress(dll, "DSDestroy");
    fn_get Eval = (fn_get)GetProcAddress(dll, "DSEvalExpr");
    int (*ErrText)(wchar_t *, int) = (void *)GetProcAddress(dll, "GetLastErrText");
    wchar_t user[256] = {0}, pass[256] = {0};
    GetEnvironmentVariableW(L"QI_USER", user, 255); GetEnvironmentVariableW(L"QI_PASS", pass, 255);
    if (Connect(argv[1], argv[2], user, pass) != 1) { printf("connect failed\n"); return 1; }
    intptr_t ds = CreateDS(argv[3]);
    static wchar_t buf[1 << 18];
    if (ds <= 0 || DSOpen(ds) < 0) { int n = ErrText(buf, 262143); buf[n > 0 ? n : 0] = 0; printf("open failed: "); put(buf); printf("\n"); Disconnect(); return 1; }
    for (int i = 4; i < argc; i++) {
        int n = Eval(ds, argv[i], buf, 262143);
        put(argv[i]); printf("  =>  ");
        if (n < 0) { n = ErrText(buf, 262143); buf[n > 0 ? n : 0] = 0; printf("ERROR: "); put(buf); }
        else { buf[n] = 0; put(buf); }
        printf("\n");
    }
    DSDestroy(ds); Disconnect();
    return 0;
}
