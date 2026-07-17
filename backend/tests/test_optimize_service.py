import logging
import subprocess
import threading
import time
from pathlib import Path

from backend.media.capabilities import Capabilities
from backend.services import optimize_service


class FakeCompletedProcess:
    returncode = 0
    stderr = b""


def _source_info():
    return {
        "has_video": True,
        "codec": "hevc",
        "profile": "main 10",
        "pix_fmt": "yuv420p10le",
        "width": 3840,
        "height": 2160,
        "duration": "120.0",
        "bitrate": 20_000_000,
        "format": "mov,mp4,m4a,3gp,3g2,mj2",
    }


def test_transcode_rejects_successful_ffmpeg_with_no_video_stream(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    output = tmp_path / "source.optimized.mp4"
    source.write_bytes(b"input-video-data")

    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_args: "tool.exe")

    def fake_run(_cmd, stdout=None, stderr=None):
        output.write_bytes(b"empty-mp4-container")
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(
        optimize_service,
        "_probe_video_info",
        lambda _path: _source_info(),
    )
    monkeypatch.setattr(
        optimize_service,
        "_validate_generated_video",
        lambda _path, _source: (False, "output has no video stream"),
    )

    ok, error = optimize_service._transcode_optimized(str(source), str(output))

    assert ok is False
    assert "no video stream" in error
    assert not output.exists()


def test_faststart_rejects_invalid_output_before_replacing_source(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"input-video-data")

    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_args: "tool.exe")
    monkeypatch.setattr(
        optimize_service,
        "_probe_video_info",
        lambda _path: _source_info(),
    )
    monkeypatch.setattr(
        optimize_service,
        "_validate_generated_video",
        lambda _path, _source: (False, "output has no video stream"),
    )

    def fake_run(cmd, capture_output=None, text=None, stdout=None, stderr=None):
        Path(cmd[-1]).write_bytes(b"empty-mp4-container")
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(
        optimize_service,
        "recycle_path",
        lambda _path: (_ for _ in ()).throw(AssertionError("source must not be recycled")),
    )

    ok, output_path, details = optimize_service._run_faststart_remux(str(source), overwrite=True)

    assert ok is False
    assert output_path == ""
    assert "Output validation failed" in details
    assert source.read_bytes() == b"input-video-data"


# ---------------------------------------------------------------------------
# F3: the transcode ladder aborts on cancel instead of falling to the next stage
# ---------------------------------------------------------------------------

def test_transcode_ladder_aborts_after_first_attempt_when_cancelled(tmp_path, monkeypatch):
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")

    calls = []

    def fake_attempt(cmd, out_path, source_info, job_id=None):
        calls.append(cmd)
        return False, "killed"

    monkeypatch.setattr(optimize_service, "_run_transcode_attempt", fake_attempt)

    # Cancel arrives AFTER the first attempt fails: False on the pre-attempt-1
    # check, True on the post-failure check → no second (heavier) attempt.
    state = {"n": 0}

    def stop_checker():
        state["n"] += 1
        return state["n"] > 1

    ok, err = optimize_service._transcode_optimized(
        str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"),
        source_info={"duration": 1.0}, stop_checker=stop_checker,
    )

    assert ok is False
    assert err == optimize_service.STOPPED_BY_USER
    assert len(calls) == 1  # second stage never ran


def test_transcode_ladder_does_not_start_when_already_cancelled(tmp_path, monkeypatch):
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")

    calls = []
    monkeypatch.setattr(
        optimize_service, "_run_transcode_attempt",
        lambda cmd, out_path, source_info, job_id=None: (calls.append(cmd), (False, "x"))[1],
    )

    ok, err = optimize_service._transcode_optimized(
        str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"),
        source_info={"duration": 1.0}, stop_checker=lambda: True,
    )

    assert ok is False
    assert err == optimize_service.STOPPED_BY_USER
    assert calls == []  # no attempt ran at all


# ---------------------------------------------------------------------------
# WP3 T3.1: caps-driven ladder, x264 fallback semaphore + log, cancel-in-wait
# ---------------------------------------------------------------------------

_NVENC = Capabilities(has_nvenc=True, has_nvdec=True, has_scale_cuda=True, detail="nvenc")
_NO_NVENC = Capabilities(has_nvenc=False, has_nvdec=False, has_scale_cuda=False, detail="cpu")


def _encoder_of(cmd) -> str:
    if "-hwaccel" in cmd:
        return "nvenc_cuda"
    if "h264_nvenc" in cmd:
        return "nvenc"
    if "libx264" in cmd:
        return "x264"
    return "?"


def _capture_attempts(monkeypatch, *, succeed_on=None):
    """Record the encoder of each attempt; succeed only on ``succeed_on``."""
    seen = []

    def fake_attempt(cmd, out_path, source_info, job_id=None):
        enc = _encoder_of(cmd)
        seen.append(enc)
        return (enc == succeed_on), ("" if enc == succeed_on else f"{enc}-failed")

    monkeypatch.setattr(optimize_service, "_run_transcode_attempt", fake_attempt)
    return seen


def test_ladder_no_nvenc_goes_straight_to_x264(tmp_path, monkeypatch):
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NO_NVENC)
    seen = _capture_attempts(monkeypatch, succeed_on="x264")

    ok, err = optimize_service._transcode_optimized(
        str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"), source_info={"duration": 1.0},
    )

    assert ok is True
    assert seen == ["x264"]  # no NVENC attempts at all


