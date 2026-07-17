"""
Small filesystem helpers shared across services (T4.5 consolidation).
"""

import os


def remove_file_quietly(path: str) -> None:
    """Delete ``path`` if it exists, swallowing OS errors (best-effort cleanup)."""
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
