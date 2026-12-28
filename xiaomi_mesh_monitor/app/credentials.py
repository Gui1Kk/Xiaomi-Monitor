"""Encrypted router password storage via Windows Credential Manager."""

from __future__ import annotations

import ctypes
import ipaddress
import re
import sys
from ctypes import wintypes

_TARGET_PREFIX = "XiaomiMeshMonitor:router:"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


def _validate_router_ip(ip: str) -> str:
    try:
        address = ipaddress.ip_address(ip.strip())
    except ValueError as exc:
        raise ValueError(f"invalid router IP address: {ip!r}") from exc
    if not isinstance(address, ipaddress.IPv4Address) or not address.is_private or address.is_link_local:
        raise ValueError("router address must be a private non-link-local IPv4 address")
    return str(address)


def normalize_mac(mac: str | None) -> str | None:
    """Canonical MAC, or ``None`` when the device identity is unknown."""
    cleaned = (mac or "").strip().replace("-", ":").casefold()
    if cleaned == "00:00:00:00:00:00" or not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", cleaned):
        return None
    return cleaned


if sys.platform == "win32":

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

    _PCREDENTIALW = ctypes.POINTER(_CREDENTIALW)
    _PPCREDENTIALW = ctypes.POINTER(_PCREDENTIALW)

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi32.CredWriteW.argtypes = [_PCREDENTIALW, wintypes.DWORD]
    _advapi32.CredWriteW.restype = wintypes.BOOL
    _advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_PCREDENTIALW),
    ]
    _advapi32.CredReadW.restype = wintypes.BOOL
    _advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _advapi32.CredDeleteW.restype = wintypes.BOOL
    _advapi32.CredEnumerateW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(_PPCREDENTIALW),
    ]
    _advapi32.CredEnumerateW.restype = wintypes.BOOL
    _advapi32.CredFree.argtypes = [ctypes.c_void_p]
    _advapi32.CredFree.restype = None


class CredentialStore:
    """Stores router passwords exclusively in Windows Credential Manager.

    Each entry is bound to the router MAC: the same private IP on another
    network is a different device and must never receive the password.
    """

    @property
    def available(self) -> bool:
        return sys.platform == "win32"

    @staticmethod
    def _target(ip: str) -> str:
        return f"{_TARGET_PREFIX}{_validate_router_ip(ip)}"

    def __repr__(self) -> str:
        return f"CredentialStore(available={self.available!r})"

    def get_password(self, ip: str, mac: str | None) -> str | None:
        target = self._target(ip)
        identity = normalize_mac(mac)
        if not self.available or identity is None:
            return None
        cred_ptr = _PCREDENTIALW()
        if not _advapi32.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(cred_ptr)):
            return None
        try:
            cred = cred_ptr.contents
            if cred.Comment != identity:
                return None
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return None
            raw = ctypes.string_at(cred.CredentialBlob, size)
            try:
                return raw.decode("utf-16-le")
            except UnicodeDecodeError:
                return None
        finally:
            _advapi32.CredFree(cred_ptr)

    def set_password(self, ip: str, mac: str | None, password: str) -> bool:
        target = self._target(ip)
        identity = normalize_mac(mac)
        if not self.available or not password or identity is None:
            return False
        blob = password.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = _CREDENTIALW()
        cred.Flags = 0
        cred.Type = _CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.Comment = identity
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
        cred.AttributeCount = 0
        cred.Attributes = None
        cred.TargetAlias = None
        cred.UserName = "admin"
        return bool(_advapi32.CredWriteW(ctypes.byref(cred), 0))

    def delete_password(self, ip: str) -> bool:
        target = self._target(ip)
        if not self.available:
            return False
        return bool(_advapi32.CredDeleteW(target, _CRED_TYPE_GENERIC, 0))

    def clear_all(self) -> int:
        if not self.available:
            return 0
        count = wintypes.DWORD(0)
        creds_ptr = _PPCREDENTIALW()
        if not _advapi32.CredEnumerateW(
            f"{_TARGET_PREFIX}*",
            0,
            ctypes.byref(count),
            ctypes.byref(creds_ptr),
        ):
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return 0
            raise ctypes.WinError(err)
        targets: list[str] = []
        try:
            for index in range(int(count.value)):
                entry = creds_ptr[index]
                if entry and entry.contents.TargetName:
                    targets.append(str(entry.contents.TargetName))
        finally:
            _advapi32.CredFree(creds_ptr)
        removed = 0
        for target in targets:
            if _advapi32.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
                removed += 1
        return removed


__all__ = ["CredentialStore", "normalize_mac"]
