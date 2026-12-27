"""Synthetic payloads only. Exercise the standalone projector and the real CLI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "otlp"


def fixture(name):
    return json.loads((DEMO / (name + ".json")).read_bytes())


class OtlpProjection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.data = fixture("before")
        self.select = fixture("before-select")
        self.scopes = self.data["resourceSpans"][0]["scopeSpans"]
        self.mix, self.root = self.scopes[0]["spans"]
        self.render, self.store = self.scopes[1]["spans"]

    def invoke(self, data=None, select=None, error=None):
        args = [sys.executable, "-IB", DEMO / "project.py"]
        for name, obj in [("export", self.data if data is None else data),
                          ("map", self.select if select is None else select)]:
            path = self.tmp / name
            raw = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
            path.write_bytes(raw)
            args.append(path)
        p = subprocess.run(args, cwd=self.tmp, capture_output=True, timeout=10)
        if error:
            self.assertEqual((p.returncode, p.stdout), (2, b""))
            self.assertEqual(p.stderr.decode("ascii").strip(), "otlp projection: " + error)
        else:
            self.assertEqual((p.returncode, p.stderr), (0, b""))
        return p.stdout

    def compare(self, left, right, code):
        a, b = self.tmp / "a", self.tmp / "b"
        a.write_bytes(left)
        b.write_bytes(right)
        p = subprocess.run([sys.executable, "-BS", "-m", "causal_trace_diff", a, b, "--json"],
                           cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual((p.returncode, p.stderr), (code, b""))
        return json.loads(p.stdout)

    def test_real_diff_aligns_fresh_span_ids(self):
        before = self.invoke()
        after = self.invoke(fixture("after"), fixture("after-select"))
        r = self.compare(before, after, 1)
        self.assertEqual(r["shared_ids"], 4)
        self.assertEqual(r["modified"], [{"id": "step-3", "fields": {
            "parents": {"removed": ["step-2"], "added": ["step-1"]}}}])
        for side in ("before", "after"):
            self.assertEqual(r[side]["first"], ["step-3"])
            self.assertEqual(r[side]["unchanged_descendants"], ["step-4"])

    def test_resource_scope_order_id_case_and_clock_do_not_add_edges(self):
        baseline = self.invoke()
        self.root["parentSpanId"] = ""
        self.root["spanId"] = self.root["spanId"].upper()
        self.select["traceId"] = self.select["traceId"].upper()
        self.mix["traceId"] = self.select["traceId"]
        self.store["parentSpanId"] = self.store["parentSpanId"].upper()
        self.store.update(startTimeUnixNano=1, endTimeUnixNano=2)
        self.scopes[1]["spans"].reverse()
        self.data["resourceSpans"].insert(0, {"scopeSpans": [self.scopes.pop()]})
        updated = self.invoke()
        self.assertEqual(baseline, updated)
        self.assertFalse(self.compare(baseline, updated, 0)["different"])

    def test_another_trace_cannot_supply_a_missing_parent(self):
        before = self.invoke()
        other = dict(self.mix, traceId="b" * 32, parentSpanId="")
        self.scopes[0]["spans"].append(other)
        self.assertEqual(before, self.invoke())
        self.scopes[0]["spans"].remove(self.mix)
        self.invoke(error="missing_parent")
        self.select["traceId"] = "c" * 32
        self.invoke(error="trace_not_found")

    def test_duplicates_cycles_and_extra_roots(self):
        original = self.store["spanId"]
        self.store["spanId"] = self.root["spanId"].upper()
        self.invoke(error="duplicate_span")
        self.store["spanId"] = original
        self.render["parentSpanId"] = self.store["spanId"]
        self.invoke(error="cycle")
        del self.render["parentSpanId"]
        self.invoke(error="multiple_roots")

    def test_selection_is_exact_and_cannot_export_text(self):
        aliases = self.select["aliases"]
        sid = self.mix["spanId"]
        for changes, code in [
            ({"fields": ["kind", "name"]}, "unsafe_projection"),
            ({"fields": ["kind"]}, "status_not_selected"),
            ({"fields": ["kind", "kind"]}, "unsafe_projection"),
            ({"aliases": {sid: "step-1"}}, "alias_set_mismatch"),
            ({"aliases": {**aliases, "d" * 16: "step-5"}}, "alias_set_mismatch"),
            ({"aliases": {**aliases, sid: "step-1"}}, "duplicate_alias"),
            ({"aliases": {**aliases, sid.upper(): "step-5"}}, "duplicate_alias_key"),
            ({"aliases": {**aliases, sid: "secret-text"}}, "unsafe_alias"),
        ]:
            with self.subTest(code=code):
                self.invoke(select={**self.select, **changes}, error=code)

    def test_no_attribute_url_id_or_message_on_either_stream(self):
        original = self.invoke()
        marker = "机密 https://example.invalid/synthetic-token"
        self.mix["name"] = marker
        self.mix["attributes"] = [{"key": "prompt", "value": {"stringValue": marker}}]
        self.scopes[0]["schemaUrl"] = marker
        self.mix["status"]["message"] = marker
        self.assertEqual(self.invoke(), original)
        for value in (marker, self.mix["spanId"], self.select["traceId"], "合成蓝"):
            self.assertNotIn(value, str(json.loads(original)))
        self.mix[marker] = marker
        self.invoke(error="unsupported_field")
        self.invoke(data=b'{"secret":1,"secr\\u0065t":2}', error="duplicate_key")

    def test_enum_defaults_and_explicit_status(self):
        for span in [self.root, self.mix, self.render, self.store]:
            del span["status"]
        del self.root["kind"]
        unset = self.invoke()
        self.assertEqual(json.loads(unset)["events"][0]["kind"], "unspecified")
        self.select["fields"] = ["kind"]
        self.assertTrue(all("status" not in e for e in json.loads(self.invoke())["events"]))
        self.select["fields"].append("status")
        self.mix["status"] = {"code": 2}
        diff = self.compare(unset, self.invoke(), 1)
        self.assertEqual(diff["modified"], [{"id": "step-2", "fields": {
            "status": {"before": "unset", "after": "error"}}}])

    def test_reject_unsupported_relationships_loss_and_bad_types(self):
        original = self.mix.copy()
        for field, value, code in [
            ("links", [{}], "unsupported_links"), ("events", [{}], "unsupported_events"),
            ("droppedEventsCount", 1, "dropped_records"), ("droppedLinksCount", 2, "dropped_records"),
            ("droppedAttributesCount", 1, "dropped_attributes"), ("flags", 256, "unsupported_flags"),
            ("traceState", "a=b", "unsupported_trace_state"), ("kind", "SERVER", "integer_range"),
            ("status", {"code": True}, "integer_range"), ("status", {"code": 3}, "integer_range"),
            ("name", "", "span_name"), ("traceId", "0" * 32, "invalid_id"),
            ("spanId", "0" * 16, "invalid_id"), ("spanId", "ab", "invalid_id"),
            ("parentSpanId", "0" * 16, "invalid_id"), ("parentSpanId", None, "invalid_id"),
            ("startTimeUnixNano", 2**64, "integer_range"), ("endTimeUnixNano", 1, "time_order"),
            ("endTimeUnixNano", "１２３", "timestamp"), ("kind", 1.0, "integer_required"),
            ("attributes", self.mix["attributes"] * 2, "attribute_key"),
        ]:
            with self.subTest(field=field, value=value):
                self.scopes[0]["spans"][0] = {**original, field: value}
                self.invoke(error=code)

    def test_bounded_input_and_invalid_unicode(self):
        for raw, code in [
            (b"[" * 17, "structure_limit"), (b"[" + b"0," * 100001, "structure_limit"),
            (b" " * (2 * 1024 * 1024 + 1), "size_limit"), (b"NaN", "integer_required"),
            (b'{"bad":"\\ud800"}', "unreadable_file_or_invalid_json"),
            (b"\xff", "unreadable_file_or_invalid_json"),
        ]:
            self.invoke(data=raw, error=code)

    def test_maximum_reverse_chain_is_iterative(self):
        spans = [dict(self.root, spanId=f"{i:016x}", parentSpanId=f"{i-1:016x}" if i > 1 else "")
                 for i in range(2048, 0, -1)]
        self.data["resourceSpans"] = [{"scopeSpans": [{"spans": spans}]}]
        self.select["aliases"] = {s["spanId"]: f"step-{i}" for i, s in enumerate(spans, 1)}
        out = self.invoke()
        self.assertEqual(self.compare(out, out, 0)["shared_ids"], 2048)
        spans.append(self.root)
        self.invoke(error="span_limit")
