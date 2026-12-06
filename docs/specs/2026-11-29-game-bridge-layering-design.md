# 游戏桥分层：协议、运行时与游戏子包

控制桥负责把游戏里的身体交给模型操作。协议与调用语义在 [一起玩运行时设计](2026-11-28-playtogether-runtime-design.md) §7 定义，本篇只谈桥内部的切分。

## 1 三层

| 层 | 位置 | 管什么 | 不管什么 |
|---|---|---|---|
| 协议层 | `src/index.js`、`src/server.js`、`src/protocol.js`、`src/throttle.js` | 进程参数、WS 连接、四类消息、握手校验、op 路由、事件节流 | 游戏语义 |
| 运行时层 | `src/runtime/context.js`、`src/runtime/op.js` | 运行时上下文、op 生命周期、超时与取消、回执拼装 | 任何 op 的实现 |
| 游戏子包 | `src/games/<game>/` | 感知、动作、寻路、反射、事件映射、op 声明 | 连接与节流 |

依赖方向单向：`index.js` 拉起 `server.js`，`server.js` 经 `registry.js` 取游戏实现，游戏子包只依赖 `runtime/`。运行时层不 import 任何游戏子包，游戏子包之间不互相 import。

## 2 RuntimeContext

`RuntimeContext` 是桥内唯一的共享状态，第一次连接前创建，之后一直复用；`disconnect()` 只清字段，不换实例。

| 字段 | 类型 | 写入方 | 读取方 |
|---|---|---|---|
| `emit(name, payload)` | 函数 | 协议层注入 | 所有事件点 |
| `settings` | 该游戏配置对象 | `connect` 模块 | 游戏子包 |
| `bot` | mineflayer 实例或 `null` | 连接模块 | 游戏子包 |
| `state` | 感知缓存对象 | 感知模块 | 感知与节奏 |
| `script` | 正在运行的脚本句柄或 `null` | 脚本模块 | `running.js` 与反射层 |
| `replies` | 最近 20 条服务器消息 | 事件模块 | `command` 与 `wait` |
| `commandAccess` | `{allowed, reason}` | `spawn` 后的权限自检 | `command` |

约束：

| 约束 | 理由 |
|---|---|
| 游戏子包只经 `ctx` 访问 `bot`、`emit`、`state`，没有模块级 `bot` | 连接生命周期与实例绑定 |
| 重连计数、反射冷却表、鼠标插件句柄、说话人记录留在各自模块 | 它们是模块私有状态，不属于跨模块共享 |
| `ctx` 只在 Node 主线程读写 | 与单连接、单事件循环的约束一致 |
| `attach(bot, state)` 与 `detach()` 成对调用 | 断线时清掉 bot、state、script、replies 与权限自检结果 |

## 3 Op 生命周期

每个 op 是一个继承 `Op` 的类，基类负责状态机、超时、取消与回执，子类只写 `execute()`。

| 状态 | 含义 |
|---|---|
| `queued` | 构造后的初始值；桥内没有入队路径，`run()` 第一行就转 `running` |
| `running` | `execute()` 执行中 |
| `done` | 无错误码结束 |
| `failed` | 抛异常或返回 `{ok:false, code}` |
| `cancelled` | 外部取消或超时 |

`run()` 的流程：

| 步骤 | 行为 |
|---|---|
| 1 | 状态不是 `queued` 直接返回自身 |
| 2 | 置 `running`，记 `startedAt` |
| 3 | `timeoutMs` 非 0 时装定时器，到点写“超过 N 秒/毫秒”并调 `cancel('超时')` |
| 4 | `Promise.race([execute(), guard])`，结果交 `_settle()` |
| 5 | 异常按 `cancelled` 或 `failed` 收口，没有 headline 时用错误消息顶 |
| 6 | 清定时器，记 `finishedAt`，resolve `done` |

取消与超时的关系：`cancel(reason)` 置原因、`abort()` 并让 `run()` 立即收口；`queued` 状态直接转 `cancelled`。超时先写错误再调 `cancel('超时')`，所以回执的 `reason` 是“已取消：超时”。

回执形状由 `toResult()` 统一：

| 结果 | 形状 |
|---|---|
| 成功 | `{ok: true, data, body}`；`headline` 与 `body` 在 `data` 内，notes 并入 `body` |
| 失败 | `{ok: false, code, reason}`；`reason` 是错误行加过程说明 |

子类可写的成员：

| 成员 | 作用 |
|---|---|
| `headline` | 一句话结论，进 `data.headline`；失败时作兜底 |
| `body` | 多行正文，与 notes 合并 |
| `data` | 结构化字段，原样进回执 |
| `note(text)` | 过程说明，成功与失败都带上 |
| `remainingMs()` / `within(ms)` | 本步剩余预算，供子步骤截断 |
| `describe()` | 一行进度：`name(args) status：text 1.2s` |

