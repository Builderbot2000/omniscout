"""Checks that links open, and tells apart dead ones from ones we could not verify."""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

DEAD = {404, 410}
USER_AGENT = "Mozilla/5.0 (compatible; omniscout link check)"


class _Refused(Exception):
    """The address is not on the public web."""


def _require_public(url: str) -> None:
    """Refuse local and private addresses: these URLs come from pages we do not trust."""
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        raise _Refused("not a web address")
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if "." not in host or host.endswith((".local", ".internal", ".localhost")):
            raise _Refused("not a public address") from None
        if _proxied(parts.scheme, host):
            return  # The proxy looks the name up, so there is nothing to check here.
        found = socket.getaddrinfo(host, None)
        addresses = [ipaddress.ip_address(entry[4][0].split("%")[0]) for entry in found]
    if not all(address.is_global for address in addresses):
        raise _Refused("not a public address")


def _proxied(scheme: str, host: str) -> bool:
    return scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(host)


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_public(url: str, user_agent: str, timeout: float):
    """Open a public web address, refusing private ones on the way."""
    _require_public(url)
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    return urllib.request.build_opener(_PublicRedirects).open(request, timeout=timeout)


def check(url: str, timeout: float = 15) -> tuple[str, str]:
    """Return ("ok" | "dead" | "unverified", reason)."""
    try:
        with open_public(url, USER_AGENT, timeout):
            return "ok", ""
    except _Refused as error:
        return "dead", str(error)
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
