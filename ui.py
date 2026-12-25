#!/usr/bin/env python3
"""A local web page for the checker: paste or load a reference, paste an
answer and optionally the question it replies to, and see the verdict,
evidence and reason for every claim, then the possible omissions.

    python ui.py              then open http://127.0.0.1:8000
    python ui.py --port 8080

It uses only the Python standard library. The server listens on 127.0.0.1, so
only this computer can reach it. The page reads a chosen reference file in the
browser and sends its text to this server only; nothing is stored, logged or
sent anywhere else.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from grounded import check

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
EXAMPLES = ROOT / "examples"
MAX_BODY = 1_000_000  # bytes per request: more than ordinary text at every field's limit needs
# Characters per field. A check takes time in proportion to the reference
# length times the number of claims; at these sizes it takes a few seconds.
LIMITS = {"reference": 200_000, "answer": 20_000, "question": 2_000}

# The local page assets, plus a static manifest for GitHub Pages and similar hosts.
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/icon.svg": ("icon.svg", "image/svg+xml"),
    "/examples.json": ("examples.json", "application/json; charset=utf-8"),
}

HEADERS = {
    # The page may run only its own script and style sheet, show only its own
    # icon, and talk only to this server: nothing from anywhere else.
    "Content-Security-Policy": ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                                "connect-src 'self'; base-uri 'none'; form-action 'none'; "
                                "frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def load_examples() -> dict:
    """The bundled reference documents and example cases, for the page's menus."""
    references: Dict[str, str] = {}
    cases = []
    for path in sorted(EXAMPLES.glob("*.json")):
        case = json.loads(path.read_text(encoding="utf-8-sig"))
        name = Path(case["reference"]).name
        references.setdefault(name, (path.parent / case["reference"]).read_text(encoding="utf-8-sig"))
        cases.append({
            "name": path.stem,
            "description": case.get("description", ""),
            "question": case.get("question", ""),
            "answer": case["answer"],
            "reference": name,
        })
    return {"references": [{"name": name, "text": text} for name, text in references.items()], "cases": cases}


def problem_with(reference: str, answer: str, question: str) -> Optional[Tuple[HTTPStatus, dict]]:
    """An empty or oversized field, as (status, error) for the page; None if all are fine."""
    for field, text in (("reference", reference), ("answer", answer), ("question", question)):
        if not text.strip() and field != "question":
            what = "the reference text to check against" if field == "reference" else "the answer to check"
            return HTTPStatus.BAD_REQUEST, {"error": f"Paste {what}.", "field": field}
        if len(text) > LIMITS[field]:
            return HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {
                "error": f"The {field} is too long: {len(text):,} characters, and the limit is {LIMITS[field]:,}."
                         + (" The command line has no limit." if field != "question" else ""),
                "field": field}
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "grounded-or-not"
    sys_version = ""
    timeout = 30  # seconds: close a connection that stops sending

    # -- routing -------------------------------------------------------------

    def do_GET(self) -> None:
        if not self._from_this_computer():
            return
        path = self.path.split("?", 1)[0]
        if path in PAGES:
            name, content_type = PAGES[path]
            self._send(HTTPStatus.OK, (STATIC / name).read_bytes(), content_type)
        elif path == "/api/examples":
            self._send_json(HTTPStatus.OK, load_examples())
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

    do_HEAD = do_GET  # the same headers, without the body (see _send)

    def do_POST(self) -> None:
        if not self._from_this_computer():
            return
        if self.path != "/api/check":
            return self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                                   {"error": "Send the text as JSON (Content-Type: application/json)."})
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            return self._send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "The request has no valid Content-Length."})
        if length > MAX_BODY:
            return self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {
                "error": f"The request is too long: the limit is {MAX_BODY:,} bytes."})
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):  # RecursionError: nested too deeply
            return self._send_json(HTTPStatus.BAD_REQUEST, {"error": "The request is not valid JSON."})
        if not (isinstance(data, dict) and isinstance(data.get("reference"), str)
                and isinstance(data.get("answer"), str) and isinstance(data.get("question", ""), str)):
            return self._send_json(HTTPStatus.BAD_REQUEST, {
                "error": 'Send a JSON object with text fields "reference" and "answer", and optionally "question".'})
        question = data.get("question", "")
        problem = problem_with(data["reference"], data["answer"], question)
        if problem:
            return self._send_json(*problem)
        try:
            report = check(data["reference"], data["answer"], question)
        except ValueError as exc:  # the reference has no sentences, for example only headings
            message = str(exc)
            return self._send_json(HTTPStatus.BAD_REQUEST,
                                   {"error": message[:1].upper() + message[1:] + ".", "field": "reference"})
        except Exception:  # a bug in the checker: keep serving, report it in the terminal
            traceback.print_exc()
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {
                "error": "The checker failed on this text. The terminal running ui.py shows the details."})
        self._send_json(HTTPStatus.OK, report.to_dict())

    # -- helpers ---------------------------------------------------------------

    def _from_this_computer(self) -> bool:
        """Refuse requests addressed to another host name (DNS rebinding) or sent
        by a page from another site."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in hosts and (origin is None or origin in {f"http://{h}" for h in hosts}):
            return True
        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Requests must come from this computer's own page."})
        return False

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def end_headers(self) -> None:
        """Every response gets the headers in HEADERS, also the error pages that
        http.server writes itself, such as 501 for a method it does not handle."""
        for name, value in HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def _send_json(self, status: HTTPStatus, data) -> None:
        self._send(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def log_message(self, format: str, *args) -> None:  # the request line only, never the text
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), format % args))


class Server(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR lets a second server bind a port that is in use.
    allow_reuse_address = sys.platform != "win32"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Serve a local page for checking an answer against a reference.")
    parser.add_argument("--port", type=int, default=8000,
                        help="the port on 127.0.0.1 (default: 8000; 0 picks a free one)")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    try:
        server = Server(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        print(f"error: cannot listen on 127.0.0.1:{args.port} ({exc.strerror}); try another --port",
              file=sys.stderr)
        return 2
    print(f"Open http://127.0.0.1:{server.server_address[1]}/ in a browser. Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
