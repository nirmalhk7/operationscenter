import ipaddress
import re
import socket
import subprocess
import tempfile
from email.parser import BytesParser
from pathlib import Path
from threading import Lock
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

MAX_BYTES = 1_000_000
BROWSER_RENDER_LOCK = Lock()


def public_target(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    ports = {"http": 80, "https": 443}
    if (parsed.scheme not in ports or not re.fullmatch(r"[a-z0-9.-]+", host)
            or parsed.username is not None or parsed.password is not None
            or not url.isascii() or any(char.isspace() for char in url)):
        raise ValueError("Expected a public HTTP or HTTPS URL")
    port = ports[parsed.scheme]
    if parsed.port not in (None, port):
        raise ValueError("Expected a standard HTTP or HTTPS port")
    records = socket.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise ValueError("Page resolves to a non-public address")
    return host, port, addresses[0]


def download(url, host, port, ip):
    with tempfile.TemporaryDirectory() as directory:
        body = Path(directory) / "body"
        headers = Path(directory) / "headers"
        response = subprocess.run(
            ["/usr/bin/curl", "-q", "--silent", "--show-error", "--noproxy", "*",
             "--proto", "=http,https", "--ipv4", "--globoff", "--http1.1",
             "--resolve", f"{host}:{port}:{ip}", "--max-time", "12",
             "--max-filesize", str(MAX_BYTES), "--dump-header", str(headers),
             "--output", str(body), "--write-out", "%{http_code}", "--url", url],
            capture_output=True, text=True, check=True, timeout=15,
        )
        header_block = headers.read_bytes().strip().split(b"\r\n\r\n")[-1]
        metadata = BytesParser().parsebytes(header_block.partition(b"\r\n")[2])
        status = int(response.stdout)
        if status == 200 and metadata.get_content_type() not in {"text/html", "text/plain", "application/xhtml+xml"}:
            raise ValueError("Page is not HTML or text")
        if body.stat().st_size > MAX_BYTES:
            raise ValueError("Page is too large")
        content = body.read_bytes()
        if status == 200 and metadata.get_content_type() == "text/plain":
            from html import escape
            content = f"<pre>{escape(content.decode('utf-8', errors='replace'))}</pre>".encode()
        return status, metadata["Location"], content


def fetch_page(url):
    for _ in range(4):
        status, location, body = download(url, *public_target(url))
        if status == 200:
            return url, body
        if status not in {301, 302, 303, 307, 308} or not location:
            raise ValueError("Page returned an unsuccessful response")
        url = urljoin(url, location)
    raise ValueError("Too many redirects")


def render_page(html):
    try:
        with BROWSER_RENDER_LOCK, sync_playwright() as playwright:
            with playwright.chromium.launch(
                chromium_sandbox=True, args=["--disable-background-networking"],
            ) as browser:
                context = browser.new_context(offline=True, java_script_enabled=False, service_workers="block")
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_content(html.decode("utf-8", errors="replace"), wait_until="domcontentloaded", timeout=5000)
                return page.locator("body").inner_text(timeout=5000).strip()[:10000]
    except PlaywrightError as exc:
        raise ValueError("Chromium could not render the page") from exc
