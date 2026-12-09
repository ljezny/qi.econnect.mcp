# QI MCP server – "virtual QI developer"

Local MCP server (stdio) for Claude Desktop on macOS. It gives the model read/write access to the
QI information system through the vendor's `EConnect.dll`, which runs under Wine.

```
Claude Desktop ──stdio/MCP──> qi_mcp (Python, .venv)
                                 │  one request per line, hex-encoded args
                                 └──> wine qi-bridge.exe (C, long-lived) ──> EConnect.dll ──> QI app server
```

## Layout

| Path | What |
|---|---|
| `bridge/qi-bridge.c` | Windows worker. Holds the single EConnect session; exposes DLL-level primitives (CONNECT, CREATEDS, SETPARAM, OPEN, ROWS, GOTO, GET/GETB, SET/SETB, EDIT/APPEND/POST/CANCEL/DELETE, STARTTRAN/COMMIT/ROLLBACK, EVAL, MACRO …). Protocol is documented at the top of the file. |
| `bridge/build.sh` | Builds `qi-bridge.exe` with `x86_64-w64-mingw32-gcc`. |
| `qi_mcp/bridge.py` | Spawns the bridge under Wine (sets WINEPREFIX etc.), logs in, serializes calls, restarts on death. |
| `qi_mcp/qi.py` | QI domain layer: metadata lookups (cached field names per slice), reads, guarded writes. |
| `qi_mcp/server.py` | MCP tools + Czech server instructions. |
| `qi_mcp/dfm.py` | Copy of `probe/dfm.py` (lossless binary DFM ⇄ text). |
| `qi_mcp/setup.py` | `--setup` mode: asks for server/login, verifies the login, merges `mcpServers.qi` into the Claude Desktop config. |
| `run_server.py` | Entry point for Claude Desktop (works from any cwd); `run_server.py --setup` runs the setup. |
| `requirements.txt` | Pinned dependencies (from the tested venv) + `pywin32` on Windows. |
| `packaging/qi-mcp.spec` | PyInstaller spec: one-file console exe `qi-mcp(.exe)`, bundles `bridge/qi-bridge.exe` as data. |
| `packaging/build_windows.bat` | Windows build: compiles the bridge (if MinGW gcc is on PATH), venv, PyInstaller, `release\` folder. |
| `packaging/setup.bat`, `packaging/README-windows.txt` | Shipped in the Windows release for the end user (Czech). |
| `tests/mcp_e2e.py` | End-to-end test over real MCP stdio JSON-RPC against the dev server (`QI_E2E_EXE=<frozen exe>` tests a PyInstaller build). |
| `tests/test_setup.py` | Non-interactive `--setup` against the dev server, writing only to a temp config. |
| `tests/test_platform.py` | Unit checks of the Wine vs. native-Windows launch selection (no server needed). |

## Setup

```sh
cd /cesta/k/qi.econnect.mcp/server
bridge/build.sh                                   # only if qi-bridge.c changed
/opt/homebrew/bin/python3.12 -m venv .venv && .venv/bin/pip install "mcp>=2.3,<3"
```

Configuration is environment-only: `QI_SERVER`, `QI_PORT`, `QI_USER`, and the password as `QI_PASS` (plain) or
`QI_PASS_REF` (`wincred:<target>`, Windows Credential Manager, see `qi_mcp/credentials.py`); optional `QI_PROFILE`
(entry name shown by `qi_session_info`), `QI_MODE` (`dev` default / `readonly` = writing tools refuse; any other
value is treated as `readonly`), optional
`QI_ECONNECT_DIR` (default `/cesta/k/qi.econnect.mcp/EConnect_pack`), `QI_WINEPREFIX` (default `~/.wine-qi`),
`QI_WINE` (default `/opt/homebrew/bin/wine`), `QI_LOG_LEVEL`. The Wine variables (`WINEARCH`, `WINEDEBUG`,
`MVK_CONFIG_LOG_LEVEL`, `WINEDLLOVERRIDES`) are set by the server itself for the bridge process. The password
is sent to the bridge over its stdin pipe, never logged and not passed in the child's environment. Logs go
to stderr only.

## Claude Desktop

Add to `~/Library/Application Support/Claude/claude_desktop_config.json` (merge into `mcpServers`), then
restart Claude Desktop:

```json
{
  "mcpServers": {
    "qi": {
      "command": "/cesta/k/qi.econnect.mcp/server/.venv/bin/python",
      "args": ["/cesta/k/qi.econnect.mcp/server/run_server.py"],
      "env": {
        "QI_SERVER": "qi.example.cz",
        "QI_PORT": "42444",
        "QI_USER": "<jméno>",
        "QI_PASS": "<heslo>",
        "QI_ECONNECT_DIR": "/cesta/k/qi.econnect.mcp/EConnect_pack",
        "QI_WINEPREFIX": "/Users/<vy>/.wine-qi",
        "PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
      }
    }
  }
}
```

## Setup mode (any OS)

`python run_server.py --setup` (or `qi-mcp.exe --setup`) asks in Czech for server address, port (default
42444), user name and password (hidden), verifies the login by starting the bridge (prints the EConnect
version and the login account, or the verbatim error with an offer to re-enter), then merges an
`mcpServers.qi` entry into the Claude Desktop config (Windows: `%LOCALAPPDATA%\Claude-Data\claude_<id>\claude_desktop_config.json` for the packaged/Store app when that folder exists, otherwise `%APPDATA%\Claude\claude_desktop_config.json`;
macOS `~/Library/Application Support/Claude/claude_desktop_config.json`). All other content is preserved,
a timestamped backup (`….json.backup-YYYYmmdd-HHMMSS`) is made first, missing folders/files are created, and an
invalid JSON file is refused untouched. The entry's command is the running exe (frozen) or this venv's python +
`run_server.py`; env gets `QI_SERVER/QI_PORT/QI_USER/QI_PASS` (+ `QI_ECONNECT_DIR` only if non-default; on macOS
also `PATH`). Then restart Claude Desktop completely.
Non-interactive: `--server HOST --port 42444 --user NAME --password-env VAR [--econnect-dir DIR]
[--name ENTRY] [--store-password wincred|config] [--mode dev|readonly] [--config-path FILE] [--no-pause]`.
`--name` (default `qi`) writes `mcpServers.<name>` and leaves other entries alone, so several QI databases can be
configured side by side; entries other than `qi` get `QI_AUTO_UPDATE=0` (they share one exe, and the updater also
takes a lock file `qi-mcp.update.lock` next to the exe). On Windows the password goes to the Credential Manager
(`QI-MCP/<name>`) and the entry gets `QI_PASS_REF` unless `--store-password config`. On Windows the console waits for a key at the end unless `--no-pause`.

## Windows (native, no Wine) – UNTESTED

On `sys.platform == "win32"` the server starts `qi-bridge.exe` directly: no Wine and no Wine variables;
the bridge gets the EConnect folder as its argument, loads `<dir>\EConnect.dll` by full path and adds the
folder to the DLL search path (so `libcrypto-3-x64.dll` / `libssl-3-x64.dll` come from the same place). The
worker is started without a console window. MCP stdio is UTF-8 (the SDK wraps it); stderr is reconfigured
to UTF-8.

Prerequisites: 64-bit Windows 10/11, Claude Desktop, network access to the QI application server, and a
**64-bit EConnect.dll of the same version as the application server** (plus its OpenSSL DLLs) – it is
**not** bundled in the exe.

Release layout (what CI produces, see `packaging/build_windows.bat`):
```
QI-MCP\
  qi-mcp.exe            one-file PyInstaller build (Python server + qi-bridge.exe)
  setup.bat             runs qi-mcp.exe --setup, then pause
  README-windows.txt    Czech instructions for the end user
  econnect\             EConnect.dll, libcrypto-3-x64.dll, libssl-3-x64.dll
