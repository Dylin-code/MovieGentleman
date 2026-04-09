import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from backend.utils.ffmpeg_runtime import (
    FfmpegBundleSpec,
    extract_archive,
    fetch_latest_btbn_asset_url,
    get_ffmpeg_bundle_spec,
    install_extracted_bundle,
    resolve_binary_path,
)


def test_get_ffmpeg_bundle_spec_for_windows_x64():
    spec = get_ffmpeg_bundle_spec(system_name="Windows", machine_name="AMD64")

    assert spec == FfmpegBundleSpec("ffmpeg-master-latest-win64-gpl.zip", "zip")


def test_get_ffmpeg_bundle_spec_for_linux_arm64():
    spec = get_ffmpeg_bundle_spec(system_name="Linux", machine_name="aarch64")

    assert spec == FfmpegBundleSpec("ffmpeg-master-latest-linuxarm64-gpl.tar.xz", "tar.xz")


def test_get_ffmpeg_bundle_spec_raises_for_unsupported_platform():
    with pytest.raises(RuntimeError):
        get_ffmpeg_bundle_spec(system_name="Darwin", machine_name="arm64")


def test_fetch_latest_btbn_asset_url_returns_matching_asset():
    payload = {
        "assets": [
            {"name": "other.zip", "browser_download_url": "https://example.com/other.zip"},
            {
                "name": "ffmpeg-master-latest-win64-gpl.zip",
                "browser_download_url": "https://example.com/ffmpeg.zip",
            },
        ]
    }

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            self.close()

    def fake_urlopen(_request):
        return FakeResponse(json.dumps(payload).encode("utf-8"))

    url = fetch_latest_btbn_asset_url(
        FfmpegBundleSpec("ffmpeg-master-latest-win64-gpl.zip", "zip"),
        urlopen=fake_urlopen,
    )

    assert url == "https://example.com/ffmpeg.zip"


def test_resolve_binary_path_prefers_project_ffmpeg_bundle(tmp_path, monkeypatch):
    backend_dir = tmp_path / "backend"
    ffmpeg_dir = backend_dir / "ffmpeg" / "bin"
    ffmpeg_dir.mkdir(parents=True)
    bundled = ffmpeg_dir / "ffmpeg.exe"
    bundled.write_text("", encoding="utf-8")
    monkeypatch.delenv("FFMPEG_BIN", raising=False)
    monkeypatch.setattr("backend.utils.ffmpeg_runtime.shutil.which", lambda _: None)

    resolved = resolve_binary_path(
        "FFMPEG_BIN",
        "ffmpeg",
        project_root=tmp_path,
        backend_dir=backend_dir,
    )

    assert resolved == str(bundled)


def test_extract_archive_handles_zip_bundle(tmp_path):
    archive_path = tmp_path / "ffmpeg.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("ffmpeg-master-latest-win64-gpl/bin/ffmpeg.exe", "")
        archive.writestr("ffmpeg-master-latest-win64-gpl/bin/ffprobe.exe", "")

    extracted_root = extract_archive(archive_path, tmp_path / "extract", "zip")

    assert (extracted_root / "bin" / "ffmpeg.exe").exists()
    assert (extracted_root / "bin" / "ffprobe.exe").exists()


def test_extract_archive_handles_tar_xz_bundle(tmp_path):
    archive_path = tmp_path / "ffmpeg.tar.xz"
    with tarfile.open(archive_path, "w:xz") as archive:
        ffmpeg_file = tmp_path / "ffmpeg"
        ffmpeg_file.write_text("", encoding="utf-8")
        archive.add(ffmpeg_file, arcname="ffmpeg-master-latest-linux64-gpl/bin/ffmpeg")

    extracted_root = extract_archive(archive_path, tmp_path / "extract", "tar.xz")

    assert (extracted_root / "bin" / "ffmpeg").exists()


def test_install_extracted_bundle_replaces_existing_installation(tmp_path):
    install_dir = tmp_path / "backend" / "ffmpeg"
    old_bin = install_dir / "bin"
    old_bin.mkdir(parents=True)
    (old_bin / "old.txt").write_text("old", encoding="utf-8")

    extracted_root = tmp_path / "bundle"
    bundle_bin = extracted_root / "bin"
    bundle_bin.mkdir(parents=True)
    (bundle_bin / "ffmpeg.exe").write_text("new", encoding="utf-8")

    install_extracted_bundle(extracted_root, install_dir)

    assert (install_dir / "bin" / "ffmpeg.exe").exists()
    assert not (install_dir / "bin" / "old.txt").exists()
