"""Tests for the D9 single-process frame extraction (media.frames + utils.video).

Command builders are snapshot-tested as pure functions; the hwaccel->software
retry helper is tested with a fake runner; ``generate_thumbnail`` /
``sample_video_frames`` are integration-tested against tiny lavfi-generated
clips (skipped when no ffmpeg binary is resolvable).
"""

import subprocess

import pytest
from PIL import Image

from backend.media import frames
from backend.media.ffmpeg import resolve_binary
from backend.utils import video

FF = "ffmpeg.exe"
IN = "input.mp4"


# ---------------------------------------------------------------------------
# Command builders (pure snapshots)
# ---------------------------------------------------------------------------

def test_contact_sheet_cmd_software():
    # 20 frames over 30s -> fps=0.666667; 5x4 grid of 320px tiles, one JPEG out.
    assert frames.build_contact_sheet_cmd(FF, IN, "sheet.jpg", 30.0) == [
        FF, "-hide_banner", "-loglevel", "error",
        "-i", IN,
        "-vf", "fps=0.666667,scale=320:-2,tile=5x4",
        "-frames:v", "1", "-q:v", "2", "-y", "sheet.jpg",
    ]


def test_contact_sheet_cmd_hwaccel_prepends_auto():
    cmd = frames.build_contact_sheet_cmd(FF, IN, "sheet.jpg", 30.0, hwaccel=True)
    assert cmd[:5] == [FF, "-hide_banner", "-loglevel", "error", "-hwaccel"]
    assert cmd[5] == "auto"
    assert cmd[6:] == frames.build_contact_sheet_cmd(FF, IN, "sheet.jpg", 30.0)[4:]


def test_contact_sheet_cmd_custom_grid():
    cmd = frames.build_contact_sheet_cmd(
        FF, IN, "s.jpg", 10.0, frames=6, cols=3, rows=2, tile_width=160
    )
    assert "fps=0.600000,scale=160:-2,tile=3x2" in cmd


def test_contact_sheet_cmd_keyframes_only_adds_skip_frame():
    cmd = frames.build_contact_sheet_cmd(FF, IN, "s.jpg", 7200.0, keyframes_only=True)
    i = cmd.index("-skip_frame")
    assert cmd[i + 1] == "nokey"
    assert i < cmd.index("-i")  # decoder option must precede the input


def test_contact_sheet_cmd_hwaccel_and_keyframes_only_order():
    cmd = frames.build_contact_sheet_cmd(
        FF, IN, "s.jpg", 7200.0, hwaccel=True, keyframes_only=True
    )
    assert cmd[4:8] == ["-hwaccel", "auto", "-skip_frame", "nokey"]


def test_frame_series_cmd_keyframes_only_adds_skip_frame():
    cmd = frames.build_frame_series_cmd(
        FF, IN, "d/f_%03d.jpg", 7200.0, count=30, keyframes_only=True
    )
    i = cmd.index("-skip_frame")
    assert cmd[i + 1] == "nokey"
    assert i < cmd.index("-i")


@pytest.mark.parametrize("duration", [0.0, -5.0])
def test_contact_sheet_cmd_rejects_non_positive_duration(duration):
    with pytest.raises(ValueError):
        frames.build_contact_sheet_cmd(FF, IN, "s.jpg", duration)


def test_contact_sheet_cmd_rejects_bad_grid():
    with pytest.raises(ValueError):
        frames.build_contact_sheet_cmd(FF, IN, "s.jpg", 10.0, frames=0)


def test_frame_series_cmd_software():
    # 30 frames over 60s -> fps=0.500000, pre-seek to first midpoint (1s).
    assert frames.build_frame_series_cmd(
        FF, IN, "d/frame_%03d.jpg", 60.0, count=30, max_side=512
    ) == [
        FF, "-hide_banner", "-loglevel", "error",
        "-ss", "1.000000", "-i", IN,
        "-vf", "fps=0.500000,scale='min(512,iw)':-1",
        "-frames:v", "30", "-q:v", "2", "-y", "d/frame_%03d.jpg",
    ]


def test_frame_series_cmd_hwaccel_prepends_auto():
    cmd = frames.build_frame_series_cmd(FF, IN, "d/f_%03d.jpg", 60.0, hwaccel=True)
    assert cmd[4:6] == ["-hwaccel", "auto"]