def test_ladder_nvenc_exhausted_requeues_instead_of_inline_x264(tmp_path, monkeypatch):
    # F1: a GPU-pool job (NVENC present) whose NVENC variants all fail must NOT
    # run x264 inline in the GPU slot — it returns a requeue signal instead.
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NVENC)
    seen = _capture_attempts(monkeypatch, succeed_on=None)  # everything fails

    ok, err = optimize_service._transcode_optimized(
        str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"), source_info={"duration": 1.0},
    )

    assert ok is False
    assert seen == ["nvenc_cuda", "nvenc"]  # x264 NOT attempted inline
    assert optimize_service.is_requeue_signal(err)
    assert "nvenc-failed" in optimize_service.requeue_reason(err)


def test_force_x264_runs_inline_x264_only_and_never_requeues(tmp_path, monkeypatch):
    # F1: the requeued run carries force_x264 → ladder is [x264], runs inline in
    # the CPU_HEAVY pool even though NVENC is present, and cannot requeue again.
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NVENC)
    seen = _capture_attempts(monkeypatch, succeed_on="x264")

    ok, err = optimize_service._transcode_optimized(
        str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"),
        source_info={"duration": 1.0}, force_x264=True,
    )

    assert ok is True
    assert seen == ["x264"]  # no NVENC attempts; x264 ran inline
    assert not optimize_service.is_requeue_signal(err)


def test_force_x264_failure_is_plain_failure_not_requeue(tmp_path, monkeypatch):
    # Loop prevention: a force_x264 job that fails x264 returns a real failure,
    # never a second requeue signal.
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NVENC)
    seen = _capture_attempts(monkeypatch, succeed_on=None)  # x264 fails

    ok, err = optimize_service._transcode_optimized(
        str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"),
        source_info={"duration": 1.0}, force_x264=True,
    )

    assert ok is False
    assert seen == ["x264"]
    assert not optimize_service.is_requeue_signal(err)


def test_x264_fallback_logs_reason_unavailable(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NO_NVENC)
    _capture_attempts(monkeypatch, succeed_on="x264")

    with caplog.at_level(logging.WARNING, logger="moviegentleman.optimize"):
        optimize_service._transcode_optimized(
            str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"), source_info={"duration": 1.0},
        )

    msgs = [r.getMessage() for r in caplog.records]
    assert any("event=transcode.fallback" in m and "reason=nvenc_unavailable" in m for m in msgs)


def test_nvenc_exhausted_logs_requeue_reason_nvenc_failed(tmp_path, monkeypatch, caplog):
    # F1: a GPU-pool job that exhausts NVENC logs an event=transcode.requeue with
    # the nvenc_failed reason (it no longer runs — nor logs a fallback for — x264).
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NVENC)
    _capture_attempts(monkeypatch, succeed_on=None)  # every nvenc stage fails

    with caplog.at_level(logging.WARNING, logger="moviegentleman.optimize"):
        optimize_service._transcode_optimized(
            str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"), source_info={"duration": 1.0},
        )

    msgs = [r.getMessage() for r in caplog.records]
    assert any("event=transcode.requeue" in m and "reason=nvenc_failed" in m for m in msgs)
    assert not any("event=transcode.fallback" in m for m in msgs)  # x264 never ran


def test_x264_semaphore_limits_concurrency_to_one(tmp_path, monkeypatch):
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NO_NVENC)

    state = {"live": 0, "max": 0}
    lock = threading.Lock()

    def fake_attempt(cmd, out_path, source_info, job_id=None):
        with lock:
            state["live"] += 1
            state["max"] = max(state["max"], state["live"])
        time.sleep(0.05)
        with lock:
            state["live"] -= 1
        return True, ""

    monkeypatch.setattr(optimize_service, "_run_transcode_attempt", fake_attempt)

    def run(idx):
        optimize_service._transcode_optimized(
            str(tmp_path / f"in{idx}.avi"), str(tmp_path / f"out{idx}.mp4"),
            source_info={"duration": 1.0},
        )

    threads = [threading.Thread(target=run, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert state["max"] == 1  # global x264 slot serialised all four


def test_cancel_during_semaphore_wait_aborts_without_running(tmp_path, monkeypatch):
    monkeypatch.setattr(optimize_service, "_resolve_binary", lambda *_a: "ffmpeg.exe")
    monkeypatch.setattr(optimize_service, "detect_capabilities", lambda *a, **k: _NO_NVENC)

    def must_not_run(*_a, **_k):
        raise AssertionError("x264 attempt ran despite cancel during slot wait")

    monkeypatch.setattr(optimize_service, "_run_transcode_attempt", must_not_run)

    # Hold the global slot so the encode is forced to wait, then cancel mid-wait.
    optimize_service.X264_FALLBACK_SEMAPHORE.acquire()
    try:
        calls = {"n": 0}

        def stop_checker():
            calls["n"] += 1
            return calls["n"] > 1  # first poll False (waits), then cancelled

        ok, err = optimize_service._transcode_optimized(
            str(tmp_path / "in.avi"), str(tmp_path / "out.mp4"),
            source_info={"duration": 1.0}, stop_checker=stop_checker,
        )
    finally:
        optimize_service.X264_FALLBACK_SEMAPHORE.release()

    assert ok is False
    assert err == optimize_service.STOPPED_BY_USER
