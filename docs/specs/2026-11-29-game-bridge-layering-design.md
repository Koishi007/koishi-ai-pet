# 游戏桥分层：运行时对象与游戏子包

控制桥负责把游戏里的身体交给模型操作。协议与调用语义在 `2026-11-28-playtogether-runtime-design.md` §7 定义，本篇只谈桥内部的切分：一个运行时对象、一层游戏无关的任务执行、若干游戏子包。

## 1 目标结构

桥内分三层，边界按「游戏无关 / 游戏专属」划：

| 层 | 位置 | 管什么 | 不管什么 |
|---|---|---|---|
| 协议层 | `src/index.js`、`src/server.js`、`src/throttle.js` | 进程参数、WS 握手、四类消息、事件节流 | 任何游戏语义 |
| 运行时层 | `src/runtime/` | 运行时上下文、op 基类、任务队列、计划执行、回执拼装 | 任何 op 的实现 |
| 游戏子包 | `src/games/<game>/` | 感知、动作、寻路、反射、事件映射、op 声明 | 队列与回执 |

上层只有一条依赖方向：`index.js` → `runtime/` → `games/<game>/`。运行时层不 import 任何游戏子包，游戏子包之间不互相 import。

## 2 改造前的问题

`src/games/minecraft.js` 单个文件承担了协议之后的一切，靠模块级可变状态串联：

| 状态 | 写入方 | 读取方 |
|---|---|---|
| `bot` | `connect` / `detachBot` | 几乎所有函数 |
| `state` | 事件处理器、`state` op | 感知、反射、节奏 |
| `emitEvent` | `connect` | 所有事件点 |
| `currentTask` / `taskQueue` | 队列函数 | `task` / `state` op、反射层 |
| `callOptions` | `call` 入口 | `enqueueTask` |

三个后果：

- 任何一块都无法单独测试。任务队列不能塞假 bot，感知层不能喂假快照，反射层不能注入假时钟。现有 Python 测试只能验证未连接路径与 op 清单。
- 游戏无关的能力被埋进游戏实现。队列串行、计划内联执行、失败即停、回执拼装与具体游戏没有关系，接第二款游戏要整段复制。
- 通用与专属混在一个文件里。原子动作、寻路、反射、事件映射、感知字段、合成树推演各自独立，改动互不相关的部分也要在同一文件里找位置。

## 3 运行时对象

`RuntimeContext` 是桥内唯一的共享状态，`connect` 时创建，`disconnect` 时丢弃。字段只有五项：

| 字段 | 类型 | 谁写 | 谁读 |
|---|---|---|---|
| `bot` | mineflayer 实例或 `null` | 连接模块 | 游戏子包 |
| `settings` | 该游戏配置对象 | 连接模块 | 游戏子包 |
| `state` | 感知缓存对象 | 感知模块 | 感知与节奏 |
| `emit(name, payload)` | 函数 | 协议层注入 | 所有事件点 |
| `tasks` | 任务执行器 | 运行时层 | 游戏子包入队 |

约束：

- 游戏子包只经 `ctx` 访问 `bot`、`emit`、`tasks`，不再有模块级 `bot`。
- 连接重试计数、反射冷却表、鼠标插件句柄、说话人记录都属于各自模块的私有状态，不进 `ctx`。
- `ctx` 只在主线程读写，与 `session.py` 的单线程约束一致；WS 回调经连接模块派发。

## 4 任务与计划

任务执行器是运行时层的核心，游戏无关，接口如下：

| 方法 | 职责 |
|---|---|
| `enqueue(op, args, run)` | 入队并立即返回受理；队列串行推进 |
| `enqueuePlan(steps)` / `checkPlan(steps)` | 计划的受理与校验；步数上限在运行时层，op 名单由游戏注入 |
| `settleCurrent(note)` | 主动结束当前任务并发完成回执，用于「停止跟随」这类 |
| `abort(reason)` | 停下当前与排队任务，为被打断的那条发回执 |
| `reset()` | 断线、死亡时静默清空，不发回执 |
| `snapshot()` / `latest()` / `current` | 只读快照，供 `task` / `state` op |

计划步骤的执行入口由构造参数 `dispatch(op, args, options)` 注入，`options.inline` 为真时当场执行，不进队列、不发回执。

回执格式、失败即停、打断语义沿用 `2026-11-28-playtogether-runtime-design.md` §7.3 与 §7.4：一条 `task_done`，`headline` 逐行列出每步结果，被打断时写明停在第几步。

## 5 游戏子包契约

一个游戏实现导出五项：

| 导出 | 签名 | 说明 |
|---|---|---|
| `name` | 字符串 | 游戏 id，与 Python 侧子包同名 |
| `catalog()` | 返回全量 op 清单数组 | 供 `ready` 上报；服务端按它校验入站 `call` 的 op 名 |
| `connect(settings, emit, onReady, onFailed)` | 建立连接 | 内部创建 `ctx`，挂载各模块 |
| `disconnect()` | 断开 | 释放任务与连接 |
| `call(op, args, options)` | 分发一次调用 | 查 op 表执行，同步返回或入队；`options.toolCallId` 透传给 `Op` |

