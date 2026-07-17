"""
AppConfig access — the single row (id=1) of application settings.

Public home of the get-or-create helper so routers never import private
``_``-prefixed functions (T4.1). ``backend.services.optimize_service`` keeps a
``_get_app_config`` alias for backward compatibility.
"""

from sqlmodel import Session

from backend.models import AppConfig


def get_app_config(session: Session) -> AppConfig:
    """Return the singleton :class:`AppConfig` row, creating it when missing."""
    config = session.get(AppConfig, 1)
    if config:
        return config
    config = AppConfig(id=1)
    session.add(config)
    session.commit()
    return config
