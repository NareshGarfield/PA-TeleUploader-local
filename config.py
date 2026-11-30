"""Environment-based configuration for the Telegram direct-link bot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Load .env next to this file, without overriding real environment variables
# (useful for Docker and systemd, which inject the variables themselves).
load_dotenv(dotenv_path=Path(__file__).with_name(".env"), override=False)

TELEGRAM_BOT_UPLOAD_LIMIT_MB = 2000


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}.") from exc


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be a number, got {raw!r}.") from exc


def _get_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _get_user_ids(name: str) -> frozenset[int]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return frozenset()

    user_ids: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            user_ids.add(int(part))
        except ValueError as exc:
            raise SystemExit(
                f"{name} must be a comma-separated list of numeric Telegram user IDs."
            ) from exc
    return frozenset(user_ids)


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str
    bot_token: str
    allowed_user_ids: frozenset[int]
    max_file_size_mb: int
    download_dir: Path
    max_concurrent_jobs: int
    allow_private_hosts: bool
    progress_interval: float
    log_level: str

    @property
    def max_file_size(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def session_dir(self) -> Path:
        return self.download_dir / ".session"

    @classmethod
    def from_env(cls) -> "Config":
        api_id = _get_int("API_ID", 0)
        api_hash = os.getenv("API_HASH", "").strip()
        bot_token = os.getenv("BOT_TOKEN", "").strip()

        problems: list[str] = []
        if api_id <= 0:
            problems.append("API_ID is missing or invalid (get it from https://my.telegram.org).")
        if not api_hash:
            problems.append("API_HASH is missing (get it from https://my.telegram.org).")
        if not bot_token:
            problems.append("BOT_TOKEN is missing (get it from @BotFather).")
        elif ":" not in bot_token:
            problems.append("BOT_TOKEN does not look like a Telegram bot token.")
        if problems:
            raise SystemExit("Configuration error:\n- " + "\n- ".join(problems) + "\n\nCopy .env.example to .env and fill it in.")

        max_file_size_mb = _get_int("MAX_FILE_SIZE_MB", TELEGRAM_BOT_UPLOAD_LIMIT_MB)
        if max_file_size_mb <= 0:
            raise SystemExit("MAX_FILE_SIZE_MB must be greater than zero.")
        if max_file_size_mb > TELEGRAM_BOT_UPLOAD_LIMIT_MB:
            print(
                f"Warning: MAX_FILE_SIZE_MB={max_file_size_mb} exceeds Telegram's bot "
                f"upload limit; clamping to {TELEGRAM_BOT_UPLOAD_LIMIT_MB} MB."
            )
            max_file_size_mb = TELEGRAM_BOT_UPLOAD_LIMIT_MB

        max_concurrent_jobs = _get_int("MAX_CONCURRENT_JOBS", 2)
        max_concurrent_jobs = max(1, min(max_concurrent_jobs, 10))

        progress_interval = _get_float("PROGRESS_INTERVAL", 5.0)
        progress_interval = max(2.0, min(progress_interval, 30.0))

        download_dir = Path(
            os.getenv("DOWNLOAD_DIR", "").strip() or "./downloads"
        ).expanduser()
        if not download_dir.is_absolute():
            download_dir = (Path(__file__).parent / download_dir).resolve()
        else:
            download_dir = download_dir.resolve()

        log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            log_level = "INFO"

        return cls(
            api_id=api_id,
            api_hash=api_hash,
            bot_token=bot_token,
            allowed_user_ids=_get_user_ids("ALLOWED_USER_IDS"),
            max_file_size_mb=max_file_size_mb,
            download_dir=download_dir,
            max_concurrent_jobs=max_concurrent_jobs,
            allow_private_hosts=_get_bool("ALLOW_PRIVATE_HOSTS", False),
            progress_interval=progress_interval,
            log_level=log_level,
        )
