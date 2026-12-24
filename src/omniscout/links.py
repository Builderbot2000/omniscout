"""Checks that links open, and tells apart dead ones from ones we could not verify."""

from __future__ import annotations

import socket
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DEAD = {404, 410}
USER_AGENT = "Mozilla/5.0 (compatible; omniscout link check)"


def open_url(url: str, user_agent: str, timeout: float):
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    return urllib.request.urlopen(request, timeout=timeout)


def check(url: str, timeout: float = 15) -> tuple[str, str]:
    """Return ("ok" | "dead" | "unverified", reason)."""
    try:
        with open_url(url, USER_AGENT, timeout):
            return "ok", ""
    except urllib.error.HTTPError as error:
        if error.code in DEAD:
            return "dead", f"page not found ({error.code})"
        # Many sites turn scripts away while working fine in a browser.
        return "unverified", f"site answered {error.code}"
    except Exception as error:  # noqa: BLE001 - one odd URL must not end the run
        reason = getattr(error, "reason", error)
        if isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_NONAME:
            return "dead", "no such site"
        return "unverified", str(reason) or type(reason).__name__


def check_all(urls: list[str]) -> dict[str, tuple[str, str]]:
    with ThreadPoolExecutor(max_workers=12) as pool:
        return dict(zip(urls, pool.map(check, urls), strict=True))
