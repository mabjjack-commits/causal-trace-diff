"""Bounded, strict decoding and validation of a single trace."""

import json
import os
import re
import stat
from collections import deque
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

MAX_BYTES = 4 * 1024 * 1024
MAX_EVENTS = 10_000
MAX_EDGES = 50_000
MAX_PARENTS = 256
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}")
DIGEST = re.compile(r"[!-~]{1,256}")
PUNCTUATION = re.compile(r'\\.|["\[\]{},]')


class InvalidTrace(ValueError):
    def __init__(self, code, message, path="$"):
        super().__init__(message)
        self.code = code
        self.path = path


@dataclass(frozen=True)
class Event:
    kind: str
    parents: Tuple[str, ...]
    status: Optional[str]
    digest: Optional[str]


@dataclass(frozen=True)
class Trace:
    events: Dict[str, Event]
    order: Tuple[str, ...]


def _guard(text):
    # Bound decoder allocations before building even a malformed document.
    # Any valid trace has depth <=4, two outer containers and at most two
    # containers per event. Backslash escapes inside strings are indivisible.
    quoted = False
    depth = containers = commas = 0
    for match in PUNCTUATION.finditer(text):
        symbol = match.group()
        if symbol == '"':
            quoted = not quoted
        elif not quoted:
            if symbol in "[{":
                depth += 1
                containers += 1
                if depth > 4:
                    raise InvalidTrace("depth_limit", "JSON depth exceeds 4")
                if containers > 2 + 2 * MAX_EVENTS:
                    raise InvalidTrace("container_limit", "too many JSON containers")
            elif symbol in "]}":
                depth -= 1
            elif symbol == ",":
                commas += 1
                if commas > 5 * MAX_EVENTS + MAX_EDGES:
                    raise InvalidTrace("item_limit", "too many JSON elements")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidTrace("duplicate_key", f"duplicate key {ascii(key[:48])}")
        result[key] = value
    return result


def _number(_):
    raise InvalidTrace("number", "numbers are not supported in traces")


def _fields(obj, required, optional, path):
    if not isinstance(obj, dict):
        raise InvalidTrace("object", "expected an object", path)
    missing = required - obj.keys()
    if missing:
        raise InvalidTrace("missing_field", "missing " + min(missing), path)
    unknown = obj.keys() - required - optional
    if unknown:
        raise InvalidTrace("unknown_field", "unexpected " + ascii(min(unknown)[:48]), path)


def _string(value, path, rule=TOKEN):
    if not isinstance(value, str) or not rule.fullmatch(value):
        expected = "1-256 visible ASCII characters" if rule is DIGEST else TOKEN.pattern
        raise InvalidTrace("string", "expected " + expected, path)
    return value


def _topological(events):
    children = {name: [] for name in events}
    remaining = {}
    for name, event in events.items():
        remaining[name] = len(event.parents)
        for parent in event.parents:
            if parent not in events:
                raise InvalidTrace("unknown_parent", f"{name} depends on missing {parent}")
            children[parent].append(name)

    ready = deque(name for name, count in remaining.items() if count == 0)
    order = []
    while ready:
        name = ready.popleft()
        order.append(name)
        for child in children[name]:
            remaining[child] -= 1
            if not remaining[child]:
                ready.append(child)

    if len(order) != len(events):
        # A blocked child need not itself be cyclic. Follow unresolved
        # parents until we can name an actual cycle member.
        node = min(name for name in remaining if remaining[name])
        seen = set()
        while node not in seen:
            seen.add(node)
            node = next(p for p in events[node].parents if remaining[p])
        raise InvalidTrace("cycle", f"dependency cycle includes {node}")
    return tuple(order)


def decode(raw: bytes) -> Trace:
    if len(raw) > MAX_BYTES:
        raise InvalidTrace("byte_limit", f"trace exceeds {MAX_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
        _guard(text)
        doc = json.loads(text, object_pairs_hook=_object, parse_int=_number,
                         parse_float=_number, parse_constant=_number)
    except UnicodeDecodeError as exc:
        raise InvalidTrace("encoding", "expected UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise InvalidTrace("json", f"invalid JSON at line {exc.lineno}, column {exc.colno}") from exc

    _fields(doc, {"events"}, set(), "$")
    rows = doc["events"]
    if not isinstance(rows, list):
        raise InvalidTrace("array", "expected an array", "$.events")
    if len(rows) > MAX_EVENTS:
        raise InvalidTrace("event_limit", f"more than {MAX_EVENTS} events", "$.events")

    events = {}
    edges = 0
    for i, row in enumerate(rows):
        path = f"$.events[{i}]"
        _fields(row, {"id", "kind", "parents"}, {"status", "digest"}, path)
        name = _string(row["id"], path + ".id")
        if name in events:
            raise InvalidTrace("duplicate_id", f"duplicate ID {name}", path + ".id")
        kind = _string(row["kind"], path + ".kind")
        parents = row["parents"]
        if not isinstance(parents, list):
            raise InvalidTrace("array", "expected an array", path + ".parents")
        if len(parents) > MAX_PARENTS:
            raise InvalidTrace("parent_limit", f"more than {MAX_PARENTS} parents", path)
        edges += len(parents)
        if edges > MAX_EDGES:
            raise InvalidTrace("edge_limit", f"more than {MAX_EDGES} dependencies", path)
        for j, parent in enumerate(parents):
            _string(parent, f"{path}.parents[{j}]")
        if len(set(parents)) != len(parents):
            raise InvalidTrace("duplicate_parent", f"duplicate parent of {name}", path)
        if "status" in row:
            _string(row["status"], path + ".status")
        if "digest" in row:
            _string(row["digest"], path + ".digest", DIGEST)
        events[name] = Event(kind, tuple(sorted(parents)), row.get("status"), row.get("digest"))

    return Trace(events, _topological(events))


def read_trace(path: str) -> Trace:
    # Never wait for a writer on a FIFO. Check the opened descriptor too.
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise InvalidTrace("file_type", "expected a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise InvalidTrace("file_type", "expected a regular file")
        return decode(source.read(MAX_BYTES + 1))
