# 一起玩运行时设计

> 新起一个长活运行时，供桌宠持续参与游戏等实时场景：单队列收全部输入、单推进点驱动、动作异步留在游戏侧、输出规范独立一套、现有按批决策的管线在会话期间整体让位。游戏经本地 WS 控制桥接入，一款游戏一个子包。

## §0 背景

### 0.1 实时交互的前提

一次实时交互与一次"想点什么"的差别不在频率，在结构。

| 前提 | 含义 | 推论 |
|---|---|---|
| 持续在场 | 会话跨越任意多次模型调用，不随单次响应结束 | 会话对象不能挂在一次请求的生命周期上 |
| 事件驱动 | 决策由发生的事触发，不由时钟触发 | 需要输入队列，而不是定时唤醒 |
| 动作异步 | 一个动作的时长可能远超一次模型调用 | 下发与完成分离，完成以事件回流 |
| 可抢占 | 新输入在安全边界插入 | 边界由调用形态决定，不由时间决定 |
| 成本受控 | 不能每条事件都调一次模型 | 通道分流：主人的话恒急、旁听不唤醒、同类型急件设重入窗口 |
| 可接管 | 用户随时能打断、能停止 | 切断是一个入口，不是四处分支 |

### 0.2 现有机制为何不为它设计

以下机制都按"一次有界决策"设计，会话期内会持续与实时交互冲突。列出是为了确定让位范围，不是需要迁就的约束。

| 机制 | 现状 | 实时场景下的表现 | 位置 |
|---|---|---|---|
| 决策节奏 | 三个固定间隔 tick（1000 / 300000 / 600000ms），自主决策挂在 `mid` | 节奏是时钟不是事件；事件积压到下一个整点 | `pet/agent/scheduled_tasks.py:48`、`pet/config.py:70-72` |
| 空闲暂停 | 系统级无输入超过 900000ms 停掉全部 tick | 用户离开时正是长会话的典型场景，会被整体停摆 | `pet/agent/scheduler.py:199-214` |
| 决策生命周期 | `_async_brain` 派发一个线程，结果回来落回 `IDLE` | 一次调用即一次生命周期，状态无法跨调用存活 | `pet/agent/pet_agent.py:727-753`、`843-847` |
| 大脑归属 | 单一 `Behavior` + `RLock`，抢不到锁的调用降级本地决策 | 独占式，无法表达"会话持有大脑" | `pet/brain/behavior.py:265-267` |
| 提示词形态 | `mode` × `task` 双维白名单，每种用途一套 prompt | 输入来源被写进模式，四种来源四套 prompt，无法合并成一条对话 | `pet/brain/prompts.py:218-225`、`455-460`、`502-511` |
| 工具可见性 | 非 `default` 组每轮结束复位为 `{"default"}` | 可见性是"每轮"的而不是"会话"的，每轮都要重新发现工具 | `pet/brain/behavior.py:219-221`、`pet/agent/pet_agent.py:903` |
| 工具超时 | 守护线程按方法 `timeout` 等待，默认 30s | 假设工具是短同步调用，长动作只能靠加大超时硬扛 | `pet/tools/executor.py:170-189` |
| 输出形态 | 一次输出 = 一段台词 + 一串动作，随即执行完毕 | 没有"意图"概念，动作与决策同生命周期 | `pet/brain/parsing.py:519` |
| 状态集合 | `IDLE` / `AUTONOMOUS` / `INTERACTING` 三态 | 表达的是"大脑在做哪类短决策"，没有"长期在做一件事"的位置 | `pet/agent/state.py:11-14` |
| 看门狗 | 无进展超过 300s 判挂死 | 长动作期间会被误判 | `pet/config.py:80` |
| 串行判定 | 硬编码前缀 `("game__", "pixel_art__")` | 接一款新游戏要改框架代码 | `pet/brain/tool_loop.py:283-288` |

### 0.3 参照

`Dwinovo/minecraft-numen` 的循环内核（`docs/agent-loop.md`）是本设计在结构上的主要参照：`Run` + `Hold` 两个状态、唯一推进点 `pump`、`Delivery` 投递档、队列熟度。它证明了在 Minecraft 这类场景下，事件队列加单推进点足以承载长期在线，且不需要轮数上限。

差别在运行位置：它的内核在游戏进程内，不涉及跨进程控制。本项目的大脑在独立 Python 进程，动作要经控制桥下发到游戏，因此多一层传输与异步任务账。

## §1 目标

- 新增 `pet/playtogether/` 运行时，与会话同生命周期，不随单次模型调用结束。
- 全部输入（用户对话、游戏事件、桥推送、定时到点）进同一个队列，共用一条会话。
- 唯一推进点 `pump()` 决定下一步，不递归，不在停摆时产生日志。
- 投递档自己声明"是否唤醒"与"随哪次调用带上"，队列与循环只读声明，不按档名判断。
- 急件判定与取件看同一段队列，结构上不产生空轮。
- 游戏动作异步：下发即返回，完成经事件回流，不占用工具超时窗口。
- 会话期间现有按批决策的管线整体让位，不改造成它的一个模式。
- 新增本地 WS 控制桥，游戏端经它提供状态快照与动作；接一款新游戏写一个子包加一个 JS 文件。
- 游戏有自己的设置与操作面板，连接参数与运行参数都在面板里配置。

## §2 非目标

- 不改造 `Scheduler`、`Behavior`、`PetState` 使其支持实时：会话期间它们不参与，不为其增加实时语义。
- 不给 `PetState` 增加表示长活的枚举值，会话存活与否由 `get_playtogether_session().has_active_session()` 回答，与既有 `GAME.has_active_session()` 同形。
- 不使用 MCP：控制桥是自定的四类消息协议。
- 不做游戏画面理解：观察来自桥的结构化状态，不截游戏窗口。
- 不做多会话并行：同一时刻只有一个 `PlaytogetherSession`，一个桥实例服务一个游戏端。
- 不做多 bot 编队与多人协作。
- 不做通用 Node 守护：桥由 Python 按需拉起，会话结束即关闭。
- 不把实时运行时用于桌面自主行为：会话结束后由既有 `Scheduler` 恢复。
- 不做暂停与恢复：会话只有运行与结束两种状态。

## §3 核心决策

### 3.1 独立运行时而非现有管线的新模式

把实时交互做成 `Behavior` 的一个 `task` 会继承 §0.2 的全部结构：会话随调用结束、工具组每轮复位、输入来源被拆成互斥模式、长动作只能靠加大超时。改造这些等于重写 `Behavior`，且会同时改变桌面场景的既有行为。

因此新运行时独占 `pet/playtogether/`，直接使用网关与工具层，不经过 `Behavior`。会话期间它持有大脑，结束即释放。

| 方案 | 取舍 |
|---|---|
| 给 `Behavior` 加 `task="playtogether"` | 复用上下文与工具循环；但会话生命周期、分组常驻、长动作三处都要改既有代码，桌面行为受影响 |
| 新运行时，复用网关与工具层 | 边界清晰、桌面行为零影响；代价是重复一小段"请求到解析到应用输出"的代码 |
| 新运行时且重写工具层 | 彻底；但工具注册、执行、输出投影三层都可直接用，重写无收益 |

选第二种。重复的那一小段通过从 `_on_brain_result` 提取一个公开方法消除，见 §11.4。

### 3.2 单队列、单会话

用户对话、游戏事件、桥推送、定时到点全部进同一个队列，共用一条会话历史。玩家的每句话与世界的每件事在同一条时间线上，模型读到的顺序是"先清发生了什么，再看主人要什么"。

这是实时交互的必要条件：边玩边聊要求两者在同一个上下文里。若对话与游戏事件各走一条线，模型在回答玩家时看不到刚才挖到了什么。

队列只当台账：不认识会话、不认识阶段、不认识停摆，只回答"现在熟没熟"，并提供取件口。能不能取（会话是否还在、是否已停止）是持有者的判断，不写进队列。

### 3.3 上下文窗口按会话隔离

真正的上下文不是内存对象，是从事件日志投影出来的消息序列。`EventStore` 已按 `session_id` 隔离事件，`new_session()` 切换会话时旧事件保留但不再参与投影。游戏会话因此天然拥有独立窗口，不需要新造上下文池。

| 要求 | 机制 |
|---|---|
| 游戏会话有独立窗口 | `new_session()` 建立新 `session_id`，投影只读这一个 |
| 窗口容量不受桌面限制 | 游戏会话用独立的 `max_entries` 与 token 预算，见 §9.6 |
| 模式切换让模型知道 | 写在系统提示里，不写进事件流，见 §9.3 |
| 游戏期间正常记录 | 全部 `append()` 带游戏会话的 `session_id` |
| 结束时摘要回桌面 | 摘要显式写到进入游戏前的 `session_id`，见 §9.5 |

模式切换不放事件的理由：它是静态事实，从会话开始到结束都不变，写在系统提示里逐轮可见且不占窗口配额。写成一条事件则要额外机制保证它不被裁剪，而它本来就没有随时间失效的性质。

### 3.4 投递档自己声明，不按档名判断

每条输入按类型查表，表里三列决定它的全部行为：

| 档 | wakes | joins | escalates | 语义 |
|---|---|---|---|---|
| `STEER` | 是 | `ANY_CALL` | 否 | 主人的话、需要当场应对的世界事件 |
| `FOLLOW_UP` | 是 | `OWN_CALL` | 否 | 自己接着做的事，不挤进别处已引起的调用 |
| `CONTROL` | 否 | `NONE` | 否 | 不是给模型的文本，循环闲时自己执行；排它后面的等它执行完 |
| `AMBIENT` | 否 | `ANY_CALL` | 否 | 该知道但不值得叫醒，随下一次调用捎带，因此不额外花钱 |
| `NOTICE` | 否 | `ANY_CALL` | 是（标急件的单条按 `STEER` 办） | 常态捎带，险情由发送方升格 |

`wakes` 决定它能否成为急件、是否可能在回合末尾再引发一次调用；`joins` 决定它随哪次调用交出去；`escalates` 决定发送方标的那句急件算不算数。三者在构造时自检：会唤醒的档必须能被取出，只随自己那次走的档必须能唤醒，可升格的档必须是不唤醒的捎带档，违背任一条立即抛错。

新增一档只改 `Delivery` 枚举一处；队列与循环中不出现档名比较。新增一种输入类型则要同时改类型表与 `Delivery` 枚举，这是两处。

### 3.5 急件与取件看同一段队列

队列按第一条控制条目划一道墙：墙之前是本次调用能取到的全部，墙与墙之后等控制执行完。`urgentPending`（该不该开一轮）、`wantsAnswer`（本来要停时还调不调）、`takeForCall`（这次带走什么）三处都从墙之前那一段、同一份声明计算。

于是"有急件"与"取得到"是同一个判断的两个投影，空轮在结构上不存在。

开轮只有一个条件：**墙之前有急件**。急件由类型表的恒急声明与发送方标记合并而来，非急的唤醒条目不开轮，只随下一次取件捎带。

除急件外还要过两道闸，都记在会话侧，不进队列：

| 闸 | 作用 |
|---|---|
| 两次调用最小间隔 `min_turn_gap_ms` | 防连续急件把模型打成串行排队 |
| 同类型急件重入窗口 `urgent_gap_ms` | 窗口内的同类急件不开新轮，留到下一轮一起交给模型 |

重入窗口由游戏适配器按类型给：Minecraft 给 `hurt` 5 秒、`targeted` 10 秒，其余类型不设。窗口只影响"叫不叫醒"，条目照常入队，时间线不丢。

### 3.6 线程模型与单推进点

`pump` 只在一条线程上执行，即 Qt 主线程。这是硬约束：`_pumping`、`_again`、`Run`、`Hold` 都是无锁字段，跨线程访问就是数据竞争。

`PlaytogetherSession` 自身不含 Qt（见 §4.1），线程约束由宿主 `PlaytogetherSessionHost` 保证：

| 来源 | 原生线程 | 到主线程的方式 |
|---|---|---|
| 桥 WS 的 `event` 推送 | WS 客户端的读线程 | `PlaytogetherBridgeClient` 回调里调注入的 `dispatch(lambda: ...)` |
| 用户输入（聊天窗、面板） | Qt 主线程 | 直接调 `push()` 与 `pump()` |
| 定时器到点 | Qt 主线程 | `PlaytogetherSessionHost` 的 `QTimer` 直接调 `pump()` |
| 模型与工具回调 | 脑线程 / 守护线程 | 同样经 `dispatch` 回到主线程，槽内核对 `run.id` |

宿主注入给 `PlaytogetherSession` 的 `dispatch(callable)` 在主线程排队执行，实现是 `QTimer.singleShot(0, callable)`。`EventQueue` 因此只在主线程被读写，与 `GameBase._sessions` 的约束一致。

**run 是单步异步状态机，不是后台线程里的循环。** 这条决定了一个实现细节：每轮只把单次模型调用或单批工具调用派发到后台，完成后经 `dispatch` 回主线程，再由主线程取件、落库、开下一步。不能把 `turn → tools → turn` 整段塞进一个 `QThread` 函数，那样工具批结束后注入新输入时会跨线程读无锁队列。

推进点仍然只有一个：

```python
def pump(self):
    if self._pumping:
        self._again = True          # 圈内再来的推进请求只记一笔
        return
    self._pumping = True
    try:
        while True:
            self._again = False
            if not (self._step() or self._again):
                break
    finally:
        self._pumping = False

def _step(self) -> bool:
    if self._run is not None:
        return False                     # run 的边界自己取队列
    if self.hold:
        return False                     # 挂起是一句话，见 §5.3
    if self._inbox.urgent_pending():
        if not self._turn_gap_elapsed():
            return False                 # 间隔未到，见下
        self._start_run()
        return True
    controls = self._inbox.next_controls()
    if controls and self._run_controls(controls):
        return True
    return False
```

调用间隔的闭环：`min_turn_gap_ms` 未满足时 `_step` 返回 `False`，不做任何事。间隔到期必须有人重新唤醒 `pump`，否则会话就此停住。做法是 `_start_run` 时记录 `_last_turn_at`，并在 `end()` 里若距上次不足间隔，由宿主排一个定时器在剩余时间到点时调 `pump()`。这条定时器只在需要时存在，触发后即销毁。

三条性质：

- 不递归。同步发生的事（端口当场回话、订阅者推了新输入）只记"再看一眼"，由同一圈接着走，调用栈不随步数变深。
- 只在真正开 run 或执行控制条目时写日志；停摆期间每 tick 调用不产生输出。
- 幂等可重入。`urgent_pending` 只读状态，反复问答案一致，所以"错过的推进"不存在，不需要记住"我刚才想推进"这类会出错的状态。

