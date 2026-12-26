"""Release boundary checks that also run inside the source package."""

import configparser
import unittest

from causal_trace_diff import __version__
from tools.check_dist import CANARIES, REQUIRED, ROOT, verify_members


class Distribution(unittest.TestCase):
    def test_lists_are_explicit_and_complete(self):
        commands = (ROOT / "MANIFEST.in").read_text(encoding="utf8").splitlines()
        operations = [line.split() for line in commands if line and not line.startswith("#")]
        self.assertEqual(operations[0], ["global-exclude", "*"])
        paths = set()
        for directive, *names in operations[1:]:
            self.assertEqual(directive, "include")
            paths.update(names)
        self.assertEqual(paths, REQUIRED)
        for name in paths:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_guard_rejects_missing_release_files(self):
        names = REQUIRED | {"PKG-INFO"}
        verify_members(names)
        for path in REQUIRED:
            with self.subTest(path=path), self.assertRaises(ValueError):
                verify_members(names - {path})

    def test_guard_rejects_scratch_and_unsafe_paths(self):
        for name in (*CANARIES, "../README.md", "/tmp/other"):
            with self.subTest(path=name), self.assertRaises(ValueError):
                verify_members(REQUIRED | {"PKG-INFO", name})

    def test_maintenance_version(self):
        cfg = configparser.ConfigParser()
        cfg.read(ROOT / "setup.cfg")
        self.assertEqual(cfg["metadata"]["version"], __version__)
        for name in ("README.md", "README.zh-CN.md"):
            text = (ROOT / name).read_text(encoding="utf8")
            self.assertIn(f"causal_trace_diff-{__version__}-py3-none-any.whl", text)
            self.assertIn("causal-trace-diff/v1", text)
