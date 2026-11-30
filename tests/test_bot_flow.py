import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Configure the bot before importing it; no network connection is made on import.
_TEST_DIR = tempfile.mkdtemp(prefix="direct-link-bot-test-")
os.environ["API_ID"] = "123456"
os.environ["API_HASH"] = "0123456789abcdef0123456789abcdef"
os.environ["BOT_TOKEN"] = "123456789:AAHfakeTokenForTests"
os.environ["DOWNLOAD_DIR"] = _TEST_DIR
os.environ["ALLOWED_USER_IDS"] = "111"

import bot  # noqa: E402
from downloader import DownloadError, DownloadResult  # noqa: E402


class FakeStatus:
    def __init__(self):
        self.texts = []

    async def edit_text(self, text, **kwargs):
        self.texts.append(text)


class TestProcessJob(unittest.IsolatedAsyncioTestCase):
    async def test_successful_download_upload_and_cleanup(self):
        async def fake_download(**kwargs):
            dest = Path(kwargs["dest_dir"])
            dest.mkdir(parents=True, exist_ok=True)
            path = dest / "sample.bin"
            path.write_bytes(b"hello")
            if kwargs["on_progress"] is not None:
                await kwargs["on_progress"](5, 5, 123.0)
            return DownloadResult(
                path=path,
                filename="sample.bin",
                size=5,
                content_type="application/octet-stream",
                final_url=kwargs["url"],
            )

        job = bot.Job(user_id=111, chat_id=111, url="https://example.com/sample.bin")
        job.status = FakeStatus()

        with mock.patch("bot.download_file", new=fake_download):
            with mock.patch.object(
                bot.app, "send_document", new_callable=mock.AsyncMock
            ) as send_document:
                await bot.process_job(job)

        send_document.assert_awaited_once()
        call_kwargs = send_document.await_args.kwargs
        self.assertEqual(call_kwargs["chat_id"], 111)
        self.assertEqual(call_kwargs["file_name"], "sample.bin")
        self.assertEqual(call_kwargs["caption"], "sample.bin\n5 B")

        self.assertTrue(any("Uploaded" in text for text in job.status.texts))
        leftovers = list(Path(bot.cfg.download_dir).glob("job_*"))
        self.assertEqual(leftovers, [])

    async def test_failed_download_cleans_job_directory(self):
        async def failing_download(**kwargs):
            raise DownloadError("simulated failure")

        job = bot.Job(user_id=111, chat_id=111, url="https://example.com/missing.bin")
        job.status = FakeStatus()

        with mock.patch("bot.download_file", new=failing_download):
            with self.assertRaises(DownloadError):
                await bot.process_job(job)

        leftovers = list(Path(bot.cfg.download_dir).glob("job_*"))
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
