// Write raw bytes into one field of one record, guarded by a compare with the expected current value.
// Build: x86_64-w64-mingw32-gcc -O1 -o put.exe put.c
// Run:   put.exe <server> <port> <DSID> <rowid "ic,u"> <field> <expected.bin> <new.bin> <readback.bin>
//        (QI_USER / QI_PASS from the environment)
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int (*fn_connect)(const char *, const char *, const char *, const char *);
typedef int (*fn_void)(void);
typedef intptr_t (*fn_createds)(const char *);
typedef int (*fn_ds)(intptr_t);
typedef int (*fn_goto)(intptr_t, const char *);
typedef int (*fn_get)(intptr_t, const char *, char *, int);
typedef int (*fn_set)(intptr_t, const char *, const char *, int);
static HMODULE dll;
static int (*ErrText)(char *, int);
static int (*ErrCode)(void);
static FARPROC need(const char *n) { FARPROC p = GetProcAddress(dll, n); if (!p) { fprintf(stderr, "missing %s\n", n); exit(2); } return p; }
static char *slurp(const char *path, int *len) {
    FILE *f = fopen(path, "rb"); if (!f) { printf("cannot read %s\n", path); exit(2); }
    fseek(f, 0, SEEK_END); *len = ftell(f); fseek(f, 0, SEEK_SET);
    char *b = malloc(*len + 1); fread(b, 1, *len, f); fclose(f); return b;
}
// Print the complete server error, never shortened.
static void fail(const char *what) {
    static char e[1 << 20];
    int code = ErrCode();
    int n = ErrText(e, sizeof e - 1);
    if (n < 0) n = 0;
    e[n] = 0;
    printf("%s FAILED (code %d):\n%s\n", what, code, e);
}
int main(int argc, char **argv) {
    if (argc < 9) return 2;
    dll = LoadLibraryA("EConnect.dll"); if (!dll) return 2;
    fn_connect Connect = (fn_connect)need("ConnectA");
    fn_void Disconnect = (fn_void)need("Disconnect");
    fn_createds CreateDS = (fn_createds)need("CreateDSA");
    fn_ds DSOpen = (fn_ds)need("DSOpen"), DSClose = (fn_ds)need("DSClose"), DSDestroy = (fn_ds)need("DSDestroy"),
          DSEdit = (fn_ds)need("DSEdit"), DSPost = (fn_ds)need("DSPost"), DSCancel = (fn_ds)need("DSCancel"),
          DSRefresh = (fn_ds)need("DSRefresh");
    fn_goto GotoRow = (fn_goto)need("DSGotoRowA");
    fn_get Get = (fn_get)need("DSGetFieldANSIValueA");
    fn_set Set = (fn_set)need("DSSetFieldANSIValueA");
    ErrText = (void *)need("GetLastErrTextA"); ErrCode = (void *)need("GetLastErr");
    int explen, newlen; char *expected = slurp(argv[6], &explen), *newval = slurp(argv[7], &newlen);
    static char buf[64 * 1024 * 1024];
    int rc = 1;
    if (Connect(argv[1], argv[2], getenv("QI_USER"), getenv("QI_PASS")) != 1) { fail("Connect"); return 1; }
    intptr_t ds = CreateDS(argv[3]);
    if (ds <= 0) { fail("CreateDS"); Disconnect(); return 1; }
    if (DSOpen(ds) < 0) { fail("DSOpen"); goto done; }
    int g = GotoRow(ds, argv[4]);
    if (g < 0) { fail("DSGotoRow"); goto done; }
    if (g == 0) { printf("row %s not found\n", argv[4]); goto done; }
    int len = Get(ds, argv[5], buf, sizeof buf);
    if (len < 0) { fail("read current value"); goto done; }
    if (len != explen || memcmp(buf, expected, len) != 0) { printf("current value differs from expected (%d vs %d bytes); nothing written\n", len, explen); goto done; }
    if (DSEdit(ds) < 0) { fail("DSEdit"); goto done; }
    if (Set(ds, argv[5], newval, newlen) < 0) { fail("DSSetFieldANSIValue"); DSCancel(ds); goto done; }
    if (DSPost(ds) < 0) { fail("DSPost"); DSCancel(ds); goto done; }
    printf("posted %d bytes\n", newlen);
    if (DSRefresh(ds) < 0) { fail("DSRefresh"); goto done; }
    if (GotoRow(ds, argv[4]) != 1) { printf("row not found after refresh\n"); goto done; }
    len = Get(ds, argv[5], buf, sizeof buf);
    if (len < 0) { fail("read back"); goto done; }
    FILE *f = fopen(argv[8], "wb"); fwrite(buf, 1, len, f); fclose(f);
    printf("read back %d bytes: %s\n", len, (len == newlen && memcmp(buf, newval, len) == 0) ? "identical to what was written" : "DIFFERENT from what was written");
    rc = 0;
done:
    DSClose(ds); DSDestroy(ds); Disconnect();
    return rc;
}