```
Env vars: same as above. `QI_ECONNECT_DIR` defaults to `<folder of qi-mcp.exe>\econnect` (when not frozen:
`<server folder>\econnect`); if EConnect.dll is not there the server fails with a Czech message naming the
expected path. It can point to a QI client installation folder instead (EConnect.dll lives next to Client.exe).

Claude Desktop config on Windows (`%APPDATA%\Claude\claude_desktop_config.json`; `--setup` writes this):
```json
{
  "mcpServers": {
    "qi": {
      "command": "C:\\QI-MCP\\qi-mcp.exe",
      "args": [],
      "env": {
        "QI_SERVER": "qi-server.example.local",
        "QI_PORT": "42444",
        "QI_USER": "uzivatel",
        "QI_PASS": "heslo"
      }
    }
  }
}
```
Without the exe: `"command": "C:\\QI-MCP\\.venv-win\\Scripts\\python.exe", "args": ["C:\\QI-MCP\\run_server.py"]`
(+ `"QI_ECONNECT_DIR"` if the DLL is not in `econnect\` next to `run_server.py`).
The password is stored in plain text in that config file.

Build on a Windows runner (from the `server` folder):
```bat
rem (a) the bridge, MinGW-w64 gcc (e.g. MSYS2 mingw-w64-x86_64-gcc, or x86_64-w64-mingw32-gcc):
gcc -O2 -Wall -municode -o bridge\qi-bridge.exe bridge\qi-bridge.c
rem (b) the exe (Python 3.12 x64):
py -3.12 -m venv .venv-win
.venv-win\Scripts\python -m pip install -r requirements.txt "pyinstaller>=6.10,<7"
.venv-win\Scripts\pyinstaller --noconfirm --clean --distpath dist --workpath build packaging\qi-mcp.spec
rem -> dist\qi-mcp.exe ; or run packaging\build_windows.bat which does all of this and assembles release\
```

## Tools

Read-only (`readOnlyHint`): `qi_session_info`, `qi_search_classes`, `qi_describe_class`, `qi_search_slices`,
`qi_describe_slice`, `qi_read_data`, `qi_get_record`, `qi_get_binary_field`, `qi_eval_expr`,
`qi_search_forms`, `qi_describe_form`, `qi_get_layout`, `qi_search_macros`, `qi_get_macro`,
`qi_search_macro_reference`.
Writes: `qi_insert_record`, `qi_update_record`, `qi_save_layout`, `qi_save_macro`;
destructive (`destructiveHint`): `qi_delete_record`, `qi_run_macro`.

Behaviour worth knowing:
- **Errors** from EConnect / the application server are returned complete and unmodified (full
  `GetLastErrTextW` text incl. MessageID, Main message, Detail message; the buffer grows until the message
  fits). Note that `GetLastErr` returns `-1` here; the real MessageID is inside the text.
- **Writes** are one closed unit: `StartTran → DSEdit/DSAppend/DSDelete → set fields → DSPost → CommitTran`;
  on any error the original error is captured first, then `DSCancel` + `RollbackTran`, and the result lists
  the steps done and the cleanup outcome. Optional guards: `expected_values`, `expected_sha256` (layouts),
  `expected_source` (macros). After a successful write the record is re-read and compared.
- **Reads** never shorten values. Results are paged (`limit`/`offset`, `next_offset`), stop at ~150k chars
  per call (whole records only, with an explicit note). Key plumbing columns, rich-text "(Značky)" twins and
  empty values are omitted by default and the result says so; flags bring them back. Enum fields get an
  extra `… (význam)` key decoded from the slice field's enum texts/values in 906,0 (only when the text and
  value lists have the same length). Binary fields (type 6) are shown as size; fetch with
  `qi_get_binary_field` / `qi_get_layout`.
- **Passwords**: field `645,0` (909,0 Heslo) and any slice field named "Heslo…" are shown as `<skryto>`,
  refused by `qi_get_binary_field`; writes to `645,0` and expressions mentioning it are refused.
- Layouts are listed per form via 916,0 with the logged-in account (909,0 row where 644,0 = QI_USER).
- Field metadata (906,0) is cached per process; restart the MCP server after changing slice definitions.
- Searching macro source text (`like` over ~31k macros) takes ~15 s.

## Testing

```sh
QI_SERVER=qi.example.cz QI_PORT=42444 QI_USER=<jméno> QI_PASS=… .venv/bin/python tests/mcp_e2e.py
```

Also: `tests/test_setup.py` (same env vars; temp config only) and `tests/test_platform.py` (no server).
`QI_E2E_EXE=dist/qi-mcp .venv/bin/python tests/mcp_e2e.py` runs the e2e suite against a PyInstaller build.

The test talks raw JSON-RPC to `run_server.py` (initialize → tools/list → tools/call). The only write it
attempts is saving foreign layout 6565398,10, which must be refused with MessageID 12825,0; it then checks
the layout is byte-identical to `backup/915_6565398_10.original.bin`. It also kills the bridge process and
checks that the next call restarts it.

## Not done / out of scope

- **Success path of all write tools is untested** (no test records may be created on the shared dev server).
  The code follows the verified error path, but insert/update/delete/save-macro/run-macro have never
  committed anything. In particular, creating a new macro or class through the generic insert may need
  additional mandatory fields that are not known yet.
- Copying a foreign form/layout as an own variant – the mechanism is not known yet; not implemented.
- HTTP transport / OAuth – not implemented (stdio only).
- **Native Windows mode and the Windows PyInstaller build are untested** (no Windows machine available).
  What was verified: launch-path selection (unit test), the bridge's DLL-directory loading (run under Wine
  from a foreign cwd with a `Z:\…` directory argument), and the same PyInstaller spec built and passing the
  full e2e suite on macOS.
- Enum decoding relies on the comma-separated enum lists in 906,0; texts that themselves contain commas
  would break the pairing, in which case no decoding is shown.
