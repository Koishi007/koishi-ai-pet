# 输出预算与截断处理设计

## §1 目标

- 输出上限由代码统一固定，不开放配置。
- 思考与正文共用同一份额度，上限不随思考开关或是否带工具变化。
- 截断（`finish_reason=length`）与格式类失败在日志和修复策略上分开。

## §2 预算模型

`pet/brain/budget.py`：

- `output_budget()` 返回常量 `_BUDGET = 16384`。
- 所有请求的 `max_tokens` 取该值：自主、对话、分析、交互、摘要、记忆合并，以及工具循环的每一轮。
- 服务商不为思考与正文分别设限，思考与正文共用额度；端点不响应关闭思考时，思考也从这份额度里出。
- 数值覆盖常规思考与工具输出；接入新模型时确认服务商允许 `max_tokens` 不小于该值。
- 上限不提供配置项；`LLM_THINKING_DISABLED` 只控制请求是否带思考。

### §2.1 思考判定

`thinking_active(thinking)`：`thinking=None` 时跟随 `LLM_THINKING_DISABLED`，显式值覆盖全局开关。provider 注入请求参数时复用同一函数，预算不读取该判定。

## §3 截断处理

### §3.1 结束原因链路

`pet/brain/parsing.py` 的 `BehaviorSink.note_finish_reason(reason)`：流式在 `collect_stream` 消费结束后上报，非流式在 `_call_llm_and_parse` 直接读 `resp.choices[0].finish_reason`。`Behavior` 用线程本地属性 `_last_finish_reason` 存放，管线入口（非修复轮）重置为空串。

非流式解析关闭动作兜底（`action_fallback=False`）：`retry_if_incomplete` 以缺少必填字段（`Summary`、`Action`）判定是否修复，兜底补出的 `sit` 会让缺 `Action` 看不出来。`sit 5s` 由 `Behavior._decide_with_repair` 在修复轮之后仍缺 `Action` 时补上。

未解析出字段时的诊断日志：`响应未解析出字段：content X 字符、reasoning Y 字符、finish_reason length`。

`Behavior._note_budget_truncation()` 在空输出且上一轮 `finish_reason == "length"` 时单独告警「预算耗尽」，与格式类失败分开。

### §3.2 只在 length 时关闭思考

`Behavior._thinking_for_repair()`：上一轮 `finish_reason == "length"` 时修复轮返回 `thinking=False`，其余失败原样透传调用方与用户设定。截断说明输出额度耗尽，关闭思考才能把额度交还正文；格式类失败的成因不在思考，保持设定以保留第二次尝试的能力。

### §3.3 修复轮预算不变

`output_budget()` 不读 `thinking`，修复轮 `thinking=False` 只改请求参数，两次请求的 `max_tokens` 相同。

## §4 工具循环上下文压力

`pet/brain/tool_budget.py` 的 `LoopBudget`：

- 压力线只统计单次请求的输入：`messages_tokens(messages) + schema_tokens`，不含输出预留 `max_tokens`。
- 压力上限读取 `LLM_TOOL_PRESSURE_TOKENS`，默认 65536，范围 16384~262144。
- 单条工具结果超过 8192 字符时保留头 4096 与尾 1024，中段替换为省略标记。
- 压力到线时停止继续工具轮次；基础上下文超过压力线时，按 `min(max_rounds, 10) * 169` token 余量抬升，封顶为 `max(配置值, 65536)`。

## §5 相关文件

| 文件 | 内容 |
|---|---|
| `pet/brain/budget.py` | 固定输出上限、`thinking_active()`、`output_budget()` |
| `pet/brain/behavior.py` | 请求取 `output_budget()`；记录 `finish_reason`；`_thinking_for_repair` / `_note_budget_truncation`；非流式解析关闭动作兜底；`_decide_with_repair` 补 `sit 5s` |
| `pet/brain/parsing.py` | `note_finish_reason` 上报，未解析出字段时输出 content/reasoning/finish_reason 诊断 |
| `pet/brain/summary.py`、`pet/brain/memory_merge.py` | 摘要与记忆合并请求取 `output_budget()` |
| `pet/brain/tool_budget.py`、`pet/brain/tool_loop.py` | 工具循环压力线只统计输入；工具结果裁剪；轮次与压力停止条件 |
| `pet/brain/providers/` | OpenAI、Gemini 通道按 `thinking_active()` 注入思考参数 |
| `tests/test_brain_budget.py` | 固定输出上限与思考开关解析 |
| `tests/test_brain_decision_modules.py` | `length` 截断关闭思考、预算不变、修复轮降温；假 LLM 记录预算与 `finish_reason` |
| `tests/test_brain_parsing.py` | 结束原因上报与无 `finish_reason` 不上报 |

## §6 约束与风险

- 上限 16384 是常量；服务商拒绝较大的 `max_tokens` 时当前链路退回本地兜底，未实现按 400 自动降档。
- 工具轮最终解析关闭动作兜底，空响应保持为空，由入口补修复轮；修复轮从初始 messages 重跑，工具结果不在其中，可能重复执行有副作用的工具：`bilibili` 有 `claim_action` 幂等兜底，其余依赖工具自身幂等。