op 声明的字段固定为 `name` / `async` / `timeout` / `args` / `desc` 五项，与 Python 侧 `op_args_schema()` 的输入一致。

分发约定：

- op 表条目是 `{op: 类, async, timeout, args, desc, needsBot}`，`call` 只查表实例化，不写成 if 链。
- 同步 op 直接执行返回 `{ok, data}`；异步 op 返回受理结果并把实例交给 `ctx.tasks.enqueue`。
- 任务回执 `task_done` 带 `tool_call_id`，取自该实例的 `toolCallId`；没有则空串。
- 失败有两种表达：抛异常，或返回 `{ok: false, code, reason}`。计划执行器两者都认，都按失败停止。

## 6 目录结构

| 路径 | 职责 |
|---|---|
| `src/index.js` | 进程参数、配置读入、拉起实现 |
| `src/server.js` | WS 握手、四类消息、事件节流调用 |
| `src/throttle.js` | 按档位合并事件 |
| `src/runtime/context.js` | `RuntimeContext` 的创建与释放 |
| `src/runtime/op.js` | op 基类：状态机、超时、取消与结果 |
| `src/runtime/tasks.js` | 队列、计划执行、回执拼装 |
| `src/games/minecraft/index.js` | 组装与连接生命周期：创建 ctx、mineflayer 连接、插件、重连、导出五项 |
| `src/games/minecraft/ops.js` | op 注册表：名称、参数、超时与用途 |
| `src/games/minecraft/ops/` | 每类 op 一个继承 `Op` 的类，按用途切分 |
| `src/games/minecraft/primitives.js` | 动作公共件：放置、等位、作物判定、合成台准备与节奏常量 |
| `src/games/minecraft/commands.js` | 服务器指令：白名单、选择器禁令、回执判定与 OP 自检 |
| `src/games/minecraft/navigation.js` | 寻路公共件：位置、卡住判定、寻路等待与视线避让 |
| `src/games/minecraft/perception.js` | 状态快照的各个字段 |
| `src/games/minecraft/reactions.js` | 反射弧：踩火、落石、低血进食、怪贴脸迎战；不反击打自己的对象，脚本占用身体时整层静默 |
| `src/games/minecraft/events.js` | bot 事件到输入类型的映射 |
| `src/games/minecraft/recipes.js` | 合成树推演 |
| `src/games/minecraft/util.js` | 坐标取整、等事件、按名字找物品与实体、可食物判定 |

## 7 迁移顺序

| 阶段 | 产出 | 验证 |
|---|---|---|
| 1 | `runtime/tasks.js` 与 `node --test` 用例，用假 ctx 跑队列 | `npm test` 全绿，现有行为不变 |
| 2 | `RuntimeContext` 落地，模块级 `bot` / `state` / `emitEvent` 改为 `ctx` | `node --check`、`npm test`、实机一局 |
| 3 | 逐块搬 `actions` / `navigation` / `perception` / `reactions` / `events` / `recipes`，`ops.js` 换成表 | 每搬一块跑 `node --check` 与 `npm test` |
| 4 | `tasks.js` 从 minecraft 子包移入 `runtime/` | `npm test` |

阶段 2 与阶段 3 之间安排一次实机验证：搬动只改引用，不改逻辑，实机跑一局确认动作与事件时序没变。

## 8 测试

| 层 | 测试 | 内容 |
|---|---|---|
| 运行时层 | `node --test` | 队列串行、计划失败即停、打断回执带已完成步骤、回执文本拼装、op 表完整性 |
| 游戏子包 | `node --test` | script 沙箱的循环、超时与取消、op 参数声明、未连接时的错误码 |
| 跨语言 | `tests/test_playtogether_minecraft_bridge.py` | op 清单、未连接路径、真实进程的握手 |

桥的单元测试用假 `ctx`：`bot` 为 `null` 或最小替身，`emit` 收集事件，`tasks` 为真实队列。这样计划执行与回执拼装可以脱离 mineflayer 验证。

## 9 不做的事

| 不做 | 理由 |
|---|---|
| 桥内加行为树或状态机 | 决策在模型手里，桥只负责执行与反射；加一层行为树会把决策从模型手里拿走 |
| 引入 MCP 协议 | 协议只有 `call` / `reply` / `event` 三类消息，工具注册由 `<game>/tools.py` 按会话登记，参数校验由 `ops()` 完成，等价能力已有 |
| 改 WS 协议或 op 清单 | 分层只动桥内结构，Python 侧工具注册、事件类型、调用语义都不变 |
| 把节流搬进运行时层 | 节流按事件类型分档，属于协议出口，留在 `server.js` |

## 10 风险与取舍

| 风险 | 处理 |
|---|---|
| 桥没有可跑的单元测试，搬迁靠实机 | 阶段 1 先补测试缝，之后每阶段都能跑 |
| 一次搬太多块，出问题难定位 | 每阶段只搬一类模块，单独验证 |
| `ctx` 变成新的全局 | `ctx` 由 `connect` 创建并注入，不导出单例；子包拿参数不拿模块变量 |
| 分层后调用链变长 | 只增加一层转发，op 表取代 if 链，定位成本持平 |
