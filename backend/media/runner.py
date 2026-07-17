"""
Subprocess execution and process tracking for the media layer.

Two responsibilities:

* :func:`run_command` — a thin, blocking wrapper over ``subprocess.run`` with a
  uniform capture policy (stdout/stderr captured as bytes, optional timeout and
  stdin payload). Semantics match the historical direct ``subprocess.run``
  calls so existing behaviour is preserved when call sites migrate.
* :class:`ProcessRegistry` / :func:`start_process` — infrastructure for
  launching a long-running ffmpeg process while keeping a handle to its
  :class:`subprocess.Popen`, so a scheduler can terminate it later (design D5).

This module only provides the plumbing; nothing here is wired into the task
scheduler yet.
"""

from __future__ import annotations

import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence


def run_command(
    cmd: Sequence[str],
    timeout: Optional[float] = None,
    input_bytes: Optional[bytes] = None,
) -> "subprocess.CompletedProcess[bytes]":
    """Run ``cmd`` to completion, capturing stdout/stderr as bytes.

    Parameters
    ----------
    cmd:
        Argument vector (as produced by the builders in ``media.ffmpeg``).
    timeout:
        Optional seconds before a :class:`subprocess.TimeoutExpired` is raised.
    input_bytes:
        Optional payload written to the child's stdin (used by the in-memory
        faststart remux path).
    """
    return subprocess.run(
        list(cmd),
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


@dataclass
class ProcessHandle:
    """A tracked child process plus the command that launched it."""

    id: str
    process: "subprocess.Popen[bytes]"
    cmd: List[str]

    def terminate(self) -> None:
        """Request termination of the child process (best effort)."""
        if self.process.poll() is None:
            try:
                self.process.terminate()
            except (OSError, ValueError):
                pass

    def kill(self) -> None:
        """Forcefully kill the child process (best effort)."""
        if self.process.poll() is None:
            try:
                self.process.kill()
            except (OSError, ValueError):
                pass


@dataclass
class ProcessRegistry:
    """Thread-safe registry of live :class:`ProcessHandle` instances.

    Lets a scheduler enumerate and terminate in-flight subprocesses (e.g. to
    cancel a running transcode). Handles are keyed by an opaque id.
    """

    _handles: Dict[str, ProcessHandle] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def register(self, handle: ProcessHandle) -> None:
        with self._lock:
            self._handles[handle.id] = handle

    def unregister(self, handle_id: str) -> None:
        with self._lock:
            self._handles.pop(handle_id, None)

    def get(self, handle_id: str) -> Optional[ProcessHandle]:
        with self._lock:
            return self._handles.get(handle_id)

    def active_ids(self) -> List[str]:
        with self._lock:
            return list(self._handles.keys())

    def terminate(self, handle_id: str) -> bool:
        """Terminate a single tracked process; returns ``True`` if found."""
        handle = self.get(handle_id)
        if handle is None:
            return False
        handle.terminate()
        return True

    def terminate_all(self) -> None:
        """Terminate every tracked process (best effort)."""
        for handle_id in self.active_ids():
            self.terminate(handle_id)


# Module-level registry shared by callers that opt into tracking.
registry = ProcessRegistry()


def start_process(
    cmd: Sequence[str],
    input_bytes: Optional[bytes] = None,
    *,
    track: bool = True,
    handle_id: Optional[str] = None,
    reg: Optional[ProcessRegistry] = None,
) -> ProcessHandle:
    """Launch ``cmd`` and return a :class:`ProcessHandle`.

    When ``track`` is true (default) the handle is added to a
    :class:`ProcessRegistry` so it can be terminated by id later — ``reg``
    selects the registry (defaulting to the module-level :data:`registry`) and
    ``handle_id`` overrides the generated id (the scheduler keys handles by
    job id so a cancel can find them). Callers are responsible for waiting on /
    communicating with ``handle.process`` and for unregistering when finished.
    """
    stdin = subprocess.PIPE if input_bytes is not None else None
    process: "subprocess.Popen[bytes]" = subprocess.Popen(
        list(cmd),
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    handle = ProcessHandle(id=handle_id or uuid.uuid4().hex, process=process, cmd=list(cmd))
    if track:
        (reg or registry).register(handle)
    return handle


def run_tracked(
    cmd: Sequence[str],
    handle_id: str,
    *,
    reg: Optional[ProcessRegistry] = None,
    input_bytes: Optional[bytes] = None,
    timeout: Optional[float] = None,
) -> "subprocess.CompletedProcess[bytes]":
    """Run ``cmd`` to completion while tracked in ``reg`` under ``handle_id``.

    Identical capture semantics to :func:`run_command`, but the child is
    registered for the duration so a scheduler can terminate it (a terminate
    makes ``communicate`` return with a non-zero ``returncode``). The handle is
    always unregistered before returning.
    """
    registry_ = reg or registry
    handle = start_process(cmd, input_bytes=input_bytes, handle_id=handle_id, reg=registry_)
    try:
        stdout, stderr = handle.process.communicate(input=input_bytes, timeout=timeout)
    finally:
        registry_.unregister(handle.id)
    return subprocess.CompletedProcess(list(cmd), handle.process.returncode, stdout, stderr)
