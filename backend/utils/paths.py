from __future__ import annotations

import tempfile
from pathlib import Path


def default_ssd_tmp_dir() -> str:
    return str(Path(tempfile.gettempdir()) / "moviegentleman")
