"""
Text helpers shared across services (T4.5 consolidation).
"""

from typing import Optional


def safe_text(value: Optional[str]) -> Optional[str]:
    """Coerce ``value`` into valid UTF-8, replacing undecodable bytes.

    Used when echoing file paths / OS error messages back through JSON
    responses, where surrogate characters from the filesystem would make
    ``json.dumps`` fail.
    """
    if value is None:
        return None
    return value.encode("utf-8", "replace").decode("utf-8")