线程归属的验收方式：`pet/playtogether/` 的内核模块测试不导入 Qt，用假的 `dispatch` 同步执行；`qt_host.py` 的测试断言 `pump` 在主线程被调用。

### 3.7 动作异步，完成以事件回流

游戏动作在桥侧执行，`call` 受理后立即返回，完成时推 `task_done` 事件，事件带同一次调用的 `tool_call_id`。

- 下发不受动作时长影响，`ToolExecutor` 的 30s 超时不再与游戏动作冲突。
- 等待期间不占模型轮次，也不阻塞推进。
- 动作在跑时循环看 `task_done` 事件，无需轮询。

动作队列在桥侧单任务串行：同时下发两个移动目标没有意义，后者会覆盖前者。与真实玩家的一次操作一致；模型读 `task` 查进度，知道何时可下发下一个。

### 3.8 抢占只在调用边界

新输入到达时，若正处于一次模型调用之后的工具批中，不打断这批调用：等这批结算完，在下一次调模型前注入。理由是不能往 `assistant.tool_calls` 与对应结果之间插入 `user` 消息，这是协议约束而非设计偏好。

切断是唯一的立即中断，作用范围见 §5.4。它不是"真取消"：`llm_gateway` 没有取消接口，在飞的 HTTP 流会继续跑到结束并照常计费。切断做的是作废调用令牌、丢弃迟到的回调。因此切断的实际语义是：

| 切断后 | 行为 |
|---|---|
| 在飞模型调用 | 请求照跑照计费，回调到达时因令牌失效被丢弃 |
| 在飞工具批 | 未结算的调用标记作废，迟到结果丢弃 |
| 迟到的台词 | `TOOL_CTX.speech()` 无条件发 `speak_requested`（`pet/tools/context.py:44-59`），不经过任何会话订阅回调，因此无法在那里拦截。改为游戏会话的台词不经 `TOOL_CTX`，而是由 `PlaytogetherSessionOutput` 解析后直接调宿主注入的 `speak(text)`，宿主内部查"本会话已结束"标记再决定是否发出 |
| 迟到的 `task_done` | 事件入队时携带游戏会话 id，会话已销毁则不入队 |

真取消需要改造 `llm_gateway` 的传输层，单列为可选项，不在本设计范围内。

台词不走流式：流式需要 `speak_stream_start` / `chunk` / `end` 三个信号，而 `pet/app.py:345-356` 的接线硬绑了 `agent.is_current_call(token)`，游戏会话没有这个令牌。游戏会话的台词一次性播出，代价是长台词出现得晚一点，收益是不必改造既有的流式接线。

### 3.9 会话期间现有机制让位

会话期间用户输入会走既有的 `trigger()` 分发，那条路径直通 `Behavior`，必须改道。让位共 10 处判断。其中 `maintenance()` 一条最容易被忽略而后果最重。

| 机制 | 会话期间的处理 | 改动 |
|---|---|---|
| `Scheduler` 的 `mid` 自主决策 | 跳过。`_autonomous` 开头检查 `get_playtogether_session().has_active_session()` | 1 处 |
| `PetAgent.trigger_once` | 跳过。它不经过 `_autonomous`，是启动 5s 后的独立入口，必须在自己的开头判断 | 1 处 |
| `trigger()` 的 `chat` | 改道。投递为 `query` 进会话队列，同时照原样写 `conversation_store` | 1 处 |
| `trigger()` 的 `interact` | 分类。`request_interact` 这类工具提醒转成 `tick` 事件；`grabbed` / `released` / `window_lost` 这类桌面窗口事件在游戏期间忽略 | 1 处 |
| `trigger()` 的 `analyze` | 拒绝。文件分析需要 `attachment_text` / `attachment_image`，队列类型表没有承载附件的字段，游戏期间提示用户稍后再试 | 1 处 |
| `Scheduler` 的空闲暂停 | 不影响会话：`PlaytogetherSession` 用自己的定时器，不注册到 `Scheduler` | 无 |
| `PetState` | 不新增取值。会话期间保持 `IDLE` | 无 |
| 无意识化动作 | 跳过。`_unconsciousness` 开头判断 | 1 处 |
| `_brain_watchdog` | 会话期间不触发。它只在 `AUTONOMOUS` / `INTERACTING` 下工作；另加保险：`is_game_active()` 并入会话判断 | 1 处 |
| `Behavior.maintenance()` | 跳过。它调 `self._events.compact()` 时不传 `session_id`，会取 `current_session`，即正在进行的游戏会话，把游戏事件折叠成快照 | 1 处 |
| `_mood_check` | 跳过 `apply_decay()`。游戏会话不产出 `Mood`，衰减只会单向下滑 | 1 处 |
| `_on_dock_changed` | 静默。贴边事件不投递也不播报 | 1 处 |
| `Behavior` / `ToolExecutor` | 不在会话路径上 | 无 |

合计 10 处判断。

`Behavior.maintenance()` 那一条容易被忽略但后果严重：`compact()` 的 `session_id` 缺省值是 `current_session_id()`（`pet/brain/events.py:222`），游戏期间它指向游戏会话。若放任执行，600 秒后游戏会话的前缀被折叠成快照，正在进行的上下文会突然断层。

用户输入改道后，`PetState` 不进 `INTERACTING`，看门狗的两个前置条件（状态为 `AUTONOMOUS` 或 `INTERACTING`）都不成立，因此看门狗不会误杀会话。`is_game_active()` 的并入是第二道保险，防止将来有人给会话加上状态取值后这里失效。

用户输入只接受 `chat` 一类。`interact` 与 `analyze` 的来源不同性质也不同：`grabbed` / `window_lost` 描述的是桌面窗口状态，喂给游戏会话会让模型把窗口消失当成游戏内事件；文件分析携带附件，队列条目没有这个字段。这两类在游戏期间明确不支持，而不是静默丢弃。

## §4 结构

一起玩自成一包，不挂进 `pet/ui/`（那是桌面界面）、`pet/tools/`（那是工具注册单元）、`pet/game/`（那是回合制）。理由见 §4.1。

```
game-bridge/                    Node 侧，独立 npm 包
├── package.json               ws、mineflayer
└── src/
    ├── index.js               入口：参数、端口绑定、就绪行、退出清理
    ├── server.js              WS 服务端、token 校验、路由、事件广播
    ├── protocol.js            消息格式与校验
    ├── throttle.js            按档位合并事件
    ├── runtime/
    │   ├── context.js         运行时上下文：bot、state、emit、tasks
    │   ├── op.js              op 基类：状态、超时、取消与结果
    │   └── tasks.js           任务队列、计划执行、回执拼装（游戏无关）
    └── games/
        ├── registry.js        游戏名 → 实现
        └── minecraft/         本游戏的全部实现
            ├── index.js       组装与连接生命周期，导出 catalog 与入口
            ├── ops.js         op 注册表：名称、参数、超时与用途
            ├── ops/           每类 op 一个继承 Op 的类，按查询、移动、方块、合成、农业、生存、脚本切分
            ├── primitives.js  动作公共件：放置、等位、作物判定与合成台
            ├── navigation.js  寻路公共件
            ├── perception.js  状态快照
            ├── reactions.js   本地反射弧
            ├── events.js      bot 事件映射与分档表
            ├── recipes.js     合成树推演
            └── util.js        坐标、等事件、名字查找

pet/playtogether/              一起玩，一个包收全部
├── __init__.py                会话单例：get_playtogether_session / init_playtogether_session
├── wiring.py                  装配：接线、工具与命令登记
├── playtogether_catalog.py    游戏登记与私有配置读取
├── launcher.py                会话发起与收场：依赖检查、桥拉起
├── adapter.py                 游戏适配基类
├── input_queue.py             队列：条目、投递档、急件、墙、取件口
├── input_types.py             类型表机制与四个通用类型：query、end、tick、task_done
├── session.py                 PlaytogetherSession：run、hold、推进、结束
├── turn.py                    单轮计算：拼上下文、工具轮次、输出解析
├── session_window.py          会话窗口切换、投影配额、结束摘要写回、启动恢复
├── playtogether_output.py     PlaytogetherSessionOutput 与标签解析
├── playtogether_prompts.py    游戏会话系统提示的分段组装
├── bridge.py                  PlaytogetherBridgeProcess + PlaytogetherBridgeClient(WS)、能力发现
├── bridge_install.py          桥依赖安装的进度通道
├── qt_host.py                 Qt：QTimer、信号桥、线程派发
├── desktop_yield.py           会话期间哪些桌面机制让位
└── minecraft/                 一款游戏一个子包，照工具子包的样子切文件
    ├── __init__.py            register()：工具与命令登记（零 Qt）
    ├── tools.py               会话工具：script 与三个配套，随会话登记与移除（零 Qt）
    ├── core.py                适配器：observe / next_delay / terminal（零 Qt）
    ├── prompt_guide.py        该游戏的提示文本：规则、脚本规范、op 清单与事件分块标题（零 Qt）
    ├── login.py               正版登录子进程
    ├── style.py               面板样式
    └── panel.py               该游戏的设置与操作面板（Qt）
```
| 模块 | 职责 | 顶层 Qt | 接新游戏时 |
|---|---|---|---|
| `input_queue` / `input_types` | 队列、投递档、急件判定 | 否 | 不读 |
| `session` | run、hold、pump、结束 | 否 | 不读 |
| `turn` | 单轮计算与工具轮次 | 否 | 不读 |
| `session_window` | `new_session()` 切换、`Budget` 配额、摘要写回、崩溃恢复 | 否 | 不读 |
| `playtogether_output` / `playtogether_prompts` | 输出规范解析、系统提示分段 | 否 | 不读 |
| `bridge` | 子进程、WS、能力发现 | 否 | 不读 |
| `bridge_install` | 桥依赖安装的进度通道，与具体游戏无关 | 否 | 不读 |
| `wiring` / `catalog` / `launcher` | 接线、游戏登记、会话发起与收场 | 否 | 不读 |
| `adapter` | 游戏适配基类 | 否 | 不读 |
| `qt_host` | 定时器、信号、线程派发 | 是 | 不读 |
| `<game>/__init__.py` | 工具与终端命令登记 | 否 | 新写 |
| `<game>/tools.py` | 会话期间的方法登记与移除 | 否 | 新写 |
| `<game>/core.py` | 观察字段、节奏、收场判定 | 否 | 新写 |
| `<game>/panel.py` | 该游戏的设置与操作面板 | 是 | 新写 |
| `game-bridge/src/games/<game>/` | 该游戏的 op、动作、感知、事件与反射 | 不适用 | 新写 |
| `game-bridge/src/runtime/` | 任务执行与上下文，游戏无关 | 不适用 | 不读 |

接一款游戏写一个 Python 子包（登记、适配器、面板）加一个 `game-bridge/src/games/<game>/` 目录。这是可拓展的实际成本，写在 §8。

`<game>/` 的组织与 `pet/tools/<name>/` 同形：业务文件零 Qt，`panel.py` 带 Qt。这不是巧合，`ARCH005` 的 `_is_tool_panel()` 认的就是「恰四段且末段 `panel.py`」这个形状，两个位置都能用同一条规则。

### 4.1 为什么独立成包

三个现有位置都不能直接承接，各有具体理由。

| 位置 | 为什么不用 |
|---|---|
| `pet/tools/<name>/` | 工具目录的单位是「一次工具调用」，`register(registry)` 注册的是可被模型调用的方法。一起玩是一个持续会话，不是一组工具方法；把会话装进工具目录等于让工具层承担调度 |
| `pet/game/` | 那里是回合制小游戏：`Game.play(state, **params)` 推进一回合、`ended` 结束、会话靠 `wait_event` 阻塞等玩家落子。一起玩是无回合、事件驱动、动作异步，两种形态的会话容器与推进模型都不同 |
| `pet/ui/` | 界面层。会话内核（队列、急件、run/hold）不含 Qt，放进去会让纯逻辑被迫与界面同层 |

自成一包之后，边界一次说清：

| 关注点 | 归属 |
|---|---|
| 队列、急件、run、hold、推进判定 | `session.py` / `input_queue.py`，纯 Python |
| 具体游戏的观察与节奏 | `<game>/core.py`，纯 Python |
| 定时器、信号、线程派发、Qt 对象生命周期 | `qt_host.py` |
| 某款游戏的设置与操作面板 | `<game>/panel.py` |

### 4.2 Qt 边界与架构测试

`ARCH005` 的放行条件是 `pet/ui/`、`pet/app.py` 与「路径恰四段且末段为 `panel.py`」三类（`tests/test_architecture_contracts.py:634-641`、`638-640`）。工具子包正是靠第三条把界面与业务分开：`pet/tools/bilibili/panel.py` 带 Qt，`core.py` 与 `__init__.py` 不带。

`pet/playtogether/` 沿用同一形状：

| 文件 | 顶层 Qt | 与放行规则的关系 |
|---|---|---|
| `qt_host.py` | 是 | 三段，不在放行名单。只被 `pet/app.py` 装配处按需导入 |
| `<game>/panel.py` | 是 | 四段且末段 `panel.py`，**放行** |
| `session.py` / `input_queue.py` / `input_types.py` / `playtogether_output.py` / `session_window.py` / `bridge.py` | 否 | 必须保持零 Qt，也不得导入 `qt_host` |
| `<game>/__init__.py` / `<game>/core.py` | 否 | 同上 |
| `__init__.py` | 否 | 惰性导出，不在顶层导入 `host` 或 `<game>/panel.py` |

`drags_heavy` 是传递判定（`tests/test_architecture_contracts.py` 的 `drags_heavy`）：只要某模块的导入链能走到 Qt 就算重模块。因此 `session.py` 不能 import `host`，两者只通过构造函数注入的 `dispatch` / `schedule` 回调协作；`<game>/core.py` 也不能 import 同子包的 `panel.py`。

`qt_host.py` 是唯一需要靠"按需导入"兜底的 Qt 文件。它的接线集中在 `pet/app.py`（装配入口），与既有单例接线同一处：

```python
from pet.playtogether.qt_host import PlaytogetherSessionHost   # 装配处按需导入
```

`ARCH009` 仍适用于本包：单例用 `get_playtogether_session()` 惰性工厂，不写 `SESSION = PlaytogetherSession()`（`tests/test_architecture_contracts.py:846-867`）。

`pet/playtogether/session.py` 的 `PlaytogetherSession` 不继承 `QObject`。它对外暴露同步的 `pump()`，异步的模型与工具回调通过注入的 `dispatch(callable)` 回到主线程，宿主的实现是 `QTimer.singleShot(0, callable)`。

这与 `pet/terminal/` 与 `pet/cli/` 的做法一致：纯逻辑模块不带 Qt，调度与界面在上层。

## §5 会话与阶段

### 5.1 会话

