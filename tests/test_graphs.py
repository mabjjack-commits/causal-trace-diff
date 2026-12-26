"""Independent graph oracles. No production helpers for graph generation or reachability."""

import itertools
import json
import random
import unittest

from causal_trace_diff.compare import compare
from causal_trace_diff.trace import InvalidTrace, decode


def event(name, *parents, **kwargs):
    return dict(id=name, kind="step", parents=list(parents), **kwargs)


def trace(rows):
    return decode(json.dumps({"events": rows}).encode())


def diff(left, right):
    return compare(trace(left), trace(right))


def graph(rows):
    return {row["id"]: set(row["parents"]) for row in rows}


def oracle(parents, changed):
    """Walk backwards separately for each target, even across unchanged nodes."""
    downstream = set()
    for target in parents:
        ancestors = set()
        todo = list(parents[target])
        while todo:
            vertex = todo.pop()
            if vertex not in ancestors:
                ancestors.add(vertex)
                todo.extend(parents[vertex])
        if ancestors & changed:
            downstream.add(target)
    return dict(events=len(parents), first=sorted((changed & parents.keys()) - downstream),
                possible_descendants=sorted(downstream),
                unchanged_descendants=sorted(downstream - changed))


def all_dags(names):
    # All strict edge subsets. An ordering witnessing every edge proves acyclicity.
    edges = list(itertools.permutations(names, 2))
    ranks = [{x: i for i, x in enumerate(order)} for order in itertools.permutations(names)]
    for mask in range(1 << len(edges)):
        chosen = [edge for i, edge in enumerate(edges) if mask >> i & 1]
        valid = any(all(rank[a] < rank[b] for a, b in chosen) for rank in ranks)
        yield [event(x, *(a for a, b in chosen if b == x)) for x in names], valid


def random_dag(rng):
    names = [f"n{i}" for i in range(26) if rng.random() < .85]
    rng.shuffle(names)
    rows = []
    for i, name in enumerate(names):
        parents = [x for x in names[:i] if rng.random() < .11]
        row = event(name, *parents)
        row["kind"] = rng.choice(["step", "read"])
        if rng.random() < .25:
            row["status"] = rng.choice(["idle", "running", "error"])
        if rng.random() < .25:
            row["digest"] = rng.choice(["r1", "r2"])
        rows.append(row)
    return rows


def permute(rng, rows):
    result = []
    for row in rows:
        keys = list(row)
        rng.shuffle(keys)
        shuffled = {k: row[k] for k in keys}
        shuffled["parents"] = rng.sample(row["parents"], len(row["parents"]))
        result.append(shuffled)
    rng.shuffle(result)
    return result


class GraphOracle(unittest.TestCase):
    def verify_pair(self, left, right):
        a, b = graph(left), graph(right)
        x = {e["id"]: e for e in left}
        y = {e["id"]: e for e in right}
        change_ids = {k for k in x.keys() & y.keys() if any(
            x[k].get(field) != y[k].get(field) for field in ("kind", "status", "digest")
        ) or a[k] != b[k]}
        direct = (a.keys() ^ b.keys()) | change_ids
        report = diff(left, right)
        self.assertEqual(report["added"], sorted(b.keys() - a.keys()))
        self.assertEqual(report["removed"], sorted(a.keys() - b.keys()))
        self.assertEqual([e["id"] for e in report["modified"]], sorted(change_ids))
        self.assertEqual(report["different"], bool(direct))
        self.assertEqual(report["before"], oracle(a, direct))
        self.assertEqual(report["after"], oracle(b, direct))
        return report

    def test_all_three_label_dag_pairs_including_subsets(self):
        dags = []
        for n in range(4):
            for labels in itertools.combinations("abc", n):
                dags.extend(rows for rows, valid in all_dags(labels) if valid)
        self.assertEqual(len(dags), 38)
        for left, right in itertools.product(dags, repeat=2):
            self.verify_pair(left, right)

    def test_all_four_label_graphs_and_change_masks(self):
        count = 0
        for rows, valid in all_dags("abcd"):
            if not valid:
                with self.assertRaises(InvalidTrace) as raised:
                    trace(rows)
                self.assertEqual(raised.exception.code, "cycle")
                continue
            count += 1
            before = trace(rows)
            parents = graph(rows)
            for mask in range(16):
                direct = {k for i, k in enumerate("abcd") if mask >> i & 1}
                after = trace([dict(e, status="held") if e["id"] in direct else e for e in rows])
                report = compare(before, after)
                expected = oracle(parents, direct)
                self.assertEqual(report["before"], expected)
                self.assertEqual(report["after"], expected)
        self.assertEqual(count, 543)

    def test_random_pairs_and_permutations(self):
        rng = random.Random(71341)
        for _ in range(400):
            left, right = random_dag(rng), random_dag(rng)
            truth = self.verify_pair(left, right)
            shuffled = permute(rng, left)
            self.assertEqual(diff(shuffled, permute(rng, right)), truth)
            self.assertFalse(diff(left, shuffled)["different"])


class Examples(unittest.TestCase):
    def test_reversed_edge_never_builds_a_union_cycle(self):
        report = diff([event("x"), event("y", "x")], [event("y"), event("x", "y")])
        self.assertEqual(report["before"]["first"], ["x"])
        self.assertEqual(report["after"]["first"], ["y"])
        self.assertEqual(report["after"]["possible_descendants"], ["x"])

    def test_concurrent_changes_across_unchanged_gap(self):
        left = [event("w"), event("t", "w"), event("x"), event("y", "t", "x"),
                event("z", "y"), event("unrelated")]
        right = [dict(e, status="new") if e["id"] in "wxz" else e for e in left]
        self.assertEqual(diff(left, right)["after"], {
            "first": ["w", "x"], "possible_descendants": ["t", "y", "z"],
            "unchanged_descendants": ["t", "y"], "events": 6,
        })

    def test_all_edit_types(self):
        left = [event("a"), event("b", "a", digest="old")]
        right = [event("c"), dict(event("b", "c", status="open"), kind="read")]
        report = diff(left, right)
        self.assertEqual(report["modified"], [{"id": "b", "fields": {
            "parents": {"added": ["c"], "removed": ["a"]},
            "kind": {"before": "step", "after": "read"},
            "status": {"before": None, "after": "open"},
            "digest": {"before": "old", "after": None},
        }}])
        self.assertEqual(report["before"]["first"], ["a"])
        self.assertEqual(report["after"]["first"], ["c"])

    def test_redundant_edge_is_an_observation(self):
        head = [event("a"), event("b", "a")]
        report = diff(head + [event("c", "b")], head + [event("c", "a", "b")])
        self.assertEqual(report["after"]["first"], ["c"])

    def test_status_strings_are_not_failure_signals(self):
        sides = [event("x", status="failed")]
        self.assertFalse(diff(sides, sides)["different"])

    def test_case_sensitive_ids_and_disjoint_warning(self):
        report = diff([event("X")], [event("x")])
        self.assertEqual(report["warnings"], ["no_shared_ids"])
        self.assertEqual(report["added"], ["x"])
        self.assertEqual(report["removed"], ["X"])

    def test_empty(self):
        self.assertFalse(diff([], [])["different"])
        self.assertEqual(diff([], [event("x")])["after"]["first"], ["x"])
        self.assertEqual(diff([event("x")], [])["after"]["first"], [])
