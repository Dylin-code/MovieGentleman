"""Tests for the browser-compatibility / action policy (design D7)."""

import pytest

from backend.media.policy import (
    decide_action,
    is_browser_compatible,
    needs_downscale,
)
from backend.media.probe import MediaInfo

_MP4_CONTAINER = "mov,mp4,m4a,3gp,3g2,mj2"


def make_info(**overrides) -> MediaInfo:
    """Build a MediaInfo for a browser-ready h264/aac/faststart MP4 by default."""
    base = dict(
        container=_MP4_CONTAINER,
        vcodec="h264",
        profile="high",
        pix_fmt="yuv420p",
        width=1920,
        height=1080,
        bitrate=5_000_000,
        duration=100.0,
        acodec="aac",
        is_faststart=True,
        is_fragmented=False,
        ext=".mp4",
    )
    base.update(overrides)
    return MediaInfo(**base)


# ---------------------------------------------------------------------------
# decide_action judgement table
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "info, expected",
    [
        (make_info(), "none"),
        (make_info(is_faststart=False), "remux"),
        (make_info(is_faststart=True, is_fragmented=True), "remux"),
        (make_info(vcodec="hevc"), "transcode"),
        (make_info(vcodec="mpeg4"), "transcode"),
        (make_info(acodec="ac3"), "transcode"),
        (make_info(pix_fmt="yuv420p10le"), "transcode"),
        (make_info(container="matroska,webm", ext=".mkv"), "transcode"),
        # .mov shares the mp4 demuxer's format_name — extension must decide.
        (make_info(ext=".mov"), "transcode"),
    ],
)
def test_decide_action_table(info, expected):
    assert decide_action(info) == expected


# ---------------------------------------------------------------------------
# is_browser_compatible
# ---------------------------------------------------------------------------

def test_compatible_h264_aac_faststart():
    ok, reasons = is_browser_compatible(make_info())
    assert ok is True
    assert reasons == []


def test_compatible_without_audio_stream():
    ok, reasons = is_browser_compatible(make_info(acodec=None))
    assert ok is True
    assert reasons == []


def test_compatible_with_mp3_audio():
    ok, _ = is_browser_compatible(make_info(acodec="mp3"))
    assert ok is True


def test_incompatible_hevc_lists_codec_reason():
    ok, reasons = is_browser_compatible(make_info(vcodec="hevc"))
    assert ok is False
    assert "vcodec_not_h264" in reasons


def test_incompatible_mkv_container():
    ok, reasons = is_browser_compatible(make_info(container="matroska,webm", ext=".mkv"))
    assert ok is False
    assert "container_not_mp4" in reasons


def test_incompatible_mov_despite_mp4_format_name():
    # QuickTime .mov: ffprobe format_name is "mov,mp4,m4a,3gp,3g2,mj2" — the
    # substring would pass, the extension must fail it.
    ok, reasons = is_browser_compatible(make_info(ext=".mov"))
    assert ok is False
    assert "container_not_mp4" in reasons


def test_incompatible_10bit_pixfmt():
    ok, reasons = is_browser_compatible(make_info(pix_fmt="yuv420p10le"))
    assert ok is False
    assert "pix_fmt_incompatible" in reasons


def test_compatible_nv12_is_8bit():
    # "nv12" contains the substring "12" but is an 8-bit 4:2:0 format.
    ok, reasons = is_browser_compatible(make_info(pix_fmt="nv12"))
    assert ok is True
    assert reasons == []


def test_incompatible_yuv444p_even_though_8bit():
    ok, reasons = is_browser_compatible(make_info(pix_fmt="yuv444p"))
    assert ok is False
    assert "pix_fmt_incompatible" in reasons


def test_incompatible_ac3_audio():
    ok, reasons = is_browser_compatible(make_info(acodec="ac3"))
    assert ok is False
    assert "acodec_incompatible" in reasons


def test_multiple_incompatibility_reasons_accumulate():
    ok, reasons = is_browser_compatible(
        make_info(
            container="matroska,webm", ext=".mkv",
            vcodec="hevc", pix_fmt="yuv420p10le", acodec="dts",
        )
    )
    assert ok is False
    assert set(reasons) == {
        "container_not_mp4",
        "vcodec_not_h264",
        "pix_fmt_incompatible",
        "acodec_incompatible",
    }


# ---------------------------------------------------------------------------
# needs_downscale
# ---------------------------------------------------------------------------

def test_needs_downscale_for_4k():
    needed, reasons = needs_downscale(make_info(width=3840, height=2160))
    assert needed is True
    assert "resolution>1080p" in reasons


def test_needs_downscale_for_high_bitrate():
    needed, reasons = needs_downscale(make_info(bitrate=20_000_000))
    assert needed is True
    assert "bitrate_high" in reasons


def test_no_downscale_for_1080p():
    needed, reasons = needs_downscale(make_info(width=1920, height=1080, bitrate=5_000_000))
    assert needed is False
    assert reasons == []


def test_downscale_is_independent_of_compatibility():
    # A 4K h264/aac/faststart file is still "browser compatible" but needs a downscale overlay.
    info = make_info(width=3840, height=2160)
    assert is_browser_compatible(info)[0] is True
    assert needs_downscale(info)[0] is True
    # base action stays "none" (faststart already), downscale is an overlay only.
    assert decide_action(info) == "none"