`PlaytogetherSession` 是长活对象，由 `pet/playtogether/__init__.py` 的 `get_playtogether_session()` 惰性工厂持有，与既有 `GAME` 同形。它的存活就是"实时交互正在进行"，对外只暴露 `has_active_session()`。

构造时记录桌面会话 id 并切换到新的 `session_id`，销毁时写回摘要并切回，见 §9.5。会话内的历史由事件日志投影，`PlaytogetherSession` 自己不持有历史对象。

### 5.2 run

一次 run 是一次完整决策的推进单元，结构与参照实现一致：

```python
@dataclass
class Run:
    id: int
    phase: Phase              # MODEL | TOOLS
    retried: bool = False
```

`run is None` 即闲。异步回调携带 `run.id` 回来，对不上即丢弃。这取代了"在不在跑"的分散判断。

取消不靠令牌对象，靠 `id`：`run` 被置为 `None` 或换成新 `id` 后，旧回调的 `id` 对不上，结果丢弃。这与 `_async_brain` 现有的 `_call_token` 是同一思路，不新增类型。

### 5.3 hold

落地后收敛成一句话：`hold` 为空即能动，非空就是动不了的原因，内核不认识游戏事件的名字。

| 谁报 | 进入 | 解除 |
|---|---|---|
| 适配器 `hold_note()` | 每轮推进按 `rhythm()` 的读数判 | 下一轮读数允许行动 |
| 会话自己 | 模型端点连续失败 | 用户说话，或每 3 个推进周期自动重试一次 |

设计稿里的 `DEAD`、`DISCONNECTED`、`FAILED` 三档取消：死亡与重生只是输入事件，进上下文交给模型；断线与没进世界由读数判，桥的控制面丢失仍走异常收场（§8.2）。挂起期间推进间隔压到 2 秒。

没有"暂停"这一档：会话只有运行与结束两种状态，结束即销毁。中途想停就结束，下次重新发起。

### 5.4 结束

结束是唯一的终止语义，由 `end` 控制条目执行。四步的顺序按"先让界面恢复、再补记录"排列：

| 步骤 | 动作 | 在哪执行 |
|---|---|---|
| 1 | 收掉在飞调用，未结算的工具调用标记作废 | 主线程 |
| 2 | 关闭桥子进程，切回桌面 `session_id`，`has_active_session()` 变假，注销单例 | 主线程 |
| 3 | 摊平游戏会话事件，发起一次模型调用生成摘要 | 后台线程 |
| 4 | 摘要回来后 `append("summary", ..., session_id=桌面会话 id)` | 后台线程完成，不回主线程 |

摘要不在主线程生成：`end` 由 `pump()` 在主线程执行，而摘要是一次 LLM 调用，同步做会冻结界面数秒到数十秒。因此第 2 步先释放会话，第 3 步异步补记录。

代价是摘要写回晚于会话结束，桌面场景可能在这几十秒内已经开始自主行动，那时摘要还没进历史。这是可接受的：摘要的用途是"下次聊天时知道刚才玩过什么"，不是"立刻影响下一轮"。

`end` 是 `CONTROL` 档：不是给模型的文本，循环闲时自己执行，排在它后面的等它执行完。

只有用户能结束会话：面板的结束按钮与终端 `:minecraft stop` 都映射到 `end`。模型没有结束通道，它通过 `Goal` 表达"做完了"，由用户决定是否结束。

进程退出时（§5.5）不等摘要：`PetAgent.stop()` 直接清理，未完成的摘要线程随进程结束。

### 5.5 生命周期

`PlaytogetherSession` 由 `get_playtogether_session()` 惰性工厂持有，构造与销毁只有一个入口。

| 环节 | 负责方 | 说明 |
|---|---|---|
| 发起 | 用户经游戏面板或终端命令 `:minecraft start` | 读该游戏子包配置，校验依赖后拉起桥 |
| 构造 | `session.py` 的 `start_playtogether(playtogether_id)` | 分配会话、记桌面 session id、切 `session_id`、拉桥子进程 |
| 桥就绪 | `PlaytogetherBridgeProcess` 的 stdout 就绪行 | 超时未就绪按启动失败处理，销毁会话并通知用户 |
| 运行 | `PlaytogetherSession.pump()` | 只在主线程 |
| 正常结束 | `end` 控制条目 | 按 §5.4 四步执行 |
| 异常结束 | 桥崩溃、断线重连用尽、连续观察失败 | 同上，摘要标记为异常收场 |
| 进程退出 | `PetAgent.stop()` | 调 `PlaytogetherSession.shutdown()`，跳过摘要，只清理与切回 |

会话结束（无论正常或异常）后立即回到桌面模式：`has_active_session()` 变假，`mid` tick 的自主决策自然恢复，不需要额外代码。若结束于深夜，`Scheduler` 的 15 分钟空闲暂停会接管，她不说话也不行动。

### 5.6 面板

每款游戏有自己的面板，放在 `<game>/panel.py`，与工具面板同形，不放进桌宠设置页。

面板承担发起与操作，四块内容都由它自己实现：

| 区域 | 内容 |
|---|---|
| 连接设置 | 游戏地址与端口、用户名、认证方式；读写子包私有配置的 `host` / `port` / `username` / `auth` |
| 运行参数 | 上下文窗口容量；读写该游戏私有配置的 `context_entries` / `context_tokens` |
| 状态显示 | 会话是否运行、桥连接状态、当前动作与进度、队列待处理条数；读会话的只读快照 |
| 操作 | 开始、结束 |

启动入口在面板里：用户填好地址与端口后按开始，会话由此发起。终端命令是等价入口，不是替代：`:minecraft start`、`:minecraft stop` 做同样的事，方便脚本化与调试。命令在 `<game>/__init__.py` 的 `register()` 里用 `add_command()` 登记，`pet/cli` 不写死。

设置项写回配置后需要重连才生效，因此面板在会话运行期间禁用整个设置区与保存按钮，只留结束按钮。这与 `TOOLS_ENABLED` 一类 `needs_restart` 键的处理一致。

UI 只做发起、设置与状态显示，不参与推进。状态经只读快照暴露，与 `LoopStatus` 同形。

各游戏的面板各写各的，与回合制那边 `rps_panel.py` / `tic_tac_toe_panel.py` 各写各的一致。当前只有一款游戏，重复为零；等第二款接入时再看是否有值得抽出的共性，不在只有一个案例时先造基类。

面板不导入会话内核以外的内部状态：它经 `qt_host.py` 拿到会话，读快照、发开始与结束请求。

### 5.7 推进时序

```
IDLE
  │  用户发起（队列入第一条 STEER）
  ▼
pump ──有急件──► start_run
                      │
          turn: 取件 → 注入 → 调模型
                      │
          有工具调用 → 跑这批 → 全部结算 → turn
          最终回复   → 队里有唤醒条目 → turn
                      │没有
                    end(DONE) ──► pump
```

`turn` 是内层边界：有待回应的东西就必然调模型；没有时，只在队里有唤醒条目时调，否则收尾。

## §6 输入与类型表

### 6.1 类型表

`input_types.py` 属系统包，只放**跨游戏通用**的输入类型。游戏专属的事件由各自的子包在自己的 `register()` 里登记，与工具、命令登记的时机一致。

系统包内置五种：

| 类型 | 档 | 恒急 | 打断时清 | 落库事件 type | 说明 |
|---|---|---|---|---|---|
| `query` 玩家的话 | `STEER` | 是 | 是 | `user_msg` | 人说话了就该有回应 |
| `end` 结束会话 | `CONTROL` | 否 | 是 | 不落库 | 见 §5.4 |
| `tick` 定时提醒 | `AMBIENT` | 否 | 否 | 不落库 | 工具侧的主动提醒，只在当轮捎带 |
| `task_done` 动作完成 | `STEER` | 是 | 否 | `tool_result`（`completion=True`） | 桥的异步任务回流；同 `tool_call_id` 的第二条结果，投影取最后一条；user 段按自驱的块进，标题与应对方向同 `self_start` |
| `self_start` 自驱 | `STEER` | 是 | 否 | 不落库 | 没人找她时自己开一轮，见 §8.4。该轮自己的输出已落成 `assistant_turn` |

开轮优先级与投递档正交：`InputType.priority` 取 `PRIORITY_EVENT`（0，默认）或 `PRIORITY_SELF`（1）。急件仍然决定"要不要开轮"，优先级决定"谁先开"：有事件急件时自驱永远不开。`self_start` 是唯一 `PRIORITY_SELF` 的内置类型。

`pet/playtogether/minecraft/__init__.py` 的 `register()` 登记它自己的事件：

| 类型 | 档 | 恒急 | user 段分块标题 | 说明 |
|---|---|---|---|---|
| `chat` | `STEER` | 是 | `[主人在说]` | 主人的话，人说话了就该有回应；名单外的发言走下一行的旁听 |
| `chat overheard` | `AMBIENT` | 否 | `[旁边的人在聊]` | 不点名的旁听，不唤醒故不额外花钱 |
| `hurt` | `STEER` | 是 | `[你受伤了]` | 远处的伤害不可见，必须当场应对 |
| `targeted` | `STEER` | 是 | `[有东西盯上你了]` | 敌人尚未动手，知情与否决定能否及时应对 |
| `death` | `STEER` | 是 | `[你死了]` | 处境认知几乎全作废 |
| `respawn` | `STEER` | 是 | `[你重生了]` | 位置前提全变了 |
| `inventory` | `AMBIENT` | 否 | `[背包变了]` | 随下次调用捎带 |
| `advancement` | `AMBIENT` | 否 | `[达成进度]` | 奖励物品已在背包里 |
| `reaction` | `NOTICE` | 发送方定 | `[已经触发的本能反应]` | 反射弧自己处置掉的险情；脚本占用身体时整层静默 |
| `hurt_source` | `AMBIENT` | 否 | `[谁打的你]` | 伤害来源推断，随挨打那次调用捎带 |
| `daytime` | `AMBIENT` | 否 | `[天时变了]` | 昼夜交替，一天两条 |
| `player_near` | `STEER` | 是 | `[主人过来了]` | 主人在范围外待够 10 分钟后再走进 4 格才报；走出视野也算离开，非主人由 `hear_filter` 丢掉 |
| `owner_hurt` | `STEER` | 是 | `[主人被打了]` | 12 格内玩家受伤单独报，非主人由 `hear_filter` 丢掉；生物受伤仍走 `hurt` |
| `bridge_error` | `NOTICE` | 否 | `[游戏控制出故障了]` | 插件没加载上、握手失败这类能力缺失 |
| `totem_pop` | `STEER` | 是 | `[刚才差点死掉]` | 不死图腾替角色挡了一次死亡 |
| `whisper` | `STEER` | 是 | `[主人私聊你]` | 单聊，与公共聊天同样打断当前动作 |
| `player_joined` / `player_left` | `AMBIENT` | 否 | `[有人进服了]` / `[有人离开了]` | 只接真实进出，进服名单同步由桥过滤 |
| `weather` | `AMBIENT` | 否 | `[天气变了]` | 下雨与打雷各报一次 |
| `teleport` | `STEER` | 是 | `[被传送了]` | 坐标突变，记的路与目标作废 |
| `durability` | `NOTICE` | 否 | `[工具快坏了]` | 耐久见底 |
| `dusk` | `AMBIENT` | 否 | `[天要黑了]` | 比昼夜切换早约一分钟 |

这些名字是 Minecraft 的概念。换一款游戏时会有它自己的概念（射击游戏的 `ammo_low`、卡牌游戏的 `turn_start`），由那款游戏的子包登记，系统包不动。

每条类型除档位外还声明 `label` 与 `hint`：`label` 是它在 user 段里的分块标题，`hint` 是这类输入到达时该怎么做，写在该块正文之后。两者是提示文本，由子包在 `register()` 时从自己的 `prompt_guide` 取，与工具说明同处一文件；通用运行时不认识任何具体事件的含义。

登记机制在系统包：

```python
def register(type_id: str, delivery: Delivery, *, always_urgent: bool = False,
             from_owner: bool = False, meta: bool = False, interrupts: bool = False,
             completion: bool = False, label: str = "", hint: str = "",
             priority: int = PRIORITY_EVENT) -> None:
    """登记一种输入类型。同一个 id 只能登记一次。"""
```

新增一种输入类型只改子包的 `register()`，系统包与 `Delivery` 枚举都不动。只有需要**新的投递方式**时才改 `Delivery`，那是框架层面的改动。

五档里 `FOLLOW_UP` 当前没有内置类型使用。它保留是因为机制完整，供将来的目标续跑使用。`NOTICE` 由 Minecraft 的 `reaction` 使用：反射弧自己处置掉险情时常态捎带，对岩浆与溺水由发送方标急升格，升格后按 `STEER` 办。脚本占用身体时反射弧整层静默，不产生 `reaction`。

### 6.2 落库映射

`EventStore.EVENT_TYPES` 是 8 种固定白名单，`append()` 对表外类型抛 `ValueError`。队列类型必须先映射到白名单内的事件类型再落库。

映射规则按类型登记时的声明走，不在使用处逐个判断：

| 声明 | 事件 type | payload |
|---|---|---|
| `completion=True`（异步完成回执） | `tool_result` | `{"ok": ..., "brief": ...}` |
| `from_owner=True` 或标记为玩家话语 | `user_msg` | `{"text": ...}` |
| `ephemeral=True`（世界事件、提醒与自驱） | 不落库 | 无 |
| 其余 | `system_note` | `{"text": ...}`，当前没有内置类型走这条 |

上表覆盖系统包与子包的全部类型：`query` 与 Minecraft 的 `chat` / `whisper` 走 `user_msg`，`task_done` 走 `tool_result`，其余全部标 `ephemeral` 不落库。`system_note` 分支留给子包自行登记需要落库的非玩家事件，当前没有类型用到。

世界事件不落库的理由：它们只在触发它的那一轮由 user 段分块呈现，落库后会在后续每轮以「[上下文备注]」形式重现，与 `## 当前状态` 的实时读数冲突，且越积越长。玩家话语与完成回执要跨轮可见，因此仍落库。自驱轮同理不落库：那一轮模型自己的输出已经写成 `assistant_turn`，再记一条「我自发开了一轮」是重复记账。

完成回执是对同一次调用已有 `tool_result` 的第二次写入：`refs.tool_call_id` 与受理那次相同，`group_id` 留空，投影阶段取最后一条作为该次调用的正文（`2026-10-22-session-event-log-projection-design.md` §3.3）。写入走会话注入的 `record_completion`，装配时绑到工具上下文的完成接口，游戏会话与桌面工具写出的完成行形态一致。

