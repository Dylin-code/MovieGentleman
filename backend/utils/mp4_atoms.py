"""
Lightweight MP4 top-level atom (box) parsing utilities.
"""

import os
import struct
from typing import Optional, Tuple


def mp4_top_level_atom_summary(
    file_path: str, max_boxes: int = 20000, max_scan_bytes: int = 128 * 1024 * 1024
) -> dict:
    """
    Lightweight MP4 top-level atom scan.
    Returns offsets for a few atoms and whether the file appears fragmented (has 'moof').
    """
    try:
        file_size = os.path.getsize(file_path)
        moov_offset: Optional[int] = None
        mdat_offset: Optional[int] = None
        moof_offset: Optional[int] = None
        sidx_offset: Optional[int] = None
        mfra_offset: Optional[int] = None

        with open(file_path, "rb") as f:
            offset = 0
            boxes_seen = 0
            while offset + 8 <= file_size and boxes_seen < max_boxes and offset <= max_scan_bytes:
                f.seek(offset)
                header = f.read(8)
                if len(header) < 8:
                    break
                size32, typ = struct.unpack(">I4s", header)
                typ_str = typ.decode("ascii", errors="ignore")

                header_size = 8
                size = int(size32)
                if size == 1:
                    ext = f.read(8)
                    if len(ext) < 8:
                        break
                    size = int(struct.unpack(">Q", ext)[0])
                    header_size = 16
                elif size == 0:
                    size = file_size - offset

                if size < header_size:
                    break

                if typ_str == "moov" and moov_offset is None:
                    moov_offset = offset
                if typ_str == "mdat" and mdat_offset is None:
                    mdat_offset = offset
                if typ_str == "moof" and moof_offset is None:
                    moof_offset = offset
                if typ_str == "sidx" and sidx_offset is None:
                    sidx_offset = offset
                if typ_str == "mfra" and mfra_offset is None:
                    mfra_offset = offset

                if moov_offset is not None and mdat_offset is not None and moof_offset is not None:
                    break

                offset += size
                boxes_seen += 1

        return {
            "file_size": file_size,
            "moov_offset": moov_offset,
            "mdat_offset": mdat_offset,
            "moof_offset": moof_offset,
            "sidx_offset": sidx_offset,
            "mfra_offset": mfra_offset,
            "is_fragmented": moof_offset is not None,
        }
    except OSError:
        return {
            "file_size": None,
            "moov_offset": None,
            "mdat_offset": None,
            "moof_offset": None,
            "sidx_offset": None,
            "mfra_offset": None,
            "is_fragmented": False,
        }


def mp4_top_level_atom_offsets(file_path: str, max_boxes: int = 2000) -> Tuple[Optional[int], Optional[int]]:
    """Return (moov_offset, mdat_offset)."""
    s = mp4_top_level_atom_summary(file_path, max_boxes=max_boxes, max_scan_bytes=64 * 1024 * 1024)
    return s.get("moov_offset"), s.get("mdat_offset")


def is_probably_faststart_mp4(
    file_path: str,
    max_boxes: int = 2000,
    max_moov_offset_bytes: int = 4 * 1024 * 1024,
) -> bool:
    """
    Consider an MP4 "faststart" only if moov exists, appears before mdat,
    and is near the start of the file (default <= 4 MB).
    """
    moov_offset, mdat_offset = mp4_top_level_atom_offsets(file_path, max_boxes=max_boxes)
    if moov_offset is None:
        return False
    if moov_offset > max_moov_offset_bytes:
        return False
    if mdat_offset is None:
        return True
    return moov_offset < mdat_offset
