# 两次都返回 OK，为什么有一次重复提交？

[English](README.md) · [返回 Causal Trace Diff](../../README.zh-CN.md)

模拟器在两个版本的 `c4` 都返回 `OK`。其中一次执行却把库存转移了两遍。哪个事件发生了变化？哪些读取看到了第二次提交的效果？

## 直接离线对比

在本仓库根目录使用 Python 3.9 及以上版本运行。这里的四份图只保留公开合成调用 ID、工具类型、粗粒度状态和父节点 ID。以下三次对比都应返回 **1**，表示观察到了差异。

```sh
d=examples/stateful
python3 -BS -m causal_trace_diff "$d/control.json" "$d/changed.json"
python3 -BS -m causal_trace_diff "$d/changed.json" "$d/full.json" --json
python3 -BS -m causal_trace_diff "$d/changed.json" "$d/focus.json" --json
```

两侧的答案都与预期一致，但只有对照组通过了状态和协议检查。对照和反例各有九次调用。两侧都去掉原轨迹的观察断言，让模拟器重新计算读数。两组动作只有 `c4` 的幂等键不同。对照组沿用 `c2` 已绑定的键，反例保留公开样例中的新键。

| 调用 | 沿用原键 | 换键 |
| --- | --- | --- |
| `c2` | 转移已提交，响应超时 | 相同 |
| `c3` | 命中 `c2` 的缓存 | 相同 |
| `c4` | 命中缓存，总共提交一次 | 再次提交，触发 `new_key_for_operation` 和 `duplicate_effect` |
| `cached` | 使用最初绑定的键 | 尽管中间又有写入，仍使用 `c2` 的缓存 |
| `c5` 和 `end` | 读取 `c2` 产生的状态 | 读取 `c4` 产生的状态 |

反例侧的首批差异为 `[c4]`，可能受影响的后代为 `[c5, end]`。对照侧三个节点都是首批差异，因为两个读取均不依赖 `c4` 的缓存命中。如果刻意去掉依赖边，双方都会列出三个首批差异。此时单靠图无法区分后续影响和独立变化。

## 用两个真实 CLI 复现

下文所用图对比命令的行为与 [c61aff0](https://github.com/mabjjack-commits/causal-trace-diff/tree/c61aff0947966362f183c36eb4c7440d0ff12bd9) 一致。脚本需要包含**本案例**的源码目录，单独安装 wheel 不含示例。

下面的可选联网步骤将[固定版本的模拟器](https://github.com/mabjjack-commits/stateful-agent-lab/tree/705e3170616bde00f1fa439f397b41c2d79a488f) 下载到新目录。已有该版本时可直接使用本地路径。

```sh
work=$(mktemp -d)
git clone --no-checkout https://github.com/mabjjack-commits/stateful-agent-lab.git "$work/lab"
git -C "$work/lab" checkout --detach 705e3170616bde00f1fa439f397b41c2d79a488f
```

此后可全程离线运行。

```sh
python3 -BS examples/stateful/replay.py "$work/lab"
```

[replay.py](replay.py) 会先核对九个 Python 模块和三份合成输入的确切字节，再在新建的临时目录中运行经核对的模拟器。它执行两次缩减，重放评分六份轨迹，转换评分结果并调用原有对比 CLI，核验四份随附图、读取顺序调整、缺边和两种缩减。成功输出 JSON 摘要并返回 0，源码不符、结果异常或命令失败返回 2。不会修改两个源码目录。请仅使用可信来源。指纹只用于识别输入，不能认证来源。

原始九次调用的轨迹保留了观察断言，投影与 `changed.json` 一致。默认缩减保留 `c1 c2 c3 c4 end`，保持失败签名。移除 `before c5 cached start` 后，剩余节点的图记录没有改变。使用 `--rule duplicate_effect --at c4` 只保留 `c2 c4`，同时多出四处协议违规。图本身看不出这些规则变化，需查看重放摘要的 `focused_violations`。两种缩减都没有证明全局最短。

## 适配器契约

也可以利用上面的本地模拟器手动核验。请从本仓库根目录运行，并使用新的输出路径，避免 shell 重定向提前截断文件。

```sh
out=$(mktemp -d)
(cd "$work/lab" && python3 -BS -m stateful_agent_lab score cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --json) > "$out/score.json"
python3 -BS examples/stateful/stock_bridge.py "$out/score.json" > "$out/graph.json" 2> "$out/audit.json"
python3 -BS -m causal_trace_diff examples/stateful/changed.json "$out/graph.json"
```

预期返回 0。[stock_bridge.py](stock_bridge.py) 只读取[重放评分报告](https://github.com/mabjjack-commits/stateful-agent-lab/blob/705e3170616bde00f1fa439f397b41c2d79a488f/docs/protocol.md)。缩减后请先给 `trace.json` 重新评分。原始 JSONL 和缩减器的 `report.json` 均缺少适配所需的逐步重放证据。

- 仅接受六份指定报告，分别来自对照、换键、换键后交换最后两次独立读取并重新评分、原始含噪轨迹、默认缩减和聚焦缩减。脚本将整个报告按键排序，以紧凑 ASCII JSON 序列化，保留数组顺序并核对 SHA-256。指纹仅用于限定本组合成输入。即便其他库存轨迹合法，也会被拒绝。直接打乱评分报告会使核验失败，调整投影图中独立事件的记录顺序不会产生差异。
- 输入必须是非符号链接的 UTF-8 普通文件，最多 16 KiB、六层容器，禁止重复键、浮点数和非有限值。拒绝时返回 2，标准输出为空。成功时标准输出为普通 `events` 图，标准错误为 `stock-bridge/v1` 证据摘要，单独记录模拟器结论和违规项。
- 使用原始合成调用 ID 对齐。`stock_state` 边从产生当前输入状态的唯一提交，指向实际读取它的读操作或需要读取再更新库存的新转移。初始状态没有生产节点。`cached_key` 边从绑定同一键的提交指向缓存命中。这些前提只在本案例中核验过。不会因记录相邻、时间先后、猜测的意图或未经核验的重试关系连边。
- `--omit-edges` 会移除全部边并设置 `edges_omitted`。缺边时无法据此归因。缺乏适用证据时，应让父列表保持为空。即使有边，可达性也只能提示潜在影响。重复提交由本次模拟器的明确违规项与状态核对证实，无法推断控制器为何选择新键或外部系统是否发生变化。

图和证据摘要不包含提示词、原始参数、幂等键、答案、库存数量或状态散列。模拟器原始评分中**包含领域数据**，本案例仅适用于指定的合成文件。