完成类条目的 `label` 为空，不参与 user 段分块：动作结果只经 `role: tool` 交给模型，同一份文案不出现在两个位置。也因此 `_take_own_seqs` 不跳过完成事件。跳过会让投影退回显示已被作废的「已受理」，同一条请求里出现自相矛盾的两句。

队列类型不进事件载荷，`EVENT_TYPES` 因而是固定白名单：新增一种游戏事件只加一行类型表，不改 `pet/brain/events.py`。

控制条目（`end`）不落库：它不产生模型可见的文本，记录它只会污染历史。

### 6.3 结构化字段的去向

历史投影只取 `headline` 并截 120 字符（`render_record`），`data` 与 `body` 不进历史。因此跨轮可见的信息必须走文本而不是结构化字段。

| 字段 | 去向 |
|---|---|
| `Goal` | 拼进 assistant 回合的正文，作为一行文本进历史 |
| 观察快照中的关键数值 | 拼进注入的 user 段（实时场面），不依赖历史 |
| op 返回的 `data` | 只供当轮使用与界面展示，不进历史 |

`Goal` 不进 `assistant_turn` 的结构化字段：`sanitize_assistant_fields` 与 `_render_assistant_fields` 的白名单都只有 `summary` / `emotion` / `speech_parts` / `actions` / `memory` / `mood` / `vitals` 七项（`pet/brain/output.py:100-133`、`pet/brain/projection.py:443-466`），加第八个键要同时改这两处，而它只是给下一轮看的一句话。

拼接方式：`Goal` 的内容写进 `summary` 之后作为独立一行，形如 `Summary: 挖矿收集木材 | 目标: 采满 64 个原木`。投影按 `summary` 字段原样渲染，模型下一轮读得到，不需要改投影代码。

模型下一轮看到的"现在在哪、血量多少"来自实时场面注入，不是从历史里翻出来的旧快照。这是有意的：位置与血量的当前值比历史值重要，历史里存一份反而会误导。

### 6.4 控制条目

控制条目的共同点：不是给模型的文本，循环闲时自己执行，排在墙的位置，它和它后面的等它执行完。

它的"急"不是开 run 的理由：按了结束不该因为结束这条本身而开一轮。若墙之前还有能开轮的话，先走完再执行。

`end` 执行后的动作见 §5.4。

### 6.5 队列上限

上限 200 条。满了先丢最老的 `AMBIENT`，没有则丢最老的，并记账；下次取件时补一句"其间还有约 N 件事没有记下"。丢弃可以，无声消失不行。

## §7 控制桥协议

桥内部的分层与模块边界见 [游戏桥分层](2026-11-29-game-bridge-layering-design.md)，本篇只定协议与调用语义。

### 7.1 消息

一条 WS 连接，单行 JSON，四类消息：

| 方向 | type | 用途 |
|---|---|---|
| 客户端 → 桥 | `hello` | 握手，带 token 与协议版本 |
| 客户端 → 桥 | `call` | 调用一个 op，带 `id` 配对；异步调用另带 `tool_call_id` |
| 桥 → 客户端 | `reply` | 对应 `call` 的结果 |
| 桥 → 客户端 | `event` | 推送；异步任务的 `task_done` 原样带回 `tool_call_id` |

`hello` 带 `id`，桥用同一 `id` 回 `reply`。握手失败的三种情况各有稳定的错误码：

| 情况 | 桥的响应 | 客户端处理 |
|---|---|---|
| token 不符 | `{"ok":false,"code":"unauthorized"}` 后关闭连接 | 判定为配置异常，销毁会话并提示重新生成 |
| 协议版本不支持 | `{"ok":false,"code":"version_mismatch","supported":[1]}` | 同左 |
| 桥未完成 bot 连接 | `{"ok":false,"code":"not_connected"}` | 保留连接，等 `ready` 事件 |

token 经环境变量传给子进程，不走命令行参数：命令行会出现在进程列表里，本机其他用户可读。

`reply` 超时 10 秒。异步 op 的 `reply` 只表示受理，完成走 `event`。

超时分两层，职责不同：

| 层 | 超时 | 触发后果 |
|---|---|---|
| 桥的 `reply` | 10 秒 | 客户端判定该次调用失败，按 `timeout` 错误码回给工具层 |
| 工具方法的 `ToolMethod.timeout` | 取 `max(op.timeout, 10) + 5`，缺省 30 秒 | `ToolExecutor` 的守护线程返回 `timeout` |

桥的超时必须短于工具超时，否则工具先超时、桥的 `reply` 到达时已无人接收。因此工具超时的下限是 15 秒，即使某个 op 上报的 `timeout` 只有 5 秒：`state` 这种快 op 的 5 秒是桥内部期望，而 `reply` 通道本身要等 10 秒，工具层必须比通道更宽容。

### 7.2 能力发现

握手后桥推 `ready`，带全量 op 清单：

```jsonc
{"type":"event","event":"ready","game":"minecraft","catalog":[
 {"name":"goto","args":{"x":"number","y":"number","z":"number","range":"number?"},
  "returns":"{position:{x,y,z}}","signature":"x,y,z num?:range","ret":"position",
  "brief":"走到坐标旁","scriptable":true,"timeout":10}
]}
```

`catalog` 是 op 表的全量投影：脚本里可调的每个 op 都在里面，带名称、参数、返回结构与一句用途。适配器把它逐行写进系统提示的游戏段，模型据此知道有哪些 op、各要什么参数、返回什么结构。行内用途取自 `brief`，需要完整说明时查 `guidance` 主题文档。服务端按它校验入站 `call` 的 op 名。

模型的工具面不由桥决定：桥只交出词表，哪些 op 注册成会话工具由 `pet/playtogether/minecraft/tools.py` 的 `SESSION_METHODS` 定义，即 `script` 与三个配套入口（看场面、查脚本进度、急停），游戏内操作一律写进 `script`。

`returns` 是模型写脚本的前提：一次调用要跑完整逻辑，得知道上一步的返回值能不能直接当下一步的参数。

### 7.2.1 跨 op 的数据约定

坐标、方块名与实体名在脚本里只有一种形状，前一个 op 的结果可以直接交给后一个：

| 约定 | 落点 | 说明 |
|---|---|---|
| 坐标 | `position: {x, y, z}` | 所有带位置的返回都用这个键；无坐标为 `null`，不省略键 |
| 坐标入参 | `pointOf(args)` | 收坐标的 op 同时接受 `{x,y,z}` 与 `{position:{x,y,z}}` |
| 方块与物品名 | `nameOf(args)` | `name` / `item` / `block` 是同义词 |
| 实体名 | `nameOf(args)` | `name` / `target` 是同义词 |
| 数量 | `count` | 成功数量统一叫 `count`，请求量另存 `requested` |
| 物品列表 | `items: [{name, count}]` | 背包、箱子、拾取结果同形 |

收坐标的 op 用 `pointOf()` 取参，取不到完整坐标时报错并给出两种写法，不让模型把 `NaN` 传下去。

### 7.3 op 与工具的对应

| op | 语义 | 有无返回值 |
|---|---|---|
| `state` | 读缓存快照 | 同步 |
| `goto` / `dig` / `place` / `equip` / `attack` | 异步动作 | 受理 |
| `find_block` / `players` / `look` / `look_at` | 同步查询或转向 | 同步 |
| `task` / `cancel` | 查进度 / 取消当前动作 | 同步 |
| `script` | 一段 JS 在沙箱里按序调用 op，可循环、判断、读中间结果 | 受理，结束后一条 `task_done` |
| `script_status` | 脚本每一步 op 的调用结果、在不在跑、已跑多久、排队几个 | 同步 |
| `chat` / `toss` | 发一句游戏内聊天 / 丢出背包物品 | 同步 |
| `till` / `plant` / `harvest` / `breed` | 农业：开垦、播种、收割、喂动物 | 受理 |
| `bonemeal` | 用骨粉催熟 8 格内没熟的作物，最多 16 个骨粉 | 受理 |
| `fill` | 用背包方块填一片长方体，一次最多 32 格 | 受理 |
| `pillar` | 垫脚上升：按住跳跃连发往脚下放置，最多 16 格 | 受理 |
| `give_to_player` | 走到 1.5 格内把物品丢到玩家脚边 | 受理 |
| `pickup` | 走到掉落物上拾取，可按物品名过滤 | 受理 |
| `sneak` / `jump` | 原地蹲起 / 跳跃，各最多 10 次 | 受理 |
| `explore` | 朝指定或随机方向分段走一段，回报实际走了多远 | 受理 |
| `survey` | 广域粗看：按步长采样周围，给地带画像 | 同步 |
| `command` | 执行服务器指令（白名单 + 无选择器 + 配置开关） | 同步，结果取服务器回执 |

异步 op 的受理回执只有「已受理」，结果由结束时的 `task_done` 带出：`headline` 取任务体返回的 `data.headline`，例如「fill 完成：填了 3/3 格 sand」。这条完成回执以同一个 `tool_call_id` 落成第二条 `tool_result`，模型在 `tool` 消息里直接看到结果。

`script` 收到一段 JS，在 `node:vm` 的独立上下文里执行。沙箱只注入三样：`bot`（43 个 op 包成 async 函数，返回 `data`）、`log()`、`sleep()`；不注入 `require`、`process` 与网络能力。脚本里的 op 走 `ops.call(..., {inline: true})` 内联执行，不占队列、不发中间回执。

### 7.3.1 脚本编写规范

光有 op 清单，模型仍写不出可用脚本：它不知道该写循环还是拆成多次调用、失败怎么处理、结果怎么交回。因此系统提示里有一个独立的 `[脚本规范]` 段，紧跟规则段、位于 op 清单之前，内容包括：

| 内容 | 说明 |
|---|---|
| 沙箱可用物 | 只有 `bot`、`log()`、`sleep()` 三样，别用 `require` / `fetch` / `process` |
| 调用形式 | `await bot.<op名>(参数)`，返回值就是清单里 `→` 后面那个结构 |
| 执行语义 | 内联调用等这一步真正做完才返回；任一步失败抛异常并中断整段 |
| 跨 op 传值 | 收坐标的 op 认 `position`，收名字的 op 认 `name` / `item` / `block` |
| 写法要求 | 一次调用跑完整逻辑；用 `log()` 记录；用 `return` 交回结果；别写死循环 |
| 示例 | 七段可照抄的脚本：找方块→走过去→循环挖；低血先吃；递东西给主人；查配方→采集→合成；主人喊过来给吃的；等任一条件成立；带退出条件的长循环 |

示例覆盖七类典型用法：带循环的连续动作、条件分支、把状态查询结果当输入、多个 op 串联成一件事、等待型交互、多条件任一成立、带退出条件的 `while` 长任务。

### 7.3.2 等待是一个 op 加条件列表

等什么状态不能靠为每种情况加一个 op（`wait_health`、`wait_drop`…），那会让 op 表随需求线性膨胀。等待是一个 op，条件由调用方给：

```js
await bot.wait({ until: [{ type: 'drop', maxDistance: 6 }], timeoutMs: 20000 });
await bot.wait({ until: [{ path: 'health', op: 'gte', value: 16 }] });
```

`until` 是条件数组，`mode` 默认 `any`（任一成立即返回），`all` 则要全部成立。条件有两种写法：

| 写法 | 例子 | 语义 |
|---|---|---|
| 枚举 `{type, …参数}` | `{type:'health', min:16}` | 每类条件一个求值函数，参数缺必需项时报错 |
| 表达式 `{path, op, value}` | `{path:'inventory.bread', op:'gte', value:3}` | `path` 走白名单，`op` 是六种比较符 |

枚举条件：`health`（min/max）、`food`（min/max）、`oxygen`（min）、`item`（name、count）、`drop`（name?、maxDistance?）、`player`（name、maxDistance?）、`hostile`（name?、maxDistance?）、`clear`（maxDistance?）、`daytime`（value）、`effect`（name）、`idle`。

表达式路径：`health`、`food`、`oxygen`、`time.daytime`、`drops.count`、`players.count`、`hostiles.count`、`inventory.<名字>`、`players.<名字>.distance`；比较符 `gte` / `lte` / `gt` / `lt` / `eq` / `ne`。

条件都读同一份轻量快照（[wait.js](../../game-bridge/src/games/minecraft/wait.js) 的 `snapshotOf`），只取实体表与背包，不扫方块，因此轮询不产生额外的游戏网络往返。默认 200 毫秒轮询、15000 毫秒超时，可被 `cancel` 打断；超时抛出时带上当时血量、饱食度与背包种类数，便于模型判断下一步。

未知类型、未知路径、未知比较符、缺必需参数都在编译阶段报错，不会静默地让条件成立。

### 7.3.3 脚本进度只报摘要

`script_status` 的 `steps` 是给模型看进度的，不是调用流水。循环里同一 op 反复调用时逐条上报会把 `steps` 顶满（上限 20 条），后段真正有用的信息反而被挤掉。因此：

| 做法 | 说明 |
|---|---|
| 按签名归并 | 签名是 `名字(规范化参数)` 的 JSON，同签名的调用合并成一条，记 `count` 与累计耗时 |
| 全局归并 | 不限于相邻步骤；`find_block` / `dig` 交替的循环同样折成两条 |
| 保留总次数 | `script.calls` 记真实调用次数，`script.steps` 记归并后的类数 |
| 上限 | 不同签名最多 20 条，超出丢最早的 |

`script_status` 的 headline 据此分两种措辞：调用次数等于类数时说「已调用 N 个 op」，否则说「共调用 N 次、M 类」。

交给模型的工具入口只有四个：`script`（脚本）、`script_status`（查脚本进度）、`state`（看场面）、`cancel`（急停），其余 op 一律写进 script 里调。这份名单是 Python 适配器的决定（`tools.py` 的 `SESSION_METHODS`），桥不参与筛选。整段脚本默认 120 秒上限，超时与取消都由 op 基类打断，脚本内部每一步也是 op 实例，`script_status` 据它们的 `status` 与 `headline` 汇报进度。不注册成工具不等于不可知：全量 op 表经 `ready` 的 `catalog` 交给适配器，逐轮写进系统提示。

### 7.4 输出契约

每个 op 统一映射为三字段。与读取自然语言文本不同，桥返回 JSON，`headline` 与 `body` 由适配器生成，结构化数值原样进 `data`：

```python
OP_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline",
                     "description": "一句话结论，进历史记录"},
        "body": {"type": "string", "x-role": "body", "description": "人可读详情"},
        "data": {"type": "object", "x-role": "data", "description": "结构化数值，不进历史"},
    },
}
```

### 7.5 桥实现要点

