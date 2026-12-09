"""Where the QI password comes from: plain env var, or Windows Credential Manager.

Configuration (environment of the MCP server entry in claude_desktop_config.json):
  QI_PASS       plain password (old way, still supported; has priority when set)
  QI_PASS_REF   reference to a stored secret, today only  "wincred:<target name>"
                e.g. "wincred:QI-MCP/qi-11460" – a *generic* credential in the Windows
                Credential Manager (Ovládací panely → Správce pověření → Pověření systému Windows).
                The setup (--setup) creates it; by hand:  cmdkey /generic:QI-MCP/qi-11460 /user:<jméno> /pass

The Credential Manager is accessed through advapi32 via ctypes (no extra dependency, nothing to
bundle). The password blob is UTF-16-LE, the same encoding `cmdkey` and Windows itself use.
Nothing in this module logs or prints a password.
"""
from __future__ import annotations

import os
import re
import sys

TARGET_PREFIX = "QI-MCP/"
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")


class CredentialError(Exception):
    """The password could not be obtained; the message is Czech and safe to show."""


def valid_name(name: str) -> bool:
    """Name of a server entry in claude_desktop_config.json (also part of the credential target)."""
    return bool(_NAME_RE.match(name or ""))


def target_for(name: str) -> str:
    return TARGET_PREFIX + name


def ref_for(name: str) -> str:
    return "wincred:" + target_for(name)


def parse_ref(ref: str) -> tuple[str, str]:
    """'wincred:QI-MCP/qi' -> ('wincred', 'QI-MCP/qi'). Raises CredentialError for unknown schemes."""
    scheme, sep, rest = (ref or "").strip().partition(":")
    if not sep or not rest.strip():
        raise CredentialError(f"QI_PASS_REF má neplatný tvar {ref!r}; očekává se např. \"wincred:QI-MCP/qi\".")
    scheme = scheme.lower()
    if scheme != "wincred":
        raise CredentialError(f"QI_PASS_REF: nepodporované úložiště {scheme!r}; podporováno je jen \"wincred\".")
    return scheme, rest.strip()


# ------------------------------------------------------------ Windows Credential Manager (ctypes)
if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
    import ctypes
    from ctypes import wintypes

    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2
    ERROR_NOT_FOUND = 1168

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    _advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    _CredReadW = _advapi.CredReadW
    _CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
    _CredReadW.restype = wintypes.BOOL
    _CredWriteW = _advapi.CredWriteW
    _CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
    _CredWriteW.restype = wintypes.BOOL
    _CredDeleteW = _advapi.CredDeleteW
    _CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _CredDeleteW.restype = wintypes.BOOL
    _CredFree = _advapi.CredFree
    _CredFree.argtypes = [ctypes.c_void_p]
    _CredFree.restype = None

    def wincred_read(target: str) -> tuple[str | None, str] | None:
        """(user, password) of a generic credential, or None when it does not exist."""
        p = ctypes.POINTER(_CREDENTIALW)()
        if not _CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
            err = ctypes.get_last_error()
            if err == ERROR_NOT_FOUND:
                return None
            raise CredentialError(f"Čtení pověření {target!r} ze Správce pověření Windows selhalo (chyba {err}).")
        try:
            c = p.contents
            blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
            try:
                password = blob.decode("utf-16-le")
            except UnicodeDecodeError:
                password = blob.decode("utf-8")
            return c.UserName, password
        finally:
            _CredFree(p)

    def wincred_write(target: str, user: str, password: str) -> None:
        blob = password.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob) if blob else None
        cred = _CREDENTIALW()
        cred.Type = CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.Comment = "QI MCP server – heslo k aplikačnímu serveru QI"
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)) if buf is not None else None
        cred.Persist = CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = user
        if not _CredWriteW(ctypes.byref(cred), 0):
            raise CredentialError(f"Uložení pověření {target!r} do Správce pověření Windows selhalo "
                                  f"(chyba {ctypes.get_last_error()}).")

    def wincred_delete(target: str) -> bool:
        if _CredDeleteW(target, CRED_TYPE_GENERIC, 0):
            return True
        if ctypes.get_last_error() == ERROR_NOT_FOUND:
            return False
        raise CredentialError(f"Smazání pověření {target!r} selhalo (chyba {ctypes.get_last_error()}).")
else:
    def wincred_read(target: str):  # noqa: D401 - same signature as on Windows
        raise CredentialError("Správce pověření Windows je dostupný jen ve Windows; nastavte QI_PASS.")

    def wincred_write(target: str, user: str, password: str) -> None:
        raise CredentialError("Správce pověření Windows je dostupný jen ve Windows.")

    def wincred_delete(target: str) -> bool:
        raise CredentialError("Správce pověření Windows je dostupný jen ve Windows.")


def available() -> bool:
    return sys.platform == "win32"


def resolve(environ=None, reader=None) -> tuple[str, str]:
    """(password, source) for the server. source is a short Czech label for qi_session_info
    ('proměnná QI_PASS' / 'Správce pověření Windows: QI-MCP/qi'). Raises CredentialError."""
    environ = os.environ if environ is None else environ
    reader = reader or wincred_read
    if environ.get("QI_PASS"):
        return environ["QI_PASS"], "proměnná QI_PASS (prostý text v konfiguraci)"
    ref = environ.get("QI_PASS_REF", "").strip()
    if not ref:
        raise CredentialError("Chybí heslo: nastavte QI_PASS_REF (např. \"wincred:QI-MCP/qi\") nebo QI_PASS. "
                              "Nejjednodušší je spustit znovu setup.bat.")
    _scheme, target = parse_ref(ref)
    found = reader(target)
    if found is None:
        raise CredentialError(f"Ve Správci pověření Windows chybí pověření {target!r}. Spusťte setup.bat "
                              f"(s --name podle položky v konfiguraci), nebo ho založte příkazem: "
                              f"cmdkey /generic:{target} /user:<jméno> /pass")
    _user, password = found
    if not password:
        raise CredentialError(f"Pověření {target!r} ve Správci pověření Windows nemá vyplněné heslo.")
    return password, f"Správce pověření Windows: {target}"
