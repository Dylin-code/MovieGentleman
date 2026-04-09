"""
Unified range-request streaming for video files.
"""

import mimetypes
import os
import re
import uuid
from typing import List, Optional, Tuple

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse


def _parse_ranges(header_value: str, size: int) -> Optional[List[Tuple[int, int]]]:
    if not header_value:
        return None
    m = re.match(r"^bytes=(.+)$", header_value.strip())
    if not m:
        return None
    ranges_part = m.group(1)
    pieces = [p.strip() for p in ranges_part.split(",") if p.strip()]
    if not pieces:
        return None

    parsed: List[Tuple[int, int]] = []
    for part in pieces:
        mm = re.match(r"^(\d*)-(\d*)$", part)
        if not mm:
            return None
        start_s, end_s = mm.groups()
        if start_s == "" and end_s == "":
            return None
        if start_s == "":
            suffix_length = int(end_s)
            if suffix_length <= 0:
                return None
            start = max(size - suffix_length, 0)
            end = size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else size - 1

        if start >= size:
            return None
        end = min(end, size - 1)
        if end < start:
            return None
        parsed.append((start, end))

    return parsed


def stream_file_with_ranges(file_path: str, request: Request):
    """
    Return an appropriate response for *file_path*, honouring the ``Range``
    header if present (single-range and multi-range).
    """
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Video file not found")

    file_size = os.path.getsize(file_path)
    range_header = request.headers.get("range")
    media_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"

    if not range_header:
        return FileResponse(
            file_path,
            media_type=media_type,
            headers={"Accept-Ranges": "bytes"},
        )

    chunk_size = 1024 * 1024

    ranges = _parse_ranges(range_header, file_size)
    if not ranges:
        raise HTTPException(
            status_code=416,
            detail="Range Not Satisfiable",
            headers={"Content-Range": f"bytes */{file_size}", "Accept-Ranges": "bytes"},
        )

    if len(ranges) == 1:
        start, end = ranges[0]
        length = end - start + 1

        def iterfile():
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(chunk_size, remaining))
                    if not chunk:
                        break
                    yield chunk
                    remaining -= len(chunk)

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        }
        return StreamingResponse(iterfile(), status_code=206, headers=headers, media_type=media_type)

    # Multi-range response
    boundary = uuid.uuid4().hex

    def itermultipart():
        with open(file_path, "rb") as f:
            for start, end in ranges:
                f.seek(start)
                remaining = end - start + 1
                preamble = (
                    f"--{boundary}\r\n"
                    f"Content-Type: {media_type}\r\n"
                    f"Content-Range: bytes {start}-{end}/{file_size}\r\n\r\n"
                ).encode("utf-8")
                yield preamble
                while remaining > 0:
                    chunk = f.read(min(chunk_size, remaining))
                    if not chunk:
                        break
                    yield chunk
                    remaining -= len(chunk)
                yield b"\r\n"
            yield f"--{boundary}--\r\n".encode("utf-8")

    headers = {"Accept-Ranges": "bytes"}
    multipart_type = f"multipart/byteranges; boundary={boundary}"
    return StreamingResponse(itermultipart(), status_code=206, headers=headers, media_type=multipart_type)
