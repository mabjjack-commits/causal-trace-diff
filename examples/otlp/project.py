"""Project one selected synthetic OTLP/JSON trace. Run with EXPORT.json SELECT.json."""

import json
import os
import re
import stat
import sys

MAX_BYTES = 2 * 1024 * 1024
MAX_SPANS = 2048
KINDS = ("unspecified", "internal", "server", "client", "producer", "consumer")
STATUSES = ("unset", "ok", "error")


class Rejected(Exception):
    """Only constant codes may cross the diagnostic boundary."""


def require(ok, code):
    if not ok:
        raise Rejected(code)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "duplicate_key")
        obj[key] = value
    return obj


def number(token):
    require(len(token) <= 20 and re.fullmatch(r"-?[0-9]+", token), "integer_required")
    return int(token)


def read(path):
    # Refuse pipes before opening and bound the read even if the size changes.
    require(stat.S_ISREG(os.lstat(path).st_mode), "regular_file_required")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "regular_file_required")
        raw = stream.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, "size_limit")
    text = raw.decode("utf-8")
    depth = punctuation = 0
    quoted = escaped = False
    for char in text:
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted and char in "{}[],":
            punctuation += 1
            depth += (char in "[{") - (char in "]}")
            require(0 <= depth <= 16 and punctuation <= 100_000, "structure_limit")
    obj = json.loads(text, object_pairs_hook=unique, parse_int=number,
                     parse_float=number, parse_constant=number)
    # Include keys and even fields that will not be emitted.
    json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return obj


def fields(obj, required, optional=()):
    require(isinstance(obj, dict), "object_required")
    require(set(required) <= obj.keys(), "missing_field")
    require(obj.keys() <= set(required) | set(optional), "unsupported_field")


def array(value):
    require(isinstance(value, list), "array_required")
    return value


def hex_id(value, size=16):
    require(isinstance(value, str) and len(value) == size and
            re.fullmatch("[a-fA-F0-9]+", value) and int(value, 16), "invalid_id")
    return value.lower()


def uint(value, limit):
    require(type(value) is int and 0 <= value <= limit, "integer_range")
    return value


def timestamp(value):
    if isinstance(value, str):
        require(re.fullmatch(r"0|[1-9][0-9]{0,19}", value), "timestamp")
        value = int(value)
    return uint(value, 2**64 - 1)


def metadata(obj):
    require(uint(obj.get("droppedAttributesCount", 0), 2**32 - 1) == 0, "dropped_attributes")
    seen = set()
    for pair in array(obj.get("attributes", [])):
        fields(pair, {"key", "value"})
        key, value = pair["key"], pair["value"]
        require(isinstance(key, str) and key and key not in seen, "attribute_key")
        seen.add(key)
        require(isinstance(value, dict) and len(value) == 1, "attribute_value")
        tag, scalar = next(iter(value.items()))
        require((tag == "stringValue" and isinstance(scalar, str)) or
                (tag == "boolValue" and type(scalar) is bool), "attribute_value")


def spans(request):
    fields(request, {"resourceSpans"})
    for resource in array(request["resourceSpans"]):
        fields(resource, {"scopeSpans"}, {"resource", "schemaUrl"})
        require(isinstance(resource.get("schemaUrl", ""), str), "metadata")
        info = resource.get("resource", {})
        fields(info, (), {"attributes", "droppedAttributesCount"})
        metadata(info)
        for scope in array(resource["scopeSpans"]):
            fields(scope, {"spans"}, {"scope", "schemaUrl"})
            require(isinstance(scope.get("schemaUrl", ""), str), "metadata")
            info = scope.get("scope", {})
            fields(info, (), {"name", "version", "attributes", "droppedAttributesCount"})
            for key in ("name", "version"):
                require(isinstance(info.get(key, ""), str), "metadata")
            metadata(info)
            yield from array(scope["spans"])


