"""The source-only stock exercise needs no external checkout for these tests."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from examples.stateful.stock_bridge import project

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "examples/stateful"


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, "-BS", *args], cwd=cwd, timeout=10,
                          capture_output=True, text=True)


def compare(left, right, code=1):
    p = run("-m", "causal_trace_diff", left, right, "--json")
    if (p.returncode, p.stderr) != (code, ""):
        raise AssertionError(p.stderr)
    return json.loads(p.stdout)


def synthetic():
    # Minimal internal projection input, deliberately not a score document.
    def write(name, before, after, key, cached=False):
        return dict(id=name, tool="transfer", before=before, after=after,
                    key=key, cached=cached, changed=before != after,
                    code="TIMEOUT" if name == "a" else "OK")

    return dict(initial_hash="x", final_hash="z", commits=2, task_success=False,
                answer_match=True, state_match=False, protocol_ok=False, violations=[], events=[
                    write("a", "x", "y", "hidden-original"),
                    dict(id="read", tool="inspect", before="y", after="y",
                         cached=False, changed=False),
                    write("b", "y", "z", "hidden-new"),
                    write("hit", "z", "z", "hidden-original", True),
                ])


class Evidence(unittest.TestCase):
    def test_cache_uses_binding_not_latest_write(self):
        graph, audit = project(synthetic())
        self.assertEqual(audit["edges"], [
            {"from": "a", "to": "b", "basis": "stock_state"},
            {"from": "a", "to": "hit", "basis": "cached_key"},
            {"from": "a", "to": "read", "basis": "stock_state"},
        ])
        self.assertNotIn("hidden", json.dumps([graph, audit]))

    def test_inconsistent_or_repeated_state_fails(self):
        for key, value in (("before", "x"), ("after", "x"), ("changed", False)):
            score = synthetic()
            score["events"][2][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                project(score)

    def test_omission_is_explicit(self):
        graph, audit = project(synthetic(), omit_edges=True)
        self.assertFalse(any(row["parents"] for row in graph["events"]))
        self.assertTrue(audit["edges_omitted"])
        self.assertEqual(audit["edges"], [])


class StockCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def test_changed_key(self):
        d = compare(HERE / "control.json", HERE / "changed.json")
        self.assertEqual(d["shared_ids"], 9)
        self.assertEqual(d["before"]["first"], ["c4", "c5", "end"])
        self.assertEqual(d["after"]["first"], ["c4"])
        self.assertEqual(d["after"]["possible_descendants"], ["c5", "end"])
        self.assertEqual(d["modified"][0], dict(id="c4", fields={
            "status": {"before": "cached.OK", "after": "commit.OK.new_key"}}))

    def test_signature_and_focused_reductions(self):
        for name, removed in [
            ("full", ["before", "c5", "cached", "start"]),
            ("focus", ["before", "c1", "c3", "c5", "cached", "end", "start"]),
        ]:
            d = compare(HERE / "changed.json", HERE / (name + ".json"))
            self.assertEqual(d["removed"], removed)
            self.assertEqual(d["modified"], [])
            self.assertEqual(d["added"], [])

    def test_reordering_and_omitted_edges(self):
        for name in ("control.json", "changed.json"):
            source = HERE / name
            target = self.tmp / name
            data = json.loads(source.read_bytes())
            data["events"].reverse()
            target.write_text(json.dumps(data))
            self.assertFalse(compare(source, target, 0)["different"])
            for e in data["events"]:
                e["parents"] = []
            target.write_text(json.dumps(data))
        d = compare(self.tmp / "control.json", self.tmp / "changed.json")
        self.assertEqual(d["after"]["first"], ["c4", "c5", "end"])
        self.assertEqual(d["after"]["possible_descendants"], [])

    def test_bridge_rejects_invalid_or_unpinned_data(self):
        file = self.tmp / "score.json"
        for raw in (b"", b"\xff", b"{" * 10000, b" " * 16385, b"NaN", b"1.2", b"0"*2000,
                    br'{"a":1,"\u0061":2}', b'{"answer":"secret-marker","events":[]}',
                    b'{"events":[{"id":"c2"},{"id":"c2"}]}', b'{"version":true}',
                    b'{"algorithm":"block-delete-v1"}', (HERE / "changed.json").read_bytes()):
            file.write_bytes(raw)
            p = run(HERE / "stock_bridge.py", file)
            self.assertEqual((p.returncode, p.stdout), (2, ""))
            self.assertIn("pinned stock score", p.stderr)
            self.assertNotIn("secret-marker", p.stderr)
            self.assertEqual(file.read_bytes(), raw)

    def test_missing_path_and_nonregular_files(self):
        bad = [self.tmp, self.tmp / "missing"]
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.tmp / "fifo")
            bad.append(self.tmp / "fifo")
        for name in bad:
            p = run(HERE / "stock_bridge.py", name)
            self.assertEqual((p.returncode, p.stdout), (2, ""))
            self.assertNotIn("Traceback", p.stderr)

    def test_untrusted_checkout_never_runs(self):
        marker = self.tmp / "ran"
        for name in ("__init__", "__main__", "domains", "engine", "evaluation",
                     "experiment", "players", "reduction", "wire"):
            path = self.tmp / "stateful_agent_lab" / (name + ".py")
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"open({str(marker)!r},'w').close()")
        for name in ("cases/stock.json", "oracles/stock.json", "examples/reduction/stock-noisy.jsonl"):
            path = self.tmp / name
            path.parent.mkdir(parents=True)
            path.write_text("{}")
        p = run(HERE / "replay.py", self.tmp, cwd=self.tmp)
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("pin mismatch", p.stderr)
        self.assertFalse(marker.exists())
