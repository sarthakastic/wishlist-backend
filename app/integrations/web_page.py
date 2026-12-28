"""Fetches a public web page from a link a user gave us.

The link is untrusted, so the server must not become a way into private systems (SSRF):
only HTTPS on port 443, only public IPv4 addresses, and the address that was checked is
the one connected to, so DNS can't change in between. Every redirect is checked again.
"""
import ipaddress
import logging
import socket
import time
import zlib
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

MAX_BYTES = 5 * 1024 * 1024  # Amazon product pages are close to 3 MB
MAX_REDIRECTS = 4
TOTAL_SECONDS = 9.0
STEP_SECONDS = 5.0
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; LinkPreview/1.0)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-IN,en;q=0.9",
    "Accept-Encoding": "gzip"
}


class PageUnavailable(Exception):
    """The page can't be read: blocked, too slow, not a web page or not allowed."""

    def __init__(self, reason: str, url: str | None = None):
        super().__init__(reason)
        # Where redirects led before it failed, if anywhere
        self.url = url


@dataclass
class Page:
    url: str
    html: str


def public_address(host: str) -> str:
    """An IPv4 address for `host`; refuses if any of its addresses isn't public."""
    try:
        found = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise PageUnavailable("unknown host")

    addresses = [entry[4][0] for entry in found]
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise PageUnavailable("address not allowed")
    if not addresses:
        raise PageUnavailable("unknown host")
    return addresses[0]


def _checked_url(url: httpx.URL) -> httpx.URL:
    if url.scheme == "http" and url.port in (None, 80):
        url = url.copy_with(scheme="https", port=None)
    if url.scheme != "https" or url.port not in (None, 443) or not url.host or url.userinfo:
        raise PageUnavailable("link not allowed")
    return url.copy_with(fragment=None)


def _read_body(response: httpx.Response, deadline: float) -> bytes:
    """Up to MAX_BYTES of the page. Unzips in bounded steps, so a zip bomb can't grow."""
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in ("identity", "gzip", ""):
        raise PageUnavailable("unsupported encoding")
    unzip = zlib.decompressobj(wbits=31) if encoding == "gzip" else None

    body = bytearray()
    for chunk in response.iter_raw():
        if time.monotonic() > deadline:
            raise PageUnavailable("too slow")
        room = MAX_BYTES - len(body)
        body += unzip.decompress(chunk, room) if unzip else chunk[:room]
        if len(body) >= MAX_BYTES:
            break
    return bytes(body)


def fetch_page(link: str, transport: httpx.BaseTransport | None = None) -> Page:
    deadline = time.monotonic() + TOTAL_SECONDS
    reached = None

    # trust_env=False: no proxy or .netrc credentials. No cookies are carried over.
    try:
        with httpx.Client(transport=transport, trust_env=False, timeout=STEP_SECONDS) as client:
            url = _checked_url(httpx.URL(link))
            for _ in range(MAX_REDIRECTS + 1):
                if time.monotonic() > deadline:
                    raise PageUnavailable("too slow")
                host = url.host
                request = client.build_request(
                    "GET",
                    url.copy_with(host=public_address(host)),
                    headers={**HEADERS, "Host": url.netloc.decode("ascii")},
                    # Certificates are still checked against the real host name
                    extensions={
                        "sni_hostname": url.raw_host.decode("ascii"),
                        "timeout": httpx.Timeout(STEP_SECONDS).as_dict()
                    }
                )
                request.headers.pop("cookie", None)
                response = client.send(request, stream=True, follow_redirects=False)
                try:
                    if response.is_redirect:
                        url = _checked_url(url.join(response.headers["location"]))
                        reached = str(url)
                        continue
                    if response.status_code != 200:
                        raise PageUnavailable(f"status {response.status_code}")
                    if "html" not in response.headers.get("content-type", "").lower():
                        raise PageUnavailable("not a web page")
                    body = _read_body(response, deadline)
                    charset = response.charset_encoding or "utf-8"
                    try:
                        html = body.decode(charset, errors="replace")
                    except LookupError:
                        html = body.decode("utf-8", errors="replace")
                    return Page(url=str(url), html=html)
                finally:
                    response.close()
            raise PageUnavailable("too many redirects")
    except PageUnavailable as error:
        error.url = reached
        raise
    except (httpx.HTTPError, httpx.InvalidURL, zlib.error, ValueError) as error:
        raise PageUnavailable(type(error).__name__, reached)
