"""Tests for the command line described under "Run it" in README.md: the
output formats, answer files, and the exit code and message for bad input."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / "examples" / "policy.md"


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "grounded.py"), *map(str, args)],
                          cwd=ROOT, capture_output=True, encoding="utf-8")


class CommandLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, data):
        path = self.folder / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def test_json_output_has_every_claim(self):
        result = run("--reference", POLICY, "--answer", "Refunds are processed within 24 hours. Thanks!", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["verdict"], "not grounded")
        self.assertEqual(report["counts"], {"supported": 0, "contradicted": 1, "unsupported": 0, "uncertain": 0})
        self.assertEqual(report["skipped"], ["Thanks!"])
        claim = report["claims"][0]
        self.assertEqual(set(claim), {"claim", "verdict", "reason", "evidence", "coverage"})
        self.assertEqual(claim["evidence"], "Refunds are processed within 5-7 business days after we receive "
                                            "the returned item.")

    def test_answer_file_may_start_with_a_byte_order_mark(self):
        answer = self.write("answer.txt", "\ufeffRefunds are issued to the original payment method.\n")
        result = run("--reference", POLICY, "--answer-file", answer)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Overall: GROUNDED (1 supported)"), result.stdout)

    def test_bad_input_prints_one_error_line_and_exits_with_2(self):
        cases = [
            (["--reference", self.folder / "missing.md", "--answer", "x"], "error: reference file not found:"),
            (["--reference", self.write("latin1.md", "Caf\xe9 hours.".encode("latin-1")), "--answer", "x"],
             "error: reference file is not UTF-8 text:"),
            (["--reference", self.write("headings.md", "# Policy\n\n## Returns\n"), "--answer", "x"],
             "error: the reference text contains no sentences"),
            (["--case", self.write("bad.json", "{")], "error: case file is not valid JSON:"),
            (["--case", self.write("deep.json", "[" * 100000)], "error: case file is nested too deeply:"),
            (["--case", self.write("list.json", "[]")], 'error: case file must be a JSON object'),
        ]
        for args, message in cases:
            with self.subTest(message=message):
                result = run(*args)
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr.startswith(message), result.stderr)
                self.assertEqual(result.stderr.count("\n"), 1, result.stderr)  # one line, no traceback
                self.assertEqual(result.stdout, "")

    def test_wrong_options_print_the_usage_and_exit_with_2(self):
        for args in ([], ["--answer", "x"], ["--case", "examples/mixed.json", "--answer", "x"]):
            with self.subTest(args=args):
                result = run(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage:", result.stderr)


if __name__ == "__main__":
    unittest.main()
