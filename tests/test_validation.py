import json
import unittest

from causal_trace_diff.compare import compare
from causal_trace_diff.trace import MAX_BYTES, InvalidTrace, decode


def encode(rows):
    return json.dumps({"events": rows}, separators=(",", ":")).encode()


def row(i, *parents):
    return {"id": str(i), "kind": "op", "parents": list(map(str, parents))}


class Validation(unittest.TestCase):
    def reject(self, code, raw):
        with self.assertRaises(InvalidTrace) as error:
            decode(raw)
        self.assertEqual(error.exception.code, code)

    def test_utf8_and_syntax(self):
        self.reject("encoding", b"\xff")
        for bad in (b"", b"{", b'{"events":[]}{}', b'{"events":[],}', b'\xef\xbb\xbf{}'):
            self.reject("json", bad)

    def test_duplicate_keys_including_escapes(self):
        for bad in (br'{"events":[],"ev\u0065nts":[]}',
                    br'{"events":[{"id":"a","\u0069d":"b","kind":"run","parents":[]}]}'):
            self.reject("duplicate_key", bad)

    def test_strict_shape(self):
        self.reject("object", b"[]")
        self.reject("array", b'{"events":{}}')
        self.reject("object", encode(["event"]))
        self.reject("missing_field", b"{}")
        self.reject("unknown_field", b'{"events":[],"extra":true}')
        self.reject("unknown_field", encode([dict(row(1), start="x")]))
        for key in ("id", "kind", "parents"):
            obj = row(1)
            del obj[key]
            self.reject("missing_field", encode([obj]))
        self.reject("array", encode([dict(row(1), parents="a")]))

    def test_numbers_do_not_reach_integer_conversion(self):
        for bad in (b"1" * 100_000, b"0.1", b"NaN", b"Infinity", b"-Infinity", b"0e100000"):
            self.reject("number", b'{"events":[' + bad + b']}')

    def test_token_bounds_and_types(self):
        for key in ("id", "kind", "status", "digest"):
            width = 256 if key == "digest" else 96
            decode(encode([dict(row(1), **{key: "A" * width})]))
            for value in (None, True, False, "", " ", "a\n", "\x00", "A" * (width+1),
                          "é", "\ud800", []):
                self.reject("string", encode([dict(row(1), **{key: value})]))
        for invalid in ("-flag", ":abc", "bad id", "x,", False, None):
            self.reject("string", encode([dict(row(1), parents=[invalid])]))

    def test_nested_parent_rejected_before_decoding(self):
        self.reject("depth_limit", encode([dict(row(1), parents=[{}])]))

    def test_punctuation_escapes_in_digest(self):
        data = '"]{\\,:[\\"' * 20
        self.assertEqual(decode(encode([dict(row(1), digest=data)])).events["1"].digest, data)

    def test_duplicate_and_unknown(self):
        self.reject("duplicate_parent", encode([row(1), row(2, 1, 1)]))
        self.reject("duplicate_id", encode([row(1), row(1, 3)]))
        self.reject("unknown_parent", encode([row(2, 3)]))

    def test_cycle_names_member_not_blocked_child(self):
        self.reject("cycle", encode([row(0, 0)]))
        with self.assertRaisesRegex(InvalidTrace, "cycle includes [23]"):
            decode(encode([row(0, 2), row(1), row(2, 3), row(3, 2)]))

    def test_decoder_budgets(self):
        self.reject("depth_limit", b"[" * 50000 + b"]" * 50000)
        self.reject("container_limit", b"[" + b"[]," * 20002 + b"[]]")
        self.reject("item_limit", b"[" + b"true," * 100001 + b"true]")
        data = encode([]).ljust(MAX_BYTES)
        self.assertEqual(decode(data).order, ())
        self.reject("byte_limit", data + b" ")

    def test_event_budget(self):
        self.reject("event_limit", encode(["x"] * 10001))
        self.reject("container_limit", encode([row(i) for i in range(10001)]))

    def test_fan_in(self):
        roots = [row(i) for i in range(257)]
        decode(encode(roots + [row(300, *range(256))]))
        self.reject("parent_limit", encode(roots + [row(300, *range(257))]))

    def test_edge_budget(self):
        rows = [row(i) for i in range(250)]
        rows.extend(row(i, *range(250)) for i in range(250, 450))
        self.assertEqual(len(decode(encode(rows)).events), 450)
        self.reject("edge_limit", encode(rows + [row(450, 0)]))

    def test_10000_chain_and_cycle_without_recursion(self):
        chain = [row(0)] + [row(i, i-1) for i in range(1, 10000)]
        before = decode(encode(chain[::-1]))
        chain[0]["status"] = "held"
        result = compare(before, decode(encode(chain)))
        self.assertEqual(result["after"]["first"], ["0"])
        self.assertEqual(len(result["after"]["unchanged_descendants"]), 9999)
        chain[0]["parents"] = ["9999"]
        self.reject("cycle", encode(chain))

    def test_all_limits_together(self):
        rows = [dict(row(i), digest="tag", status="ok") for i in range(10000)]
        for obj in rows[5000:]:
            obj["parents"] = list(map(str, range(10)))
        raw = encode(rows).ljust(MAX_BYTES)
        self.assertEqual(len(raw), MAX_BYTES)
        self.assertEqual(len(decode(raw).order), 10000)
