"""
Shared embedding serialisation helpers and small utilities used by
auto_tag_service, actress_service, and movie_service.
"""

import re
import struct
from typing import List, Optional


def float_list_to_bytes(vec: List[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *[float(x) for x in vec])


def bytes_to_float_tensor(blob: bytes):
    import torch  # type: ignore

    try:
        if hasattr(torch, "frombuffer"):
            return torch.frombuffer(memoryview(blob), dtype=torch.float32).clone()
    except Exception:
        pass
    n = len(blob) // 4
    vals = struct.unpack(f"<{n}f", blob)
    return torch.tensor(vals, dtype=torch.float32)


def safe_close_images(images) -> None:
    for im in images or []:
        try:
            im.close()
        except Exception:
            pass


def split_actress_names(value: Optional[str]) -> List[str]:
    s = (value or "").strip()
    if not s:
        return []

    parts = re.split(r"[,\uFF0C]", s)
    out: List[str] = []
    seen: set = set()
    for p in parts:
        name = (p or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def iter_even_timestamps(duration_s: float, total: int, margin_s: float = 1.0) -> List[float]:
    total = max(1, int(total))
    duration_s = float(duration_s)
    if duration_s <= 0:
        return []
    margin = max(0.0, min(float(margin_s), duration_s * 0.05))
    start = margin
    end = max(start, duration_s - margin)
    span = max(1e-6, end - start)
    return [start + span * (i + 0.5) / total for i in range(total)]
