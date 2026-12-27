"""Fetch claim files from links, without letting a link reach our own network."""
import ipaddress
import os
import socket
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import httpx

MAX_BYTES = 25 * 1024 * 1024
MAGIC = {b"%PDF": ".pdf", b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png"}


class BadFile(ValueError):
    """The file itself is the problem, so trying again will not help."""


def file_type(data):
    """Decide by the first bytes, never by the name."""
    for start, ending in MAGIC.items():
        if data.startswith(start):
            return ending
    raise BadFile("Only PDF, JPG and PNG files can be read")


def check_url(url):
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BadFile("File links must start with http:// or https://")
    if os.getenv("ALLOW_PRIVATE_URLS") == "1":  # only for testing on a laptop
        return
    for info in socket.getaddrinfo(parts.hostname, parts.port or 443):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise BadFile("File links must not point to a private address")


def download(url):
    for _ in range(4):  # follow up to 3 redirects, checking every stop
        check_url(url)
        data = bytearray()
        with httpx.stream("GET", url, timeout=60) as reply:
            if reply.is_redirect:
                url = urljoin(url, reply.headers["location"])
                continue
            if reply.status_code in (400, 401, 403, 404, 410):
                raise BadFile(f"A claim file could not be downloaded (HTTP {reply.status_code})")
            reply.raise_for_status()
            for chunk in reply.iter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    raise BadFile("A file is larger than 25 MB")
            return bytes(data)
    raise BadFile("Too many redirects")


def name_from(url, number):
    return Path(unquote(urlparse(url).path)).name or f"file-{number}"