@pytest.mark.parametrize("kwargs", [{"count": 0}, {"max_side": 0}])
def test_frame_series_cmd_rejects_bad_args(kwargs):
    with pytest.raises(ValueError):
        frames.build_frame_series_cmd(FF, IN, "d/f_%03d.jpg", 60.0, **kwargs)


def test_frame_series_cmd_rejects_non_positive_duration():
    with pytest.raises(ValueError):
        frames.build_frame_series_cmd(FF, IN, "d/f_%03d.jpg", 0.0)


def test_timestamp_frame_cmd_matches_historical_shape():
    # Byte-for-byte the old inline command from utils.video.sample_video_frames.
    assert frames.build_timestamp_frame_cmd(FF, IN, "f.jpg", 12.5, 512) == [
        FF, "-hide_banner", "-loglevel", "error",
        "-ss", "12.5", "-i", IN,
        "-frames:v", "1", "-q:v", "2",
        "-vf", "scale='min(512,iw)':-1", "-y", "f.jpg",
    ]


# ---------------------------------------------------------------------------
# hwaccel -> software retry helper (mocked runner)
# ---------------------------------------------------------------------------

def _builder(hw: bool):
    return frames.build_contact_sheet_cmd(FF, IN, "s.jpg", 30.0, hwaccel=hw)


def test_fallback_hw_success_runs_once(monkeypatch):
    calls = []

    def fake_run(cmd):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), 0, b"", b"")

    monkeypatch.setattr(frames, "run_command", fake_run)
    proc = frames.run_with_software_fallback(_builder)
    assert proc.returncode == 0
    assert len(calls) == 1
    assert "-hwaccel" in calls[0]


def test_fallback_hw_failure_retries_software(monkeypatch):
    calls = []

    def fake_run(cmd):
        calls.append(list(cmd))
        rc = 1 if "-hwaccel" in cmd else 0
        return subprocess.CompletedProcess(list(cmd), rc, b"", b"hw decode failed")

    monkeypatch.setattr(frames, "run_command", fake_run)
    proc = frames.run_with_software_fallback(_builder)
    assert proc.returncode == 0
    assert len(calls) == 2
    assert "-hwaccel" in calls[0]
    assert "-hwaccel" not in calls[1]


def test_fallback_both_fail_returns_software_result(monkeypatch):
    def fake_run(cmd):
        return subprocess.CompletedProcess(list(cmd), 1, b"", b"boom")

    monkeypatch.setattr(frames, "run_command", fake_run)
    proc = frames.run_with_software_fallback(_builder)
    assert proc.returncode == 1
    assert "-hwaccel" not in proc.args


# ---------------------------------------------------------------------------
# utils.video failure paths (no real ffmpeg needed)
# ---------------------------------------------------------------------------

def test_generate_thumbnail_false_when_no_output(monkeypatch, tmp_path):
    monkeypatch.setattr(video, "_resolve_binary", lambda env, name: FF)
    monkeypatch.setattr(video, "get_video_duration", lambda p: 10.0)
    monkeypatch.setattr(
        video.media_frames,
        "run_with_software_fallback",
        lambda build: subprocess.CompletedProcess([], 0, b"", b""),
    )
    assert video.generate_thumbnail("in.mp4", str(tmp_path / "out.jpg")) is False


def test_generate_thumbnail_false_when_zero_duration(monkeypatch, tmp_path):
    monkeypatch.setattr(video, "_resolve_binary", lambda env, name: FF)
    monkeypatch.setattr(video, "get_video_duration", lambda p: 0.0)
    assert video.generate_thumbnail("in.mp4", str(tmp_path / "out.jpg")) is False


def test_generate_thumbnail_long_video_uses_keyframes_then_retries_full(monkeypatch, tmp_path):
    """duration/frames >= 10s gates -skip_frame nokey; an empty result retries full decode."""
    out = tmp_path / "sheet.jpg"
    seen = []

    def fake_fallback(build):
        cmd = build(False)
        seen.append(cmd)
        if "-skip_frame" not in cmd:
            out.write_bytes(b"jpg")  # only the full-decode attempt produces output
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(video, "_resolve_binary", lambda env, name: FF)
    monkeypatch.setattr(video, "get_video_duration", lambda p: 600.0)  # 30s interval
    monkeypatch.setattr(video.media_frames, "run_with_software_fallback", fake_fallback)

    assert video.generate_thumbnail("in.mp4", str(out)) is True
    assert len(seen) == 2
    assert "-skip_frame" in seen[0]
    assert "-skip_frame" not in seen[1]


