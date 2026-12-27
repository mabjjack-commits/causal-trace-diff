# Causal Trace Diff

[中文说明](README.zh-CN.md) · MIT · Python 3.9+ · no runtime dependencies

Two runs built a weather atlas. Did the workers just finish in a different order? Which changes are earliest according to the recorded dependencies? Which unchanged steps sit downstream?

Compare two local JSON files by stable event ID. The CLI reads explicit edges only. It never executes events, contacts a service or writes a report file. All examples here are synthetic.

## Try it from the source directory

Version **0.2.1** adds an offline OTLP/JSON example alongside the optional required-event check. Existing comparisons keep their exit codes and `causal-trace-diff/v1` report format. Run the examples from a checkout or unpacked source distribution (sdist). The wheel installs the command only.

```sh
python3 -Bm causal_trace_diff examples/before.json examples/reordered.json
python3 -Bm causal_trace_diff examples/before.json examples/after.json --json
python3 -Bm causal_trace_diff examples/before.json examples/cycle.json --json
```

Run these individually. The expected exit codes are **0, 1, 2**. The second example changes two parallel aggregates and a later publication. Part of the human report, available by omitting `--json`, reads

```text
After (7 events)
  First changes: rain, wind
  Possible descendants: atlas, receipt, tile
  Unchanged descendants: receipt, tile
```

`rain` has a different digest and `wind` a different status. The two feed `tile`. Although its record is unchanged, `tile` carries both dependencies to `atlas`, whose status also changed. Check the two aggregates first. This evidence alone cannot explain why publication was held.

## A retry that committed twice

In the [offline stock exercise](examples/stateful/README.md), both calls at the same ID return `OK`. Reusing a key yields one commit. Changing it yields two. Compare the bundled graphs, then replay the fixed Stateful Agent Lab scenario to see how cached results, independent reads and missing dependencies affect attribution. No external checkout is needed for the graph comparison.

## Compare two OTLP/JSON exports

The [synthetic span exercise](examples/otlp/README.md) uses an explicit alias map for each run. Only recorded parent IDs define edges. The example rejects missing parents and unsupported links. Use `--require-event step-4` on the projected files if the store step must be present in both runs. The mapping needs independent verification. A changed parent alone cannot explain a failure.

## When both traces miss the same step

If both collectors stop before writing a receipt, their event lists can match exactly. Exit 0 means the records agree. To make the presence of a known step a prerequisite in CI, name its stable ID on the command line.

```sh
python3 -Bm causal_trace_diff examples/before.json examples/reordered.json --require-event wind --require-event receipt
python3 -Bm causal_trace_diff examples/stateful/full.json examples/stateful/focus.json --require-event end --json
```

The first command exits 0. The second exits 2 with `missing_event` on the `after` side and empty stdout. The focused reduction deliberately omits `end`. Without the requirement it is a valid comparison and exits 1. Even comparing two copies of the focused reduction would fail the requirement, on the `before` side.

- Repeat `--require-event ID` for distinct case-sensitive tokens (at most 10,000, subject to the operating system’s command-line limit). All must occur in both inputs. Invalid or duplicate requirements are usage errors.
- For each file, validate the graph first, then check the IDs. Stop on the first failing side, baseline first. When several IDs are absent, report the ASCII-smallest missing ID at `$.events`. When the check passes, the report is identical to an ordinary comparison.
- Choose the IDs independently of the traces. A missing record cannot tell you whether execution or capture stopped. A present ID proves neither success nor complete coverage. For example, requiring only `receipt` cannot detect an omitted parallel branch if both collectors also dropped its edges.

## Install offline

The module command above needs only Python. To build a wheel, use a build environment that already has pip, setuptools >=58 and wheel. The following Unix commands use no index. The wheel can also be copied to a separate machine with Python and pip.

```sh
python3 -m pip --isolated --disable-pip-version-check wheel --no-deps --no-index --no-build-isolation -w dist .
python3 -m venv .venv
.venv/bin/python -m pip --isolated --disable-pip-version-check install --no-index --no-deps dist/causal_trace_diff-0.2.1-py3-none-any.whl
.venv/bin/causal-trace-diff --version
.venv/bin/causal-trace-diff examples/before.json examples/reordered.json
```

## Trace format

Each file is one UTF-8 JSON object without a BOM. The only top-level field is `events`. The array can be empty. Parent records may appear later in the file.

```json
{"events":[
  {"id":"read","kind":"load","parents":[]},
  {"id":"grid","kind":"compute","parents":["read"],"status":"ready","digest":"sample:R1"}
]}
```

