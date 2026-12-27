"""CLI with two read-only inputs and one report on stdout."""

import argparse
import json
import sys

from . import __version__
from .compare import compare
from .trace import MAX_EVENTS, TOKEN, InvalidTrace, read_trace


def _names(names):
    return ", ".join(names) or "(none)"


def _value(value):
    return "<absent>" if value is None else json.dumps(value)


def render(report):
    lines = [
        "Recorded differences" if report["different"] else "No recorded differences",
        f"Shared IDs: {report['shared_ids']}",
        "Added: " + _names(report["added"]),
        "Removed: " + _names(report["removed"]),
    ]
    if report["warnings"]:
        lines.append("Warning: no shared IDs. Check ID alignment before interpreting changes.")
    for change in report["modified"]:
        lines.append("Modified " + change["id"])
        for key, edit in change["fields"].items():
            if key == "parents":
                lines.append("  parents added: " + _names(edit["added"]))
                lines.append("  parents removed: " + _names(edit["removed"]))
            else:
                lines.append(f"  {key}: {_value(edit['before'])} -> {_value(edit['after'])}")
    for label in ("before", "after"):
        side = report[label]
        lines.extend([
            f"{label.capitalize()} ({side['events']} events)",
            "  First changes: " + _names(side["first"]),
            "  Possible descendants: " + _names(side["possible_descendants"]),
            "  Unchanged descendants: " + _names(side["unchanged_descendants"]),
        ])
    lines.append("Recorded dependencies only. Reachability does not prove impact or failure.")
    return "\n".join(lines)


def _checked_trace(path, required):
    trace = read_trace(path)
    missing = [name for name in required if name not in trace.events]
    if missing:
        raise InvalidTrace("missing_event", f"required event absent: {min(missing)}", "$.events")
    return trace


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="causal-trace-diff", allow_abbrev=False,
        description="Compare two explicit event DAGs. Exit 0 equal, 1 different, 2 invalid.",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("--json", action="store_true", help="write a machine-readable report")
    parser.add_argument("--require-event", action="append", metavar="ID", default=[],
                        help="require this event ID in both traces before comparing "
                             "(repeat for distinct IDs)")
    parser.add_argument("before", help="baseline trace JSON file")
    parser.add_argument("after", help="candidate trace JSON file")
    args = parser.parse_args(argv)
    if len(args.require_event) > MAX_EVENTS:
        parser.error(f"at most {MAX_EVENTS} required events")
    if any(not TOKEN.fullmatch(name) for name in args.require_event):
        parser.error("--require-event expects an event ID matching " + TOKEN.pattern)
    required = set(args.require_event)
    if len(required) != len(args.require_event):
        parser.error("--require-event IDs must be distinct")

    try:
        side = "before"
        before = _checked_trace(args.before, required)
        side = "after"
        after = _checked_trace(args.after, required)
    except (InvalidTrace, OSError) as exc:
        if isinstance(exc, InvalidTrace):
            code, path, message = exc.code, exc.path, str(exc)
        else:
            code, path, message = "io", "$", "cannot read file"
        if args.json:
            error = dict(side=side, code=code, path=path, message=message)
            print(json.dumps({"error": error}, sort_keys=True), file=sys.stderr)
        else:
            print(f"{side} {path} [{code}] {message}", file=sys.stderr)
        return 2

    report = compare(before, after)
    if args.json:
        print(json.dumps(report, sort_keys=True, separators=(",", ":")))
    else:
        print(render(report))
    return int(report["different"])
