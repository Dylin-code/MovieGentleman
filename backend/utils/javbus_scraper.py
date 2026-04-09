from __future__ import annotations

from typing import List


def fetch_actress_names_by_code(code: str, timeout_s: float = 12.0) -> List[str]:
    """
    Fetch actress names from javbus.com by designation code (e.g., "WAAA-134").

    Notes:
    - This is a best-effort scraper; the site may block requests or change layout.
    - Returns a list; caller can join with ', ' to fit a single-string `girl_name`.
    """
    code = (code or "").strip()
    if not code or code.upper() == "UNKNOWN":
        return []

    try:
        import requests  # type: ignore
        from bs4 import BeautifulSoup  # type: ignore
    except Exception as e:
        raise RuntimeError(
            "Scraper dependencies are not installed. Run: pip install requests beautifulsoup4"
        ) from e

    url = f"https://www.javbus.com/{code.upper()}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    session = requests.Session()
    resp = session.get(url, headers=headers, timeout=timeout_s, allow_redirects=True)
    if resp.status_code >= 400:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")

    # Legacy WinForms code used `.genre a[href*="/star/"]`; keep a broad net but de-dup.
    links = soup.select('a[href*="/star/"]')
    names: List[str] = []
    seen = set()
    for a in links:
        text = (a.get_text() or "").strip()
        if not text:
            continue
        if text in seen:
            continue
        seen.add(text)
        names.append(text)

    return names

