// Dump one field of every row of a data slice as raw bytes (ANSI variant of the API),
// one file per record: <outdir>/<ic>_<u>.bin
// Build: x86_64-w64-mingw32-gcc -O1 -o dump.exe dump.c
// Run:   dump.exe <server> <port> <DSID> <field> <outdir> [max]   (QI_USER/QI_PASS/QI_FILTER from env)
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int (*fn_connect)(const char *, const char *, const char *, const char *);
typedef int (*fn_void)(void);
typedef intptr_t (*fn_createds)(const char *);
typedef int (*fn_ds)(intptr_t);
typedef int (*fn_get)(intptr_t, const char *, char *, int);
typedef int (*fn_set)(intptr_t, const char *, const char *, int);
static HMODULE dll;
static FARPROC need(const char *n) { FARPROC p = GetProcAddress(dll, n); if (!p) { fprintf(stderr, "missing %s\n", n); exit(2); } return p; }
int main(int argc, char **argv) {
    if (argc < 6) return 2;
    dll = LoadLibraryA("EConnect.dll");
    if (!dll) return 2;
    fn_connect Connect = (fn_connect)need("ConnectA");
    fn_void Disconnect = (fn_void)need("Disconnect");
    fn_createds CreateDS = (fn_createds)need("CreateDSA");
    fn_ds DSOpen = (fn_ds)need("DSOpen"), DSClose = (fn_ds)need("DSClose"), DSDestroy = (fn_ds)need("DSDestroy"),
          DSRecordCount = (fn_ds)need("DSRecordCount"), DSNext = (fn_ds)need("DSNext");
    fn_get Get = (fn_get)need("DSGetFieldANSIValueA");
    fn_set SetParam = (fn_set)need("DSSetParamA");
    int (*ErrText)(char *, int) = (void *)need("GetLastErrTextA");
    int max = argc > 6 ? atoi(argv[6]) : 1000000;
    if (Connect(argv[1], argv[2], getenv("QI_USER"), getenv("QI_PASS")) != 1) { printf("connect failed\n"); return 1; }
    intptr_t ds = CreateDS(argv[3]);
    const char *flt = getenv("QI_FILTER");
    if (flt && *flt) SetParam(ds, "FILTER", flt, (int)strlen(flt));
    if (ds <= 0 || DSOpen(ds) < 0) { char e[2048] = {0}; ErrText(e, 2047); printf("open failed: %s\n", e); Disconnect(); return 1; }
    int total = DSRecordCount(ds), written = 0, empty = 0;
    static char buf[64 * 1024 * 1024];
    for (int i = 0; i < total && i < max; i++) {
        char ic[64] = {0}, u[64] = {0}, path[1024];
        int n = Get(ds, "ic", ic, 63); if (n >= 0) ic[n] = 0;
        n = Get(ds, "u", u, 63); if (n >= 0) u[n] = 0;
        int len = Get(ds, argv[4], buf, sizeof buf);
        if (len > 0) {
            snprintf(path, sizeof path, "%s\\%s_%s.bin", argv[5], ic, u);
            FILE *f = fopen(path, "wb");
            if (f) { fwrite(buf, 1, len, f); fclose(f); written++; }
        } else empty++;
        if (i + 1 < total && DSNext(ds) < 0) break;
    }
    printf("records %d, written %d, empty %d\n", total, written, empty);
    DSClose(ds); DSDestroy(ds); Disconnect();
    return 0;
}
