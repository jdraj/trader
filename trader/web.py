"""Fetching from the internet: size and time limits, and no reaching into the home network."""
import ipaddress
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

import httpx

from . import db
from .errors import TraderError

AGENT = "trader-app/1.0 (personal desktop feed reader)"
MAX_BYTES = 8_000_000
BLOCKED = "175.139.142.25"  # where Malaysian internet providers send lookups for sites the regulator, MCMC, has blocked; it never answers


def _check(url: str) -> None:
    """Links come from feeds that anyone can write, so they must not point at this computer or the router."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise TraderError("Only http and https addresses can be opened.")
    try:
        found = {a[4][0] for a in socket.getaddrinfo(parts.hostname, None)}
    except (OSError, UnicodeError):
        return  # can't be looked up here, so the request itself will fail or go through a proxy
    if BLOCKED in found:
        raise TraderError(f"{parts.hostname} appears to be blocked by your internet provider. The rest of Trader isn't affected.")
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        raise TraderError("That address is on a private network.")


def get(url: str, agent: str = AGENT, params: dict | None = None, limit: int = MAX_BYTES) -> bytes:
    try:
        with httpx.Client(timeout=15, headers={"User-Agent": agent}) as client:
            for _ in range(6):
                _check(url)
                with client.stream("GET", url, params=params) as r:
                    if r.is_redirect:
                        url, params = urljoin(str(r.url), r.headers.get("location", "")), None
                        continue
                    if r.status_code >= 400:
                        raise TraderError(f"{r.url.host} refused the request ({r.status_code}).")
                    body = bytearray()
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > limit:
                            raise TraderError(f"{r.url.host} sent more than expected.")
                    return bytes(body)
        raise TraderError("Too many redirects.")
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise TraderError(f"Couldn't reach {urlsplit(url).hostname or 'that site'}.") from e


def xml(data: bytes) -> ElementTree.Element:
    if b"<!ENTITY" in data:  # never needed in feeds or filings, and a known way to attack XML readers
        raise TraderError("That file isn't in a format the app accepts.")
    try:
        return ElementTree.fromstring(data.strip())
    except (ElementTree.ParseError, ValueError, LookupError) as e:
        raise TraderError("That page isn't a valid feed.") from e


_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


def cached(key: str, seconds: float, load):
    """Keeps an answer in the database. If a refresh fails, the previous answer is used."""
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        old = db.get_setting(f"cache:{key}")
        if old and time.time() - old["at"] < seconds:
            return old["value"]
        try:
            value = load()
        except TraderError:
            if old:
                return old["value"]
            raise
        db.set_setting(f"cache:{key}", {"at": time.time(), "value": value})
        return value
