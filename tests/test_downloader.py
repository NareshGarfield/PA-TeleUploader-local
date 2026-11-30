import asyncio
import tempfile
import unittest
from pathlib import Path

from aiohttp import web

from downloader import (
    DownloadCancelled,
    DownloadError,
    FileTooLargeError,
    UnsafeURLError,
    download_file,
)


class TestDownloader(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = web.Application()
        app.router.add_get("/file.bin", self.file_handler)
        app.router.add_get("/redirect", self.redirect_handler)
        app.router.add_get("/large", self.large_handler)
        app.router.add_get("/slow", self.slow_handler)
        app.router.add_get("/empty", self.empty_handler)
        app.router.add_get("/chunked", self.chunked_handler)

        self.runner = web.AppRunner(app)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await self.site.start()
        port = self.site._server.sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.temp_dir = tempfile.TemporaryDirectory()

    async def asyncTearDown(self):
        await self.runner.cleanup()
        self.temp_dir.cleanup()

    async def file_handler(self, request):
        body = b"0123456789" * 1024  # 10 KiB
        return web.Response(
            body=body,
            headers={
                "Content-Disposition": 'attachment; filename="test file.bin"',
                "Content-Type": "application/octet-stream",
            },
        )

    async def redirect_handler(self, request):
        raise web.HTTPFound("/file.bin")

    async def large_handler(self, request):
        return web.Response(body=b"x" * (2 * 1024 * 1024))

    async def slow_handler(self, request):
        response = web.StreamResponse(headers={"Content-Type": "application/octet-stream"})
        response.content_length = 20 * 1024 * 1024
        await response.prepare(request)
        try:
            for _ in range(20):
                await response.write(b"z" * (1024 * 1024))
                await asyncio.sleep(0.02)
            await response.write_eof()
        except Exception:
            # The client cancelled and closed the connection; expected.
            pass
        return response

    async def empty_handler(self, request):
        return web.Response(body=b"")

    async def chunked_handler(self, request):
        response = web.StreamResponse(headers={"Content-Type": "application/octet-stream"})
        await response.prepare(request)
        for _ in range(2):
            await response.write(b"c" * (1024 * 1024))
        await response.write_eof()
        return response

    async def test_download_and_filename(self):
        result = await download_file(
            self.base_url + "/file.bin",
            Path(self.temp_dir.name),
            max_bytes=1024 * 1024,
            allow_private_hosts=True,
        )
        self.assertEqual(result.filename, "test file.bin")
        self.assertEqual(result.size, 10 * 1024)
        self.assertTrue(result.path.exists())
        self.assertEqual(result.path.read_bytes(), b"0123456789" * 1024)

    async def test_follows_redirect(self):
        result = await download_file(
            self.base_url + "/redirect",
            Path(self.temp_dir.name),
            max_bytes=1024 * 1024,
            allow_private_hosts=True,
        )
        self.assertEqual(result.size, 10 * 1024)

    async def test_rejects_private_host_by_default(self):
        with self.assertRaises(UnsafeURLError):
            await download_file(
                self.base_url + "/file.bin",
                Path(self.temp_dir.name),
                max_bytes=1024 * 1024,
            )

    async def test_rejects_large_content_length(self):
        with self.assertRaises(FileTooLargeError):
            await download_file(
                self.base_url + "/large",
                Path(self.temp_dir.name),
                max_bytes=1024 * 1024,
                allow_private_hosts=True,
            )

    async def test_download_without_content_length(self):
        result = await download_file(
            self.base_url + "/chunked",
            Path(self.temp_dir.name),
            max_bytes=5 * 1024 * 1024,
            allow_private_hosts=True,
        )
        self.assertEqual(result.size, 2 * 1024 * 1024)

    async def test_rejects_large_stream_without_content_length(self):
        with self.assertRaises(FileTooLargeError):
            await download_file(
                self.base_url + "/chunked",
                Path(self.temp_dir.name),
                max_bytes=1024 * 1024,
                allow_private_hosts=True,
            )
        leftovers = list(Path(self.temp_dir.name).rglob("*"))
        self.assertEqual(leftovers, [])

    async def test_rejects_empty_file(self):
        with self.assertRaises(DownloadError):
            await download_file(
                self.base_url + "/empty",
                Path(self.temp_dir.name),
                max_bytes=1024 * 1024,
                allow_private_hosts=True,
            )

    async def test_cancellation_cleans_partial_file(self):
        cancel = asyncio.Event()

        async def on_progress(done, total, speed):
            cancel.set()

        with self.assertRaises(DownloadCancelled):
            await download_file(
                self.base_url + "/slow",
                Path(self.temp_dir.name),
                max_bytes=100 * 1024 * 1024,
                on_progress=on_progress,
                cancel_event=cancel,
                allow_private_hosts=True,
            )

        leftovers = list(Path(self.temp_dir.name).rglob("*"))
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
