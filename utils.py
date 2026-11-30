"""Small, dependency-free helpers used by the bot and its tests."""

from __future__ import annotations

import math
import mimetypes
import re
import time
import unicodedata
from pathlib import PurePath
from urllib.parse import unquote, urlparse

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
# Punctuation that is commonly appended to a URL in chat messages.
_TRAILING_PUNCTUATION = ".,;:!?)]}'\">"
_GENERIC_NAMES = {"download", "file", "index", "attachment", "get", "uc"}
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_MAX_FILENAME_BYTES = 200


def _truncate_utf8(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", "ignore")


def extract_url(text: str) -> str | None:
    """Return the first http(s) URL in *text*, or ``None``.

    Trailing sentence punctuation is removed, but a closing parenthesis is kept
    when it belongs to the URL (for example a Wikipedia-style ``Foo_(bar)``).
    """
    if not text:
        return None

    match = _URL_RE.search(text)
    if not match:
        return None

    url = match.group(0)
    while url and url[-1] in _TRAILING_PUNCTUATION:
        if url[-1] == ")" and url.count("(") >= url.count(")"):
            break
        url = url[:-1]

    return url or None


def human_bytes(value: float | int | None) -> str:
    """Format a byte count in a compact, human-readable form."""
    if value is None:
        return "?"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "?"
    if not math.isfinite(number) or number < 0:
        return "?"

    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while number >= 1024 and index < len(units) - 1:
        number /= 1024
        index += 1

    if index == 0:
        return f"{int(number)} B"
    if number >= 100:
        return f"{number:.0f} {units[index]}"
    return f"{number:.1f} {units[index]}"


def human_eta(seconds: float | None) -> str:
    """Format an ETA in seconds as ``12s``, ``3m 05s`` or ``1h 02m``."""
    if seconds is None:
        return "--"
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return "--"
    if not math.isfinite(seconds) or seconds < 0:
        return "--"

    total = int(round(seconds))
    if total < 60:
        return f"{total}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def format_progress(
    title: str,
    done: int,
    total: int | None,
    speed: float | None = None,
    elapsed: float | None = None,
) -> str:
    """Build the status message shown while downloading or uploading."""
    lines = [title]

    if total and total > 0:
        percent = min(100.0, done * 100.0 / total)
        filled = int(percent / 100 * 12)
        bar = "#" * filled + "-" * (12 - filled)
        lines.append(f"[{bar}] {percent:.1f}%")
        size_line = f"{human_bytes(done)} / {human_bytes(total)}"
    else:
        size_line = human_bytes(done)

    if speed and speed > 0:
        size_line += f"  {human_bytes(speed)}/s"

    if total and speed and speed > 0 and done < total:
        size_line += f"  ETA {human_eta((total - done) / speed)}"
    elif elapsed is not None and elapsed > 0:
        size_line += f"  {human_eta(elapsed)} elapsed"

    lines.append(size_line)
    return "\n".join(lines)


def parse_content_disposition(value: str | None) -> str | None:
    """Extract a filename from a Content-Disposition header.

    Supports both the plain ``filename=`` form and RFC 5987
    ``filename*=UTF-8''...`` form.
    """
    if not value:
        return None

    match = re.search(r"filename\*\s*=\s*([^;]+)", value, re.IGNORECASE)
    if match:
        raw = match.group(1).strip().strip('"')
        if "''" in raw:
            raw = raw.split("''", 1)[1]
        filename = unquote(raw).strip()
        if filename:
            return filename

    match = re.search(r'filename\s*=\s*"((?:[^"\\]|\\.)*)"', value, re.IGNORECASE)
    if match:
        return match.group(1).replace('\\"', '"').strip() or None

    match = re.search(r"filename\s*=\s*([^;]+)", value, re.IGNORECASE)
    if match:
        return match.group(1).strip().strip('"').strip() or None

    return None


def sanitize_filename(name: str | None) -> str:
    """Make an arbitrary remote filename safe to write to disk."""
    if not name:
        return "file"

    name = unicodedata.normalize("NFKC", str(name))
    name = name.replace("\x00", "")
    # Never allow path separators or characters Windows/Telegram dislike.
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip().strip(".")

    if not name or name in {".", ".."}:
        return "file"

    # Keep the extension while limiting the overall length (bytes, not just
    # characters: ext4 allows at most 255 bytes per filename).
    path = PurePath(name)
    suffix = path.suffix[:20]
    stem = name[: -len(suffix)] if suffix and name.endswith(suffix) else name
    stem = stem.strip()[:180].strip()
    if not stem:
        stem = "file"

    if stem.upper() in _RESERVED_WINDOWS_NAMES:
        stem = f"_{stem}"

    if len((stem + suffix).encode("utf-8")) > _MAX_FILENAME_BYTES:
        budget = max(1, _MAX_FILENAME_BYTES - len(suffix.encode("utf-8")))
        stem = _truncate_utf8(stem, budget).rstrip(" .") or "file"

    return f"{stem}{suffix}" if suffix else stem


def filename_from_url(url: str) -> str | None:
    """Derive a filename from the last path segment of a URL."""
    try:
        path = urlparse(url).path
    except ValueError:
        return None

    # URLs always use "/" separators, regardless of the host OS.
    name = unquote(path.rsplit("/", 1)[-1]).strip()
    if not name:
        return None
    return sanitize_filename(name)


def guess_extension(content_type: str | None) -> str:
    """Return a sensible extension for a MIME type (or an empty string)."""
    if not content_type:
        return ""
    mime = content_type.split(";", 1)[0].strip().lower()
    if not mime or mime == "application/octet-stream":
        return ""
    extension = mimetypes.guess_extension(mime, strict=False) or ""
    if extension == ".jpe":
        extension = ".jpg"
    return extension


def choose_filename(
    url: str,
    content_disposition: str | None = None,
    content_type: str | None = None,
) -> str:
    """Pick the best available remote filename and normalise it."""
    name = parse_content_disposition(content_disposition)
    if not name:
        name = filename_from_url(url)

    if not name:
        name = f"file_{int(time.time())}"

    # Add an extension when the URL only gave us "download" or similar.
    if not PurePath(name).suffix:
        url_name = filename_from_url(url)
        url_suffix = PurePath(url_name).suffix if url_name else ""
        if url_suffix:
            name += url_suffix
        else:
            extension = guess_extension(content_type)
            if extension:
                name += extension
            elif name.lower() in _GENERIC_NAMES:
                name = f"file_{int(time.time())}"

    return sanitize_filename(name)


def truncate(text: str, limit: int = 700) -> str:
    """Shorten long error messages so a Telegram message stays valid."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def telegram_filename(name: str, limit: int = 64) -> str:
    """Shorten a display filename to Telegram's 64-character limit."""
    name = sanitize_filename(name)
    if len(name) <= limit:
        return name

    suffix = PurePath(name).suffix
    if len(suffix) >= limit:
        return name[:limit]

    stem = name[: limit - len(suffix)].rstrip(" .")
    return f"{stem or 'file'}{suffix}"
