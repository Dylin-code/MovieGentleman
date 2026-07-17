"""
Runtime detection of the ffmpeg build's hardware-encode capabilities (design D8).

The transcode ladder needs to know, *for the ffmpeg binary we actually resolve
at runtime*, whether NVENC/NVDEC are usable — not merely listed. The ``-encoders``
table advertises ``h264_nvenc`` even on machines with no NVIDIA driver / no free
encode session, so the only reliable probe is to **open a real encode session**:
encode a tiny ``lavfi`` source to the ``null`` muxer and check the exit code.

Detection is expensive (it spawns ffmpeg), machine-global and stable for the
life of the process, so the result is computed once and cached at module level.
:func:`reset_capabilities_cache` and :func:`set_capabilities` are test seams;
production code only calls :func:`detect_capabilities` / :func:`transcode_variants`.
"""

from __future__ import annotations

import logging
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from backend.media.ffmpeg import (
    TRANSCODE_NVENC,
    TRANSCODE_NVENC_CUDA,
    TRANSCODE_X264,
    resolve_ffmpeg,
)

logger = logging.getLogger("moviegentleman.capabilities")

#: Wall-clock ceilings for the probe subprocesses (seconds). The NVENC session
#: test drives a 0.1s clip so it finishes near-instantly on healthy hardware;
#: the ceiling only guards against a wedged driver.
_NVENC_PROBE_TIMEOUT = 20.0
_LIST_PROBE_TIMEOUT = 10.0

#: A probe runner: given an argv, return the finished process or ``None`` when
#: the binary could not be spawned / timed out. Injectable for tests.
CapabilityRunner = Callable[[List[str]], "Optional[subprocess.CompletedProcess]"]


@dataclass(frozen=True)
class Capabilities:
    """What the resolved ffmpeg binary can actually do on this machine.

    * ``has_nvenc`` — a real ``h264_nvenc`` encode session succeeded.
    * ``has_nvdec`` — ``cuda`` appears in ``-hwaccels`` (full-GPU decode path).
    * ``has_scale_cuda`` — the ``scale_cuda`` filter is compiled in.
    * ``detail`` — a one-line human summary logged once at detection time.
    """

    has_nvenc: bool
    has_nvdec: bool
    has_scale_cuda: bool
    detail: str


_cache: Optional[Capabilities] = None
_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Probe primitives
# ---------------------------------------------------------------------------

def _default_runner(cmd: List[str]) -> "Optional[subprocess.CompletedProcess]":
    """Run ``cmd`` capturing output; return ``None`` on spawn failure/timeout."""
    timeout = _NVENC_PROBE_TIMEOUT if "h264_nvenc" in cmd else _LIST_PROBE_TIMEOUT
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _stdout_text(result: "Optional[subprocess.CompletedProcess]") -> str:
    if result is None or result.stdout is None:
        return ""
    if isinstance(result.stdout, bytes):
        return result.stdout.decode(errors="ignore")
    return result.stdout


def _stderr_text(result: "Optional[subprocess.CompletedProcess]") -> str:
    if result is None or result.stderr is None:
        return ""
    if isinstance(result.stderr, bytes):
        return result.stderr.decode(errors="ignore")
    return result.stderr


def _probe_nvenc(ffmpeg_bin: str, runner: CapabilityRunner) -> Tuple[bool, str]:
    """Open a real NVENC encode session — the only reliable availability test.

    Encodes a 0.1s ``testsrc`` to the ``null`` muxer; a zero exit code means the
    driver granted a session. Returns ``(ok, detail)`` where ``detail`` is a
    short reason on failure.
    """
    cmd = [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc=duration=0.1:size=256x256:rate=10",
        "-c:v", "h264_nvenc", "-f", "null", "-",
    ]
    result = runner(cmd)
    if result is None:
        return False, "session-probe-failed"
    if result.returncode == 0:
        return True, "ok"
    err = " ".join(_stderr_text(result).split())[:160]
    return False, f"rc={result.returncode}:{err}" if err else f"rc={result.returncode}"


def _probe_token(ffmpeg_bin: str, runner: CapabilityRunner, flag: str, token: str) -> bool:
    """Return whether ``token`` appears in ``ffmpeg <flag>`` output."""
    result = runner([ffmpeg_bin, "-hide_banner", flag])
    if result is None or result.returncode != 0:
        return False
    return token in _stdout_text(result).lower()


# ---------------------------------------------------------------------------
# Detection (cached)
# ---------------------------------------------------------------------------

def _detect(runner: CapabilityRunner) -> Capabilities:
    try:
        ffmpeg_bin = resolve_ffmpeg()
    except FileNotFoundError:
        return Capabilities(False, False, False, "ffmpeg not found")

    has_nvenc, nvenc_detail = _probe_nvenc(ffmpeg_bin, runner)
    has_nvdec = _probe_token(ffmpeg_bin, runner, "-hwaccels", "cuda")
    has_scale_cuda = _probe_token(ffmpeg_bin, runner, "-filters", "scale_cuda")
    detail = (
        f"nvenc={has_nvenc}({nvenc_detail}) nvdec={has_nvdec} "
        f"scale_cuda={has_scale_cuda}"
    )
    return Capabilities(has_nvenc, has_nvdec, has_scale_cuda, detail)


def detect_capabilities(
    *, force: bool = False, runner: Optional[CapabilityRunner] = None
) -> Capabilities:
    """Return this process's ffmpeg capabilities, detecting + caching once.

    The first call (or any ``force=True`` call) runs the probes and logs the
    result exactly once; subsequent calls return the cached value. ``runner`` is
    a test seam for injecting a fake probe backend.
    """
    global _cache
    with _lock:
        if _cache is not None and not force:
            return _cache
        caps = _detect(runner or _default_runner)
        _cache = caps
    logger.info(
        "event=capabilities.detected has_nvenc=%s has_nvdec=%s has_scale_cuda=%s detail=%s",
        caps.has_nvenc, caps.has_nvdec, caps.has_scale_cuda, caps.detail,
    )
    return caps


def reset_capabilities_cache() -> None:
    """Drop the cached detection result (tests re-detect with a fresh runner)."""
    global _cache
    with _lock:
        _cache = None


def set_capabilities(caps: Capabilities) -> None:
    """Seed the cache directly (test seam — avoids spawning ffmpeg in tests)."""
    global _cache
    with _lock:
        _cache = caps


# ---------------------------------------------------------------------------
# Ladder planning (caps → ordered transcode variants)
# ---------------------------------------------------------------------------

def transcode_variants(caps: Capabilities) -> List[str]:
    """Ordered transcode variants to attempt for ``caps`` (design D8).

    * no NVENC ....... ``[x264]`` — straight to the CPU encoder.
    * NVENC .......... full-GPU (``nvenc_cuda``) first **iff** NVDEC + scale_cuda
      are both present, then CPU-decode + NVENC (``nvenc``), then ``x264`` as the
      terminal safety net (guarded by the CPU_HEAVY semaphore at the call site).
    """
    if not caps.has_nvenc:
        return [TRANSCODE_X264]
    variants: List[str] = []
    if caps.has_nvdec and caps.has_scale_cuda:
        variants.append(TRANSCODE_NVENC_CUDA)
    variants.append(TRANSCODE_NVENC)
    variants.append(TRANSCODE_X264)
    return variants
