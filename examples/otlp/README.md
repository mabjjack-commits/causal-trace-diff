# Compare two synthetic OTLP/JSON exports offline

[中文](README.zh-CN.md)

Two runs render the same picture. Every trace and span ID changed. In the second export, rendering is a child of the canvas span instead of the mixing span. The store span still has the same parent. The standalone script converts a limited span tree to the event format accepted by `causal-trace-diff`. No Collector, SDK or external service is involved.

## Reproduce

From the root of a checkout or unpacked sdist containing this example, use Python 3.9+ and a POSIX shell. With a wheel installed, replace `python3 -Bm causal_trace_diff` with `causal-trace-diff`. The wheel only installs the comparison CLI. Redirect into a **fresh** directory so the shell cannot truncate an input.

```sh
set -eu
d=examples/otlp
work=$(mktemp -d)
python3 -IB "$d/project.py" "$d/before.json" "$d/before-select.json" > "$work/old.json"
python3 -IB "$d/project.py" "$d/after.json" "$d/after-select.json" > "$work/new.json"
rc=0
python3 -Bm causal_trace_diff "$work/old.json" "$work/new.json" --json || rc=$?
test "$rc" = 1
```

The report has four shared IDs and one change. The parent of `step-3` changed from `step-2` to `step-1`. On both sides `first` contains `step-3` and `unchanged_descendants` contains `step-4`. A parent relationship records context. It cannot demonstrate scheduling, data flow, real impact or the cause of an error.

In the same shell, remove the mixing span while retaining the child that refers to it.

```sh
python3 -IB - "$d/before.json" "$work/partial.json" <<'PY'
import json, pathlib, sys
data = json.loads(pathlib.Path(sys.argv[1]).read_bytes())
del data["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
pathlib.Path(sys.argv[2]).write_text(json.dumps(data), encoding="ascii")
PY
rc=0
python3 -IB "$d/project.py" "$work/partial.json" "$d/before-select.json" > "$work/rejected.json" || rc=$?
test "$rc" = 2
test ! -s "$work/rejected.json"
```

Expect `otlp projection: missing_parent` on stderr. Never compare the failed output. Success writes one graph on stdout and exits 0. Invalid input exits 2 with a fixed diagnostic and no graph.

## Align logical steps explicitly

The [before](before-select.json) and [after](after-select.json) selections are local sidecars. Use synthetic files only. Supply a single `traceId` and an exact `aliases` map from every selected span ID to a distinct `step-1` through `step-9999` label. Here 1 means canvas, 2 mix, 3 render and 4 store. Assign the same label to the same logical occurrence across runs, including retries. Labels carry no ordering. If you cannot establish correspondence independently, stop. A wrong map can create or conceal changes. Never use sensitive identifiers as labels.

Only aliases, mapped parent IDs and the requested enum fields reach the graph. Set `fields` to `["kind","status"]` in both selections. Choosing `["kind"]` succeeds only when every selected status is unset. The script never emits raw IDs, names, timestamps, attributes, schema URLs or status messages. A difference in any omitted field will be invisible. This example makes no anonymity or general log-sanitization guarantee.

## Supported subset

- Follow the [OTLP JSON encoding](https://opentelemetry.io/docs/specs/otlp/#json-protobuf-encoding), [export request](https://github.com/open-telemetry/opentelemetry-proto/blob/main/opentelemetry/proto/collector/trace/v1/trace_service.proto) and [span definitions](https://github.com/open-telemetry/opentelemetry-proto/blob/main/opentelemetry/proto/trace/v1/trace.proto). One lowerCamelCase JSON object must contain `resourceSpans[].scopeSpans[].spans[]`. The local checker rejects unknown fields even though general OTLP receivers must ignore them. No protobuf bytes, batches of requests or JSONL.
- Trace IDs are 32 nonzero-as-a-whole hex digits, span IDs 16, case-insensitive. Root `parentSpanId` is empty or omitted. Parent edges come only from that field, across resources and scopes within the selected trace. All payload spans undergo shape and ID checks. Only the selected tree is checked for closure and cycles. Duplicate IDs within a trace, missing parents, multiple roots and aliases that omit or invent spans fail. A complete-looking subtree or missing leaf cannot always be detected without an independently prepared map.
- A nonempty name and both ordered uint64 nanosecond timestamps are required. Use decimal strings or exact JSON integers. No cross-span time checks. Integer kinds 0–5 map to unspecified, internal, server, client, producer and consumer. Status codes 0–2 map to unset, ok and error. Absent enum fields default to zero. A changed status is a difference regardless of its interpretation.
- Only unique string or boolean attributes are accepted and discarded, alongside scope name/version, schema URLs, messages and trace flags 0–255. Nonempty links or span events, reported drops, remote-parent flags, nonempty trace state, unsupported attribute types and extensions fail. A span becomes one event in the comparison graph. Embedded OTLP span events have no representation here.
- Each input must be a regular UTF-8 JSON file up to 2 MiB. Limits are 16 levels, 100,000 structural brackets/braces/commas, 2,048 spans across the request and 2,048 aliases. Duplicate keys, unpaired surrogates, floating-point tokens and nonfinite numbers fail.
