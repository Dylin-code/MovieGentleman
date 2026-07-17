"""
Browser-compatibility and optimisation-action policy (design D7).

Pure functions over :class:`backend.media.probe.MediaInfo`. They separate two
questions that the legacy ``_needs_transcode`` heuristic conflated:

* *Can a browser play this as-is?* — :func:`is_browser_compatible`
* *What should we do about it?* — :func:`decide_action`

plus an orthogonal *should we shrink it?* overlay — :func:`needs_downscale`.

This module is intentionally **not** wired into the optimisation path in this
work package; it only establishes and tests the decision logic. Wiring it into
the pipeline is a later work package (doing it now would change behaviour).
"""

from __future__ import annotations

from typing import List, Literal, Tuple

from backend.media.probe import MediaInfo

# Audio codecs a browser can play inside an MP4 (``None`` == no audio stream).
_COMPATIBLE_AUDIO = {"aac", "mp3"}

# Pixel formats browsers reliably decode for h264: 8-bit 4:2:0 only. A
# whitelist, not a bit-depth substring check — "nv12" contains "12" but is
# 8-bit, and 8-bit yuv444p/yuv422p are widely *un*supported. Empty string
# (ffprobe gave no pix_fmt) gets the benefit of the doubt, matching the legacy
# heuristic which only rejected on positive evidence.
_COMPATIBLE_PIX_FMTS = {"yuv420p", "yuvj420p", "nv12", ""}

# Downscale thresholds.
_MAX_WIDTH = 1920
_MAX_HEIGHT = 1080
_MAX_BITRATE = 12_000_000

Action = Literal["none", "remux", "transcode"]


def is_browser_compatible(info: MediaInfo) -> Tuple[bool, List[str]]:
    """Return ``(compatible, reasons)`` per the D7 white-list.

    Compatible iff: the file is an ``.mp4`` **and** video codec is ``h264``
    **and** pixel format is 8-bit 4:2:0 **and** audio codec is one of
    ``aac``/``mp3`` or absent. ``reasons`` lists every failed condition (empty
    when compatible).

    Container is judged by file extension (``info.ext``), not ffprobe's
    ``format_name``: the mp4 demuxer reports "mov,mp4,m4a,3gp,3g2,mj2" for
    QuickTime .mov files too, and the rest of the codebase (remux/overwrite
    paths) keys MP4-ness off the extension.
    """
    reasons: List[str] = []

    if (info.ext or "").lower() != ".mp4":
        reasons.append("container_not_mp4")
    if (info.vcodec or "").lower() != "h264":
        reasons.append("vcodec_not_h264")
    if (info.pix_fmt or "").lower() not in _COMPATIBLE_PIX_FMTS:
        reasons.append("pix_fmt_incompatible")
    if info.acodec is not None and info.acodec.lower() not in _COMPATIBLE_AUDIO:
        reasons.append("acodec_incompatible")

    return (len(reasons) == 0), reasons


def needs_downscale(info: MediaInfo) -> Tuple[bool, List[str]]:
    """Return ``(needed, reasons)`` when the file exceeds 1080p or 12 Mbps."""
    reasons: List[str] = []

    width = info.width or 0
    height = info.height or 0
    if width > _MAX_WIDTH or height > _MAX_HEIGHT:
        reasons.append("resolution>1080p")
    if info.bitrate and info.bitrate > _MAX_BITRATE:
        reasons.append("bitrate_high")

    return (len(reasons) > 0), reasons


def decide_action(info: MediaInfo) -> Action:
    """Decide the optimisation action for ``info`` (design D7).

    * incompatible ................................. ``"transcode"``
    * compatible but not faststart / fragmented .... ``"remux"``
    * otherwise .................................... ``"none"``

    Downscaling is an overlay reported by :func:`needs_downscale`; it does not
    change the base action here.
    """
    compatible, _ = is_browser_compatible(info)
    if not compatible:
        return "transcode"
    if (not info.is_faststart) or info.is_fragmented:
        return "remux"
    return "none"
