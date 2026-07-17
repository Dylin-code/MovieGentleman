"""
WP3 T3.1/T3.4 — capability detection (mocked ffmpeg) and ladder planning.

``detect_capabilities`` is exercised with an injected probe *runner* so no real
ffmpeg is spawned: the runner classifies the argv (NVENC session test vs
``-hwaccels`` / ``-filters`` listing) and returns a canned result. The autouse
``_seed_capabilities`` fixture seeds a stub cache, so every test here first
resets it and re-detects with ``force=True``.
"""

from backend.media import capabilities
from backend.media.capabilities import (
    Capabilities,
    detect_capabilities,
    reset_capabilities_cache,
    transcode_variants,
)
from backend.media.ffmpeg import TRANSCODE_NVENC, TRANSCODE_NVENC_CUDA, TRANSCODE_X264


class FakeProc:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def make_runner(*, nvenc_rc=0, hwaccels=b"cuda\nvdec\ndxva2\n", filters=b" scale_cuda   V->V\n"):
    calls = []

    def runner(cmd):
        calls.append(cmd)
        if "h264_nvenc" in cmd:
            stderr = b"" if nvenc_rc == 0 else b"No capable devices found"
            return FakeProc(returncode=nvenc_rc, stderr=stderr)
        if "-hwaccels" in cmd:
            return FakeProc(stdout=hwaccels)
        if "-filters" in cmd:
            return FakeProc(stdout=filters)
        return FakeProc(returncode=1)

    runner.calls = calls
    return runner


def _use_fake_ffmpeg(monkeypatch):
    monkeypatch.setattr(capabilities, "resolve_ffmpeg", lambda: "ffmpeg.exe")
    reset_capabilities_cache()


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def test_detect_full_nvenc_stack(monkeypatch):
    _use_fake_ffmpeg(monkeypatch)
    caps = detect_capabilities(force=True, runner=make_runner())
    assert caps.has_nvenc and caps.has_nvdec and caps.has_scale_cuda
    assert "nvenc=True" in caps.detail


def test_detect_nvenc_session_denied_by_driver(monkeypatch):
    # -encoders would list h264_nvenc, but the real session probe fails (rc!=0).
    _use_fake_ffmpeg(monkeypatch)
    caps = detect_capabilities(force=True, runner=make_runner(nvenc_rc=1))
    assert caps.has_nvenc is False
    assert "rc=1" in caps.detail


def test_detect_without_cuda_hwaccel(monkeypatch):
    _use_fake_ffmpeg(monkeypatch)
    caps = detect_capabilities(force=True, runner=make_runner(hwaccels=b"dxva2\nqsv\n"))
    assert caps.has_nvenc is True
    assert caps.has_nvdec is False


def test_detect_without_scale_cuda_filter(monkeypatch):
    _use_fake_ffmpeg(monkeypatch)
    caps = detect_capabilities(force=True, runner=make_runner(filters=b" scale   V->V\n"))
    assert caps.has_scale_cuda is False


def test_detect_ffmpeg_missing_is_all_false(monkeypatch):
    def boom():
        raise FileNotFoundError("no ffmpeg")

    monkeypatch.setattr(capabilities, "resolve_ffmpeg", boom)
    reset_capabilities_cache()
    caps = detect_capabilities(force=True, runner=make_runner())
    assert caps == Capabilities(False, False, False, "ffmpeg not found")


def test_detection_is_cached_until_reset(monkeypatch):
    _use_fake_ffmpeg(monkeypatch)
    runner = make_runner()
    first = detect_capabilities(runner=runner)  # cache empty after reset → detects
    again = detect_capabilities(runner=runner)  # cached → runner not consulted
    assert first is again
    assert len(runner.calls) == 3  # nvenc + hwaccels + filters, exactly once

    reset_capabilities_cache()
    detect_capabilities(runner=runner)
    assert len(runner.calls) == 6  # re-detected after reset


# ---------------------------------------------------------------------------
# Ladder planning (caps → ordered variants)
# ---------------------------------------------------------------------------

def test_variants_full_gpu_path():
    caps = Capabilities(True, True, True, "")
    assert transcode_variants(caps) == [TRANSCODE_NVENC_CUDA, TRANSCODE_NVENC, TRANSCODE_X264]


def test_variants_nvenc_without_nvdec_skips_cuda_decode():
    caps = Capabilities(True, False, True, "")
    assert transcode_variants(caps) == [TRANSCODE_NVENC, TRANSCODE_X264]


def test_variants_nvenc_without_scale_cuda_skips_full_gpu():
    caps = Capabilities(True, True, False, "")
    assert transcode_variants(caps) == [TRANSCODE_NVENC, TRANSCODE_X264]


def test_variants_no_nvenc_is_x264_only():
    caps = Capabilities(False, False, False, "")
    assert transcode_variants(caps) == [TRANSCODE_X264]