## 4 游戏子包契约

一个游戏实现导出五项：

| 导出 | 签名 | 说明 |
|---|---|---|
| `name` | 字符串 | 游戏 id，与 Python 侧子包同名 |
| `catalog()` | 返回 op 清单数组 | 供 `ready` 上报；服务端按它校验入站 `call` 的 op 名 |
| `connect(settings, emit, onReady, onFailed)` | 建立连接 | 内部创建 `ctx`，挂载各模块 |
| `disconnect()` | 断开 | 释放连接与脚本状态 |
| `call(op, args, options)` | 分发一次调用 | 查 op 表实例化并执行；`options.toolCallId` 透传给 op |

`catalog()` 的条目字段固定：

| 字段 | 内容 |
|---|---|
| `name` / `args` | op 名与参数表；catalog 会给每个 op 补 `timeoutMs` |
| `returns` / `ret` | 返回结构描述，以及前 5 个顶层字段 |
| `signature` | 一行签名，供提示里的 op 清单使用 |
| `brief` | 一行用途 |
| `scriptable` | 缺省为真；为假时不进脚本沙箱与提示清单 |
| `timeout` | 桥内预算秒数，0 表示不设 |

分发约定：

| 约定 | 实现 |
|---|---|
| op 表取代 if 链 | `OPS` 表条目是 `{op: 类, timeout, args, brief, returns, scriptable, needsBot}` |
| 参数校验 | `validateArgs()` 拦未知键、类型不符、数值越界、枚举越界与 `wait` 条件编译失败 |
| 未登记 op | 返回 `unknown_op`，不抛异常 |
| 未连接 | `needsBot` 为真的 op 先查 `ctx.bot`，缺失返回 `not_connected` |
| 执行 | `await instance.run()`，然后 `toResult()`；失败原因经 `explainError()` 换成可读提示 |
| 失败表达 | 抛异常或返回 `{ok:false, code, reason}`，调用方两者都认 |

运行时层没有任务队列，也没有异步受理：`call` 执行完才回 `reply`。`task_done` 只有测试桩 `games/stub.js` 的 `goto` 会发，Minecraft 子包不产生该事件；Python 侧也没有对应的输入类型，见运行时设计 §12。

## 5 协议层

`server.js` 只服务一条连接，已有客户端时新连接以 1013 `busy` 关闭。

| 环节 | 行为 |
|---|---|
| 解析 | 不是 JSON、不是对象、缺 `type` 回 `bad_message` |
| 握手 | 校验 `id`、`token` 字段与版本；token 值不符回 `unauthorized` 并关闭；游戏名未登记回 `unknown_op` |
| 握手成功 | 回 `{ok:true, game}`，随后调游戏实现的 `connect(settings, emit, onReady, onFailed)` |
| 就绪 | `onReady` 广播 `ready {game, catalog}`；`onFailed` 广播 `ready_failed {headline}` |
| 调用 | 校验 `call` 字段，按 catalog 查 op 名，未命中回 `unknown_op` |
| 超时 | `Promise.race` 兜底 `max(10 秒, op.timeout + 1 秒)`；到点回 `timeout` 并调一次 `cancel` |
| 回执 | 成功回 `{ok:true, data}`；失败回 `{ok:false, code, reason}` |
| 事件 | `emit` 统一补 `__event` 与 `__delivery`，经节流后广播 |

节流在协议出口，按事件标签分三档：

| 档 | 行为 | 窗口 |
|---|---|---|
| `immediate` | 逐条广播 | 无 |
| `urgent` | 同类合窗，保留 `severity` 更大的一条 | `event_urgent_ms`，默认 1000 毫秒 |
| `normal` | 同类合窗，只留最后一条 | `event_merge_ms`，默认 2000 毫秒 |

合并键取 `__delivery.key`，未给时用事件名；窗口在首次入队时固定。合窗 flush 时去掉 `__event`，保留 `__delivery`。节流只压住合并档，不改变事件本身的产生条件。

## 6 目录结构