| 项 | 做法 |
|---|---|
| 状态缓存 | `spawn` 后维护坐标、血量、饥饿、背包、实体、聊天环形缓冲，`state` 读缓存不产生网络往返 |
| 任务队列 | 单任务串行；`busy` 时拒绝新的动作下发并说明正在做什么 |
| 重连 | 断线指数退避，最多 5 次，每次广播 `disconnected`；成功广播 `spawn` 并清空任务队列 |
| 安全 | 只绑 `127.0.0.1`，token 经环境变量传入，端口用 `--port 0` 由桥自选后经 stdout 单行报告 |

### 7.6 事件节流按类型分档

统一窗口会把急件一起压住：被弓箭手射中若延迟两秒才叫醒，反应已经慢了。因此节流按事件紧迫性分档：分档表在桥的 `events.js`，窗口值来自游戏配置。

| 档 | 事件 | 节流 |
|---|---|---|
| 立即 | `chat`、`task_done`，以及 `EVENT_CLASS` 未登记的类型（`reaction`、`bridge_error`） | 不合并，逐条推送 |
| 短窗合并 | `hurt`、`targeted`、`death`、`respawn`、`totem_pop`、`player_near`、`owner_hurt` | 1 秒窗口内同类合并为一条，保留窗口内最严重的 |
| 合并 | `inventory`、`advancement`、`hurt_source`、`daytime` | 2 秒窗口内同类只留最后一条 |

位置与血量不走事件：两者是 `state` 的快照字段，每轮读取，做成事件会随移动高频唤醒。去重只靠合并窗口，没有「状态未变就不推」的额外判定。

急件不能完全放开逐条推送：`hurt` 在持续受击时每秒可能产生多条，每条都唤醒就是每条都跑一次全窗口请求。1 秒窗口合并把这类高频急件压到每秒至多一次，同时保留"立刻应对"的语义。

合并档的窗口值分别是 `event_merge_ms`（2 秒，普通档）与 `event_urgent_ms`（1 秒，急件档）。

### 7.7 频次下限

急件是唯一的开轮条件，因此需要两道频次下限：调用间隔压住整体节奏，同类型重入窗口压住战斗场景的高频急件。

| 规则 | 值 | 说明 |
|---|---|---|
| 最短调用间隔 | 游戏配置的 `min_turn_gap_ms`，默认 3000 | 两次模型调用之间至少间隔三秒，期间的急件攒到下一次 |
| 同类型重入间隔 | 游戏适配器按类型给，Minecraft 为 `hurt` 5 秒、`owner_hurt` 8 秒、`targeted` 10 秒、`player_near` 30 秒 | 窗口内的同类急件不开新轮，留到下一轮一起交给模型 |

只保留间隔，不设连续轮次熔断：熔断会在真正需要应对时强制停手，而三秒间隔已经把成本压在可控范围内。战斗场景下最坏是每三秒一次调用，攒下的事件在这一次里一并交给模型，由它自己决定先处理哪个。

### 7.8 工具注册与可见性

`TOOL_REGISTRY.add_command()` 要求 `tool_name` 已注册（`pet/tools/registry.py:278-279`），而游戏工具要等桥 `ready` 后才动态注册。两者有先后矛盾，需要分开处理命令与工具。

| 项 | 何时注册 | 怎么避免污染桌面 |
|---|---|---|
| `:minecraft start` / `:minecraft stop` 命令 | 固定：`pet/app.py` 装配时由子包 `register()` 登记，命令名取子包名 | 命令本身不依赖桥，`start` 时才连桥 |
| `minecraft` 工具本身 | 固定：装配时注册，`meta=True` | `meta` 的工具不进右键工具菜单，也不进 `tool_search` 的工具管理列表（`pet/ui/pet_window.py:749`、`registry.py:36`） |
| `minecraft__*` 动作方法 | 动态：握手完成后由适配器 `attach_tools` 按 `SESSION_METHODS` 登记 | 工具组为 `minecraft`，非 `default`，桌面场景不激活 |

`meta=True` 是这里的关键：右键菜单遍历 `TOOL_REGISTRY.tool_names` 生成可勾选项（`pet/ui/pet_window.py:745-757`），而游戏会话不是"勾选即启用的能力"，它要先连桥、填地址、点开始。把它放进那个菜单，用户看到的是一个勾了也不会发生任何事的开关，且与面板上的开始按钮重复。`tool_search`、`food`、`terminal` 同样是靠 `meta` 隐藏的。

不用 `set_enabled(False)`：它只影响 `to_tool_specs` 与 `commands()`，`get_method` 不查 `enabled`，于是"禁用了却仍能被命令调用"是一种晦涩的隐含行为。`meta` 从登记层面就把它排除在管理界面外，可见性只由会话内的 `tools_param` 决定。

命令的归属：`add_command()` 的 `resolve` 要返回「方法名 + 参数」，实际调用经 `ToolExecutor` 走 `minecraft__start`（`pet/cli/dispatch.py:40-46`）。因此 `minecraft` 工具必须有真实的 `start` 与 `stop` 两个方法承载命令，不能是空方法集；空方法集会让命令执行时返回 `unknown_tool`。

这两个方法在装配时（`pet/app.py`）就注册好，不依赖桥连接：`start` 读该游戏配置并校验依赖后拉起桥；`stop` 投递 `end` 控制条目。

会话期间工具组的可见范围：

| 组 | 会话内可见 | 理由 |
|---|---|---|
| `minecraft` | 是 | 游戏动作 |
| `default` | 否 | `game__play` 是回合制游戏、`food__spawn` 是桌面觅食、`terminal` 是桌面终端，都与游戏会话无关 |
| 其他组 | 否 | 需要 `tool_search` 显示激活，而会话内没有 `tool_search` |

游戏会话的 `tools_param` 只下发 `{"minecraft"}`，与桌面场景的 `_build_tools_param` 是两套独立逻辑，不共用 `_active_tool_groups`。

这也意味着会话内模型无法调用 `recall__search` 回忆。这是有意的取舍：游戏会话要专注，记忆召回在桌面场景更合适。

## §8 游戏适配契约

### 8.1 三处差异

```python
class PlaytogetherAdapter:
    playtogether_id: str                  # 唯一标识，同时是工具分组名
    tool_group: str

    def register(self, registry) -> None: ...
    def connect(self, settings: dict, client) -> None: ...
    def disconnect(self) -> None: ...

    def observe(self) -> dict:
        """观察快照，读桥缓存，不阻塞。返回 {headline, body, data}。"""

    def scene_text(self, observation: dict) -> str:
        """实时场面注入文本，供 user 段使用。"""

    def feeling_text(self, observation: dict) -> str:
        """状态数值与该注意的方向，如「血量 8/20（偏低）」；空串表示没有。"""

    def prompt_guide(self) -> str:
        """本游戏的系统提示块；注入位置紧跟人格段，逐轮不变。"""

    def bridge_settings(self, settings: dict) -> dict:
        """交给桥的配置：需要补的绝对路径与派生键由游戏自己填。"""

    def preflight(self, settings: dict) -> dict | None:
        """起桥前的前置检查；可启动返回 None，否则返回 {headline, data}。"""

    def rhythm(self) -> dict:
        """节奏与收场判定所需的轻量状态；读桥缓存，不产生游戏网络往返。"""

    def next_delay(self, rhythm: dict) -> float:
        """距下次唤醒秒数。桥事件会把它压到最短。"""

    def terminal(self, rhythm: dict) -> str | None:
        """返回非空即收场，字符串是原因。"""

    def urgent_gap_ms(self, type_id: str) -> int: ...
    def min_turn_gap_ms(self) -> int: ...
    def inbox_cap(self) -> int: ...
    def context_quota(self) -> dict: ...

    def self_start_interval(self, rhythm: dict) -> float:
        """没人找她时自发开一轮的间隔秒数；0 表示这款游戏不自驱。"""

    def self_start_max_interval(self) -> float:
        """连续自驱时间隔翻倍的封顶秒数。"""

    def self_start_ready(self, rhythm: dict) -> bool:
        """现在适不适合自发行动。"""

    def self_start_wishes(self, rhythm: dict) -> list[dict]:
        """这一轮适合做的心愿：key / kind / text / priority / ttl_s。"""

    def wish_done(self, wish, rhythm: dict) -> bool:
        """这条心愿是否已达成。"""

    def self_start_prompt(self, rhythm: dict, wish) -> str:
        """把挑中的那条心愿写成注入文本；wish 为空表示这次不开轮。"""
```

`PlaytogetherAdapter` 提供通用默认实现；具体游戏覆盖观察、场面、节奏与收场四项。配额取值方法从该游戏的私有配置读，因此会话与上下文只认适配器，不认识具体游戏。

与启动链路相关的三件事也归子包：`prompt_guide()` 给系统提示里的游戏段，`bridge_settings()` 补桥需要的绝对路径与派生键，`preflight()` 决定这次能不能起、起不来怎么说。通用启动器只调用这三者，不判断具体游戏的登录方式与配置键。

`register()` 一次做四件事：注册 `start` / `stop` 两个命令方法（§7.8）、登记 `:<game>` 终端命令、登记该游戏的工具组名、把该游戏登进 `catalog` 并给出适配器与面板工厂。这些都在装配时完成，不依赖桥连接；动作方法要等握手完成后由适配器登记，登记哪些由 `SESSION_METHODS` 决定，与桥上报的清单无关。

适配器只回答游戏语义，不描述界面：面板是 `<game>/panel.py` 自己的事，它读写哪些配置键、显示哪些状态，都由它自己决定，不经过适配器转运。

接入一款游戏写一个子包加一个 JS 文件：

| 位置 | 内容 |
|---|---|
| `<game>/__init__.py` | `register()`：`start` / `stop` 命令方法、`:<game>` 终端命令 |
| `<game>/core.py` | 适配器：`observe` / `scene_text` / `feeling_text` / `rhythm` / `hold_note` / `next_delay` / `terminal`、`prompt_guide`、自驱四项与心愿两项（§8.4、§8.5）与配额取值 |
| `<game>/prompt_guide.py` | 该游戏的提示文本：规则段、脚本编写规范与示例、op 清单渲染、各输入类型的分块标题和应对方向、心愿文案 |
| `<game>/panel.py` | 该游戏的设置与操作面板 |
| `<game>/config.example.json` | 该游戏的私有配置模板 |
| `game-bridge/src/games/<game>.js` | 状态采集、动作实现 |

子包内业务文件零 Qt，界面在 `panel.py`，与 `pet/tools/<name>/` 同一形状。

### 8.2 收场判定

| 条件 | 原因 |
|---|---|
| 桥崩溃 | 控制面消失 |
| 断线重连用尽 | 与游戏断开 |
| 连续 3 轮全部观察失败 | 状态不可读 |
| 用户结束 | 用户终止 |

不设轮次上限：开轮只由急件与自驱（§8.4）两种输入决定，两者都没有就不会调模型；自驱的频率由 §8.4 的三道闸控住，轮次上限解决的是一个不存在的问题。

### 8.3 节奏与唤醒

定时器不往队列推 `tick`。`tick` 是 `AMBIENT`（`wakes=False`），持续推它既不会唤醒模型，又会在 200 条上限下挤占队列、触发丢弃提示。定时器的职责只有两件：调 `pump()` 让推进点重新看一眼，以及按适配器给出的延迟重设下一次触发。唯一的入队动作是到点推一条 `self_start`（§8.4）。

会话的 `tick()` 每次返回距下次推进的秒数，宿主据此 `setInterval`；不再有固定周期。

```python
def next_delay(self, rhythm: dict) -> float:
    if rhythm.get("event_pending"):
        return self.option("wake_s", 2.0)       # 桥事件刚到达
    if (rhythm.get("task") or {}).get("state") == "running":
        return self.option("task_poll_s", 8.0)  # 动作在跑，稍后再看
    return self.option("idle_s", 20.0)          # 无事可做
```

动作在跑时不抢决策：等 `task_done` 事件唤醒即可。这三次唤醒都只调 `pump()`，`pump` 发现没有急件就不开 run，不产生日志也不产生队列条目。

`tick` 类型保留但不由定时器产生：它留给工具侧的 `request_interact` 这类主动提醒，用于"到点了该做点什么"。这条路径走 `AMBIENT` 是合适的，因为提醒本身不该打断正在进行的动作，只在她下次开口时捎带。

### 8.4 自驱

纯事件驱动下有个硬缺口：没人说话就不会有输入，桌宠在游戏里一动不动。自驱让会话在没有事件时按间隔自己开一轮。

判定在 `tick()` 的 `_maybe_self_start()` 里，三道闸：

| 闸 | 条件 | 行为 |
|---|---|---|
| 退避 | 挂起，或正在跑一轮 | 不开；这次到点只记 `drive_deferred`，事件轮结束后不补跑 |
| 让位 | 队列里有事件急件 | 不开，也不把自驱排进队列；高峰过去不该补跑一串自驱 |
| 到点 | 距上次活动满 `self_start_interval`，且 `self_start_ready` 为真 | 推一条 `self_start` 开轮 |

间隔逐次翻倍、封顶 `self_start_max_interval`：挂机时 30、60、120 秒，而不是稳定每 30 秒烧一次调用。任何事件入队都把间隔与计数归零，并清掉队列里攒着的自驱条目，有人来找她，主动性从头算。

提示词注入由游戏包提供：`self_start_prompt(rhythm, wish)` 的返回值就是这一轮注入 user 段的正文，会话在它前面加一行 `[没人找你，你自己决定做什么]` 与该条心愿上模型上次写下的打算。目标语义绑在具体游戏上，所以由子包写；管线跨游戏共用。Minecraft 给的是"天黑先找地方躲""木头够了先合工作台"这类一行建议。

开轮之前先过心愿表（§8.5）：这一轮要做什么由表里挑出来，而不是每次从状态现算。模型在输出里写的 `Goal` 记到当前那条心愿上，换一条心愿就换一份打算，不会串味。

自驱轮不额外落触发记录：那一轮的输出已经是 `assistant_turn`，下一次投影里看得到她之前说过什么、做过什么，不会原地重复。

### 8.5 心愿表

自驱每轮重新挑一件事的话，多阶段作业（挖一条矿道、盖一间屋）每 30 秒都会重新起步。心愿表把"要做什么"变成跨轮状态：

```python
class WishBoard:                       # pet/playtogether/wishes.py
    def propose(key, kind, text, priority, ttl_s, now) -> Wish
    def active(now) -> list[Wish]      # 顺手丢过期的
    def pick(now) -> Wish | None       # 优先级小的先，同级先来的先
    def close(key) / note(key, text) / has(key) / clear() / snapshot()
```

职责划分：

| 谁 | 管什么 |
|---|---|
| 游戏包 | `self_start_wishes(rhythm)` 按当前状态提议心愿，`key` 稳定、`priority` 跨游戏可比；`wish_done(wish, rhythm)` 判定是否已达成 |
| 会话 | 去重（同 `key` 刷新文本与期限）、丢过期、丢达成、挑一条、拼注入文本、把模型的 `Goal` 记到心愿上 |
| 上限 | 表最多 8 条；游戏包每次提议都会刷新期限，条件持续存在时心愿不会中途消失 |

