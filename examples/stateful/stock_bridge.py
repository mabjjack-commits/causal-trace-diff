"""A closed example for six stock replays, not a general score importer."""

import argparse
import hashlib
import json
import os
import stat
import sys

# SHA-256 of compact key-sorted ASCII JSON from score --json. Pin the
# entire document, including its ordered audit, violation list and states.
# The pins restrict inputs. They never select the output graph.
SCORES = {
    "control": "ef1d9aab7612d82938a572f898ca8d95f15bdb3dbfbe3a145e91b0ea421af48a",
    "changed": "a0c9d90310cbae2488731808f0ce3bc506ea7aa2fc664ebfabb4deaa146f4990",
    "reordered": "bbb2bc09fa68e45405fe79ea553641cc44b50079f6de0230e7d3956bc32e079f",
    "noisy": "0fec54de219bb8954a377359d6a693435a714a408f345a3bab1c9af53a2f1ec8",
    "full": "8bf88269e9dcac1aee1b9ecace681b5b85df4380cc90b2a19a8196ddb362915d",
    "focus": "b95583d9baa7c71a42943d1bc5ff7a8b92ea305590a05702c2a70061878284a4",
}


def bounded_file(path, limit=16384):
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ValueError("regular files only")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_NONBLOCK", 0)), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("regular files only")
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("size limit")
    return raw


def unique(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("duplicate key")
    return obj


def reject(_):
    raise ValueError("invalid number")


def load_score(raw):
    text = raw.decode("utf-8")
    depth = 0
    quoted = escaped = False
    for c in text:
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c in "[{":
            depth += 1
            if depth > 6:
                raise ValueError("nesting limit")
        elif c in "]}":
            depth -= 1
    doc = json.loads(text, object_pairs_hook=unique, parse_float=reject,
                     parse_constant=reject, parse_int=lambda n: int(n) if len(n) <= 10 else reject(n))
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("ascii")
    if hashlib.sha256(canonical).hexdigest() not in SCORES.values():
        raise ValueError("outside the pinned stock exercise")
    return doc


def project(score, omit_edges=False):
    """Only called after checking the pinned score. No edges from adjacency."""
    state = score["initial_hash"]
    producer = {state: None}
    commits = {}
    rows, evidence = [], []
    for event in score["events"]:
        name, kind = event["id"], event["tool"]
        before, after = event["before"], event["after"]
        if before != state or event["changed"] != (before != after):
            raise ValueError("inconsistent replay")

        # A cache hit uses the earlier result even if stock later changed.
        # A successful read or fresh transfer consumes the current stock.
        parent = producer[before]
        reason = "stock_state"
        if event["cached"]:
            parent = commits[event["key"]]
            reason = "cached_key"
            status = "cached." + event["code"]
        elif event["changed"]:
            if after in producer or event["key"] in commits:
                raise ValueError("ambiguous producer")
            status = "commit." + event["code"]
            if commits:
                status += ".new_key"
            producer[after] = name
            commits[event["key"]] = name
        else:
            status = "read." + ("initial", "after_one_commit", "after_two_commits")[len(commits)]
        state = after

        parents = []
        if parent is not None and not omit_edges:
            parents.append(parent)
            evidence.append({"from": parent, "to": name, "basis": reason})
        rows.append(dict(id=name, kind=kind, status=status, parents=parents))
    if state != score["final_hash"] or len(commits) != score["commits"]:
        raise ValueError("inconsistent totals")
    audit = dict(format="stock-bridge/v1", commits=len(commits), task_success=score["task_success"],
                 state_match=score["state_match"], protocol_ok=score["protocol_ok"],
                 answer_match=score["answer_match"],
                 edges=sorted(evidence, key=lambda e: e["to"]), edges_omitted=omit_edges,
                 violations=score["violations"])
    return {"events": sorted(rows, key=lambda e: e["id"])}, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("score", help="pinned Stateful Agent Lab score --json file")
    parser.add_argument("--omit-edges", action="count", default=0,
                        help="drop all dependencies for the missing-edge experiment")
    args = parser.parse_args()
    if args.omit_edges > 1:
        parser.error("supply --omit-edges only once")
    try:
        graph, audit = project(load_score(bounded_file(args.score)), bool(args.omit_edges))
    except (ValueError, OSError, RecursionError, KeyError):
        print("Expected a pinned stock score from score --json (regular UTF-8 file, <=16 KiB).",
              file=sys.stderr)
        return 2
    print(json.dumps(audit, sort_keys=True), file=sys.stderr)
    print(json.dumps(graph, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