| 路径 | 职责 |
|---|---|
| `src/index.js` | 命令行参数、环境变量、游戏加载、端口绑定、就绪行、信号与父进程看门狗 |
| `src/server.js` | 单连接、握手、`call` 路由、`reply` 与 `event` 广播 |
| `src/protocol.js` | 消息校验、错误码、就绪行格式 |
| `src/throttle.js` | 三档事件合并 |
| `src/log.js` | stderr 日志格式 |
| `src/runtime/context.js` | `RuntimeContext` 的创建、`attach`、`detach` 与消息缓存 |
| `src/runtime/op.js` | Op 基类：状态、超时、取消、回执与进度 |
| `src/games/registry.js` | 游戏名到实现的登记表 |
| `src/games/stub.js` | 测试桩：`state`、`goto`、`echo` |
| `src/games/minecraft/index.js` | 连接生命周期、插件注入、重连、导出五项 |
| `src/games/minecraft/ops.js` | 49 个 op 的声明与参数校验 |
| `src/games/minecraft/ops/` | 按用途拆分的 Op 子类 |
| `src/games/minecraft/events.js` | bot 事件映射、分档表与去重键 |
| `src/games/minecraft/perception.js` | 状态缓存、危险段、农事段、广域画像 |
| `src/games/minecraft/snapshot.js` | 八块环境快照 |
| `src/games/minecraft/reactions.js` | 本地反射弧 |
| `src/games/minecraft/primitives.js` | 放置、采集、拾取、作物判定、手势常量 |
| `src/games/minecraft/navigation.js` | 卡住判定、停滞开门、视线避让、分段探索、水中脱困、走不到的诊断 |
| `src/games/minecraft/running.js` | 脚本与身体的停止入口 |
| `src/games/minecraft/script.js` | 脚本子进程的启动、IPC 与取消 |
| `src/games/minecraft/script_sandbox.js` | 脚本沙箱注入 |
| `src/games/minecraft/wait.js` | `wait` 条件编译与轻量快照 |
| `src/games/minecraft/commands.js` | 服务器指令白名单与权限自检 |
| `src/games/minecraft/recipes.js` | 合成树推演 |
| `src/games/minecraft/login.js` | 正版登录子进程 |
| `src/games/minecraft/util.js` | 坐标、名字、错误消息、寻路等待 |

## 7 状态边界

| 状态 | 归属 | 生命周期 |
|---|---|---|
| `bot` / `state` / `script` | `ctx` | 连接期间，断线清空 |
| 服务器消息与权限自检 | `ctx` | 连接期间；`replies` 只留 20 条 |
| 重连次数与定时器 | `games/minecraft/index.js` | 进程期间；`onSpawn` 归零 |
| 反射冷却、脱困参数 | `reactions.js` | 进程期间 |
| 鼠标插件句柄 | `index.js` 的注入插件表 | 连接期间 |
| 脚本子进程 | `script.js` | 一次 `script` op 期间 |

事件出口只有一条：游戏子包调 `ctx.emit(name, payload)`，`index.js` 的包装补上 `__event` 与 `__delivery`，`server.js` 交给节流并广播。游戏子包不直接碰 socket。

脚本是唯一长时间占用身体的动作，停止入口集中在 `running.js`：

| 函数 | 行为 |
|---|---|
| `runningScript(ctx)` | 读 `ctx.script.active` |
| `settleBody(ctx)` | 停寻路目标，清控制键 |
| `abortScript(ctx)` | 取消正在跑的脚本子进程 |
| `abortRunning(ctx)` | 前两步的组合 |

## 8 测试

| 层 | 测试 | 覆盖 |
|---|---|---|
| 协议 | `node --test` | 消息校验、错误码、节流窗口与合并规则 |
| 运行时 | `node --test` | op 状态机、超时、取消、回执形状 |
| 游戏子包 | `node --test` | 体素快照、脚本沙箱、op 参数校验、农业与采集分支 |
| 跨语言 | `tests/test_playtogether_bridge.py` | 握手三种失败、`call` 往返、`event` 到达回调、节流常量 |

桥的单元测试用假 `ctx`：`bot` 为最小替身或 `null`，`emit` 收集事件，`state` 用固定快照。这样 op 执行与感知逻辑可以脱离 mineflayer 验证。

## 9 不做的事

| 不做 | 理由 |
|---|---|
| 桥内加行为树或状态机 | 决策在模型手里，桥只负责执行与反射 |
| 引入 MCP | 四类消息加 op 表已经覆盖调用与推送，工具注册由 Python 侧按会话完成 |
| 把节流搬进运行时层 | 节流按事件类型分档，属于协议出口 |
| 在运行时层做异步任务队列 | 当前所有 op 都是执行完回包；需要长时动作时由 op 自身预算与 `cancel` 承担 |

## 10 限制

| 项 | 现状 |
|---|---|
| 没有异步受理 | `call` 一直等到 op 结束才回 `reply`；服务端兜底 `max(10 秒, op.timeout + 1 秒)`，超时后回 `timeout` 并清身体 |
| `follow` 无自身时限 | 声明 `timeout: 0`，只能靠服务端 10 秒兜底结束 |
| 单连接 | 第二个客户端以 1013 `busy` 关闭 |
| 测试桩与真实游戏不一致 | `stub.js` 的 `goto` 会模拟异步并发 `task_done`，Minecraft 子包没有这条路径 |
| 脚本是唯一可取消的长动作 | 其他 op 在服务端超时后调 `cancel`，但 `CancelOp` 只停脚本与寻路，不取消正在执行的普通 op 实例 |
| 快照体积 | 体素快照的 base64 约 1.6 MB，客户端帧上限设为 4 MiB |
