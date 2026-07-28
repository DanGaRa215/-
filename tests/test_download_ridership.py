import importlib.util
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "download_ridership.py"
_spec = importlib.util.spec_from_file_location("download_ridership", SCRIPT)
downloader = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(downloader)


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self.headers = {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *args: object) -> None:
        return None


DATA_PAGE = (
    "<html><body><table><tr><th>駅名</th><th>1日平均</th></tr>"
    "<tr><td>八千穂</td><td>116</td></tr></table></body></html>"
).encode("utf-8")

WAF_PAGE = (
    "<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD><BODY>"
    "<H1>Access Denied</H1></BODY></HTML>"
).encode("utf-8")


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://example", code, "err", {}, None)


class FetchOutcomeTest(unittest.TestCase):
    def test_404_is_the_only_way_a_page_is_declared_absent(self):
        with mock.patch.object(downloader.urllib.request, "urlopen", side_effect=_http_error(404)):
            body, outcome = downloader.fetch("https://example/2005.html", 5)
        self.assertIsNone(body)
        self.assertEqual(outcome, downloader.ABSENT)

    def test_403_is_a_block_and_never_recorded_as_absent(self):
        """A WAF refusal must not be mistaken for a page that does not exist."""
        for code in (403, 429):
            with self.subTest(code=code):
                with mock.patch.object(
                    downloader.urllib.request, "urlopen", side_effect=_http_error(code)
                ):
                    with self.assertRaises(downloader.Blocked):
                        downloader.fetch("https://example/2005.html", 5)

    def test_server_error_stays_retryable_rather_than_absent(self):
        with mock.patch.object(downloader.urllib.request, "urlopen", side_effect=_http_error(500)):
            _, outcome = downloader.fetch("https://example/2005.html", 5)
        self.assertTrue(outcome.startswith(downloader.FAILED))
        self.assertNotEqual(outcome, downloader.ABSENT)

    def test_waf_body_returned_with_status_200_is_treated_as_a_block(self):
        with mock.patch.object(
            downloader.urllib.request, "urlopen", return_value=_Response(WAF_PAGE)
        ):
            with self.assertRaises(downloader.Blocked):
                downloader.fetch("https://example/2005.html", 5)

    def test_successful_data_page_is_returned(self):
        with mock.patch.object(
            downloader.urllib.request, "urlopen", return_value=_Response(DATA_PAGE)
        ):
            body, outcome = downloader.fetch("https://example/2005.html", 5)
        self.assertEqual(outcome, downloader.OK)
        self.assertEqual(body, DATA_PAGE)

    def test_page_without_a_table_is_not_saved_as_data(self):
        empty = b"<html><body><p>maintenance</p></body></html>"
        with mock.patch.object(
            downloader.urllib.request, "urlopen", return_value=_Response(empty)
        ):
            body, outcome = downloader.fetch("https://example/2005.html", 5)
        self.assertIsNone(body)
        self.assertIn("not_a_data_page", outcome)


class DiscoveryTest(unittest.TestCase):
    def test_discovers_sibling_pages_from_navigation(self):
        html = (
            "<a href='2000.html'>トップ</a><a href='2000_01.html'>（1）</a>"
            "<a href='2000_05.html'>（5）</a><a href='2000_shinkansen.html'>新幹線</a>"
            "<a href='2001_01.html'>翌年度</a>"
        )
        self.assertEqual(
            downloader.discover_pages(html, 2000),
            ["2000.html", "2000_01.html", "2000_05.html", "2000_shinkansen.html"],
        )

    def test_decode_html_handles_cp932_and_utf8(self):
        text = "<html><head><meta charset=Shift_JIS></head><body>鰺ケ沢</body></html>"
        self.assertIn("鰺ケ沢", downloader.decode_html(text.encode("cp932")))
        self.assertIn(
            "鰺ケ沢",
            downloader.decode_html(text.replace("Shift_JIS", "UTF-8").encode("utf-8")),
        )


if __name__ == "__main__":
    unittest.main()
