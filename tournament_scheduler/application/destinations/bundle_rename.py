"""No-replace installation primitive. Unsupported platforms fail before replacement."""
from __future__ import annotations

import ctypes
import errno
import os
import sys
from pathlib import Path


def rename_new(source: Path, target: Path) -> None:
    """Atomically rename without replacing even an empty directory appearing concurrently."""
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, "renameat2", None)
        if rename is None:
            raise OSError(errno.ENOSYS, "no-replace rename unavailable")
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(target))
    elif sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(os.fsencode(source), os.fsencode(target), 4):  # RENAME_EXCL
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(target))
    elif sys.platform == "win32":
        os.rename(source, target)  # Windows rename refuses an existing destination
    else:
        raise OSError(errno.ENOTSUP, "atomic no-replace bundle rename unavailable on this platform")
