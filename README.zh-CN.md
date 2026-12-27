# Causal Trace Diff · 执行轨迹对比

[English](README.md) · MIT · Python 3.9 及以上 · 运行时只使用标准库

生成某份气象图册的两次执行，究竟只是并行任务的完成顺序变了，还是记录的依赖或结果也变了？哪些变化最早出现？哪些步骤虽然记录相同，却处在变化的下游？

本工具通过稳定的事件 ID 对比两份本地 JSON 文件，只沿显式声明的依赖关系分析。它不会执行事件、联网或写入报告文件。仓库示例均为原创合成数据。

## 在源码目录试用

**0.2.1** 新增离线 OTLP/JSON 示例，保留可选的事件存在性检查。原有对比的退出码和 `causal-trace-diff/v1` 报告格式保持不变。请在仓库根目录或解压后的源码目录运行示例。wheel 只安装命令。

```sh
python3 -Bm causal_trace_diff examples/before.json examples/reordered.json
python3 -Bm causal_trace_diff examples/before.json examples/after.json --json
python3 -Bm causal_trace_diff examples/before.json examples/cycle.json --json
```

请逐条运行。预期退出码依次为 **0、1、2**。第二条命令对比两条并行分支和后续发布步骤。去掉 `--json` 后，人读报告中会有以下内容。

```text
After (7 events)
  First changes: rain, wind
  Possible descendants: atlas, receipt, tile
  Unchanged descendants: receipt, tile
```

`rain` 的摘要和 `wind` 的状态都有变化。两者共同流向 `tile`。虽然 `tile` 的记录没变，后续 `atlas` 的状态也变了。排查时可以先检查两条并行分支。仅凭这些记录无法判定发布被暂缓的原因。

## 同样返回 OK，库存却转移了两次

[库存重试案例](examples/stateful/README.zh-CN.md)中，相同调用 ID 都返回 `OK`。沿用同一幂等键只提交一次，换键后却提交了两次。可直接离线比较随附的图，再按需重放固定版本的 Stateful Agent Lab 场景，观察缓存、独立读取和缺边对分析的影响。单独对比图无需下载其他仓库。

## 比较两份 OTLP/JSON 导出

[合成 span 示例](examples/otlp/README.zh-CN.md)为两次运行分别提供显式别名映射。只按记录的父节点 ID 建边，缺少父节点或包含无法表示的链接时拒绝转换。若要求两侧都记录存储步骤，比较转换后的文件时加上 `--require-event step-4`。映射需要独立核实，父节点变化本身无法解释故障原因。

## 两份轨迹都漏掉同一步怎么办

如果两次采集都在写回执前中断，记录的事件可以完全相同。退出 0 只表示已有记录一致。CI 如果需要确认某一步确实留下了记录，可以在命令行指定它的稳定 ID。

```sh
python3 -Bm causal_trace_diff examples/before.json examples/reordered.json --require-event wind --require-event receipt
python3 -Bm causal_trace_diff examples/stateful/full.json examples/stateful/focus.json --require-event end --json
```

第一条退出 0。第二条退出 2，标准错误中标明 `after` 侧的 `missing_event`，标准输出为空。聚焦缩减有意去掉了 `end`，不要求该事件时，两份图可以正常比较并退出 1。即使拿两份相同的聚焦缩减结果对比，只要要求 `end`，也会在 `before` 侧报缺失。

- 可以多次指定 `--require-event ID`，最多 10,000 个不同的 ID，实际还受操作系统命令行长度限制。ID 区分大小写，两侧都必须包含全部指定事件。重复或非法 ID 属于用法错误。
- 先检查基线，再检查候选。每一侧先验证图，再检查指定 ID，遇到错误即停止。如果同侧缺少多个 ID，在 `$.events` 处报告 ASCII 字典序最小的缺失 ID。检查通过时，报告和普通对比完全一致。
- 请根据独立于待测轨迹的要求选择 ID。缺少记录无法区分步骤未执行和采集遗漏。存在记录也不能证明步骤成功或采集完整。例如，两侧同时漏掉某个并行分支及其相关边时，只检查回执 `receipt` 仍可能通过。

## 离线安装

上面的模块命令只需要 Python。构建 wheel 时，构建环境需预先具备 pip、setuptools >=58 和 wheel。以下 Unix 命令不访问包索引。生成的 wheel 可以复制到另一台已有 Python 和 pip 的机器上安装。

```sh
python3 -m pip --isolated --disable-pip-version-check wheel --no-deps --no-index --no-build-isolation -w dist .
python3 -m venv .venv
.venv/bin/python -m pip --isolated --disable-pip-version-check install --no-index --no-deps dist/causal_trace_diff-0.2.1-py3-none-any.whl
.venv/bin/causal-trace-diff --version
.venv/bin/causal-trace-diff examples/before.json examples/reordered.json
```

## 输入格式

每个文件包含一个 UTF-8 JSON 对象，无 BOM。顶层只允许 `events` 字段，数组可以为空。父事件可以出现在子事件后面。

```json
{"events":[
  {"id":"read","kind":"load","parents":[]},
  {"id":"grid","kind":"compute","parents":["read"],"status":"ready","digest":"sample:R1"}
]}
```

