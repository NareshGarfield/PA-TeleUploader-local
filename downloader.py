"""Streaming HTTP(S) downloader with redirect, size and SSRF safeguards."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Optional
from urllib.parse import urljoin, urlparse

import aiohttp

from utils import choose_filename, human_bytes

log = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024
MAX_REDIRECTS = 6
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

ProgressCallback = Callable[[int, Optional[int], float], Awaitable[None]]


class DownloadError(Exception):
    """A user-presentable download failure."""


class UnsafeURLError(DownloadError):
    """The URL points somewhere the bot must not connect to."""


class FileTooLargeError(DownloadError):
    """The remote file exceeds the configured/Telegram limit."""


class DownloadCancelled(DownloadError):
    """The user cancelled the job."""


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    filename: str
    size: int
    content_type: str | None
    final_url: str


async def _assert_public_url(url: str, allow_private_hosts: bool) -> None:
    """Reject non-HTTP schemes and hosts that resolve to non-public IPs.

    This is a basic SSRF guard: a direct-link bot must never be usable to reach
    localhost, a LAN device, or a cloud metadata service.
    """
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise UnsafeURLError("That is not a valid URL.") from exc

    if parsed.scheme.lower() not in {"http", "https"}:
        raise UnsafeURLError("Only http:// and https:// links are supported.")
    if not parsed.hostname:
        raise UnsafeURLError("That link has no hostname.")
    if parsed.username or parsed.password:
        raise UnsafeURLError("Links containing embedded usernames/passwords are not supported.")
    if allow_private_hosts:
        return

    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain", "metadata.google.internal"} or host.endswith(
        ".local"
    ):
        raise UnsafeURLError("Local and private network addresses are blocked.")

    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise UnsafeURLError("That link has an invalid port.") from exc

    addresses: set[str] = set()
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        loop = asyncio.get_running_loop()
        try:
            infos = await asyncio.wait_for(
                loop.getaddrinfo(host, port, type=socket.SOCK_STREAM),
                timeout=10,
            )
        except (socket.gaierror, asyncio.TimeoutError, OSError) as exc:
            raise DownloadError(f"Could not resolve the host {host!r}.") from exc
        addresses = {info[4][0] for info in infos}
        if not addresses:
            raise DownloadError(f"Could not resolve the host {host!r}.")
    else:
        addresses.add(str(literal))

    for address in addresses:
        ip = ipaddress.ip_address(address)
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise UnsafeURLError(
                "That link points to a private, loopback or reserved address, which is blocked."
            )


async def _open_response(
    session: aiohttp.ClientSession,
    url: str,
    allow_private_hosts: bool,
) -> tuple[aiohttp.ClientResponse, str]:
    """Follow redirects manually so every hop is validated."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        await _assert_public_url(current, allow_private_hosts)
        try:
            response = await session.get(current, allow_redirects=False)
        except aiohttp.ClientError as exc:
            raise DownloadError(f"Could not connect to the server: {exc}") from exc

        if response.status in {301, 302, 303, 307, 308}:
            location = response.headers.get("Location")
            response.release()
            if not location:
                raise DownloadError("The server sent a redirect without a destination.")
            current = urljoin(current, location)
            log.debug("Redirected to %s", current)
            continue

        return response, current

    raise DownloadError("The link redirected too many times.")


def _unique_path(path: Path) -> Path:
    """Avoid overwriting an existing file inside a job directory."""
    if not path.exists():
        return path

    stem, suffix = path.stem, path.suffix
    for index in range(2, 10_000):
        candidate = path.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{stem}_{int(time.time())}{suffix}")


async def _stream_response(
    response: aiohttp.ClientResponse,
    final_url: str,
    dest_dir: Path,
    max_bytes: int,
    on_progress: ProgressCallback | None,
    cancel_event: asyncio.Event | None,
) -> DownloadResult:
    try:
        if response.status not in {200, 206}:
            body = await response.content.read(300)
            snippet = body.decode("utf-8", "replace").strip()
            detail = f" {snippet[:160]!r}" if snippet else ""
            raise DownloadError(f"The server returned HTTP {response.status}.{detail}")

        content_type = response.headers.get("Content-Type")
        total = response.content_length
        if total is not None and total > max_bytes:
            raise FileTooLargeError(
                f"The file is {human_bytes(total)}, which is over the "
                f"{human_bytes(max_bytes)} limit."
            )

        filename = choose_filename(
            final_url,
            response.headers.get("Content-Disposition"),
            content_type,
        )
        dest_dir.mkdir(parents=True, exist_ok=True)
        path = _unique_path(dest_dir / filename)
        temp_path = path.with_name(path.name + ".part")

        downloaded = 0
        speed = 0.0
        last_emit = 0.0
        window_time = time.monotonic()
        window_bytes = 0
        success = False

        try:
            with temp_path.open("wb") as handle:
                async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                    if cancel_event is not None and cancel_event.is_set():
                        raise DownloadCancelled("Download cancelled.")
                    if not chunk:
                        continue

                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise FileTooLargeError(
                            f"The file is larger than the {human_bytes(max_bytes)} limit."
                        )
                    handle.write(chunk)

                    now = time.monotonic()
                    if now - window_time >= 0.75:
                        speed = (downloaded - window_bytes) / (now - window_time)
                        window_time = now
                        window_bytes = downloaded

                    finished = total is not None and downloaded >= total
                    if on_progress is not None and (finished or now - last_emit >= 0.5):
                        last_emit = now
                        await on_progress(downloaded, total, speed)

            if total is not None and downloaded != total:
                raise DownloadError(
                    f"The connection closed early ({human_bytes(downloaded)} of "
                    f"{human_bytes(total)} received)."
                )
            if downloaded == 0:
                raise DownloadError("The server returned an empty file.")

            temp_path.replace(path)
            success = True

            return DownloadResult(
                path=path,
                filename=path.name,
                size=downloaded,
                content_type=content_type.split(";", 1)[0].strip() if content_type else None,
                final_url=final_url,
            )
        finally:
            if not success:
                temp_path.unlink(missing_ok=True)
    finally:
        response.release()


async def download_file(
    url: str,
    dest_dir: Path,
    max_bytes: int,
    on_progress: ProgressCallback | None = None,
    cancel_event: asyncio.Event | None = None,
    allow_private_hosts: bool = False,
) -> DownloadResult:
    """Download *url* into *dest_dir* and return metadata about the file.

    The file is written as ``<name>.part`` and only renamed when complete, so a
    failed or cancelled transfer never leaves a seemingly valid file behind.
    """
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=180)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
    }

    try:
        connector = aiohttp.TCPConnector(limit=8, ttl_dns_cache=300)
        async with aiohttp.ClientSession(
            timeout=timeout, headers=headers, connector=connector
        ) as session:
            response, final_url = await _open_response(session, url, allow_private_hosts)
            return await _stream_response(
                response=response,
                final_url=final_url,
                dest_dir=Path(dest_dir),
                max_bytes=max_bytes,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
    except DownloadError:
        raise
    except asyncio.TimeoutError as exc:
        raise DownloadError("The server took too long to respond. Try again later.") from exc
    except aiohttp.ClientError as exc:
        raise DownloadError(f"Network error while downloading: {exc}") from exc
    except OSError as exc:
        raise DownloadError(f"Could not save the file on the server: {exc}") from exc
