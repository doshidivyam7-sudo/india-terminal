"""Secrets kept on disk encrypted with Windows' own per-user protection (DPAPI). Only your Windows account on
this computer can decrypt them; another account, or a copy of the file on another machine, sees only gibberish.
Stored values look like "dpapi:<base64>". Plain values still load, and are encrypted the next time they are saved."""
import base64
import ctypes
import ctypes.wintypes as wt

PREFIX = "dpapi:"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _out(b: _Blob) -> bytes:
    data = ctypes.string_at(b.pbData, b.cbData)
    ctypes.windll.kernel32.LocalFree(b.pbData)
    return data


def protect(text: str) -> str:
    if not text or text.startswith(PREFIX):
        return text
    src, dst = _blob(text.encode("utf-8")), _Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), "India Terminal", None, None, None, 0x1, ctypes.byref(dst)):
        raise OSError("Windows could not encrypt the secret")
    return PREFIX + base64.b64encode(_out(dst)).decode("ascii")


def reveal(value: str) -> str:
    if not value or not value.startswith(PREFIX):
        return value
    src, dst = _blob(base64.b64decode(value[len(PREFIX):])), _Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(dst)):
        raise OSError("This secret was encrypted by another Windows account or computer; enter it again")
    return _out(dst).decode("utf-8")
