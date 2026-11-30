"""Telegram bot: download a direct HTTP(S) link and upload it to Telegram.

Uses Pyrogram/MTProto rather than the HTTP Bot API, so bot uploads can be up to
Telegram's ~2 GB bot limit instead of the Bot API's 50 MB limit.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
import shutil
import time
from dataclasses import dataclass, field

from pyrogram import Client, filters, idle
from pyrogram.errors import FloodWait, RPCError
from pyrogram.types import Message

from config import Config
from downloader import (
    DownloadCancelled,
    DownloadError,
    FileTooLargeError,
    UnsafeURLError,
    download_file,
)
from utils import (
    extract_url,
    format_progress,
    human_bytes,
    human_eta,
    telegram_filename,
    truncate,
)

cfg = Config.from_env()

logging.basicConfig(
    level=getattr(logging, cfg.log_level, logging.INFO),
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
log = logging.getLogger("direct-link-bot")

# Keep the Pyrogram session (which contains the auth key) and downloaded files
# private to the account running the bot.
os.umask(0o077)

try:
    cfg.download_dir.mkdir(parents=True, exist_ok=True)
    cfg.session_dir.mkdir(parents=True, exist_ok=True)
except OSError as exc:
    raise SystemExit(f"Cannot create {cfg.download_dir}: {exc}") from exc

app = Client(
    "direct_link_bot",
    api_id=cfg.api_id,
    api_hash=cfg.api_hash,
    bot_token=cfg.bot_token,
    workdir=str(cfg.session_dir),
    sleep_threshold=30,
)

active_jobs: dict[int, "Job"] = {}
job_slots = asyncio.Semaphore(cfg.max_concurrent_jobs)


@dataclass
class Job:
    user_id: int
    chat_id: int
    url: str
    status: Message | None = None
    task: asyncio.Task | None = None
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    phase: str = "queued"
    started: float = field(default_factory=time.monotonic)
    last_text: str = ""


def is_allowed(user_id: int) -> bool:
    return not cfg.allowed_user_ids or user_id in cfg.allowed_user_ids


async def safe_edit(job: Job, text: str) -> None:
    """Status edits are best-effort; a failed edit must never kill the job."""
    if job.status is None:
        return
    try:
        await job.status.edit_text(text)
    except FloodWait as exc:
        log.warning("Telegram asked us to wait %ss before editing status.", exc.value)
    except Exception as exc:  # noqa: BLE001 - status updates are cosmetic
        log.debug("Could not edit status message: %s", exc)


class ProgressReporter:
    """Throttled download/upload progress updates for one job."""

    def __init__(self, job: Job, title: str) -> None:
        self.job = job
        self.title = title
        self.speed = 0.0
        self._last_edit = 0.0
        self._last_scheduled = 0.0
        self._lock = asyncio.Lock()

    async def update(self, done: int, total: int | None, speed: float = 0.0) -> None:
        async with self._lock:
            if self.job.phase in {"done", "failed", "cancelled"}:
                return
            now = time.monotonic()
            if speed > 0:
                self.speed = speed
            finished = bool(total) and done >= total
            if not finished and now - self._last_edit < cfg.progress_interval:
                return
            self._last_edit = now
            text = format_progress(
                self.title,
                done,
                total,
                self.speed,
                elapsed=now - self.job.started,
            )
            self.job.last_text = text
            await safe_edit(self.job, text)

    def upload_callback(self, current: int, total: int, *_: object) -> None:
        """Pyrogram calls this synchronously from the event loop thread."""
        now = time.monotonic()
        total = int(total or 0)
        if total and current < total and now - self._last_scheduled < 1.0:
            return
        self._last_scheduled = now
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.update(current, total or None))
        task.add_done_callback(_consume_task_exception)


def _consume_task_exception(task: asyncio.Task) -> None:
    with contextlib.suppress(asyncio.CancelledError, Exception):
        task.exception()


async def run_job(job: Job) -> None:
    try:
        await process_job(job)
    except asyncio.CancelledError:
        job.phase = "cancelled"
        # /cancel already edited the status message; re-raise so the task ends.
        raise
    except DownloadCancelled:
        job.phase = "cancelled"
        await safe_edit(job, "🛑 Cancelled.")
    except FileTooLargeError as exc:
        job.phase = "failed"
        await safe_edit(job, f"❌ {truncate(str(exc))}")
    except UnsafeURLError as exc:
        job.phase = "failed"
        await safe_edit(job, f"🚫 {truncate(str(exc))}")
    except DownloadError as exc:
        job.phase = "failed"
        await safe_edit(job, f"❌ Download failed.\n\n{truncate(str(exc))}")
    except RPCError as exc:
        job.phase = "failed"
        await safe_edit(job, f"❌ Telegram rejected the upload.\n\n{truncate(str(exc))}")
    except Exception as exc:  # noqa: BLE001 - keep the bot alive on any job failure
        job.phase = "failed"
        log.exception("Unexpected failure for user %s", job.user_id)
        await safe_edit(job, f"❌ Unexpected error.\n\n{truncate(str(exc))}")
    finally:
        active_jobs.pop(job.user_id, None)


async def process_job(job: Job) -> None:
    async with job_slots:
        if job.cancel.is_set():
            raise DownloadCancelled("Download cancelled.")

        job.phase = "downloading"
        await safe_edit(job, "⬇️ Starting download...")

        workdir = (
            cfg.download_dir
            / f"job_{job.user_id}_{int(time.time())}_{secrets.token_hex(4)}"
        )
        workdir.mkdir(parents=True, exist_ok=True)

        try:
            download_reporter = ProgressReporter(job, "⬇️ Downloading")
            result = await download_file(
                url=job.url,
                dest_dir=workdir,
                max_bytes=cfg.max_file_size,
                on_progress=download_reporter.update,
                cancel_event=job.cancel,
                allow_private_hosts=cfg.allow_private_hosts,
            )

            if job.cancel.is_set():
                raise DownloadCancelled("Download cancelled.")

            job.phase = "uploading"
            await safe_edit(
                job,
                f"✅ Downloaded {human_bytes(result.size)}\n⬆️ Uploading to Telegram...",
            )

            upload_reporter = ProgressReporter(job, "⬆️ Uploading to Telegram")
            caption = f"{result.filename}\n{human_bytes(result.size)}"
            await app.send_document(
                chat_id=job.chat_id,
                document=str(result.path),
                file_name=telegram_filename(result.filename),
                caption=caption[:1024],
                progress=upload_reporter.upload_callback,
            )

            job.phase = "done"
            await safe_edit(
                job,
                f"✅ Uploaded — {result.filename} ({human_bytes(result.size)})",
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


@app.on_message(filters.command("start") & filters.private)
async def start_handler(_: Client, message: Message) -> None:
    if not is_allowed(message.from_user.id):
        await message.reply_text(
            "🚫 You are not authorized to use this bot.\n\n"
            "Send /id to get your Telegram user ID, then ask the owner to add it "
            "to ALLOWED_USER_IDS."
        )
        return

    await message.reply_text(
        "👋 Send me a <b>direct download link</b> and I'll download the file and "
        "upload it here.\n\n"
        "<b>How to use</b>\n"
        "1. Copy a direct file URL (it should start the download immediately).\n"
        "2. Paste it in this chat.\n"
        "3. Wait for the progress message to finish.\n\n"
        "<b>Commands</b>\n"
        "/help — usage and limits\n"
        "/status — current job progress\n"
        "/cancel — stop the current job\n"
        "/id — your Telegram user ID\n\n"
        f"<b>Limit:</b> up to {cfg.max_file_size_mb} MB per file.",
        parse_mode="html",
    )


@app.on_message(filters.command("help") & filters.private)
async def help_handler(_: Client, message: Message) -> None:
    if not is_allowed(message.from_user.id):
        await message.reply_text("🚫 You are not authorized to use this bot. Send /id to see your ID.")
        return

    await message.reply_text(
        "<b>Direct Link Uploader</b>\n\n"
        "Send an <code>http://</code> or <code>https://</code> link that points "
        "straight at a file. The bot downloads it to its own disk, then uploads "
        "it to this chat.\n\n"
        "<b>Supported</b>\n"
        "• Direct file URLs ending in .zip, .pdf, .mp4, .apk, etc.\n"
        "• CDN links with query strings or tokens\n"
        "• Server redirects (the bot follows up to 6)\n\n"
        "<b>Not supported</b>\n"
        "• Web pages, Google Drive/Dropbox share pages, YouTube, social media\n"
        "• Torrents and magnet links\n"
        "• Links that require a browser login/cookie\n\n"
        f"<b>Limits:</b> {cfg.max_file_size_mb} MB per file (Telegram's bot upload "
        f"limit). One active job per user; {cfg.max_concurrent_jobs} job(s) run "
        "at once overall.\n\n"
        "<b>Commands:</b> /status · /cancel · /id",
        parse_mode="html",
    )


@app.on_message(filters.command("id") & filters.private)
async def id_handler(_: Client, message: Message) -> None:
    await message.reply_text(
        f"Your Telegram user ID is:\n<code>{message.from_user.id}</code>\n\n"
        "Put it in <code>ALLOWED_USER_IDS</code> in the bot's .env file to "
        "authorize yourself.",
        parse_mode="html",
    )


@app.on_message(filters.command("status") & filters.private)
async def status_handler(_: Client, message: Message) -> None:
    if not is_allowed(message.from_user.id):
        await message.reply_text("🚫 You are not authorized to use this bot.")
        return

    job = active_jobs.get(message.from_user.id)
    if job is None:
        await message.reply_text("No active job. Send a direct link to start one.")
        return

    elapsed = human_eta(time.monotonic() - job.started)
    await message.reply_text(
        f"<b>Current job:</b> {job.phase}\n"
        f"<b>Elapsed:</b> {elapsed}\n\n"
        f"{job.last_text or 'Waiting for a free slot...'}",
        parse_mode="html",
    )


@app.on_message(filters.command("cancel") & filters.private)
async def cancel_handler(_: Client, message: Message) -> None:
    if not is_allowed(message.from_user.id):
        await message.reply_text("🚫 You are not authorized to use this bot.")
        return

    job = active_jobs.get(message.from_user.id)
    if job is None:
        await message.reply_text("There is no active job to cancel.")
        return

    job.cancel.set()
    job.phase = "cancelled"
    await safe_edit(job, "🛑 Cancelling...")
    if job.task is not None and not job.task.done():
        job.task.cancel()
    await message.reply_text("🛑 Cancelling your job. Any temporary file will be deleted.")


@app.on_message(filters.private & filters.text)
async def link_handler(_: Client, message: Message) -> None:
    if message.from_user is None or not message.text:
        return
    # Commands are handled above; don't treat them as links.
    if message.text.startswith("/"):
        return

    if not is_allowed(message.from_user.id):
        await message.reply_text(
            "🚫 You are not authorized to use this bot.\n"
            "Send /id to get your Telegram user ID and ask the owner to allow it."
        )
        return

    url = extract_url(message.text)
    if url is None:
        lower = message.text.lower()
        if any(token in lower for token in ("http", "www.", ".com/", ".net/", ".org/")):
            await message.reply_text(
                "That doesn't look like a complete direct link. "
                "Send a URL that starts with http:// or https://."
            )
        return

    existing = active_jobs.get(message.from_user.id)
    if existing is not None:
        await message.reply_text(
            f"⏳ You already have a job in progress ({existing.phase}).\n"
            "Wait for it to finish or send /cancel."
        )
        return

    job = Job(
        user_id=message.from_user.id,
        chat_id=message.chat.id,
        url=url,
    )
    active_jobs[job.user_id] = job

    try:
        job.status = await message.reply_text(
            "⏳ Queued — waiting for a free slot..." if cfg.max_concurrent_jobs == 1 else "⏳ Queued..."
        )
    except Exception:  # noqa: BLE001 - user may have blocked the bot
        log.exception("Could not send status message to user %s", job.user_id)
        active_jobs.pop(job.user_id, None)
        return

    job.task = asyncio.create_task(run_job(job))
    job.task.add_done_callback(_consume_task_exception)


def cleanup_stale_jobs() -> None:
    """Remove partial downloads left behind by a crash or restart."""
    for path in cfg.download_dir.glob("job_*"):
        if path.is_dir():
            log.info("Removing stale job directory %s", path)
            shutil.rmtree(path, ignore_errors=True)


async def main() -> None:
    async with app:
        # Clean only after the session lock is held, so a second accidental
        # instance cannot delete the first instance's active downloads.
        cleanup_stale_jobs()
        me = await app.get_me()
        log.info("Bot started as @%s (id=%s)", me.username, me.id)
        log.info("Download directory: %s", cfg.download_dir)
        log.info("Max file size: %s MB", cfg.max_file_size_mb)
        if not cfg.allowed_user_ids:
            log.warning(
                "ALLOWED_USER_IDS is empty: ANY Telegram user can use this bot. "
                "Set it before sharing the bot."
            )
        await idle()


if __name__ == "__main__":
    app.run(main())
