"""End-to-end checks for the module or, with --installed, a fresh console script."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
BEFORE = ROOT / "examples/before.json"
AFTER = ROOT / "examples/after.json"
REORDERED = ROOT / "examples/reordered.json"
CYCLE = ROOT / "examples/cycle.json"
INSTALLED = __name__ == "__main__" and "--installed" in sys.argv


class Command(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.scratch = Path(directory.name)
        self.file = self.scratch / "trial.json"

    def invoke(self, *args, seed=4):
        if INSTALLED:
            cmd = [str(Path(sys.executable).with_name("causal-trace-diff"))]
        else:
            cmd = [sys.executable, "-Bm", "causal_trace_diff"]
        return subprocess.run(
            [*cmd, *args], cwd=self.scratch if INSTALLED else ROOT,
            capture_output=True, text=True, timeout=15, check=False,
            env=dict(os.environ, PYTHONHASHSEED=str(seed)),
        )

    def test_version(self):
        p = self.invoke("--version")
        self.assertEqual((p.returncode, p.stdout.strip(), p.stderr),
                         (0, "causal-trace-diff 0.1.1", ""))

    def test_equal(self):
        p = self.invoke(BEFORE, REORDERED, "--json")
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertFalse(json.loads(p.stdout)["different"])

    def test_human(self):
        p = self.invoke(BEFORE, AFTER)
        self.assertEqual((p.returncode, p.stderr), (1, ""))
        self.assertIn("First changes: rain, wind", p.stdout)
        self.assertIn("Unchanged descendants: receipt, tile", p.stdout)
        self.assertIn("does not prove", p.stdout)

    def test_stable_report_and_no_writes(self):
        data = AFTER.read_bytes()
        self.file.write_bytes(data)
        files = set(self.scratch.iterdir())
        for extra in ([], ["--json"]):
            p = self.invoke(*extra, BEFORE, self.file)
            q = self.invoke(REORDERED, self.file, *extra, seed=9)
            self.assertEqual((p.returncode, q.returncode, p.stderr, q.stderr), (1, 1, "", ""))
            self.assertEqual(p.stdout, q.stdout)
            if extra:
                report = json.loads(p.stdout)
                self.assertEqual(report["format"], "causal-trace-diff/v1")
                self.assertEqual(report["after"]["first"], ["rain", "wind"])
                self.assertEqual(report["before"]["possible_descendants"], ["atlas", "receipt", "tile"])
        self.assertEqual(self.file.read_bytes(), data)
        self.assertEqual(set(self.scratch.iterdir()), files)

    def test_invalid_streams(self):
        p = self.invoke(BEFORE, CYCLE, "--json")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        error = json.loads(p.stderr)["error"]
        self.assertEqual((error["side"], error["code"]), ("after", "cycle"))
        p = self.invoke(CYCLE, AFTER)
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("before $ [cycle]", p.stderr)

    def test_no_output_option_and_no_abbreviations(self):
        self.file.write_text("unchanged")
        for args in [[], ["--json", BEFORE], [BEFORE, AFTER, "--js"],
                     [BEFORE, AFTER, "--output", self.file]]:
            p = self.invoke(*args)
            self.assertEqual((p.returncode, p.stdout), (2, ""))
            self.assertIn("usage:", p.stderr)
        self.assertEqual(self.file.read_text(), "unchanged")

    def test_io(self):
        for file, code in [(self.file, "io"), (self.scratch, "file_type")]:
            p = self.invoke("--json", file, AFTER)
            self.assertEqual((p.returncode, p.stdout), (2, ""))
            self.assertEqual(json.loads(p.stderr)["error"]["code"], code)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires POSIX")
    def test_fifo_cannot_block(self):
        os.mkfifo(self.file)
        p = self.invoke(BEFORE, self.file, "--json")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertEqual(json.loads(p.stderr)["error"]["code"], "file_type")

    def test_byte_limit(self):
        self.file.write_bytes(b'{"events":[]}'.ljust(4194305))
        p = self.invoke(self.file, BEFORE, "--json")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertEqual(json.loads(p.stderr)["error"]["code"], "byte_limit")

    def test_escaped_error(self):
        self.file.write_bytes(br'{"events":[],"\u001b[1m\ud800":true}')
        p = self.invoke(BEFORE, self.file)
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertNotIn("\x1b", p.stderr)
        self.assertIn("unknown_field", p.stderr)

    def test_deleted_and_inserted_roots(self):
        self.file.write_bytes(b'{"events":[{"id":"sun","parents":[],"kind":"read"}]}')
        p = self.invoke(BEFORE, self.file, "--json")
        report = json.loads(p.stdout)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(report["before"]["first"], ["ingest", "legend"])
        self.assertEqual(report["after"]["first"], ["sun"])
        self.assertEqual(report["warnings"], ["no_shared_ids"])


if __name__ == "__main__":
    if INSTALLED:
        sys.argv.remove("--installed")
    unittest.main()