Minecraft 的心愿与优先级：

| key | 何时出现 | 达成判定 |
|---|---|---|
| `escape` | 脚下是岩浆，或在水里且氧气 ≤6 | 不再处于这两种状态 |
| `heal` | 血量 ≤8 | 血量 ≥14 |
| `feed` | 饥饿 ≤8（血量够时不出现） | 饥饿 ≥14 |
| `shelter` | 天黑 | 天亮；有床说明放床睡，没有说明挖洞躲 |
| `harvest` | 12 格内有成熟作物 | 不再有成熟作物 |
| `plant` | 有种子且有空耕地 | 空耕地归零 |
| `workbench` | 原木 ≥4 且没有工作台 | 背包里有工作台 |
| `wood` | 一根原木都没有 | 原木 ≥8 |
| `pickaxe` | 没有任何镐子 | 背包里有镐 |
| `farm` | 有锄头与种子、附近一块耕地都没有 | 近旁出现耕地 |
| `breed` | 附近有两只以上同类动物且带了对口的食物 | 不判定，靠期限刷新 |
| `wander` | 永远有，优先级最低 | 不判定，靠期限刷新 |

`wander` 是兜底：表里永远至少有一条，避免"没有条件成立就不自驱"退化成发呆。

心愿判断要读的数据在 `state` 的两段里：`danger`（岩浆、水、氧气、敌对生物、装备）与 `farm`（耕地数、空耕地数、成熟作物、附近动物）。`farm` 要遍历附近区块，桥侧按 5 秒缓存，`state` 连发不会每次都扫。

第三段 `wide` 是地带画像：`surveyOf()` 按步长采样周围方块，给主要方块、水、岩浆、树、矿、农田的概况，默认半径 48、步长 4，缓存 20 秒。它解决的是「站在空地上什么都不知道」的问题：不靠放大所有搜索半径，而是加一层便宜的广域粗看。

| 扫描方式 | 半径 | 耗时 |
|---|---|---|
| `findBlocks` 单类型全量（零命中） | 16 / 32 / 48 | 7ms / 40ms / 114ms |
| `survey` 采样 | 24（步长 2） / 48（步长 4） / 64（步长 6） | 62ms / 25ms / 12ms |
| `state` 全量（两段缓存都过期 / 都命中） | 按需 | 峰值约 200ms / 1ms |

真要调大范围的顺序是：先看缓存能不能吸收（`state` 每 2 秒被节奏层拉一次，别让它每次都扫）；再看是不是能用采样代替全量；最后才是放大具体动作的搜索半径。心愿文案也吃这段画像：附近没有树时，`wood` 心愿从「去砍几棵树」改成「这一带看不到树，往远处走走找林子」。

## §9 提示词与输出

### 9.1 独立的输出规范

桌宠现有的输出规范是为桌面行为设计的：`Action` 驱动的是一套帧动画（`idle` / `walk` / `sit` / `sleep`），`Mood` / `Vitals` 驱动的是心理与生理数值，`Memory` 写入的是长期记忆。这三样在游戏会话里语义都不对：身体在游戏里，桌面上的帧动画没有意义。

因此游戏会话用一套独立规范，不与桌面规范共用解析。

| 字段 | 游戏会话 | 理由 |
|---|---|---|
| `Summary` | 必填 | 本步打算做什么，进历史 |
| `Speech` | 可选 | 要说给玩家听的话，沿用现有台词通道 |
| `Action` | 不定义 | 身体在游戏里，桌面帧动画无意义 |
| `Emotion` | 可选 | 头顶表情仍可见，沿用现有表情通道 |
| `Mood` / `Vitals` | 不定义 | 游戏会话不驱动桌面数值 |
| `Memory` | 不定义 | 游戏会话不写 `MemoryStore`；跨会话的连续性由结束时的一条摘要承担，见 §9.5 |
| `Goal` | 可选，新增 | 当前阶段的意图，供后续轮次参考 |

`Goal` 是本设计新增的字段：游戏会话需要跨轮次的意图连续性，否则每轮都从零规划。它不是长期目标系统，只是写在历史里的一句话，仅本会话有效。它随 assistant 回合的正文写入事件日志，因此下一轮能从投影里读到，见 §6.3。

### 9.2 解析与落地分离

输出规范独立，但落地路径共用。

| 环节 | 复用还是新写 |
|---|---|
| 行标签解析 | 新写。`parsing._TAGS` 是模块级常量，新增一套标签不修改既有解析器 |
| 输出数据结构 | 新写 `PlaytogetherSessionOutput`，不复用 `BehaviorOutput`（后者的字段集与桌面绑定） |
| 台词落地 | 新写。经宿主注入的 `speak(text)`，不走 `TOOL_CTX.speech`，原因见 §3.8 |
| 表情落地 | 复用现有表情通道 |
| 记忆写入 | 不写 `MemoryStore`，见 §9.5 |

不用 `behavior.parse_behavior` 的原因：它的 `_TAGS` 与 `ACTION_NAMES` 校验都指向桌面动作表，游戏输出要绕过这层校验只能靠"输出空 Action"，使该约束得不到执行。

### 9.3 上下文组成

| 块 | 内容 | 位置 |
|---|---|---|
| 系统提示 | 身份、人格、说话规则、游戏工具使用规则、输出规范、当前所处模式 | 前缀，逐轮不变；游戏相关的规则段与 op 清单来自适配器的 `prompt_guide()`，紧跟人格段 |
| 通用段 `## 当前状态` | 实时场面（`scene_text()`）与状态数值（`feeling_text()`），与事件类型无关 | user 段首段 |
| 分块段 `## 你需要关注的信息` | 按条目类型分块：每块是 `###` 标题，标题文字来自类型的 `label`，正文是该类条目的文本，块尾是该类型的 `hint`。`label` 为空的类型不进这一段 | user 段中段 |
| 条目时间 | 排队超过 5 秒的条目在正文前加 `[N 秒前]` 这类前缀 | 块内每行 |
| 丢弃记账 | 队列溢出时「其间还有约 N 件事没有记下」 | 分块段末尾 |
| 本轮步骤 | 五步任务清单 | user 段末尾 |
| 会话历史 | 本会话的往返记录，从事件日志投影 | 会话级 |

user 段分两部分：通用段只放不受事件类型影响的事实（在哪、多少血、周围有什么），分块段按这次触发的类型分别成块。同类型的多条条目合成一块，块序按首次出现。于是挨打触发的轮次看到 `[你受伤了]` 与「先看是谁打的、还危不危险」，主人说话触发的轮次看到 `[主人在说]` 与「主人等着回应」，每种触发机制都带自己的应对方向，不靠通用规则推。

动作结果不在这一段里：它的 `label` 为空，由事件日志投影成 `role: tool` 消息交给模型，与历史里其它工具结果同形。一个事件只有一种呈现方式。

`label` 与 `hint` 由子包在登记类型时给出，通用运行时不认识任何具体事件的含义。`label` 为空的类型（控制档 `end`）不交给模型。

一次调用会带走队列里所有可带的条目，因此一批里常混有不同时刻发生的事：调用进行期间到达的条目要等到下一次取件，最短间隔与同类型急件的重入窗口还会再推迟。状态是这一轮现读的，事件却是排队时发生的，两者可能互相矛盾（状态显示满血，积压的 `hurt` 说只剩 8 点）。条目正文前的相对时间前缀与 `[当前状态]` 上的说明共同给出先后关系：以状态为当前值，带前缀的条目是历史。

5 秒以下的条目不标时间，避免每行都是「刚刚」。前缀按条目的到达时刻与本轮取件时刻的差算，两者都取自单调时钟，不受系统时间调整影响。

状态数值保留原始数字并只在压线时括注方向，如「血量 8/20（偏低）」。血量与饱食度是角色在游戏里的属性，不是桌宠的生理感受，因此不译成「饿得肚子咕咕叫」这类现实身体描述。

本轮步骤清单写在 user 段末尾而不是系统提示里：它指示这一轮按什么顺序想，与静态规则分开，且不进 prompt 缓存的可变部分。

系统前缀逐轮不变，是 prompt 缓存生效的前提。桌面场景的窗口描述、需求提示、旧事提示都不注入。

模式切换写在系统提示里：一段说明当前在一起玩什么游戏、桌面上的身体暂不活动、动作经游戏下发。它是静态事实，会话开始到结束都不变，因此不会随时间失效，也不需要防裁剪机制。

身份段不能直接复用 `build_system_prompt`：它的 `_IDENTITY_GUIDE` 把身份固定为"桌面宠物，生活在电脑桌面上"（`pet/brain/prompts.py:51`），与游戏会话不符。游戏会话另写一份身份段，只取 `PET_PERSONALITY`、`PET_PERSONALITY_EXAMPLES`、称谓与说话规则这些配置，避开桌面场景的描述。两套提示的身份定义必须同源，否则会话里与桌面上的不是同一个角色。

### 9.4 上下文投影

游戏会话的历史由既有投影链路产出，不改投影算法。

| 环节 | 做法 |
|---|---|
| 事件来源 | `EventStore.load(session_id=游戏会话 id)`，只读本会话 |
| 投影 | 沿用 `projection.project()`，配额见 §9.6 |
| 调试快照 | 沿用 `_rebuild_context_snapshot()`，供面板查看 |

游戏会话不进 `Behavior` 的内存池：`_context` 是桌面场景的调试快照，游戏会话的事件写在独立 `session_id` 下，两者互不干扰。

### 9.5 会话结束的摘要写回

游戏会话结束后留一条摘要给桌面场景，避免"刚陪完游戏就全忘了"。

| 步骤 | 做法 |
|---|---|
| 进入时记录 | `PlaytogetherSession` 启动前记下当时的 `current_session_id()` 作为桌面会话 id，写 `meta_set("playtogether_parent", 桌面会话 id)` |
| 切换 | 调 `new_session()` 建立游戏会话，同时写 `meta_set("playtogether_active", 游戏会话 id)` |
| 起止通知 | 切会话前后各写一条 `system_note` 到两个会话：开局与收场。收场那条带时长，不足一分钟不带 |
| 结束触发 | `end` 控制条目执行完第 2 步后，在后台线程 |
| 跳过条件 | 会话时长低于 2 分钟不写摘要：太短的会话摘要价值低于一次调用的成本 |
| 摘要来源 | 游戏会话事件按文本摊平（`[User]` / `[Assistant]` / `[Tool result]` 逐行，工具结果截 2000 字），交一次模型调用 |
| 写回 | `append("summary", {...}, session_id=桌面会话 id)`，并 `meta_set("current_session", 桌面会话 id)` |
| 清理 | 删 `playtogether_active`，保留 `playtogether_parent` 供下次用 |
| 失败处理 | 摘要调用失败或为空则不写；不阻塞收场 |

起止通知与收场摘要分开：通知是无条件写的短句，摘要要模型生成且有跳过条件。通知让两边都能从自己的历史里看出这一局从哪里开始、在哪里结束；摘要承担跨会话的连续性。没有游戏会话时 `leave_session` 不写通知。

摘要只写 `EventStore`，不写 `MemoryStore`。理由：`MemoryStore` 是长期记忆，条目带重要性评分与去重，适合"用户喜欢喝什么"这类稳定事实；一次游戏流程的过程记录不是那个性质。若将来需要她长期记得"一起玩过什么"，应该由模型在会话内主动输出 `Memory` 行走桌面路径写入，而不是每次结束自动灌一条。

写回位置是桌面会话而不是游戏会话：摘要是给桌面场景读的，写进游戏会话等于留在没人读的地方。

### 9.5.1 会话内滚动摘要

会话进行中另外维护一份滚动摘要，让长局不必靠 `context_entries` 撑住全部历史。

| 项 | 取值 |
|---|---|
| 触发 | 每轮结算后检查未被摘要覆盖的事件，达到 `ROLLUP_TRIGGER_EVENTS = 40` 条即压一次 |
| 压缩范围 | 最旧的 30 条，留最近 `ROLLUP_KEEP_TAIL = 10` 条原文 |
| 边界 | 末尾未闭合的工具组不压，避免切断一次调用的记录 |
| 写回 | `append("summary", {...}, refs={"covers": [起, 止]}, session_id=游戏会话 id)` |
| 投影 | 覆盖区间内的原文由 `_covered_ranges` 隐藏，摘要作为 system 消息参与 `max_summaries` 配额 |
| 线程 | 模型调用在后台线程，不阻塞轮次结算 |

与收场摘要的分工：滚动摘要写进游戏会话，解决"局内记不住"；收场摘要写进桌面会话，解决"局后全忘"。两者共用 `flatten_events` 的摊平口径与同一份提示词。

事件总数不会无限增长：每次触发压掉 30 条，稳态在 `context_entries` 与触发阈值之间震荡。

会话中途崩溃时不写摘要：崩溃现场没有可信的结束状态。此时 `current_session` 停在游戏会话上，若不管，下次启动会从游戏会话重建上下文，表现为仍处于游戏会话，与桌面的启动预期不符。

恢复方式：启动时读一次 `playtogether_active`。该键存在说明上次未正常收场，把 `current_session` 切回 `playtogether_parent` 记录的值并删除该键；不存在则不做任何事。读取位置在 `PetAgent` 初始化完成后、`Scheduler` 启动之前，只有这一处读它。

### 9.6 窗口容量

`Budget` 的配额在游戏会话下只有两项独立取值，它们是该游戏私有配置的 `context_*` 两项，配置入口在游戏面板的运行参数区。

| 参数 | 桌面 | 游戏 | 理由 |
|---|---|---|---|
| `max_entries` | `CONTEXT_HISTORY_ENTRIES`（默认 15） | `context_entries`（默认 50） | 50 条约等于 25 轮决策；更长的连续性由会话内滚动摘要承担 |
| `max_tokens` | `CONTEXT_TOKEN_BUDGET`（默认 16384） | `context_tokens`（默认 32768） | 需要模型窗口至少 64K；余量给长工具结果 |
| `max_groups` | 按 `max_entries * 0.4` 派生 | 同桌面 | 与条数联动，见下 |
| `max_summaries` | 按 `max_entries * 0.2` 派生 | 同桌面 | 会话内滚动摘要的席位，见 §9.5 |
| `evict_before_ts` | `now - CONTEXT_HALF_LIFE_S` | 同桌面 | 早于边界的工具组在投影前滤掉 |

`_trim` 的实际行为与配额的分工需要说清：`max_entries` 只裁 dialogue，工具组按 `_GROUP_RATIO = 0.4` 独立派生（`projection.py:435`），token 超限时优先丢工具组、对话次之（`projection.py:447-455`）。因此配额的几项不是"先条数后 token"的串联，而是各管一摊。

