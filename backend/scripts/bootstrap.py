from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from backend.utils.ffmpeg_runtime import install_ffmpeg_bundle, resolve_binary_path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9000
PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENV_DIR = PROJECT_ROOT / ".venv"
VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe"
BACKEND_DIR = PROJECT_ROOT / "backend"

Runner = Callable[..., subprocess.CompletedProcess[str]]
PopenFactory = Callable[..., subprocess.Popen]


@dataclass(frozen=True)
class BootstrapConfig:
    host: str
    port: int
    project_root: Path = PROJECT_ROOT
    venv_dir: Path = VENV_DIR
    backend_dir: Path = BACKEND_DIR

    @property
    def venv_python(self) -> Path:
        return self.venv_dir / "Scripts" / "python.exe"


def load_config(env: dict[str, str] | None = None) -> BootstrapConfig:
    environment = env or os.environ
    host = environment.get("HOST", DEFAULT_HOST)
    port = int(environment.get("PORT", str(DEFAULT_PORT)))
    return BootstrapConfig(host=host, port=port)


def resolve_uv_command(which: Callable[[str], str | None] = shutil.which) -> list[str]:
    uv_path = which("uv")
    if uv_path:
        return [uv_path]

    if VENV_PYTHON.exists():
        return [str(VENV_PYTHON), "-m", "uv"]

    return [sys.executable, "-m", "uv"]


def run_checked(command: Sequence[str], *, cwd: Path | None = None, runner: Runner = subprocess.run) -> None:
    runner(list(command), cwd=str(cwd) if cwd else None, check=True, text=True)


def ensure_uv_available(
    runner: Runner = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    uv_path = which("uv")
    if uv_path:
        return [uv_path]

    run_checked([sys.executable, "-m", "pip", "install", "uv"], runner=runner)
    return resolve_uv_command(which)


def ensure_project_environment(
    config: BootstrapConfig,
    *,
    runner: Runner = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    uv_command = ensure_uv_available(runner=runner, which=which)

    if not config.venv_python.exists():
        run_checked([*uv_command, "venv", str(config.venv_dir)], cwd=config.project_root, runner=runner)

    run_checked([*uv_command, "sync"], cwd=config.project_root, runner=runner)
    return uv_command


def build_server_command(config: BootstrapConfig, uv_command: Sequence[str]) -> list[str]:
    return [
        *uv_command,
        "run",
        "uvicorn",
        "backend.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        str(config.port),
        "--reload",
    ]


def build_browser_probe_command(config: BootstrapConfig) -> list[str]:
    url = f"http://{config.host}:{config.port}/"
    script = (
        "$ProgressPreference='SilentlyContinue'; "
        f"$url='{url}'; "
        "for ($i = 0; $i -lt 60; $i++) { "
        "try { "
        "$r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 $url; "
        "if ($r.StatusCode -ge 200) { Start-Process $url; break } "
        "} catch {} "
        "Start-Sleep -Milliseconds 500 "
        "}"
    )
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]


def ensure_ffmpeg_available(config: BootstrapConfig, *, auto_install: bool = True) -> None:
    try:
        resolve_binary_path("FFMPEG_BIN", "ffmpeg", project_root=config.project_root, backend_dir=config.backend_dir)
        resolve_binary_path("FFPROBE_BIN", "ffprobe", project_root=config.project_root, backend_dir=config.backend_dir)
    except FileNotFoundError:
        if not auto_install:
            raise
        install_ffmpeg_bundle(config.backend_dir / "ffmpeg")
        resolve_binary_path("FFMPEG_BIN", "ffmpeg", project_root=config.project_root, backend_dir=config.backend_dir)
        resolve_binary_path("FFPROBE_BIN", "ffprobe", project_root=config.project_root, backend_dir=config.backend_dir)


def start_browser_probe(config: BootstrapConfig, popen_factory: PopenFactory = subprocess.Popen) -> None:
    popen_factory(build_browser_probe_command(config))


def main() -> int:
    config = load_config()
    uv_command = ensure_project_environment(config)
    ensure_ffmpeg_available(config)
    start_browser_probe(config)
    server_command = build_server_command(config, uv_command)
    completed = subprocess.run(server_command, cwd=str(config.project_root), check=False)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
