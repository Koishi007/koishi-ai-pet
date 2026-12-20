# 0010 输出上限收归代码

- 状态：已采纳
- 相关代码：`pet/brain/budget.py`、`pet/brain/behavior.py`（`_thinking_for_repair`、`_note_budget_truncation`）、`pet/brain/parsing.py`（`note_finish_reason`）
- 相关文档：[specs/2026-10-16-output-budget-design.md](../specs/2026-10-16-output-budget-design.md)

## 决定

- 输出上限由 `pet/brain/budget.py` 固定为 16384，所有请求共用，不提供配置项。
- 思考状态判定与请求参数注入同源（`thinking_active`），只决定请求侧的思考参数，不参与预算计算。
- 空响应修复只在上一轮 `finish_reason=length` 时关闭思考，其余失败保持调用方与用户设定。
- `finish_reason` 由解析器经 sink 回传编排方，日志把「预算耗尽」与「格式类失败」分开。
- 工具循环压力线只统计单次请求的输入，不含输出预留。

## 后果

- 用户无法调整输出上限；旧 `settings.json` 中的输出上限残留键被 `Config._load_user_settings` 过滤，不生效。
- 思考与正文共用同一份额度；端点不遵守关闭思考或思考变长时，超长以 `finish_reason=length` 结束并触发修复。
- 上限是常量，服务商拒绝较大的 `max_tokens` 时退回本地兜底；未实现按 400 自动降档。
