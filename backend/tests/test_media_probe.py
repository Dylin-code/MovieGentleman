"""Tests for media probing (ffprobe payload parsing + faststart wiring)."""

import struct

import pytest

from backend.media import probe
from backend.media.probe import (
    MediaInfo,
    first_audio_stream,
    first_video_stream,
    media_info_from_payload,
    probe_media,
    run_ffprobe,
)


def _payload(streams, fmt):
    return {"streams": streams, "format": fmt}


def _mp4_box(box_type: bytes, content: bytes = b"\x00" * 8) -> bytes:
    size = 8 + len(content)
    return struct.pack(">I4s", size, box_type) + content


# ---------------------------------------------------------------------------
# media_info_from_payload — parsing
# ---------------------------------------------------------------------------

def test_parses_video_and_audio_streams():
    payload = _payload(
        streams=[
            {
                "codec_type": "video",
                "codec_name": "H264",
                "profile": "High",
                "pix_fmt": "YUV420P",
                "width": 1920,
                "height": 1080,
                "bit_rate": "6000000",
            },
            {"codec_type": "audio", "codec_name": "AAC"},
        ],
        fmt={"format_name": "mov,mp4,m4a", "duration": "123.45", "bit_rate": "6200000"},
    )

    info = media_info_from_payload(payload, "sample.mkv")

    assert isinstance(info, MediaInfo)
    assert info.vcodec == "h264"  # lower-cased
    assert info.profile == "high"
    assert info.pix_fmt == "yuv420p"
    assert info.width == 1920
    assert info.height == 1080
    assert info.bitrate == 6_000_000  # stream bit_rate preferred over format
    assert info.duration == pytest.approx(123.45)
    assert info.acodec == "aac"
    assert info.container == "mov,mp4,m4a"
    # non-mp4 extension → faststart flags stay False
    assert info.is_faststart is False
    assert info.is_fragmented is False


def test_no_audio_stream_gives_none_acodec():
    payload = _payload(
        streams=[{"codec_type": "video", "codec_name": "h264"}],
        fmt={"format_name": "mov,mp4,m4a", "duration": "10.0"},
    )

    info = media_info_from_payload(payload, "sample.mkv")

    assert info.acodec is None


def test_missing_fields_fall_back_to_defaults():
    info = media_info_from_payload(_payload(streams=[], fmt={}), "sample.mkv")

    assert info.vcodec == ""
    assert info.profile == ""
    assert info.pix_fmt == ""
    assert info.width is None
    assert info.height is None
    assert info.bitrate == 0
    assert info.duration is None
    assert info.acodec is None
    assert info.container == ""


def test_bitrate_falls_back_to_format_when_stream_missing():
    payload = _payload(
        streams=[{"codec_type": "video", "codec_name": "h264"}],
        fmt={"format_name": "mov,mp4,m4a", "bit_rate": "7000000"},
    )

    info = media_info_from_payload(payload, "sample.mkv")

    assert info.bitrate == 7_000_000


def test_first_video_stream_skips_leading_audio():
    payload = _payload(
        streams=[
            {"codec_type": "audio", "codec_name": "aac"},
            {"codec_type": "video", "codec_name": "h264"},
        ],
        fmt={},
    )

    assert first_video_stream(payload)["codec_name"] == "h264"
    assert first_audio_stream(payload)["codec_name"] == "aac"


def test_first_stream_helpers_return_empty_when_absent():
    payload = _payload(streams=[{"codec_type": "audio", "codec_name": "aac"}], fmt={})
    assert first_video_stream(payload) == {}
    payload2 = _payload(streams=[{"codec_type": "video", "codec_name": "h264"}], fmt={})
    assert first_audio_stream(payload2) == {}


# ---------------------------------------------------------------------------
# MP4 faststart wiring
# ---------------------------------------------------------------------------

def test_faststart_mp4_detected(tmp_path):
    mp4 = tmp_path / "fast.mp4"
    mp4.write_bytes(_mp4_box(b"ftyp") + _mp4_box(b"moov") + _mp4_box(b"mdat"))

    payload = _payload(
        streams=[{"codec_type": "video", "codec_name": "h264"}],
        fmt={"format_name": "mov,mp4,m4a", "duration": "5.0"},
    )
    info = media_info_from_payload(payload, str(mp4))

    assert info.is_faststart is True
    assert info.is_fragmented is False


def test_non_faststart_mp4_detected(tmp_path):
    mp4 = tmp_path / "slow.mp4"
    mp4.write_bytes(_mp4_box(b"ftyp") + _mp4_box(b"mdat") + _mp4_box(b"moov"))

    payload = _payload(
        streams=[{"codec_type": "video", "codec_name": "h264"}],
        fmt={"format_name": "mov,mp4,m4a", "duration": "5.0"},
    )
    info = media_info_from_payload(payload, str(mp4))

    assert info.is_faststart is False


def test_fragmented_mp4_detected(tmp_path):
    mp4 = tmp_path / "frag.mp4"
    mp4.write_bytes(_mp4_box(b"ftyp") + _mp4_box(b"moov") + _mp4_box(b"moof") + _mp4_box(b"mdat"))

    payload = _payload(
        streams=[{"codec_type": "video", "codec_name": "h264"}],
        fmt={"format_name": "mov,mp4,m4a", "duration": "5.0"},
    )
    info = media_info_from_payload(payload, str(mp4))

    assert info.is_fragmented is True


# ---------------------------------------------------------------------------
# run_ffprobe / probe_media
# ---------------------------------------------------------------------------

class _FakeResult:
    def __init__(self, returncode, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_run_ffprobe_parses_json(monkeypatch):
    def fake_run(cmd, stdout=None, stderr=None):
        assert cmd[0] == "ffprobe.exe"
        assert "-show_streams" in cmd and "-show_format" in cmd
        return _FakeResult(0, stdout=b'{"streams": [], "format": {"duration": "9.0"}}')

    monkeypatch.setattr(probe.subprocess, "run", fake_run)

    payload = run_ffprobe("video.mkv", "ffprobe.exe")

    assert payload["format"]["duration"] == "9.0"


def test_run_ffprobe_raises_on_error(monkeypatch):
    monkeypatch.setattr(
        probe.subprocess, "run", lambda *a, **k: _FakeResult(1, stderr=b"boom")
    )

    with pytest.raises(RuntimeError):
        run_ffprobe("video.mkv", "ffprobe.exe")


def test_probe_media_end_to_end(monkeypatch):
    monkeypatch.setattr(probe, "resolve_ffprobe", lambda: "ffprobe.exe")
    monkeypatch.setattr(
        probe,
        "run_ffprobe",
        lambda path, binary: _payload(
            streams=[
                {"codec_type": "video", "codec_name": "h264", "width": 1280, "height": 720},
                {"codec_type": "audio", "codec_name": "aac"},
            ],
            fmt={"format_name": "mov,mp4,m4a", "duration": "42.0"},
        ),
    )

    info = probe_media("video.mkv")

    assert info.vcodec == "h264"
    assert info.acodec == "aac"
    assert info.width == 1280
    assert info.duration == pytest.approx(42.0)
