"""
Validation helpers for generated video files.

.. deprecated::
    The implementation moved to :mod:`backend.media.integrity`. This module is
    kept as a thin re-export so existing imports
    (``from backend.services.video_integrity import ...``) keep working.
"""

from backend.media.integrity import (  # noqa: F401  (re-export)
    parse_positive_float,
    probe_video_info,
    validate_video_output,
)

__all__ = ["parse_positive_float", "probe_video_info", "validate_video_output"]
