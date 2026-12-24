"""Tests for ui.py, the local web page: it serves the page, runs the same
checker as the command line, and refuses bad or foreign requests."""

import contextlib
import http.client
import io
import json
import re
import socket
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # lets the tests run from any folder, not only the project root

import ui  # noqa: E402
from grounded import check  # noqa: E402

POLICY = (ROOT / "examples" / "policy.md").read_text(encoding="utf-8-sig")
ANSWER = json.loads((ROOT / "examples" / "mixed.json").read_text(encoding="utf-8-sig"))["answer"]


class QuietHandler(ui.Handler):
    def log_message(self, format, *args):  # keep the test output to the test results
        pass


class LocalServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ui.Server(("127.0.0.1", 0), QuietHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, path, body=None, headers=None):
        """(status, headers, body) for a GET, or a POST when body is given."""
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        all_headers = {"Content-Type": "application/json"} if body is not None else {}
        all_headers.update(headers or {})
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=body, headers=all_headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers, err.read()

    def check_text(self, reference, answer, headers=None):
        status, _, body = self.request("/api/check", {"reference": reference, "answer": answer}, headers)
        return status, json.loads(body)

    def test_serves_the_page_with_a_strict_content_policy(self):
        status, headers, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn(b"<title>Grounded or not</title>", body)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        for path, content_type in (("/static/app.js", "text/javascript"), ("/static/style.css", "text/css")):
            with self.subTest(path=path):
                status, headers, _ = self.request(path)
                self.assertEqual((status, headers["Content-Type"].split(";")[0]), (200, content_type))

    def test_the_page_loads_nothing_from_other_hosts(self):
        for path in ("/", "/static/app.js", "/static/style.css"):
            with self.subTest(path=path):
                self.assertIsNone(re.search(rb"https?://|//[a-z]", self.request(path)[2]))

    def test_check_returns_the_report_of_the_checker(self):
        status, data = self.check_text(POLICY, ANSWER)
        self.assertEqual(status, 200)
        self.assertEqual(data, check(POLICY, ANSWER).to_dict())

    def test_empty_input_gets_a_clear_message(self):
        cases = [
            ("  \n", ANSWER, "reference", "Paste the reference text to check against."),
            (POLICY, "", "answer", "Paste the answer to check."),
            ("# Only a heading", ANSWER, "reference", "The reference text contains no sentences."),
        ]
        for reference, answer, field, message in cases:
            with self.subTest(field=field, message=message):
                status, data = self.check_text(reference, answer)
                self.assertEqual((status, data), (400, {"error": message, "field": field}))

    def test_text_over_the_limit_of_its_field_is_refused(self):
        with mock.patch.dict(ui.LIMITS, {"reference": 1000, "answer": 100}):
            status, data = self.check_text(POLICY, "Refunds are issued to the original payment method.")
            self.assertEqual((status, data["field"]), (413, "reference"))
            self.assertIn(f"{len(POLICY):,} characters, and the limit is 1,000", data["error"])
            status, data = self.check_text(POLICY[:1000], ANSWER)
            self.assertEqual((status, data["field"]), (413, "answer"))
            self.assertEqual(self.check_text(POLICY[:1000], ANSWER[:100])[0], 200)
        with mock.patch.object(ui, "MAX_BODY", 1000):
            status, data = self.check_text(POLICY, ANSWER)
            self.assertEqual(status, 413)
            self.assertIn("too long", data["error"])

    def test_malformed_requests_are_refused(self):
        cases = [
            ("/api/check", b"{not json", {}, 400),
            ("/api/check", b"[" * 100000, {}, 400),  # nested too deeply for the JSON parser
            ("/api/check", {"reference": POLICY}, {}, 400),
            ("/api/check", {"reference": 1, "answer": ANSWER}, {}, 400),
            ("/api/check", {"reference": POLICY, "answer": ANSWER}, {"Content-Type": "text/plain"}, 415),
            ("/api/other", {"reference": POLICY, "answer": ANSWER}, {}, 404),
        ]
        for path, body, headers, expected in cases:
            with self.subTest(path=path, body=body, headers=headers):
                status, _, raw = self.request(path, body, headers)
                self.assertEqual(status, expected)
                self.assertIn("error", json.loads(raw))
        for path in ("/missing", "/static/../grounded.py", "/static/index.html/.."):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)
        for length in ("-1", "many"):
            with self.subTest(content_length=length):
                connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
                try:
                    connection.putrequest("POST", "/api/check")
                    connection.putheader("Content-Type", "application/json")
                    connection.putheader("Content-Length", length)
                    connection.endheaders()
                    self.assertEqual(connection.getresponse().status, 411)
                finally:
                    connection.close()

    def test_head_and_unhandled_methods_get_the_same_headers(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(f"HEAD / HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode("ascii"))
            raw = b""
            while chunk := sock.recv(65536):
                raw += chunk
        head, _, body = raw.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.0 200"), head)
        self.assertIn(b"Content-Security-Policy: default-src 'none'", head)
        self.assertEqual(body, b"")
        for method in ("OPTIONS", "PUT", "DELETE"):
            with self.subTest(method=method):
                connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
                try:
                    connection.request(method, "/")
                    response = connection.getresponse()
                    response.read()
                    self.assertEqual(response.status, 501)
                    self.assertIn("default-src 'none'", response.getheader("Content-Security-Policy"))
                    self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
                finally:
                    connection.close()

    def test_requests_for_another_host_or_from_another_site_are_refused(self):
        for headers in ({"Host": "attacker.example"}, {"Origin": "http://attacker.example"}):
            with self.subTest(headers=headers):
                status, data = self.check_text(POLICY, ANSWER, headers)
                self.assertEqual(status, 403)
        self.assertEqual(self.check_text(POLICY, ANSWER, {"Origin": f"http://localhost:{self.port}"})[0], 200)

    def test_examples_menu_lists_the_bundled_cases(self):
        status, _, body = self.request("/api/examples")
        examples = {e["name"]: e for e in json.loads(body)}
        self.assertEqual(status, 200)
        self.assertTrue({"supported", "unsupported", "mixed"} <= examples.keys())
        self.assertEqual(examples["mixed"]["answer"], ANSWER)
        self.assertEqual(examples["mixed"]["reference"], POLICY)

    def test_a_port_in_use_is_reported(self):
        with socket.socket() as taken, contextlib.redirect_stderr(io.StringIO()) as stderr:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            self.assertEqual(ui.main(["--port", str(port)]), 2)
        self.assertTrue(stderr.getvalue().startswith(f"error: cannot listen on 127.0.0.1:{port}"), stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