def parse_span(span):
    fields(span, {"traceId", "spanId", "name", "startTimeUnixNano", "endTimeUnixNano"},
           {"parentSpanId", "kind", "status", "attributes", "flags", "traceState",
            "links", "events", "droppedLinksCount", "droppedEventsCount", "droppedAttributesCount"})
    trace = hex_id(span["traceId"], 32)
    sid = hex_id(span["spanId"])
    parent = span.get("parentSpanId", "")
    if parent != "":
        parent = hex_id(parent)
    require(isinstance(span["name"], str) and span["name"], "span_name")
    require(timestamp(span["endTimeUnixNano"]) >= timestamp(span["startTimeUnixNano"]), "time_order")
    # Never flatten links, span events, remote parent flags or reported losses.
    require(not array(span.get("links", [])), "unsupported_links")
    require(not array(span.get("events", [])), "unsupported_events")
    for key in ("droppedLinksCount", "droppedEventsCount"):
        require(uint(span.get(key, 0), 2**32 - 1) == 0, "dropped_records")
    require(uint(span.get("flags", 0), 2**32 - 1) < 256, "unsupported_flags")
    require(span.get("traceState", "") == "", "unsupported_trace_state")
    metadata(span)
    status = span.get("status", {})
    fields(status, (), {"code", "message"})
    require(isinstance(status.get("message", ""), str), "status_message")
    kind = KINDS[uint(span.get("kind", 0), len(KINDS) - 1)]
    code = STATUSES[uint(status.get("code", 0), len(STATUSES) - 1)]
    return trace, sid, parent, kind, code


def project(request, selection):
    fields(selection, {"traceId", "aliases", "fields"})
    wanted = hex_id(selection["traceId"], 32)
    keep = selection["fields"]
    require(keep in (["kind"], ["kind", "status"], ["status", "kind"]), "unsafe_projection")
    allow = selection["aliases"]
    require(isinstance(allow, dict) and 1 <= len(allow) <= MAX_SPANS, "alias_count")
    aliases = {}
    for key, label in allow.items():
        sid = hex_id(key)
        require(sid not in aliases, "duplicate_alias_key")
        require(isinstance(label, str) and re.fullmatch("step-[1-9][0-9]{0,3}", label),
                "unsafe_alias")
        aliases[sid] = label
    require(len(set(aliases.values())) == len(aliases), "duplicate_alias")

    selected, seen = {}, set()
    for span in spans(request):
        require(len(seen) < MAX_SPANS, "span_limit")
        trace, sid, parent, kind, code = parse_span(span)
        require((trace, sid) not in seen, "duplicate_span")
        seen.add((trace, sid))
        if trace == wanted:
            selected[sid] = (parent, kind, code)
    require(selected, "trace_not_found")

    # Resolve only inside the selected trace, even if another trace has that ID.
    children = {sid: [] for sid in selected}
    roots = []
    for sid, (parent, _, _) in selected.items():
        if parent:
            require(parent in children, "missing_parent")
            children[parent].append(sid)
        else:
            roots.append(sid)
    require(len(roots) <= 1, "multiple_roots")
    visited = 0
    while roots:
        visited += 1
        current = roots.pop()
        roots.extend(children[current])
    require(visited == len(selected), "cycle")
    require(aliases.keys() == selected.keys(), "alias_set_mismatch")

    events = []
    for sid in sorted(selected, key=aliases.get):
        parent, kind, code = selected[sid]
        event = {"id": aliases[sid], "kind": kind, "parents": [aliases[parent]] if parent else []}
        if "status" in keep:
            event["status"] = code
        else:
            require(code == "unset", "status_not_selected")
        events.append(event)
    return {"events": events}


def main(args):
    if len(args) != 2:
        print("usage: project.py EXPORT.json SELECT.json", file=sys.stderr)
        return 2
    try:
        result = project(read(args[0]), read(args[1]))
    except Rejected as exc:
        print("otlp projection:", str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError):
        print("otlp projection: unreadable_file_or_invalid_json", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