def test_generate_thumbnail_short_video_never_uses_keyframes_only(monkeypatch, tmp_path):
    out = tmp_path / "sheet.jpg"
    seen = []

    def fake_fallback(build):
        cmd = build(False)
        seen.append(cmd)
        out.write_bytes(b"jpg")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(video, "_resolve_binary", lambda env, name: FF)
    monkeypatch.setattr(video, "get_video_duration", lambda p: 60.0)  # 3s interval
    monkeypatch.setattr(video.media_frames, "run_with_software_fallback", fake_fallback)

    assert video.generate_thumbnail("in.mp4", str(out)) is True
    assert len(seen) == 1
    assert "-skip_frame" not in seen[0]


def test_sample_video_frames_empty_on_series_failure(monkeypatch):
    monkeypatch.setattr(video, "_resolve_binary", lambda env, name: FF)
    monkeypatch.setattr(video, "get_video_duration", lambda p: 10.0)
    monkeypatch.setattr(
        video.media_frames,
        "run_with_software_fallback",
        lambda build: subprocess.CompletedProcess([], 1, b"", b"boom"),
    )
    assert video.sample_video_frames("in.mp4", count=5) == []


# ---------------------------------------------------------------------------
# Integration against tiny lavfi clips (real ffmpeg, skipped if unavailable)
# ---------------------------------------------------------------------------

def _ffmpeg_available() -> bool:
    try:
        resolve_binary("FFMPEG_BIN", "ffmpeg")
        resolve_binary("FFPROBE_BIN", "ffprobe")
        return True
    except FileNotFoundError:
        return False


requires_ffmpeg = pytest.mark.skipif(
    not _ffmpeg_available(), reason="ffmpeg/ffprobe not resolvable"
)


def _make_clip(path: str, duration: float) -> None:
    ffmpeg_bin = resolve_binary("FFMPEG_BIN", "ffmpeg")
    subprocess.run(
        [
            ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=30:duration={duration}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            path,
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@pytest.fixture(scope="module")
def clip_2s(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("clips") / "clip_2s.mp4")
    _make_clip(path, 2.0)
    return path


@pytest.fixture(scope="module")
def clip_short(tmp_path_factory):
    # Sub-second clip: fps expression goes above the source frame rate and the
    # tile grid cannot be filled — must still produce a (padded) sheet.
    path = str(tmp_path_factory.mktemp("clips") / "clip_short.mp4")
    _make_clip(path, 0.4)
    return path


@requires_ffmpeg
def test_generate_thumbnail_integration(clip_2s, tmp_path):
    out = str(tmp_path / "sheet.jpg")
    assert video.generate_thumbnail(clip_2s, out) is True
    with Image.open(out) as sheet:
        # 5 cols x 320px tiles; 320x240 source keeps 240px tile height (even).
        assert sheet.size == (5 * 320, 4 * 240)


@requires_ffmpeg
def test_generate_thumbnail_short_clip_does_not_crash(clip_short, tmp_path):
    out = str(tmp_path / "sheet_short.jpg")
    assert video.generate_thumbnail(clip_short, out) is True
    with Image.open(out) as sheet:
        assert sheet.size == (5 * 320, 4 * 240)


@requires_ffmpeg
def test_sample_video_frames_integration(clip_2s):
    images = video.sample_video_frames(clip_2s, count=6, max_side=512)
    assert isinstance(images, list)
    assert len(images) == 6
    for img in images:
        assert isinstance(img, Image.Image)
        assert img.mode == "RGB"
        assert max(img.size) <= 512


@requires_ffmpeg
def test_sample_video_frames_short_clip(clip_short):
    # May yield fewer than requested frames but must not crash or return junk.
    images = video.sample_video_frames(clip_short, count=10, max_side=256)
    assert isinstance(images, list)
    assert len(images) >= 1
    assert all(isinstance(img, Image.Image) for img in images)


@requires_ffmpeg
def test_sample_video_frames_explicit_timestamps(clip_2s):
    images = video.sample_video_frames(clip_2s, timestamps=[0.2, 1.0, -3.0])
    # Negative timestamps are filtered; the rest extract one frame each.
    assert len(images) == 2
    assert all(img.mode == "RGB" for img in images)
