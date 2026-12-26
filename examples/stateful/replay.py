"""Opt-in offline integration check. Supply an explicit pinned Stateful checkout."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from stock_bridge import bounded_file

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UPSTREAM = "705e3170616bde00f1fa439f397b41c2d79a488f"
INPUT_PIN = "8096abe900128883aee733ecd1b2d25628563be50fe7aaf854bb5ae1e42f6fd8"
SCENARIO = ("cases/stock.json", "oracles/stock.json")
NOISY = "examples/reduction/stock-noisy.jsonl"
MODULES = ("__init__", "__main__", "domains", "engine", "evaluation", "experiment",
           "players", "reduction", "wire")


def stage(source, work):
    # Check exactly the bytes we will run. Never load code from source
    # directly, including extra modules, .pth files or stale bytecode.
    paths = [f"stateful_agent_lab/{m}.py" for m in MODULES] + [*SCENARIO, NOISY]
    for directory in ("stateful_agent_lab", "cases", "oracles", "examples", "examples/reduction"):
        if (source / directory).is_symlink():
            raise ValueError("unexpected directory link")
    files = {p: bounded_file(source / p, 32768) for p in paths}
    pin = hashlib.sha256(b"".join(hashlib.sha256(b).digest() for b in files.values()))
    if pin.hexdigest() != INPUT_PIN:
        raise ValueError("upstream pin mismatch")
    for path, raw in files.items():
        dest = work / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(raw)


def invoke(cwd, *args, expected=0):
    result = subprocess.run([sys.executable, "-BS", *args], cwd=cwd,
                            env={"PYTHONUTF8": "1"}, capture_output=True, timeout=15)
    if result.returncode != expected:
        raise ValueError("unexpected CLI outcome")
    return result


def variants(work):
    header, *steps, footer = map(json.loads, (work / NOISY).read_bytes().splitlines())
    for step in steps:
        # Recompute the observations for both runs rather than asserting
        # inventory snapshots from the original against a changed action.
        del step["observation"]
    by_id = {s["id"]: s for s in steps}
    for label in ("changed", "reordered", "control"):
        if label == "control":
            by_id["c4"]["key"] = by_id["c2"]["key"]
        order = steps[:-2] + steps[-2:][::-1] if label == "reordered" else steps
        doc = dict(header, steps=order, **footer)
        (work / (label + ".json")).write_text(json.dumps(doc), encoding="utf8")


def replay(work):
    def lab(command, trace, *args):
        return invoke(work, "-m", "stateful_agent_lab", command, *SCENARIO, trace, *args)

    variants(work)
    traces = {"control": "control.json", "changed": "changed.json",
              "reordered": "reordered.json", "noisy": NOISY}
    for label, flags in [("full", []), ("focus", ["--rule", "duplicate_effect", "--at", "c4"])]:
        lab("reduce", NOISY, *flags, "--output", label)
        reduction = json.loads((work / label / "report.json").read_bytes())
        if reduction["status"] != "verified" or reduction["one_minimal"] is not True:
            raise ValueError("unexpected reduction status")
        traces[label] = label + "/trace.json"

    audits = {}
    for label, trace in traces.items():
        score = work / (label + ".score")
        score.write_bytes(lab("score", trace, "--json").stdout)
        result = invoke(work, HERE / "stock_bridge.py", score)
        fixture = "changed" if label in ("reordered", "noisy") else label
        if json.loads(result.stdout) != json.loads(bounded_file(HERE / (fixture + ".json"))):
            raise ValueError("projection mismatch")
        (work / (label + ".graph")).write_bytes(result.stdout)
        audits[label] = json.loads(result.stderr)
        if label in ("control", "changed"):
            flat = invoke(work, HERE / "stock_bridge.py", score, "--omit-edges")
            (work / (label + "-flat.graph")).write_bytes(flat.stdout)

    def diff(left, right, code=1):
        p = invoke(ROOT, "-m", "causal_trace_diff", work / (left + ".graph"),
                   work / (right + ".graph"), "--json", expected=code)
        return json.loads(p.stdout)

    # Reject even plausible near-matches to an otherwise valid score.
    original = json.loads((work / "changed.score").read_bytes())
    for variant in ("missing", "extra", "forged", "shuffled"):
        doc = dict(original, events=list(original["events"]))
        if variant == "missing":
            del doc["initial_hash"]
        elif variant == "extra":
            doc["note"] = "private-marker"
        elif variant == "forged":
            doc["events"][1] = dict(doc["events"][1], changed=True)
        else:
            doc["events"].reverse()
        trial = work / "invalid.score"
        trial.write_text(json.dumps(doc), encoding="utf8")
        bad = invoke(work, HERE / "stock_bridge.py", trial, expected=2)
        if bad.stdout or b"private-marker" in bad.stderr:
            raise ValueError("unexpected rejected score output")

    diff("changed", "reordered", 0)
    diff("changed", "noisy", 0)
    change = diff("control", "changed")["after"]
    missing = diff("control-flat", "changed-flat")["after"]
    removed = diff("noisy", "full")["removed"]
    focused = diff("noisy", "focus")["after"]["events"]
    if (change["first"] != ["c4"] or change["possible_descendants"] != ["c5", "end"]
            or missing["first"] != ["c4", "c5", "end"] or missing["possible_descendants"]
            or removed != ["before", "c5", "cached", "start"] or focused != 2):
        raise ValueError("unexpected comparison")
    return dict(upstream=UPSTREAM, control=audits["control"], changed=audits["changed"],
                changed_side=change, without_edges=missing, reordered_equal=True,
                signature_removed=removed, focused_violations=audits["focus"]["violations"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="local Stateful Agent Lab at " + UPSTREAM)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            stage(args.checkout, work)
            report = replay(work)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        message = str(error) if type(error) is ValueError else "input or replay error"
        print(f"Stock exercise failed ({message}). Expected Stateful {UPSTREAM}.",
              file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
