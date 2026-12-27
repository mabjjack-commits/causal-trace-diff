# 离线比较两份合成 OTLP/JSON 导出

[English](README.md)

两次运行都在绘制同一张图，trace ID 与 span ID 全部不同。第二次记录中，渲染的父节点从调色变成画布。存储的父节点保持不变。独立脚本把受限的 span 树转为 `causal-trace-diff` 接受的事件图，无需 Collector、SDK 或外部服务。

## 复现

在包含本示例的仓库或解压源包根目录，用 Python 3.9 以上版本和 POSIX shell 执行。若已安装 wheel，可用 `causal-trace-diff` 替换 `python3 -Bm causal_trace_diff`。wheel 只安装比较命令。重定向请使用**新目录**，避免 shell 截断输入文件。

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

报告对齐四个 ID，只有一处变化。`step-3` 的父节点从 `step-2` 改为 `step-1`。两侧 `first` 均为 `step-3`，`unchanged_descendants` 均为 `step-4`。父子关系只表示记录的上下文，不能证明调度顺序、数据流、实际影响或错误根因。

继续在同一 shell 删除调色 span，保留仍指向它的子节点。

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

预期标准错误流出现 `otlp projection: missing_parent`。不得比较失败产物。转换成功退出 0，标准输出只有一份事件图。输入无效退出 2，标准输出为空，诊断仅使用固定文本。

## 显式对齐步骤

[旧版](before-select.json)与[新版](after-select.json)选择文件是本地约定。只用合成输入。指定单个 `traceId`，用 `aliases` 将所选 trace 的每个 span ID 一一映射到不同的 `step-1` 到 `step-9999` 别名。本例 1 表示画布、2 调色、3 渲染、4 存储。两次运行中的同一逻辑步骤使用相同别名，重试也要逐次对齐。数字不代表顺序。若无法独立确认对应关系，请停止比较。错误映射会制造或掩盖变化。切勿用敏感标识作别名。

图中只保留别名、映射后的父节点与指定的枚举字段。两侧都用 `fields: ["kind","status"]`。仅当所选 span 的状态全为未设置时，才允许选择 `["kind"]`。脚本不输出原始 ID、名称、时间戳、属性、schema URL 或状态消息。这些字段的差异不会出现在报告里。本例不保证匿名性，也不适合用作通用日志脱敏工具。

## 支持范围

- 对照 [OTLP JSON 编码](https://opentelemetry.io/docs/specs/otlp/#json-protobuf-encoding)、[导出请求](https://github.com/open-telemetry/opentelemetry-proto/blob/main/opentelemetry/proto/collector/trace/v1/trace_service.proto)和 [span 定义](https://github.com/open-telemetry/opentelemetry-proto/blob/main/opentelemetry/proto/trace/v1/trace.proto)。仅接收一个包含 `resourceSpans[].scopeSpans[].spans[]` 的小驼峰 JSON 对象。标准 OTLP 接收方须忽略未知字段，本地校验为了避免漏掉语义会拒绝它们。不支持 protobuf 二进制、请求数组或 JSONL。
- trace ID 为 32 位十六进制，span ID 为 16 位，忽略大小写，整体不能全零。根节点的 `parentSpanId` 为空字符串或省略。仅从该字段取边，同一 trace 内可跨资源和作用域。所有 span 都检查结构和 ID，仅对所选树检查父节点是否齐备及有无环。同一 trace 内 ID 重复、缺父、多根、别名遗漏或多余都拒绝。缺少独立清单时，外观完整的残缺子树或遗漏的叶节点可能无法识别。
- 名称非空，起止时间为 uint64 纳秒十进制字符串或 JSON 整数，结束时间不得早于开始时间。不比较不同 span 的时间顺序。整数 kind 0–5 依次为 unspecified、internal、server、client、producer、consumer。状态码 0–2 为 unset、ok、error。省略枚举时按 0 处理。状态变化只计为差异。
- 只接受键名唯一且值为字符串或布尔值的属性。属性、作用域名称与版本、schema URL、消息和 0–255 的追踪标志均不输出。非空 links、非空 span 内事件、报告的数据丢失、远程父节点标志、非空 traceState、不支持的属性类型和扩展都拒绝。每个 span 转成一个比较事件，内嵌的 OTLP 事件无法由此表示。
- 每个输入须为不超过 2 MiB 的 UTF-8 JSON 常规文件。最多 16 层、10 万个结构性括号及逗号，整份请求最多 2048 个 span，映射最多 2048 项。重复键、未配对代理码、浮点数和非有限数均拒绝。
