"""
Filesystem helpers: recycle-bin deletion, memory checks, filename normalisation.
"""

import ctypes
import os
import re
from typing import Optional

from ctypes import wintypes

# ---------------------------------------------------------------------------
# Bracket patterns used by strip_bracketed / normalize_code_from_name
# ---------------------------------------------------------------------------
_BRACKET_PATTERNS = [
    r"\[[^\]]*\]",   # [ ... ]
    r"【[^】]*】",     # 【 ... 】
    r"［[^］]*］",     # ［ ... ］
]


def recycle_path(path: str) -> Optional[str]:
    """Send *path* to the Windows Recycle Bin (or simply delete on non-Windows)."""
    if not path or not os.path.exists(path):
        return None
    if os.name != "nt":
        os.remove(path)
        return None

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.UINT),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", wintypes.LPVOID),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 0x0003
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMATION = 0x0010
    FOF_SILENT = 0x0004
    FOF_NOERRORUI = 0x0400
    flags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI

    from_buf = path + "\0\0"
    op = SHFILEOPSTRUCTW(
        hwnd=None,
        wFunc=FO_DELETE,
        pFrom=from_buf,
        pTo=None,
        fFlags=flags,
        fAnyOperationsAborted=False,
        hNameMappings=None,
        lpszProgressTitle=None,
    )
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted:
        raise OSError(f"Recycle failed with code {result}")
    return None


def get_available_memory_bytes() -> int:
    """Return available physical RAM on Windows (0 on failure / non-Windows)."""
    if os.name != "nt":
        return 0

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)) == 0:
        return 0
    return int(stat.ullAvailPhys)


def can_use_ram_for_faststart(file_size: int) -> bool:
    available = get_available_memory_bytes()
    needed = file_size * 2 + 64 * 1024 * 1024
    return available >= needed


def strip_bracketed(text: str) -> str:
    if not text:
        return ""
    cleaned = text
    for pattern in _BRACKET_PATTERNS:
        cleaned = re.sub(pattern, " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def normalize_code_from_name(name: str) -> Optional[str]:
    if not name:
        return None
    cleaned = strip_bracketed(name)
    if not cleaned:
        return None
    fc2 = re.search(r"\bFC2(?:-?PPV)?-?(\d{6,10})\b", cleaned, flags=re.IGNORECASE)
    if fc2:
        raw = fc2.group(0).upper()
        digits = fc2.group(1)
        if "PPV" in raw:
            return f"FC2-PPV-{digits}"
        return f"FC2-{digits}"

    general = re.search(r"\b([A-Z]{2,8})-?\s?(\d{3,5})\b", cleaned, flags=re.IGNORECASE)
    if general:
        prefix = general.group(1).upper()
        number = general.group(2)
        return f"{prefix}-{number}"
    return None
