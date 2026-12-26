"""Direct observations and possible downstream effects are separate."""

from .trace import Trace


def _edits(before, after):
    fields = {}
    for key in ("kind", "status", "digest"):
        a, b = getattr(before, key), getattr(after, key)
        if a != b:
            fields[key] = {"before": a, "after": b}
    if before.parents != after.parents:
        a, b = set(before.parents), set(after.parents)
        fields["parents"] = {"removed": sorted(a - b), "added": sorted(b - a)}
    return fields


def _side(trace, direct):
    # By induction, at each node we know whether any proper ancestor
    # changed. A single pass propagates this fact through unchanged gaps.
    descendants = set()
    for name in trace.order:
        if any(p in direct or p in descendants for p in trace.events[name].parents):
            descendants.add(name)
    present = direct.intersection(trace.events)
    return {
        "events": len(trace.events),
        "first": sorted(present - descendants),
        "possible_descendants": sorted(descendants),
        "unchanged_descendants": sorted(descendants - present),
    }


def compare(before: Trace, after: Trace) -> dict:
    left, right = before.events, after.events
    added = sorted(right.keys() - left.keys())
    removed = sorted(left.keys() - right.keys())
    common = left.keys() & right.keys()
    modified = []
    direct = set(added + removed)
    for name in sorted(common):
        edits = _edits(left[name], right[name])
        if edits:
            direct.add(name)
            modified.append({"id": name, "fields": edits})

    return {
        "format": "causal-trace-diff/v1",
        "different": bool(direct),
        "shared_ids": len(common),
        "added": added,
        "removed": removed,
        "modified": modified,
        "before": _side(before, direct),
        "after": _side(after, direct),
        "warnings": ["no_shared_ids"] if left and right and not common else [],
    }
