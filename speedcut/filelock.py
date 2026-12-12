"""파일 잠금: macOS·Linux는 fcntl.flock, Windows는 LockFileEx를 사용합니다."""

from __future__ import annotations

import os

if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _FAIL_IMMEDIATELY = 0x1
    _EXCLUSIVE = 0x2
    _LOCK_VIOLATION = 33
    _OFFSET = 0x7FFFFFFE  # 파일 내용과 겹치지 않도록 먼 위치의 1바이트를 잠급니다.

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.DWORD, ctypes.POINTER(_Overlapped)]
    _kernel32.LockFileEx.restype = wintypes.BOOL
    _kernel32.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                       ctypes.POINTER(_Overlapped)]
    _kernel32.UnlockFileEx.restype = wintypes.BOOL

    def _parts(file):
        overlapped = _Overlapped()
        overlapped.Offset = _OFFSET
        return wintypes.HANDLE(msvcrt.get_osfhandle(file.fileno())), overlapped

    def lock(file, exclusive: bool = True, wait: bool = True) -> None:
        """파일 객체를 닫을 때까지 유지되는 잠금을 겁니다. wait=False에서 쥐고 있는 곳이 있으면 BlockingIOError입니다."""
        handle, overlapped = _parts(file)
        flags = (_EXCLUSIVE if exclusive else 0) | (0 if wait else _FAIL_IMMEDIATELY)
        if not _kernel32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
            code = ctypes.get_last_error()
            if not wait and code == _LOCK_VIOLATION:
                raise BlockingIOError(code, "다른 곳에서 잠금을 쥐고 있습니다.")
            raise OSError(code, "파일 잠금을 걸지 못했습니다.")

    def unlock(file) -> None:
        handle, overlapped = _parts(file)
        if not _kernel32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(overlapped)):
            raise OSError(ctypes.get_last_error(), "파일 잠금을 풀지 못했습니다.")
else:
    import fcntl

    def lock(file, exclusive: bool = True, wait: bool = True) -> None:
        """파일 객체를 닫을 때까지 유지되는 잠금을 겁니다. wait=False에서 쥐고 있는 곳이 있으면 BlockingIOError입니다."""
        fcntl.flock(file, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if wait else fcntl.LOCK_NB))

    def unlock(file) -> None:
        fcntl.flock(file, fcntl.LOCK_UN)
