from __future__ import annotations

import json
import os
import platform
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

GITHUB_RELEASE_API = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest"
DOWNLOAD_USER_AGENT = "MovieGentleman/2.1"


@dataclass(frozen=True)
class FfmpegBundleSpec:
    asset_name: str
    archive_kind: str


def binary_filename(binary_name: str, system_name: str | None = None) -> str:
    system_value = (system_name or platform.system()).lower()
    return f"{binary_name}.exe" if system_value == "windows" else binary_name


def resolve_binary_path(
    env_var: str,
    binary_name: str,
    *,
    project_root: Path | None = None,
    backend_dir: Path | None = None,
) -> str:
    env_path = os.environ.get(env_var)
    if env_path:
        env_candidate = Path(env_path)
        if env_candidate.is_file():
            return str(env_candidate)
        resolved_env = shutil.which(env_path)
        if resolved_env:
            return resolved_env

    resolved = shutil.which(binary_name)
    if resolved:
        return resolved

    root_dir = Path(project_root) if project_root else Path(__file__).resolve().parents[2]
    backend_root = Path(backend_dir) if backend_dir else root_dir / "backend"
    file_name = binary_filename(binary_name)
    candidates = [
        root_dir / "ffmpeg" / "bin" / file_name,
        backend_root / "ffmpeg" / "bin" / file_name,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    raise FileNotFoundError(
        f"{binary_name} not found. Install ffmpeg and ensure {file_name} is in PATH, "
        f"or place it under {backend_root / 'ffmpeg' / 'bin'}, or set {env_var}."
    )


def get_ffmpeg_bundle_spec(
    system_name: str | None = None,
    machine_name: str | None = None,
) -> FfmpegBundleSpec:
    system_value = (system_name or platform.system()).lower()
    machine_value = (machine_name or platform.machine()).lower()

    if system_value == "windows":
        if machine_value in {"amd64", "x86_64"}:
            return FfmpegBundleSpec("ffmpeg-master-latest-win64-gpl.zip", "zip")
        if machine_value in {"arm64", "aarch64"}:
            return FfmpegBundleSpec("ffmpeg-master-latest-winarm64-gpl.zip", "zip")
    if system_value == "linux":
        if machine_value in {"amd64", "x86_64"}:
            return FfmpegBundleSpec("ffmpeg-master-latest-linux64-gpl.tar.xz", "tar.xz")
        if machine_value in {"arm64", "aarch64"}:
            return FfmpegBundleSpec("ffmpeg-master-latest-linuxarm64-gpl.tar.xz", "tar.xz")

    raise RuntimeError(
        f"Automatic ffmpeg download is not supported on {system_value}/{machine_value}. "
        "Install ffmpeg manually and set FFMPEG_BIN / FFPROBE_BIN if needed."
    )


def fetch_latest_btbn_asset_url(
    spec: FfmpegBundleSpec,
    *,
    urlopen=urllib.request.urlopen,
) -> str:
    request = urllib.request.Request(
        GITHUB_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": DOWNLOAD_USER_AGENT,
        },
    )
    with urlopen(request) as response:
        payload = json.load(response)

    for asset in payload.get("assets", []):
        if asset.get("name") == spec.asset_name:
            url = asset.get("browser_download_url")
            if url:
                return url
            break

    raise RuntimeError(f"Unable to find ffmpeg asset {spec.asset_name} in latest BtbN release.")


def download_file(url: str, destination: Path, *, urlopen=urllib.request.urlopen) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": DOWNLOAD_USER_AGENT})
    with urlopen(request) as response, destination.open("wb") as output_file:
        shutil.copyfileobj(response, output_file)


def extract_archive(archive_path: Path, destination_dir: Path, archive_kind: str) -> Path:
    destination_dir.mkdir(parents=True, exist_ok=True)
    if archive_kind == "zip":
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(destination_dir)
    elif archive_kind == "tar.xz":
        with tarfile.open(archive_path, mode="r:xz") as archive:
            archive.extractall(destination_dir, filter="data")
    else:
        raise ValueError(f"Unsupported archive kind: {archive_kind}")

    entries = [entry for entry in destination_dir.iterdir()]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return destination_dir


def install_extracted_bundle(extracted_root: Path, install_dir: Path) -> None:
    install_dir.parent.mkdir(parents=True, exist_ok=True)
    if install_dir.exists():
        shutil.rmtree(install_dir)

    if extracted_root.is_dir() and (extracted_root / "bin").exists():
        shutil.move(str(extracted_root), str(install_dir))
        return

    install_dir.mkdir(parents=True, exist_ok=True)
    for child in extracted_root.iterdir():
        shutil.move(str(child), str(install_dir / child.name))


def install_ffmpeg_bundle(
    install_dir: Path,
    *,
    system_name: str | None = None,
    machine_name: str | None = None,
    urlopen=urllib.request.urlopen,
) -> Path:
    spec = get_ffmpeg_bundle_spec(system_name=system_name, machine_name=machine_name)
    download_url = fetch_latest_btbn_asset_url(spec, urlopen=urlopen)

    with tempfile.TemporaryDirectory(prefix="moviegentleman_ffmpeg_") as temp_dir_name:
        temp_dir = Path(temp_dir_name)
        archive_path = temp_dir / spec.asset_name
        extracted_dir = temp_dir / "extracted"
        download_file(download_url, archive_path, urlopen=urlopen)
        extracted_root = extract_archive(archive_path, extracted_dir, spec.archive_kind)
        install_extracted_bundle(extracted_root, install_dir)

    return install_dir