| Field | Rule |
| --- | --- |
| `id` | Required, unique case-sensitive token. Use the same ID for the same logical step across runs. |
| `kind` | Required token describing the event. |
| `parents` | Required array of distinct IDs in this file. An empty array declares a root. Each edge goes from parent to event. |
| `status` | Optional token. Compared literally, including presence. No status has special meaning. |
| `digest` | Optional opaque string of 1–256 visible ASCII characters (0x21–0x7E). Supplied by the caller, never computed or authenticated here. |

Tokens match `[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}` in full. Unknown fields, repeated JSON keys, explicit nulls, numbers, duplicate IDs or parents, unknown parents and cycles are rejected. No timestamps or implicit ordering rules are used.

Each regular file is limited to 4 MiB (4,194,304 bytes), 10,000 events, 50,000 edges and 256 parents per event. Before decoding, a guard caps JSON nesting at 4, containers at 20,002 and structural commas at 100,000. A structural limit may be reported before a more specific error. The graph walk is iterative, including cycle detection. After parsing, graph traversal takes O(V + E) time and space plus sorting for stable field and ID comparisons and reporting.

## Report contract

`causal-trace-diff BEFORE AFTER [--json] [--require-event ID]...` compares event maps. Event order, property order and parent order are ignored. A redundant direct edge still counts as an edit even if reachability is unchanged. Output lists use ASCII lexicographic ID order, independent of traversal order.

| Exit | Standard output | Standard error |
| --- | --- | --- |
| 0 | Equal recorded fields and edges | Empty |
| 1 | At least one direct difference | Empty |
| 2 | Empty | Invalid input, missing required event or usage error |

`--json` produces one `causal-trace-diff/v1` object with `different`, `shared_ids`, `added`, `removed`, `modified`, `before`, `after` and `warnings`. The first two change lists contain IDs. Each modified record includes an `id` and only the changed `fields`. Scalar edits have `before` and `after` values with JSON null for absence. Parent edits list `added` and `removed` IDs. Invalid files produce `{"error":{"side":"after","code":"cycle","path":"$","message":"..."}}` on stderr. Usage errors always use argparse text.

For each side, restrict the set of all direct changes to IDs present in that graph. The side report contains its event count (`events`) and three sets.

- `first` contains direct changes with no **strict changed ancestor**, even across unchanged steps. Multiple incomparable changes can be first.
- `possible_descendants` contains every event reachable by at least one edge from any direct change. Other changed events may be included.
- `unchanged_descendants` removes all direct changes from that reachable set.

Each node inherits a flag if any parent is changed or already carries the flag. Compute it separately on each DAG in topological order. Unioning the edges could invent cycles or paths. Try the direction reversal

```sh
python3 -Bm causal_trace_diff examples/reversed-before.json examples/reversed-after.json
```

Both nodes changed parents. `label` is first before and `key` is first after. There is no assumed common clock.

## Limits of interpretation

A changed field is an observation. A path indicates possible downstream impact. Neither establishes an actual fault or proves causation. A parent pointing to a nonexistent event is invalid. An omitted dependency cannot be detected and can hide impact or create extra first changes. Different ID schemes appear as additions and removals. `no_shared_ids` warns when both traces are nonempty and disjoint. Partial mismatches and reused IDs may be undetectable. Matching digests do not prove matching content. Reports can contain IDs, statuses and digests verbatim. Avoid sensitive data. Use separate redirection targets because a shell can truncate an input before launching the CLI.

## Verify

```sh
python3 -Bm unittest discover -s tests -v
.venv/bin/python -IB tests/test_cli.py --installed
```

The suite checks every pair of DAGs on subsets of three labels, all loop-free directed graphs on four labels and every change mask on the acyclic ones. Independent backward walks check reachability. Seeded random permutations, a 10,000-node chain and invalid input cases exercise ordering and limits. The second command tests the installed executable outside the source directory. GitHub Actions is configured for Python 3.11 and 3.13.

### Check the release artifacts

Use a build environment with pip, setuptools and wheel. CI installs the exact build dependencies in [tools/build-requirements.txt](tools/build-requirements.txt) and checks out the [pinned simulator](examples/stateful/README.md) before running this offline check.

```sh
python3 -BS tools/check_dist.py
# For the full replay, supply the local simulator directory instead.
python3 -BS tools/check_dist.py --stateful /path/to/stateful-agent-lab
```

The checker builds a temporary sdist, rejects missing or unexpected members, runs the tests inside the extracted package, then builds and installs its wheel into a new virtual environment. It exercises the installed CLI outside the checkout. Without `--stateful` it still compares the bundled stock graphs and explicitly skips the external replay. When adding source, examples, tests or verification tools, review both `MANIFEST.in` and `REQUIRED` in the checker. Only list intended public files.

[MIT license](LICENSE)