**工具组配额与条数联动**：工具组上限从 `max_entries` 派生，不再单独配置。曾用固定 `context_groups = 40` 规避工具组 token 被低估的问题，但固定值在条数调小时比例倒挂（对话 10 条、工具组仍 40 组），且低估本身已在 `_Item.cost_text` 修正。派生后默认 50 条得 20 组。

配额依据实测：

| 项 | tokens |
|---|---|
| 系统提示 | 4376 |
| 工具 schema（12 个工具） | 3713 |
| 输出预留（`playtogether` 档，含 `_TOOLS_RESERVE`） | 8192 |
| 固定合计 | 16281 |
| 单轮历史（1 次工具调用） | 58 |

输出预留取 `budget.output_budget("playtogether", has_tools=True)`：基线 2048 加思考预留 4096 加工具预留 2048，封顶 `_CEILING = 8192`。

固定成本每轮都发，历史能拿到的就是窗口减去它。`context_tokens` 取 32768 对应总占用约 49000，要求模型窗口至少 64K。若模型窗口更小，投影超限会由供应商返回 400，此时按 `ProviderBadRequest` 处理，不做自动降级。

裁剪：游戏会话的条目数超过上限时按既有投影规则丢最旧的，不做特殊保留。这是有意的：游戏流程的早期步骤价值随时间下降，真正需要跨越保留的是会话结束时的摘要。

### 9.7 预算

`budget._MODES` 增加 `"playtogether": (2048, 4096)`。游戏会话的输出是短决策加台词，不需要更高档位。

## §10 配置

配置分两层，划分依据是**语义是否绑定具体游戏**：只有严格不与特定游戏绑定的键才进全局 `_KEY_META`，其余进该游戏子包的私有配置。存储位置不改变归属，读的人是通用运行时也不构成进全局表的理由。

### 10.1 运行时参数（全局）

进 `_KEY_META`，与 `SCHEDULER_*` 一类同级，由 `gen_docs.py` 生成到 `docs/reference/config.md`。

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `PLAY_BRIDGE_NODE` | str | `node` | node 可执行文件路径 |
| `PLAY_BRIDGE_DIR` | str | 空 | 桥目录；空时按包位置解析仓库内 `game-bridge/` |

两项都与具体游戏无关：桥进程的 node 路径与目录由所有游戏共用一份。

不设启用开关：托盘菜单点开某款游戏就是要玩这个游戏，面板的「开始」是唯一发起入口，多加一层勾选框只制造「点了开始却提示先去勾框」的失败路径。

### 10.2 游戏专属（子包私有）

不进 `_KEY_META`。每个游戏子包带 `config.example.json`，首次加载时复制为 `config.json`，后者进 `.gitignore`。这与 `pet/tools/<name>/config.example.json` 是同一套约定（`pet/tools/__init__.py` 的 `_ensure_tool_config()`）。

调用间隔、队列上限、上下文配额与三段节奏的量纲都依赖该游戏的事件密度与动作耗时，脱离具体游戏无法判断该调大还是调小，因此都在这里。

`pet/playtogether/minecraft/config.example.json`：

```jsonc
{
    "host": "127.0.0.1",
    "port": 25565,
    "username": "Koishi",
    "version": "",
    "auth": "offline",
    "reconnect_max": 5,
    "event_merge_ms": 2000,
    "event_urgent_ms": 1000,
    "min_turn_gap_ms": 3000,
    "inbox_cap": 200,
    "context_entries": 50,
    "context_tokens": 32768,
    "allow_commands": false,
    "wake_s": 2.0,
    "task_poll_s": 8.0,
    "idle_s": 20.0,
    "self_start_enabled": true,
    "self_start_interval_s": 30.0,
    "self_start_night_interval_s": 20.0,
    "self_start_max_interval_s": 120.0
}
```

| 键 | 默认 | 读取方 | 说明 |
|---|---|---|---|
| `enabled` | false | Python | 是否启用该游戏 |
| `host` | `127.0.0.1` | 桥 | 服务器地址 |
| `port` | 25565 | 桥 | 服务器端口 |
| `username` | `Koishi` | 桥 | bot 用户名 |
| `version` | 空 | 桥 | 协议版本；空则自动探测 |
| `auth` | `offline` | 桥 | 认证方式：`offline` 离线，`microsoft` 正版 |
| `auth_account` | 空 | Python | 正版登录账号；填了即走 `microsoft`，空则离线 |
| `reconnect_max` | 5 | 桥 | 桥侧重连上限 |
| `event_merge_ms` | 2000 | 桥 | 合并档事件的节流窗口 |
| `event_urgent_ms` | 1000 | 桥 | 急件档的合并窗口 |
| `min_turn_gap_ms` | 3000 | Python | 两次模型调用的最短间隔 |
| `inbox_cap` | 200 | Python | 会话输入队列上限条数 |
| `context_entries` | 50 | Python | 会话投影的对话条目上限 |
| `context_tokens` | 32768 | Python | 会话投影的 token 预算 |
| `allow_commands` | false | 桥 | 是否允许 `command` 执行服务器指令；白名单与选择器禁令见下 |
| `wake_s` | 2.0 | Python | 桥事件到达后到下一轮的最短延迟 |
| `task_poll_s` | 8.0 | Python | 动作在跑时的复查间隔 |
| `idle_s` | 20.0 | Python | 无事可做时的基础复查间隔 |
| `self_start_enabled` | true | Python | 是否允许自驱（§8.4） |
| `self_start_interval_s` | 30.0 | Python | 白天的自驱间隔；连续自驱逐次翻倍 |
| `self_start_night_interval_s` | 20.0 | Python | 夜里的自驱间隔，天黑时怪物多、需要更主动 |
| `self_start_max_interval_s` | 120.0 | Python | 自驱间隔翻倍的封顶 |

`allow_commands` 打开后，`command` 的边界由 `game-bridge/src/games/minecraft/commands.js` 决定：

| 规则 | 内容 |
|---|---|
| 白名单 | `give` `tp` `time` `weather` `summon` `locate` `effect` `enchant` `setblock` `list` `seed` |
| 选择器 | 除 `list` 外一律拒绝带 `@` 的参数 |
| 长度 | 200 字以内 |
| 回执 | 取指令后 300ms 内的全部消息，任一行命中失败措辞即判失败，原文进回执 |

`fill`、`kill`、`gamerule`、`op`、`ban` 不在白名单：区域填充走 `fill` op，它有 32 格上限；其余属于改服或影响他人的操作。

桥在 `spawn` 后用 `/seed` 探一次权限：`/seed` 无副作用且只有 OP 能用，回种子即 `allowed`，结果写进 `state.commands`。

键名不带 `MC_` 前缀：文件已经在 `minecraft/` 目录下，目录名表明了归属。接第二款游戏时它的配置照抄这个形状，键名相同也不冲突。

连接参数由子包在会话启动时拼成子进程环境变量交给桥。运行期改动需重启会话：节奏与配额在会话创建时读入适配器。

`gen_docs.py` 不扫描子包配置：它是游戏实现的一部分，与工具私有配置同等对待，不进 `docs/reference/`。

### 10.3 配置入口是面板

全局 `PLAY_*` 与子包私有配置的入口都在该游戏的会话面板（§5.6），不放桌宠设置页。

理由：`context_entries` 的量纲是"会话能记住多久"，`min_turn_gap_ms` 的量纲是"两次开口之间至少隔多久"，脱离具体游戏无法判断该调大还是调小。子包私有配置更是只对那款游戏有意义。

新增游戏时各自有面板与 `config.example.json`，配置不共享。

## §11 与现有模块的边界

### 11.1 复用

| 模块 | 复用方式 |
|---|---|
| `brain.llm_gateway` / `providers` | 直接调用，流式与失败重试沿用 |
| `brain.events.EventStore` | `new_session()` 隔离窗口、`append(session_id=...)` 写回摘要、`load(session_id=...)` 读本会话 |
| `brain.projection.project` | 游戏会话的历史投影沿用，只换 `Budget` 的配额值 |
| `tools.registry` / `tools.executor` | 游戏工具经它们注册与执行 |
| `tools.output` | 输出契约与投影沿用 |
| `config` | 全局 `PLAY_*` 登记进 `_KEY_META`；游戏私有配置由子包自管，不进全局表（§10） |

游戏会话不写 `MemoryStore`：摘要只落 `EventStore`（§9.5）。也不复用 `TOOL_CTX.speech`：它无条件发信号、无法拦截迟到台词，游戏会话经宿主注入的 `speak()` 播出（§3.8）。

### 11.2 不共用

| 模块 | 原因 |
|---|---|
| `brain.parsing` | `_TAGS` 与 `ACTION_NAMES` 校验指向桌面动作表，游戏输出另写一套，见 §9.2 |
| `brain.output.BehaviorOutput` | 字段集与桌面行为绑定，游戏会话用 `PlaytogetherSessionOutput` |
| `brain.context_builder` | 每种用途一套 prompt 拼装，游戏会话的上下文组成与它们都不同 |
| `brain.behavior` | 会话生命周期、模式矩阵、RLock 都不适用 |
| `BrainMixin._context` | 内存池是桌面场景的调试快照，游戏会话不写入，见 §9.4 |

### 11.3 让位（10 处判断）

细则见 §3.9，这里只列文件与检查点。

| 文件 | 检查点 |
|---|---|
| `pet/agent/scheduled_tasks.py` | `_autonomous`、`_unconsciousness`、`_brain_watchdog`（3 处） |
| `pet/agent/scheduled_tasks.py` | `_mood_check` 跳过 `apply_decay()`（1 处） |
| `pet/agent/pet_agent.py` | `trigger_once`、`_trigger_chat`、`_trigger_interact`、`_trigger_analyze`（4 处） |
| `pet/agent/pet_agent.py` | `_on_dock_changed` 静默（1 处） |
| `pet/brain/behavior.py` | `maintenance()` 跳过 `self._events.compact()`，否则会折叠正在进行的游戏会话 |

### 11.4 提取（一处）

| 文件 | 改动 |
|---|---|
| `pet/agent/pet_agent.py` | 从 `_on_brain_result` 提取"应用一次输出"的方法，供既有路径与 `PlaytogetherSession` 共用 |

提取的边界必须写清，否则会把桌面管线的状态带进会话路径。

**提取的部分**：台词播放（含 `speech_parts` 分流）、`conversation_store.add`、表情发射。这三样与桌面状态无关，游戏会话也需要同样的效果。

**不提取的部分**：

| 留在 `_on_brain_result` | 原因 |
|---|---|
| `_stop_loading()` 与状态机转 `IDLE` | 服务于 `_async_brain` 的线程模型，游戏会话不进入 `INTERACTING` / `AUTONOMOUS` |
| `add_assistant_turn` | 写的是桌面 `session_id` 的事件，游戏会话写自己的 |
| `reset_active_tool_groups` | 会话期间工具组按会话管理，不按轮 |
| `flush_summaries` | 桌面摘要队列走内存池淘汰；游戏会话的滚动摘要按事件日志触发，见 §9.5.1 |
| mood / vitals / memory 更新 | 游戏会话不产出这些字段 |
| `action_batch_started` 与 `_emit_action` | 游戏会话没有桌面动作 |

提取后的方法签名只接收输出对象，不读 `self.state_machine`、不读 `self._thread`。这是"行为不变"的可验证判据：既有路径调用它前后，状态机与线程状态都不该有差异。

### 11.5 不碰

`Scheduler` 的间隔与暂停、`PetState` 的取值、`Behavior` 的模式矩阵与锁、`ToolExecutor` 的超时语义、`pet/game/` 的回合制游戏。实时会话不进入这些路径，因此不需要为它们增加实时语义。

### 11.6 串行标记与工具批抽取

`ToolDef` 增加 `serial: bool = False`，`register(..., serial=True)` 声明。`tool_loop` 与游戏会话的调用批都读该标记，删除 `_SERIAL_PREFIXES` 硬编码。既有 `game` 与 `pixel_art` 注册处补声明，行为不变。

查找路径要写清：`tool_calls_map[idx]["name"]` 是 `工具名__方法名` 全名（如 `minecraft__goto`），查 `serial` 必须先按 `__` 拆出工具名：

```python
tool_name = full_name.split("__", 1)[0]
tool = TOOL_REGISTRY.get_tool(tool_name)
serial = bool(tool and tool.serial)
```

未注册的工具按 `serial=False` 处理，不抛异常：`ToolExecutor` 已经在执行阶段返回 `unknown_tool`，串行判定不必重复报错。

### 11.7 抽出工具批执行函数

`run_tool_loop` 不与游戏会话共用。它的外层循环、终止条件与提示词都是按"一次有界决策"写的，与游戏会话的外层循环语义不同：

| | `run_tool_loop` | 游戏会话的 `turn` |
|---|---|---|
| 终止条件 | 模型不再返回 `tool_calls` | 队列里没有 `wantsAnswer()` 的条目 |
| 每轮开始时 | 直接调模型 | 先从队列取件、注入 |
| 轮次上限 | `max_rounds` | 无上限，靠急件判定与两道频次闸 |
| 返回 | `BehaviorOutput` | `PlaytogetherSessionOutput` |

另有两处写死的提示词带桌面语义（`pet/brain/tool_loop.py:187-200`）：回忆衔接那句要求"不必再输出 Memory 行"，最终轮那句要求输出 `Summary+Speech+Action`。游戏会话不产出 `Memory` 与 `Action`，这两句直接注入会给出错误引导。

因此共用的是**内层那一批**，抽成 `pet/brain/tool_batch.py`：

```
execute_tool_batch(calls, executor, session, ...) -> list[RenderedResult]
  ├─ 派发     并行或串行，读 ToolDef.serial
  ├─ 执行     校验参数、跑 handler、校验输出契约、渲染失败视图
  ├─ 记账     写成 tool_call / tool_result 事件
  └─ 返回     每条结果与它的渲染文本
```

`run_tool_loop` 改为调用它，其对外行为不变。游戏会话也调用它，但自己写外层循环。

抽出的必要性主要在记账：`_record_tool_events` 把调用写成 `tool_call` / `tool_result` 事件（`pet/brain/tool_loop.py:255-277`），投影靠它把工具组还原成消息。游戏会话若各写一套，这一步很容易漏，症状是模型反复做同一个动作，因为它不知道自己已经做过。

提示词不共用：两套外层循环各自持有自己的注入文本，`execute_tool_batch` 不产生任何面向模型的话。

## §12 风险与限制

