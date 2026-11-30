import unittest

from utils import (
    choose_filename,
    extract_url,
    format_progress,
    human_bytes,
    human_eta,
    parse_content_disposition,
    sanitize_filename,
    telegram_filename,
)


class TestExtractUrl(unittest.TestCase):
    def test_plain_url(self):
        self.assertEqual(
            extract_url("download this https://example.com/file.zip now"),
            "https://example.com/file.zip",
        )

    def test_strips_sentence_period(self):
        self.assertEqual(
            extract_url("Here: https://example.com/file.zip."),
            "https://example.com/file.zip",
        )

    def test_keeps_balanced_parenthesis(self):
        self.assertEqual(
            extract_url("https://example.com/wiki/Foo_(bar)"),
            "https://example.com/wiki/Foo_(bar)",
        )

    def test_strips_unbalanced_closing_parenthesis(self):
        self.assertEqual(
            extract_url("(see https://example.com/file.zip)"),
            "https://example.com/file.zip",
        )

    def test_no_url(self):
        self.assertIsNone(extract_url("just some text"))
        self.assertIsNone(extract_url(""))


class TestFilenameHelpers(unittest.TestCase):
    def test_content_disposition_plain(self):
        self.assertEqual(
            parse_content_disposition('attachment; filename="report final.pdf"'),
            "report final.pdf",
        )

    def test_content_disposition_rfc5987(self):
        header = "attachment; filename*=UTF-8''na%C3%AFve%20file.txt"
        self.assertEqual(parse_content_disposition(header), "naïve file.txt")

    def test_content_disposition_missing(self):
        self.assertIsNone(parse_content_disposition(None))

    def test_sanitize_removes_path_separators(self):
        name = sanitize_filename("../../etc/passwd")
        self.assertNotIn("/", name)
        self.assertNotIn("\\", name)
        self.assertFalse(name.startswith("."))

    def test_sanitize_windows_reserved_characters(self):
        self.assertEqual(sanitize_filename('a:b*c?.txt'), "a_b_c_.txt")

    def test_sanitize_windows_reserved_name(self):
        self.assertEqual(sanitize_filename("CON"), "_CON")

    def test_sanitize_limits_utf8_bytes(self):
        name = sanitize_filename("😀" * 200 + ".zip")
        self.assertLessEqual(len(name.encode("utf-8")), 200)
        self.assertTrue(name.endswith(".zip"))

    def test_choose_filename_prefers_header(self):
        self.assertEqual(
            choose_filename(
                "https://example.com/wrong.zip",
                'attachment; filename="real name.zip"',
                "application/zip",
            ),
            "real name.zip",
        )

    def test_choose_filename_from_url(self):
        self.assertEqual(
            choose_filename("https://example.com/path/My%20File.PDF?token=abc"),
            "My File.PDF",
        )

    def test_choose_filename_adds_mime_extension(self):
        self.assertEqual(
            choose_filename("https://example.com/download", content_type="application/zip"),
            "download.zip",
        )

    def test_choose_filename_uses_url_extension_when_header_lacks_one(self):
        self.assertEqual(
            choose_filename(
                "https://example.com/movie.mp4",
                'attachment; filename="download"',
            ),
            "download.mp4",
        )

    def test_choose_filename_fallback(self):
        name = choose_filename("https://example.com/download", content_type="application/octet-stream")
        self.assertRegex(name, r"^file_\d+$")

    def test_telegram_filename_shortens_but_keeps_extension(self):
        name = telegram_filename("x" * 100 + ".zip")
        self.assertLessEqual(len(name), 64)
        self.assertTrue(name.endswith(".zip"))


class TestFormatting(unittest.TestCase):
    def test_human_bytes(self):
        self.assertEqual(human_bytes(0), "0 B")
        self.assertEqual(human_bytes(1024), "1.0 KB")
        self.assertEqual(human_bytes(1536), "1.5 KB")
        self.assertEqual(human_bytes(1024 ** 3), "1.0 GB")
        self.assertEqual(human_bytes(None), "?")

    def test_human_eta(self):
        self.assertEqual(human_eta(5), "5s")
        self.assertEqual(human_eta(65), "1m 05s")
        self.assertEqual(human_eta(3661), "1h 01m")
        self.assertEqual(human_eta(None), "--")

    def test_format_progress(self):
        text = format_progress("Downloading", 50, 100, speed=10)
        self.assertIn("50.0%", text)
        self.assertIn("ETA 5s", text)


if __name__ == "__main__":
    unittest.main()
