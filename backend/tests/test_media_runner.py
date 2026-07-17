"""Tests for the media subprocess runner and process registry."""

import subprocess
import sys

from backend.media.runner import (
    ProcessHandle,
    ProcessRegistry,
    run_command,
    start_process,
)


def test_run_command_captures_stdout():
    result = run_command([sys.executable, "-c", "print('hello')"])
    assert result.returncode == 0
    assert result.stdout.strip() == b"hello"


def test_run_command_forwards_stdin_bytes():
    result = run_command(
        [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
        input_bytes=b"payload",
    )
    assert result.returncode == 0
    assert result.stdout == b"payload"


def test_run_command_timeout_raises():
    import pytest

    with pytest.raises(subprocess.TimeoutExpired):
        run_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)


class _FakePopen:
    def __init__(self):
        self.terminated = False
        self.killed = False
        self._alive = True

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self.terminated = True
        self._alive = False

    def kill(self):
        self.killed = True
        self._alive = False


def test_registry_register_get_unregister():
    registry = ProcessRegistry()
    handle = ProcessHandle(id="abc", process=_FakePopen(), cmd=["ffmpeg"])

    registry.register(handle)
    assert registry.get("abc") is handle
    assert "abc" in registry.active_ids()

    registry.unregister("abc")
    assert registry.get("abc") is None


def test_registry_terminate_marks_process():
    registry = ProcessRegistry()
    fake = _FakePopen()
    registry.register(ProcessHandle(id="x", process=fake, cmd=["ffmpeg"]))

    assert registry.terminate("x") is True
    assert fake.terminated is True
    assert registry.terminate("missing") is False


def test_registry_terminate_all():
    registry = ProcessRegistry()
    fakes = [_FakePopen() for _ in range(3)]
    for i, fake in enumerate(fakes):
        registry.register(ProcessHandle(id=str(i), process=fake, cmd=["ffmpeg"]))

    registry.terminate_all()

    assert all(fake.terminated for fake in fakes)


def test_start_process_tracks_and_runs():
    from backend.media import runner

    handle = start_process([sys.executable, "-c", "print('ok')"])
    try:
        assert runner.registry.get(handle.id) is handle
        stdout, _ = handle.process.communicate(timeout=10)
        assert stdout.strip() == b"ok"
    finally:
        runner.registry.unregister(handle.id)

    assert runner.registry.get(handle.id) is None


def test_start_process_untracked():
    from backend.media import runner

    handle = start_process([sys.executable, "-c", "pass"], track=False)
    try:
        assert runner.registry.get(handle.id) is None
        handle.process.communicate(timeout=10)
    finally:
        handle.process.wait(timeout=10)
