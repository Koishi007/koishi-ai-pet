# 限制与报错：错误码、时限与中断

## 错误码

| code | 触发条件 | 处置方式 |
|---|---|---|
| `bad_args` | 参数名、类型或数值越界 | 按回执列出的参数和范围修改 |
| `op_failed` / `failed` | 动作失败 | 看 `reason` 写明的原因和条件 |
| `script_syntax` / `script_runtime` | 脚本语法或运行异常 | 按出错行号和源码原文修正 |
| `script_low_health` | 血量 12 以下且 8 格内有敌对生物 | 先撤离、回血或清怪再重试 |
| `script_cancelled` / `cancelled` / `timeout` | 脚本被中断或超时 | 先读当前状态，拆小再提交 |
| `not_connected` / `disconnected` | 桥断开 | 等重连后再试 |

## 时限与批量上限

- 脚本默认 120 秒，`timeout` 最大 300 秒；更长的活拆成几段。
- 沙箱 `sleep(毫秒)` 单次最多等 30,000 毫秒。
- 区域上限：`fill` 和 `dig_area` 各 32 格，`place_many` 为 24 格，超限直接报错。

## 未知 op 名

写错 `bot.<名>` 不中断脚本：该步跳过并记录“没有 xxx 这个 op，已跳过”，`await` 返回 `undefined`。

## 中断

用户说话或私聊、掉进岩浆、快溺水、踩到火、角色死亡和断线都会立刻停掉脚本，回执带出原因和已跑步骤。中断后先看新状态再行动。
