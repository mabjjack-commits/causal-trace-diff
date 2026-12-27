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
                         (0, "causal-trace-diff 0.2.1", ""))

    def test_required_alias_on_projected_otlp_spans(self):
        demo = ROOT / "examples/otlp"

        def project(side):
            result = subprocess.run(
                [sys.executable, "-IB", demo / "project.py", demo / (side + ".json"),
                 demo / (side + "-select.json")],
                cwd=self.scratch, capture_output=True, check=True, timeout=10)
            target = self.scratch / side
            target.write_bytes(result.stdout)
            return target

        a, b = project("before"), project("after")
        flags = ("--require-event", "step-4", "--json")
        checked = self.invoke(a, b, *flags)
        self.assertEqual((checked.returncode, checked.stderr), (1, ""))
        self.assertEqual(checked.stdout, self.invoke(a, b, "--json").stdout)
        # Losing the same leaf in both graphs would otherwise look equal.
        graph = json.loads(a.read_bytes())
        graph["events"] = [e for e in graph["events"] if e["id"] != "step-4"]
        self.file.write_text(json.dumps(graph), encoding="ascii")
        self.assertEqual(self.invoke(self.file, self.file).returncode, 0)
        for left, side in ((a, "after"), (self.file, "before")):
            missing = self.invoke(left, self.file, *flags)
            self.assertEqual((missing.returncode, missing.stdout), (2, ""))
            error = json.loads(missing.stderr)["error"]
            self.assertEqual((error["side"], error["code"]), (side, "missing_event"))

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

    def test_equal_prefixes_can_both_lack_the_expected_receipt(self):
        rows = json.loads(BEFORE.read_bytes())["events"]
        rows = [row for row in rows if row["id"] != "receipt"]
        other = self.scratch / "other.json"
        for prefix in (rows, []):
            self.file.write_text(json.dumps({"events": prefix}))
            other.write_text(json.dumps({"events": prefix[::-1]}))
            p = self.invoke(self.file, other, "--json")
            self.assertEqual((p.returncode, p.stderr), (0, ""))
            self.assertFalse(json.loads(p.stdout)["different"])
            p = self.invoke(self.file, other, "--json", "--require-event", "receipt")
            self.assertEqual((p.returncode, p.stdout), (2, ""))
            self.assertEqual(json.loads(p.stderr), {"error": {
                "code": "missing_event", "side": "before", "path": "$.events",
                "message": "required event absent: receipt",
            }})

    def test_missing_optional_branch_and_lost_parent_are_distinct(self):
        rows = json.loads(BEFORE.read_bytes())["events"]
        rows = [row for row in rows if row["id"] != "wind"]
        self.file.write_text(json.dumps({"events": rows}))
        flags = ["--require-event", "receipt", "--require-event=wind"]
        p = self.invoke(BEFORE, self.file, "--json", *flags)
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertEqual(json.loads(p.stderr)["error"]["code"], "unknown_parent")
        for row in rows:
            if "wind" in row["parents"]:
                row["parents"].remove("wind")
        self.file.write_text(json.dumps({"events": rows}))
        p = self.invoke(BEFORE, self.file, "--json", "--require-event=receipt")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["removed"], ["wind"])
        p = self.invoke(BEFORE, self.file, *flags)
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("after $.events [missing_event] required event absent: wind", p.stderr)

    def test_required_ids_do_not_change_reports_or_imply_success(self):
        for other, rc in [(REORDERED, 0), (AFTER, 1)]:
            for style in ([], ["--json"]):
                old = self.invoke(BEFORE, other, *style)
                p = self.invoke("--require-event", "atlas", BEFORE, other, *style,
                                "--require-event=wind", "--require-event", "rain")
                self.assertEqual((p.returncode, p.stdout, p.stderr), (rc, old.stdout, ""))
                if rc == 1 and style:
                    self.assertEqual(json.loads(p.stdout)["after"]["first"], ["rain", "wind"])

    def test_required_ids_are_literal_and_order_independent(self):
        name = "A/:" + "9" * 93
        self.file.write_text(json.dumps({"events": [
            {"id": name, "parents": [], "kind": "op", "status": "failed"}]}))
        p = self.invoke(self.file, self.file, "--require-event", name)
        self.assertEqual(p.returncode, 0)
        a = self.invoke("--require-event", "z", "--require-event", name.lower(),
                        self.file, self.file, "--json")
        b = self.invoke(self.file, self.file, "--json", "--require-event", name.lower(),
                        "--require-event", "z", seed=98)
        for proc in (a, b):
            self.assertEqual((proc.returncode, proc.stdout), (2, ""))
            self.assertEqual(json.loads(proc.stderr)["error"]["message"],
                             "required event absent: " + name.lower())
        self.assertEqual(a.stderr, b.stderr)

    def test_invalid_requirement_is_usage_error_before_reading(self):
        for flags in (["--require-event"], ["--require-event="],
                      ["--require-event", "x" * 97], ["--require-event", "bad id"],
                      ["--require-event=x", "--require-event", "x"], ["--require=x"]):
            with self.subTest(flags=flags):
                p = self.invoke(self.file, AFTER, "--json", *flags)
                self.assertEqual((p.returncode, p.stdout), (2, ""))
                self.assertIn("usage:", p.stderr)
                self.assertNotIn("Traceback", p.stderr)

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
