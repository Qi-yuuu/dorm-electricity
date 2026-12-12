"""Opt-in Windows Credential Manager entry for one WebView2 account.

Only the host consumes a saved password. The desktop checks the entry's
metadata, replaces it on explicit request or removes it.
"""

import ctypes as C
import hashlib
import os
from ctypes import wintypes as W

from .config import validate_student


_GENERIC = 1
_LOCAL_MACHINE = 2  # Same Windows user on this computer, across logons.
_NOT_FOUND = 1168
_MAX_BLOB = 5 * 512


class _Credential(C.Structure):
    _fields_ = [
        ("Flags", W.DWORD), ("Type", W.DWORD),
        ("TargetName", W.LPWSTR), ("Comment", W.LPWSTR),
        ("LastWritten", W.FILETIME), ("CredentialBlobSize", W.DWORD),
        ("CredentialBlob", C.c_void_p), ("Persist", W.DWORD),
        ("AttributeCount", W.DWORD), ("Attributes", C.c_void_p),
        ("TargetAlias", W.LPWSTR), ("UserName", W.LPWSTR),
    ]


if os.name == "nt":
    _api = C.WinDLL("advapi32", use_last_error=True)
    _api.CredReadW.argtypes = W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(C.POINTER(_Credential))
    _api.CredReadW.restype = W.BOOL
    _api.CredFree.argtypes = (C.c_void_p,)
    _api.CredFree.restype = None
    _api.CredWriteW.argtypes = C.POINTER(_Credential), W.DWORD
    _api.CredWriteW.restype = W.BOOL
    _api.CredDeleteW.argtypes = W.LPCWSTR, W.DWORD, W.DWORD
    _api.CredDeleteW.restype = W.BOOL


def _target(student_id: str) -> str:
    validate_student(student_id)
    if os.name != "nt":
        raise OSError("自动登录需要 Windows 凭据管理器。")
    # Match the WebView2 profile name and webview_host/CampusCredential.cs.
    return "ECNUDormElectricity/WebView2/" + hashlib.sha256(student_id.encode()).hexdigest()


def has_login(student_id: str) -> bool:
    if not student_id:
        return False
    target = _target(student_id)
    pointer = C.POINTER(_Credential)()
    if not _api.CredReadW(target, _GENERIC, 0, C.byref(pointer)):
        error = C.get_last_error()
        if error == _NOT_FOUND:
            return False
        raise C.WinError(error)
    try:
        entry = pointer.contents
        size = entry.CredentialBlobSize
        return (entry.Persist == _LOCAL_MACHINE and entry.UserName == student_id
                and bool(entry.CredentialBlob) and 0 < size <= _MAX_BLOB and size % 2 == 0)
    finally:
        if pointer.contents.CredentialBlob:
            C.memset(pointer.contents.CredentialBlob, 0, pointer.contents.CredentialBlobSize)
        _api.CredFree(pointer)


def save_login(student_id: str, password: str) -> None:
    target = _target(student_id)
    if not isinstance(password, str) or not password or any(c in password for c in "\0\r\n"):
        raise ValueError("请输入有效的校园账号密码。")
    # Windows wchar_t is UTF-16. The blob excludes the trailing NUL.
    buffer = C.create_unicode_buffer(password)
    try:
        size = C.sizeof(buffer) - C.sizeof(C.c_wchar)
        if size > _MAX_BLOB:
            raise ValueError("密码过长，无法保存至 Windows 凭据管理器。")
        entry = _Credential(Type=_GENERIC, TargetName=target, UserName=student_id,
                            Persist=_LOCAL_MACHINE, CredentialBlobSize=size,
                            CredentialBlob=C.addressof(buffer))
        if not _api.CredWriteW(C.byref(entry), 0):
            raise C.WinError(C.get_last_error())
    finally:
        C.memset(buffer, 0, C.sizeof(buffer))


def delete_login(student_id: str) -> None:
    if not student_id:
        return
    target = _target(student_id)
    if not _api.CredDeleteW(target, _GENERIC, 0):
        error = C.get_last_error()
        if error != _NOT_FOUND:
            raise C.WinError(error)
