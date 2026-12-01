# PyInstaller spec: one-file qi-mcp.exe = Python MCP server + qi-bridge.exe as a data file.
# EConnect.dll is NOT bundled: it comes from the customer's QI installation (QI_ECONNECT_DIR).
# Build from the server directory:  pyinstaller packaging\qi-mcp.spec
import os
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

# mcp.cli needs optional extras (typer) and mcp.server.fastmcp is a v1 stub that raises on import.
skip = ("mcp.cli", "mcp.server.fastmcp")
hidden = (collect_submodules("mcp", filter=lambda n: not n.startswith(skip))
          + collect_submodules("mcp_types") + collect_submodules("qi_mcp"))
datas = [(os.path.join(ROOT, "bridge", "qi-bridge.exe"), "bridge")]
for dist in ("mcp", "mcp-types", "pydantic", "pydantic-core"):
    datas += copy_metadata(dist)

a = Analysis(
    [os.path.join(ROOT, "run_server.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "mcp.cli", "mcp.server.fastmcp"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="qi-mcp",
    console=True,  # stdio transport needs a console-subsystem executable
    upx=False,
    runtime_tmpdir=None,
)