| 字段 | 约束 |
| --- | --- |
| `id` | 必填，区分大小写，在文件内唯一。两次执行的相同逻辑步骤必须使用相同 ID。 |
| `kind` | 必填，表示事件类型。 |
| `parents` | 必填，本文件内互不重复的父事件 ID 数组。空数组表示根节点。边从父事件指向本事件。 |
| `status` | 可选，逐字比较，也比较字段是否存在。不解释状态值是否代表成功或错误。 |
| `digest` | 可选，由调用者提供的 1 至 256 个可见 ASCII 字符（0x21 至 0x7E）。工具不计算也不认证摘要。 |

ID、类型和状态必须完整匹配 `[A-Za-z0-9][A-Za-z0-9_.:/-]{0,95}`。拒绝未知字段、重复 JSON 键、显式 null、数字、重复 ID、重复父事件、未知父事件和依赖环。不会使用时间戳或根据记录顺序推断依赖。

每个输入必须是普通文件，最多 4 MiB（4,194,304 字节）、10,000 个事件、50,000 条边，每个事件最多有 256 个父事件。解码前先检查 JSON 嵌套深度、容器数和结构逗号数，分别限制为 4、20,002、100,000。结构限制可能先于具体的字段错误被报告。图遍历和环检测均无递归。解析后图遍历的时间和空间复杂度为 O(V + E)，字段比较与稳定输出另计排序开销。

## 解读输出

`causal-trace-diff BEFORE AFTER [--json] [--require-event ID]...` 按 ID 比较事件。事件、对象字段和父列表的顺序不影响结果。即使某条直接依赖没有改变可达性，它的增删依然算变化。所有 ID 列表按 ASCII 字典序输出。

| 退出码 | 标准输出 | 标准错误 |
| --- | --- | --- |
| 0 | 记录的字段与依赖相同 | 空 |
| 1 | 至少有一处直接变化 | 空 |
| 2 | 空 | 输入错误、缺少指定事件或用法错误 |

`--json` 输出一个带有 `format: causal-trace-diff/v1` 的报告对象。`different` 表示是否有变化，`shared_ids` 是两侧共有 ID 的数量。`added` 和 `removed` 列出新增和移除的 ID。`modified` 中每条记录包含 `id` 和发生变化的 `fields`。标量变化使用 `before` 和 `after` 表示，缺失字段在输出中记为 null。父列表变化用 `added` 和 `removed` 列出父 ID。`warnings` 提供警告。无效文件的错误示例为 `{"error":{"side":"after","code":"cycle","path":"$","message":"..."}}`。命令用法错误始终以 argparse 文本输出。

分别在 `before` 和 `after` 两侧计算。每侧只考虑在该图中存在的直接变化节点。每侧报告包含事件数 `events` 以及三个集合。

- `first` 为首批变化，即没有任何严格祖先发生直接变化的变化节点。即使中间隔着未变节点，祖先变化依然有效。互不依赖的多个变化可以同时入选。
- `possible_descendants` 为从任一直接变化节点出发，沿至少一条边可以到达的所有节点，可能包括其他变化节点。
- `unchanged_descendants` 从上述集合中移除所有直接变化节点，保留记录未变但值得检查的下游节点。

按拓扑顺序遍历每张图。如果某个父节点发生变化或已有变化祖先，本节点就有变化祖先。两张图合并后可能产生原本不存在的环或路径。可以试试依赖方向反转的例子。

```sh
python3 -Bm causal_trace_diff examples/reversed-before.json examples/reversed-after.json
```

两个节点的父列表都变了。原图中 `label` 最先变化，新图中 `key` 最先变化。工具没有假设存在共同的时间顺序。

## 分析边界

字段变化是直接观察到的差异，可达路径只提示可能的影响。二者都无法证明实际故障或因果关系。引用不存在的父节点会报错。漏记的边无法识别，可能导致遗漏后代或多报首批变化。ID 规则不一致会表现为增删。如果两份非空轨迹没有共有 ID，报告会给出 `no_shared_ids` 警告。部分错配和 ID 复用可能无法识别。摘要相同也无法证明内容一致。报告可能原样包含 ID、状态和摘要，请避免敏感数据。重定向时请使用独立的输出文件，防止 shell 在启动工具前截断输入文件。

## 验证

```sh
python3 -Bm unittest discover -s tests -v
.venv/bin/python -IB tests/test_cli.py --installed
```

测试穷举三个标签子集上的所有 DAG 组合、四个标签上的所有无自环有向图及其中无环图的每种变化集合。独立算法逐点反向查找祖先，另有固定种子随机置换、10,000 节点长链和非法输入测试。第二条命令从源码目录外运行已安装的可执行文件。GitHub Actions 配置覆盖 Python 3.11 和 3.13。

### 核验发行包

构建环境需要预装 pip、setuptools 和 wheel。CI 会先按照 [tools/build-requirements.txt](tools/build-requirements.txt) 安装固定版本的构建依赖，并检出[固定版本的模拟器](examples/stateful/README.zh-CN.md)，再运行离线检查。

```sh
python3 -BS tools/check_dist.py
# 如需完整重放，改用下面的命令，并传入本地模拟器目录。
python3 -BS tools/check_dist.py --stateful /path/to/stateful-agent-lab
```

脚本会临时构建 sdist，检查缺失和意外文件，在解压目录运行测试，再从中构建 wheel 并在新虚拟环境安装。安装后的 CLI 会在仓库外接受验证。不提供 `--stateful` 时仍会对比随附的库存图，并明确提示跳过外部重放。新增源码、示例、测试或复验工具时，请同时核对 `MANIFEST.in` 和检查脚本内的 `REQUIRED`，仅列入准备公开的文件。

[MIT 许可证](LICENSE)
