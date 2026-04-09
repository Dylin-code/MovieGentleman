# MovieGentleman 2.1

MovieGentleman 2.1 is a local video management tool built with FastAPI and a static frontend. It includes movie browsing, tag management, thumbnail generation, streaming, video optimization, and diagnostic utilities.

The project now uses:
- `uv` for Python dependency management
- `.venv/` at the repository root as the local virtual environment
- `start.cmd` as the one-click entry point for setup and startup

## Requirements

- Windows 10 or Windows 11
- Python 3.12 or newer
- Network access for first-time ffmpeg download if ffmpeg is not already installed

## Quick Start

### One-click startup

Run this from the repository root:

```bat
start.cmd
```

`start.cmd` will:

1. Find a usable Python 3.12+ interpreter
2. Ensure `uv` is available
3. Create or update `.venv`
4. Sync dependencies from `pyproject.toml` and `uv.lock`
5. Check `ffmpeg` and `ffprobe`
6. Automatically download a matching ffmpeg bundle when missing
7. Start the FastAPI app and open the browser after the server is ready

Default URL:

```text
http://127.0.0.1:9000/
```

### Manual startup

```bash
uv sync
uv run uvicorn backend.main:app --host 0.0.0.0 --port 9000 --reload
```

## ffmpeg behavior

The runtime resolves `ffmpeg` and `ffprobe` in this order:

1. `FFMPEG_BIN` / `FFPROBE_BIN`
2. System `PATH`
3. Local project bundle under `backend/ffmpeg/bin/`

If none of these are available, startup will auto-download a supported bundle into `backend/ffmpeg/`.

Current auto-download support:

- Windows `x64`
- Windows `arm64`
- Linux `x64`
- Linux `arm64`

If your platform is not supported, install ffmpeg manually and optionally set:

```powershell
$env:FFMPEG_BIN = "C:\path\to\ffmpeg.exe"
$env:FFPROBE_BIN = "C:\path\to\ffprobe.exe"
```

## Dependency management

This project uses `uv` with `pyproject.toml`.

- Runtime dependencies: `[project.dependencies]`
- Dev and test dependencies: `[dependency-groups.dev]`

Useful commands:

```bash
uv sync
uv run pytest backend/tests
uv run uvicorn backend.main:app --host 0.0.0.0 --port 9000 --reload
```

## Testing

Run the backend test suite:

```bash
uv run pytest backend/tests
```

## Project structure

```text
.
|- backend/
|  |- main.py
|  |- database.py
|  |- models.py
|  |- schemas.py
|  |- routers/
|  |  |- movies.py
|  |  \- system.py
|  |- services/
|  |  |- actress_service.py
|  |  |- auto_tag_service.py
|  |  |- movie_service.py
|  |  |- optimize_service.py
|  |  |- status_manager.py
|  |  |- streaming_service.py
|  |  |- tag_service.py
|  |  \- thumbnail_service.py
|  |- scripts/
|  |  |- bootstrap.py
|  |  |- seed_data.py
|  |  \- verify_db.py
|  |- static/
|  |- tests/
|  \- utils/
|     |- ffmpeg_runtime.py
|     |- file_utils.py
|     |- javbus_scraper.py
|     |- mp4_atoms.py
|     \- video.py
|- pyproject.toml
|- uv.lock
\- start.cmd
```

## Main features

- Movie listing and metadata management
- Tag CRUD
- Thumbnail and preview generation
- Single and batch video optimization
- MP4 faststart inspection and rewrite
- Streaming with HTTP range support
- Video diagnostics
- Entry points for auto-tagging and related enrichment workflows

## Notes

- `.venv/`, `node_modules/`, `*.db`, and `backend/ffmpeg/` should stay out of version control
- `backend/ffmpeg/` is a runtime artifact and can be recreated automatically
- To force a fresh ffmpeg install, remove `backend/ffmpeg/` and run `start.cmd` again

## Known issues

- FastAPI still uses `@app.on_event("startup")`, so tests currently show a deprecation warning
- Some SQLModel `from_orm` usage still produces a deprecation warning
- Optional CLIP and InsightFace related flows still need their own extra dependency and model setup if you plan to enable them