| 风险 | 说明 | 应对 |
|---|---|---|
| Node 依赖 | `game-bridge/` 需 `npm install`，用户环境须有 Node | 沿用工具目录的依赖自装模式，首次启用时安装并写标记；安装输出不进就绪行，就绪行只认带固定前缀的那一行 |
| 两套输出规范 | 桌面与游戏各一套，字段语义不一致时人格表现可能分裂 | 身份段与台词通道同源；两套规范的差异只在动作与数值两项，见 §9.1、§9.3 |
| 两套决策路径 | 桌面走 `Behavior`，游戏走 `PlaytogetherSession` | 会话摘要写到桌面会话（§9.5）保证回到桌面后仍有连续性 |
| 无轮次上限 | 世界一直有事件时可持续运行 | 急件判定、调用间隔与同类型重入窗口共同控制频率（§3.5、§7.7）；自驱另有退避与翻倍封顶（§8.4） |
| 自驱推高成本 | 没人说话时也会按间隔调模型 | 三道闸（退避、让位、到点）加间隔翻倍封顶；`self_start_enabled` 可整项关掉 |
| 自驱喧宾夺主 | 事件高峰期间自驱排队，事后补跑一串 | 事件入队即清掉待跑的自驱并把间隔归零，不补跑 |
| 急件推高成本 | 战斗场景每条事件都唤醒 | 1 秒短窗合并、`min_turn_gap_ms` 与同类型急件重入窗口 |
| 切断不是真取消 | `llm_gateway` 无取消接口，在飞请求照跑照计费 | 令牌作废与迟到回调丢弃；迟到的台词由会话结束标记拦截（§3.8） |
| 摘要延迟写回 | 摘要在后台生成，桌面场景可能先开始自主行动 | 摘要用途是"下次聊天时知道玩过什么"，不是立刻影响下一轮（§5.4） |
| 桥崩溃 | Node 进程异常退出后失去控制面 | `PlaytogetherBridgeProcess` 监听退出，非主动关闭立即收场，随即回到桌面模式 |
| 无视觉输入 | 桥不提供画面 | 观察全文本；不为此引入桌面截图 |
| 大范围方块扫描 | 48 格全量扫描 114ms，范围再放大会到秒级 | 靠采样与缓存压住成本：`surveyOf` 按步长采样、20 秒缓存，`state` 命中缓存 1ms；不靠换语言，见 §14 技术选型 |
| 协议约束 | 不能往 `tool_calls` 与结果之间插 user 消息 | 抢占只在工具批结算后；切断是唯一的立即中断 |
| 队列上限丢弃 | 长时间无人取件会丢最老的捎带条目 | 记账并在取件时如实补一句 |
| 工具组 token 低估 | 记账只看台词时估算偏小 | 已修：`_Item.cost_text` 计入参数与结果正文，工具组按条数派生（§9.6） |
| 指令越权 | 一条指令能波及全服或改服 | 默认关闭；白名单不含 `fill`/`kill`/`gamerule`/`op`/`ban`；拒绝 `@` 选择器；失败回执原文进对话 |
| 游戏窗口裁剪 | 超过 `context_entries` 时丢最旧条目 | 不作特殊保留：早期步骤价值随时间下降，跨会话连续性由结束时的摘要承担 |
| 会话中途崩溃 | `current_session` 停在游戏会话 | 两个 meta 键配对写入，启动时据 `playtogether_active` 切回（§9.5） |
| 正版登录 | `auth: microsoft` 走设备码，面板点「登录」后由 `login.py` 拉起脚本并打开浏览器 | 桥是隐藏子进程，设备码不能在会话里弹；token 缓存在 `app_dir()/minecraft_auth`，启动时静默复用，失效时经 `bridge_error` 提示重登录 |
| 账号安全 | 桥承载账号凭证 | 只绑回环、token 经环境变量传递、正版缓存目录排除出版本控制、离线模式下无凭证外泄风险 |

## §13 落地顺序

阶段 1 先建包并同步架构文档，因为 `tests/test_docs.py::test_architecture_describes_every_package_and_module` 要求每个 `pet/*/` 出现在 `architecture.md` 里，包一建好该项就会失败。

`pet/playtogether/` 的内核模块（`input_queue` / `input_types` / `session` / `session_window` / `playtogether_output` / `bridge`，以及 `<game>/__init__.py` 与 `<game>/core.py`）不得在顶层导入 Qt，也不得导入同包的 `qt_host` 与 `<game>/panel.py`，阶段 1 就要过 `ARCH001`、`ARCH005`、`ARCH009`。

| 阶段 | 内容 | 验收 |
|---|---|---|
| 1 | 建 `pet/playtogether/` 骨架 + `architecture.md` 补模块说明 + `input_queue` / `input_types`：条目、投递档自检、墙、急件判定、取件口 + `get_playtogether_session()` 惰性工厂 | `pytest tests/test_docs.py` 与 `pytest tests/test_architecture_contracts.py` 通过；单测覆盖档位声明可推出全部行为、有急件时取件必非空、超限如实记账 |
| 2 | `session.py`：run、hold、`pump`、单步异步边界、调用间隔的定时器闭环；`qt_host.py` 的 `dispatch` / `schedule` 注入 | 单测覆盖急件开轮、非急件不开轮、两道间隔未到不开、停摆时 `pump` 无输出、run 内不重入、失败重试一次 |
| 3 | 输出规范：`playtogether_output.py` 的 `PlaytogetherSessionOutput`、标签解析、身份段与输出规范段 | 能解析出合法 `PlaytogetherSessionOutput`；未知标签被忽略而非报错 |
| 4 | 输出落地：台词与表情的应用方法提取、`_on_brain_result` 改为调用它；台词走注入的 `speak()` 而非 `TOOL_CTX` | 既有测试全绿；提取前后状态机与线程状态无差异 |
| 5 | 上下文隔离：`context.py` 的 `new_session()` 切换、两个 meta 键、投影独立配额、启动恢复 | 游戏事件不进桌面投影；配额生效；模拟崩溃后能切回 |
| 6 | 会话结束：先释放在主线程（关桥、切回、注销），摘要后台生成后写回 | 结束后桌面会话多一条 `summary` 事件；结束调用不阻塞主线程；摘要失败不影响收场 |
| 7 | `game-bridge/`：WS 服务端、握手与错误码、四类消息、就绪行（不混安装输出）、分档节流；Python 侧 `bridge.py` 的 `PlaytogetherBridgeProcess` / `PlaytogetherBridgeClient` | 桩桥完成 `call` 往返与 `event` 接收；三种握手失败各有错误码；急件合并生效 |
| 8 | 能力发现转工具注册；抽出 `pet/brain/tool_batch.py` 的 `execute_tool_batch()`，`run_tool_loop` 改为调用它；`serial` 标记与查找路径；`:minecraft` 命令的 `start` / `stop` 方法与会话后禁用 | 桩桥上报的 op 自动成为工具；`run_tool_loop` 对外行为不变（既有测试全绿）；全名拆分查 `serial` 正确；会话结束后游戏工具不出现在桌面工具表 |
| 9 | `game-bridge/src/games/minecraft/`：mineflayer 接入、任务执行、状态缓存、本地反射、重连 | 本地局域网服中能连、能移动、能挖、断线能重连 |
| 10 | `minecraft/core.py`：观察字段、节奏、收场 | 完整会话跑通，事件唤醒生效 |
| 11 | `minecraft/panel.py`：四区域面板、运行期禁用设置、开始与结束；`minecraft/__init__.py` 的工具与命令登记；配置项登记；`setup` 脚本 | 面板能起会话与改配置；运行期设置区禁用；`ARCH005` 通过 |
| 12 | 让位判断（10 处，含 `maintenance`） | 用户输入改道后不进 `Behavior`；看门狗不误杀；`maintenance` 不折叠游戏会话 |
| 13 | 文档收尾：`gen_docs.py` 与 `pytest tests/test_docs.py` 双通过 | 两项命令退出码均为 0 |
| 14 | 自驱：`input_types` 的 `priority` 与 `self_start`、`session` 的退避与翻倍、适配器自驱四项、`Goal` 回读写回 | 单测覆盖事件让位、退避、间隔翻倍与封顶；面板快照带自驱状态 |
| 15 | 生存与连续作业：`state.danger`（岩浆、水、氧气、敌对生物、装备）、反射层补岩浆/溺水/怪贴脸、`owner_hurt` 事件、`wishes.py` 心愿表与适配器两项钩子 | 反射分支逐个验证；心愿按优先级挑、达成即移除；`Goal` 记在心愿上 |
| 16 | 农业与建造 op：`till` / `plant` / `harvest` / `breed` / `fill`，抽出可复用的 `placeAt`，异步 `task_done` 带上任务体自己的结果文案 | 真服端到端：开垦/播种/收割/喂食给出明确前置缺失说明；`dig` 挖空后 `fill` 填回，背包与方块都对得上 |
| 17 | 视野分层：`survey` 采样与 `state.wide` 地带画像，`farm` 缓存，附近实体范围提到 24 | 采样 48 格 25ms、`state` 命中缓存 1ms；心愿文案按画像切换 |
| 18 | 服务器指令：`command` 白名单与选择器规则、回执判定、`/seed` 权限自检、面板开关 | 真服：`/seed` 判可用、`/give` 成功、无效物品与不存在玩家失败并带原文、`/kill @e` 与 `/fill` 被拒；指令回执不再被当成玩家发言打断 |

阶段 1、2 不依赖网络、Node 与模型调用，可独立验证，这是本设计核心假设的成立条件。

## §14 未决

| 问题 | 现状 | 需要 |
|---|---|---|
| 开轮条件 | 只认急件；同类型重入窗口由游戏适配器给（Minecraft：`hurt` 5 秒、`targeted` 10 秒） | 攒批档位在恒急类型占满的类型表上没有消费者，删掉；重入窗口按实测挨打频率调 |
| 事件节流窗口 | 合并档 2000ms、急件档 1000ms | 按刷屏程度调整 |
| 调用间隔 | `min_turn_gap_ms` 取 3000 | 按模型实际延迟调整 |
| 游戏窗口容量 | `context_entries` 取 50、`context_tokens` 取 32768 | 按实测任务长度与模型窗口调整 |
| 面板细节 | 四区域划分已定，控件与布局已落地 | 按实际使用调整 |
| 自驱成本曲线 | 自驱轮与事件轮同配额、同工具轮次上限 | 实测后再给自驱轮单独的小配额与更少的工具轮次 |
| `request_interact` | 仍推 `AMBIENT` 的 `tick`，不唤醒模型 | 用途已被自驱覆盖，可删掉或改走自驱 |
| 蓝图建造 | 没有可用插件：`mineflayer-schematic` 已不存在，`mineflayer-builder` 停在 2022 年且依赖 pathfinder 的 GitHub 分支；`prismarine-schematic` 只是 .schem 读写库 | 需要时自建薄建造器：`prismarine-schematic` 解析 + 现成的逐块放置，再加一个面板选文件的入口 |
| 多模态接入 | 正版经设备码登录，缓存进 `app_dir()` | 缓存失效时需重新点面板的「登录」 |

### 技术选型：不引入原生模块

方块检索全部留在 JS，不引入 C++/Rust 原生层。实测依据（256³ 体素数组，48 格范围 91 万格，取五次最快）：

| 实现 | 耗时 |
|---|---|
| JS 对象数组，模仿 mineflayer 的方块对象 | 11.1ms |
| JS 紧凑数组 `Uint16Array` | 2.2ms |
| C++ 紧凑数组（DLL + FFI 调用） | 1.6ms |

同一份数据上，换成紧凑数组快 5 倍，再换成 C++ 只快 1.4 倍；扫描范围放大到 1677 万格时 C++ 是 1.8 倍。真实 `findBlock` 的 114ms 主要花在区块索引与 `Block` 对象构造，不在循环本身。

若将来引入，替换范围限于四个位置：`perception.surveyOf`、`util.findNearestBlock`、`actions.collect` / `harvest` / `bonemeal` 里的 `findBlocks`。前置条件是常驻体素镜像加 `blockUpdate` 增量同步，否则每次查询仍要遍历区块，省不下主要开销。不接管协议解析、物理仿真与寻路 - 这三块与 mineflayer 的 world 强耦合，搬走等于 fork。

### 实现状态

全部十二个阶段已实现并提交在 `feat/playtogether-session` 分支。与设计稿的两处偏差，均由既有架构红线决定：

| 项 | 设计稿 | 实现 | 原因 |
|---|---|---|---|
| `qt_host.py` 的 Qt 导入 | 顶层导入 Qt | 顶层不导入，`QObject`/`QTimer` 由 `pet/app.py` 注入 | `ARCH005` 放行名单只有 `pet/ui/`、`pet/app.py` 与 `<game>/panel.py` |
| `BrainMixin` 的事件访问 | 未提及 | 新增 `events` 公开属性 | `ARCH006` 禁止跨对象读私有字段 |

另有一处执行中发现的约束，已写入 `docs/architecture.md`：`pump()` 的单步必须先取件再交给模型，
否则同步派发下急件不消失，循环不会收敛。

阶段 14（自驱）后补实现并写入本章程：`self_start` 作为第五个内置类型与 `priority` 字段（§6.1）、自驱三道闸与间隔翻倍（§8.4）、`Goal` 回读写回（§8.4）、Minecraft 侧的四个自驱钩子与四个配置键（§10.2）。

阶段 15（生存与连续作业）后补：`state` 增加 `danger` 段（岩浆、水与氧气、敌对生物、装备）、反射层补岩浆浇水与溺水上浮与怪贴脸应对、`owner_hurt` 事件、`wishes.py` 心愿表与适配器的 `self_start_wishes` / `wish_done` 两项钩子（§8.5）。`Goal` 的存放位置从会话字段改为当前心愿的 `note`：换一条心愿就换一份打算。

已定并写入本章程：上下文窗口按 `session_id` 隔离、模式切换写在系统提示（§3.3）；游戏会话用独立输出规范，`Memory` 与 `Action` 不定义（§9.1）；`Goal` 拼进 `summary` 而非扩展字段白名单（§6.3）；结束时摘要写到桌面会话且只写 `EventStore`（§9.5）；只有 `end` 一种终止语义（§5.4）；一起玩独占 `pet/playtogether/`，每款游戏一个子包，业务文件零 Qt、`<game>/panel.py` 带 Qt，与 `pet/tools/<name>/` 同形（§4.1、§4.2）；面板自己承担发起、配置、状态与开始结束，适配器不描述界面（§5.6、§8.1）；`pump` 只在主线程执行且 run 是单步异步状态机（§3.6）；`min_turn_gap_ms` 与同类型急件重入窗口是两道频次闸（§3.5、§7.7）；会话结束后立即回到桌面模式（§5.5）；只有用户能结束会话（§5.4）；配置入口是游戏面板（§10.3）；工具批执行抽成共享函数，外层循环各写（§11.7）。
