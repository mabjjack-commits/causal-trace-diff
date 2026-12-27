# When a retry commits twice

[中文](README.zh-CN.md) · [Back to Causal Trace Diff](../../README.md)

The simulator returns `OK` at `c4` in both runs. One run moved the stock twice. Which event changed, and which reads saw the second effect?

## Compare offline

Run in this repository's root with Python 3.9+. The four graphs in this directory contain only synthetic public call IDs, tool kinds, coarse statuses and parent IDs. The following comparisons deliberately exit **1**.

```sh
d=examples/stateful
python3 -BS -m causal_trace_diff "$d/control.json" "$d/changed.json"
python3 -BS -m causal_trace_diff "$d/changed.json" "$d/full.json" --json
python3 -BS -m causal_trace_diff "$d/changed.json" "$d/focus.json" --json
```

The answer matches in both runs. Only the control passes the state and protocol checks. The paired runs use nine calls each. We omit the original observation assertions on **both** sides so the simulator can recompute reads. The only action edit is the key at `c4`. For the control, we reuse the key bound at `c2`. The changed run keeps the public counterexample's different key.

| Call | Same key | Changed key |
| --- | --- | --- |
| `c2` | Transfer commits, response times out | Same |
| `c3` | Cached acknowledgement from `c2` | Same |
| `c4` | Cache hit, one commit overall | Second commit, `new_key_for_operation` and `duplicate_effect` |
| `cached` | Uses the original binding | Still uses `c2`, despite the intervening write |
| `c5` and `end` | Read state produced by `c2` | Read state produced by `c4` |

On the changed side, `first = [c4]` and `possible_descendants = [c5, end]`. On the control side, all three are minimal differences because neither read depends on the cache hit. With edges deliberately omitted from both graphs, all three look minimal on **both** sides. Those observations no longer distinguish a downstream effect from a separate change.

## Reproduce with both real CLIs

The graph comparisons below behave as they did at [c61aff0](https://github.com/mabjjack-commits/causal-trace-diff/tree/c61aff0947966362f183c36eb4c7440d0ff12bd9). Use the checkout containing **this example** for the scripts. A wheel alone does not contain the examples.

One optional network step obtains the [fixed simulator](https://github.com/mabjjack-commits/stateful-agent-lab/tree/705e3170616bde00f1fa439f397b41c2d79a488f). Use a new local directory or supply an existing exact checkout.

```sh
work=$(mktemp -d)
git clone --no-checkout https://github.com/mabjjack-commits/stateful-agent-lab.git "$work/lab"
git -C "$work/lab" checkout --detach 705e3170616bde00f1fa439f397b41c2d79a488f
```

From here, everything runs offline.

```sh
python3 -BS examples/stateful/replay.py "$work/lab"
```

[replay.py](replay.py) checks the exact bytes of nine Python modules and three synthetic input files before running the pinned simulator in a fresh temporary directory. It runs two reductions, scores six traces, converts the scores and invokes the ordinary diff CLI. It checks the four bundled graphs, the reordered reads, the removed edges and both reductions. Success prints a JSON summary and exits 0. An invalid checkout, unexpected result or failed command exits 2. No source tree is updated. Use only trusted checkouts. Fingerprints identify inputs and provide no authentication.

The original nine-call trace includes observations. Its graph matches `changed.json`. Default reduction retains `c1 c2 c3 c4 end` and preserves the failure signature. Removing `before c5 cached start` leaves all surviving graph records unchanged. Focusing on `--rule duplicate_effect --at c4` keeps only `c2 c4` and introduces four extra protocol violations. The reduced graphs alone cannot show these episode rules. Read `focused_violations` in the replay summary. Neither reduction establishes global minimality.

## Adapter contract

For a manual round trip using the same checkout, run the following from this repository's root. Use fresh output paths because shell redirection truncates files.

```sh
out=$(mktemp -d)
(cd "$work/lab" && python3 -BS -m stateful_agent_lab score cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --json) > "$out/score.json"
python3 -BS examples/stateful/stock_bridge.py "$out/score.json" > "$out/graph.json" 2> "$out/audit.json"
python3 -BS -m causal_trace_diff examples/stateful/changed.json "$out/graph.json"
```

Expect exit 0. [stock_bridge.py](stock_bridge.py) reads **only** a [score report](https://github.com/mabjjack-commits/stateful-agent-lab/blob/705e3170616bde00f1fa439f397b41c2d79a488f/docs/protocol.md). For a reduction, score its `trace.json` first. Neither raw JSONL nor the reducer's `report.json` contains the required replay audit.

- The six accepted documents are control, changed, changed with the last two independent reads swapped and re-scored, original noisy, signature reduction and focused reduction. The script checks a SHA-256 pin for the entire compact key-sorted ASCII JSON including array order. Pins only admit known synthetic documents. Even a valid unrelated stock run is rejected. Swapping records in an existing score invalidates it. Reordering independent records in a projected graph leaves the diff unchanged.
- Input must be a regular non-symlink UTF-8 file of at most 16 KiB, depth at most six, with unique keys and no floats or non-finite numbers. Rejection exits 2 with empty stdout. Success writes an ordinary `events` graph to stdout and a `stock-bridge/v1` evidence summary to stderr. This summary carries the simulator's verdict and violations separately from the graph.
- Each graph preserves call IDs. A `stock_state` edge goes from the unique commit producing the recorded input state to an actual read or new read-modify-write transfer. Initial state has no producer. A `cached_key` edge points from the commit that bound the matching key to its cache hit. Only this fixed exercise has been checked for these assumptions. No edges come from adjacent positions, timestamps, inferred intent or an unverified retry guess.
- `--omit-edges` deliberately removes every edge and sets `edges_omitted`. Missing edges prevent attribution. Without an applicable evidence model, leave parents empty. Even with edges, reachability indicates possible influence only. The simulator's explicit violation and state checks establish the duplicate in this experiment. They cannot establish why an agent selected a key or whether an outside system changed.

No prompts, raw arguments, keys, answers, stock counts or state hashes are included in the graphs or evidence summaries. Raw simulator scores **do** contain domain data. This example is limited to fixed synthetic files.
