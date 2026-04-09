from pathlib import Path

from backend.scripts.bootstrap import (
    BootstrapConfig,
    build_browser_probe_command,
    build_server_command,
    ensure_ffmpeg_available,
    load_config,
)


def test_load_config_uses_defaults():
    config = load_config({})

    assert config.host == "127.0.0.1"
    assert config.port == 9000


def test_load_config_reads_environment_values():
    config = load_config({"HOST": "localhost", "PORT": "8123"})

    assert config.host == "localhost"
    assert config.port == 8123


def test_build_server_command_uses_uv_run_and_project_port():
    config = BootstrapConfig(host="localhost", port=7001)

    command = build_server_command(config, ["uv"])

    assert command == [
        "uv",
        "run",
        "uvicorn",
        "backend.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        "7001",
        "--reload",
    ]


def test_build_browser_probe_command_targets_configured_url():
    config = BootstrapConfig(host="127.0.0.1", port=9123, project_root=Path("."), venv_dir=Path(".venv"))

    command = build_browser_probe_command(config)

    assert command[:5] == ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command"]
    assert "http://127.0.0.1:9123/" in command[-1]


def test_ensure_ffmpeg_available_raises_when_missing(tmp_path, monkeypatch):
    backend_dir = tmp_path / "backend"
    backend_dir.mkdir()
    config = BootstrapConfig(host="127.0.0.1", port=9000, project_root=tmp_path, venv_dir=tmp_path / ".venv", backend_dir=backend_dir)
    monkeypatch.setattr(
        "backend.scripts.bootstrap.resolve_binary_path",
        lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError("missing")),
    )

    try:
        ensure_ffmpeg_available(config, auto_install=False)
    except FileNotFoundError as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("Expected FileNotFoundError when ffmpeg/ffprobe are unavailable")
