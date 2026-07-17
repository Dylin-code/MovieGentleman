"""Guardrails for the WP4 source-layout acceptance criteria."""

from __future__ import annotations

import ast
import re
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_SOURCE_SUFFIXES = {".py", ".js", ".css", ".html"}
WINDOW_ASSIGNMENT = re.compile(r"\bwindow\.[A-Za-z_$][\w$]*\s*=")


def _production_source_files() -> list[Path]:
    return [
        path
        for path in BACKEND_ROOT.rglob("*")
        if path.is_file()
        and path.suffix in PROJECT_SOURCE_SUFFIXES
        and "tests" not in path.parts
        and "ffmpeg" not in path.parts
    ]


def test_production_source_files_stay_below_1000_lines():
    oversized = {
        path.relative_to(BACKEND_ROOT).as_posix(): len(
            path.read_text(encoding="utf-8").splitlines()
        )
        for path in _production_source_files()
        if len(path.read_text(encoding="utf-8").splitlines()) > 1000
    }

    assert oversized == {}


def test_routers_do_not_import_private_symbols():
    violations: list[str] = []
    for path in (BACKEND_ROOT / "routers").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name.startswith("_"):
                        violations.append(f"{path.name}:{node.lineno}:{alias.name}")

    assert violations == []


def test_frontend_modules_do_not_publish_window_globals():
    violations = {
        path.name: WINDOW_ASSIGNMENT.findall(path.read_text(encoding="utf-8"))
        for path in (BACKEND_ROOT / "static" / "js").glob("*.js")
        if WINDOW_ASSIGNMENT.search(path.read_text(encoding="utf-8"))
    }

    assert violations == {}


def test_index_uses_current_modular_stylesheet_version():
    index_html = (BACKEND_ROOT / "static" / "index.html").read_text(encoding="utf-8")

    assert 'href="style.css?v=8"' in index_html


def test_index_declares_a_local_favicon():
    static_root = BACKEND_ROOT / "static"
    index_html = (static_root / "index.html").read_text(encoding="utf-8")

    assert 'rel="icon" href="favicon.svg"' in index_html
    assert (static_root / "favicon.svg").is_file()
