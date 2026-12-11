# 一起玩运行时设计

> 长活会话运行时：单队列收全部输入，单推进点 `pump()` 驱动决策，游戏经本地 WS 控制桥接入，一款游戏一个子包。会话期间桌面管线让位，结束后摘要写回桌面会话。

## §1 定位与范围

### 1.1 运行前提

一次实时交互与一次有界决策的差别在结构，不在频率。

| 前提 | 含义 | 对应机制 |
|---|---|---|
| 持续在场 | 会话跨越任意多次模型调用 | `PlaytogetherSession` 与会话同生命周期，不挂在单次请求上 |
| 事件驱动 | 决策由发生的事触发 | 输入队列与急件判定，定时器只负责让推进点重新看一眼 |
| 可抢占 | 新输入在安全边界插入 | 插话只在工具批结算之后进入下一次模型调用 |
| 成本受控 | 不能每条事件都调模型 | 投递档分流：玩家话语恒急，旁听不唤醒，同类急件设重入窗口 |

### 1.2 不做的范围

| 项 | 说明 |
|---|---|
| 不改造桌面管线 | `Scheduler`、`Behavior`、`PetState` 不增加实时语义，会话期间整体让位 |
| 不使用 MCP | 控制桥是自定的四类消息协议 |
| 不做画面理解 | 观察来自桥的结构化状态；`view` 工具用体素采样渲染图片，不截游戏窗口 |
| 不做多会话 | 同一时刻只有一个 `PlaytogetherSession`，一个桥实例只服务一条 WS 连接 |
| 不做暂停与恢复 | 会话只有运行与结束两种状态，中途想停就结束 |
| 不做多 bot 编队 | 一个桥进程对应一个游戏账号 |
| 不做通用 Node 守护 | 桥由 Python 按需拉起，会话结束即关闭，父进程退出后桥自行收场 |

## §2 结构

### 2.1 目录

```
game-bridge/                      Node 侧，独立 npm 包
├── package.json                  ws、mineflayer 及插件
└── src/
    ├── index.js                  入口：命令行参数、环境变量、就绪行、退出清理
    ├── server.js                 WS 服务端：单连接、握手、op 路由、事件广播与节流
    ├── protocol.js               四类消息的格式与校验、错误码、就绪行前缀
    ├── throttle.js               按档位合并事件
    ├── log.js                    stderr 日志格式
    ├── runtime/
    │   ├── context.js            RuntimeContext：bot、state、settings、emit、脚本状态
    │   └── op.js                 op 基类：状态、超时、取消与回执
    └── games/
        ├── registry.js           游戏名到实现的登记表
        ├── stub.js               测试桩：三个 op，含一个模拟异步任务的 goto
        └── minecraft/
            ├── index.js          组装与连接生命周期，导出 name/catalog/connect/disconnect/call
            ├── ops.js            op 注册表：名称、参数、超时、用途与参数校验
            ├── ops/              每个 op 一个继承 Op 的类，按查询、移动、方块、流体、工作方块、农业、生存、脚本、村民、体素切分
            ├── events.js         bot 事件到事件名的映射与分档表，以及各事件的去重键
            ├── perception.js     状态缓存、危险段、农事段、广域地带画像
            ├── snapshot.js       八块环境快照 env_snapshot
            ├── reactions.js      本地反射弧
            ├── primitives.js     动作公共件：放置、采集、拾取、作物判定、手势常量
            ├── navigation.js     寻路公共件：卡住判定、停滞开门、视线避让、分段探索、水中脱困与走不到的诊断
            ├── running.js        脚本与身体的停止入口
            ├── script.js         脚本子进程的启动、IPC、取消与回执
            ├── script_sandbox.js 脚本沙箱：注入 bot、log、sleep
            ├── wait.js           wait op 的条件编译与轻量快照
            ├── commands.js       服务器指令白名单、选择器禁令与 OP 自检
            ├── recipes.js        合成树推演
            ├── login.js          正版登录子进程
            └── util.js           坐标、名字、错误消息与寻路等待

pet/playtogether/                 一起玩运行时，一个包收全部
├── __init__.py                   会话与宿主单例：get_playtogether_session / init_playtogether_session
├── wiring.py                     装配：注入依赖、起止窗口、轮次记录、滚动摘要、LLM 调用
├── launcher.py                   会话发起与收场：依赖检查、桥拉起、适配器装配
├── playtogether_catalog.py       游戏登记表与私有配置读取
├── adapter.py                    游戏适配基类
├── input_types.py                投递档枚举、类型登记表、四个系统内置类型
├── input_queue.py                队列：条目、急件、控制条目墙、取件口
├── session.py                    会话内核：pump、run 边界、hold、插话、自驱、结束
├── turn.py                       单轮计算：拼上下文、工具轮次、输出解析
├── session_window.py             会话窗口切换、启动恢复、滚动摘要与结束摘要
├── playtogether_output.py        PlaytogetherSessionOutput 与标签解析
├── playtogether_prompts.py       系统提示分段与 user 段标题
├── bridge.py                     桥子进程、WS 客户端、握手与事件分发
├── bridge_install.py             桥依赖安装的进度通道
├── qt_host.py                    Qt 边界：定时器、跨线程派发、会话持有
├── desktop_yield.py              让位判定 session_active()
├── activity.py                   面板活动流水，环形缓冲 200 条
├── plan.py                       计划表，按游戏名持久化到 pet.db
└── minecraft/
    ├── __init__.py               登记工具载体、命令、22 个输入类型与该游戏条目
    ├── core.py                   MinecraftAdapter：观察、场面文本、节奏、挂起、收场
    ├── emergencies.py            生存危机表与注入块
    ├── tools.py                  会话期方法 script/cancel/view/guidance 的登记与移除
    ├── minecraft_prompt.py       系统提示游戏块、op 清单、事件分块标题、紧急事项文案
    ├── guidance.py               读取 guidance_docs/*.md 提供操作指引
    ├── guidance_docs/            按主题拆分的操作指引正文
    ├── voxel_view.py             体素快照渲染成 PNG
    ├── login.py                  设备码登录子进程与缓存目录
    ├── style.py                  面板样式常量
    ├── panel.py                  该游戏的会话面板
    └── config.example.json       私有配置模板
```

`game-bridge/` 的内部切分见 [游戏桥分层](2026-11-29-game-bridge-layering-design.md)，本篇只定协议与调用语义。

### 2.2 模块职责与 Qt 边界

| 模块 | 职责 | 顶层 Qt | 接新游戏时 |
|---|---|---|---|
| `input_queue` / `input_types` | 队列、投递档、急件判定 | 否 | 不改 |
| `session` | 推进、run 边界、hold、插话、自驱 | 否 | 不改 |
| `turn` | 单轮计算与工具轮次 | 否 | 不改 |
| `session_window` | 会话切换、启动恢复、摘要 | 否 | 不改 |
| `playtogether_output` / `playtogether_prompts` | 输出解析、系统提示分段 | 否 | 不改 |
| `bridge` | 子进程、WS、握手、事件分发 | 否 | 不改 |
| `bridge_install` | 桥依赖安装进度 | 否 | 不改 |
| `wiring` / `playtogether_catalog` / `launcher` | 接线、登记、发起与收场 | 否 | 不改 |
| `adapter` | 游戏适配契约 | 否 | 不改 |
| `plan` / `activity` / `desktop_yield` | 计划、活动流水、让位判定 | 否 | 不改 |
| `qt_host` | 定时器、派发、会话持有 | 是 | 不改 |
| `<game>/__init__.py` | 工具、命令与输入类型登记 | 否 | 新写 |
| `<game>/core.py` | 适配器实现 | 否 | 新写 |
| `<game>/tools.py` | 会话期方法 | 否 | 新写 |
| `<game>/minecraft_prompt.py` | 提示文本与事件分块；名字随游戏改，Minecraft 用 `minecraft_prompt.py` | 否 | 新写 |
| `<game>/panel.py` | 设置与操作面板 | 是 | 新写 |
| `game-bridge/src/games/<game>/` | 该游戏的 op、感知、事件、反射 | 不适用 | 新写 |

`ARCH005` 放行 `pet/ui/`、`pet/app.py` 与路径恰四段且末段为 `panel.py` 的文件，因此 `<game>/panel.py` 可以导入 Qt，其余业务文件必须保持零 Qt。`ARCH009` 要求单例走惰性工厂：会话与宿主分别由 `get_playtogether_session()` 与 `get_playtogether_host()` 取，不在模块顶层构造。

`qt_host.py` 是唯一带 Qt 的通用文件，由 `pet/app.py` 装配处按需导入；`QObject`、`QTimer` 经构造参数注入，`qt_host` 顶层不导入 Qt。

### 2.3 为什么独立成包

| 位置 | 不适用的原因 |
|---|---|
| `pet/tools/<name>/` | 工具目录的单位是一次工具调用；一起玩是持续会话，推进与调度不属于工具层 |
| `pet/game/` | 那里是回合制小游戏，靠 `wait_event` 阻塞等落子；一起玩无回合、事件驱动 |
| `pet/ui/` | 界面层；会话内核的队列与推进逻辑必须保持零 Qt |

## §3 线程与推进

### 3.1 线程归属

`pump()` 只在 Qt 主线程执行。`_pumping`、`_again`、队列与 `_busy` 都是无锁字段，跨线程访问即数据竞争。

| 来源 | 原生线程 | 到主线程的方式 |
|---|---|---|
| 桥 WS 的 `event` 推送 | WS 读线程 | `on_event` 回调里调注入的 `dispatch(...)`，只入队不阻塞 |
| 桥 WS 的 `reply` 唤醒 | WS 读线程 | 经 `reply_waker` 排进待办，保证先到的事件处理完再唤醒；等方是主线程时就地唤醒，见下方 |
| 用户输入（聊天窗、面板、终端命令） | Qt 主线程 | 直接 `push()` 后 `pump()` |
| 宿主定时器 | Qt 主线程 | `QTimer` 直接调 `session.tick()` |
| 模型与工具回调 | 工作线程 | 结果经 `dispatch` 回主线程，再核对 `run_id` |

`PlaytogetherSessionHost` 的派发实现：`dispatch(callable)` 把回调追加进待办列表，30 毫秒的 `QTimer` 在主线程清空该列表；`schedule(delay, callable)` 在主线程建一次性 `QTimer`，非主线程调用时先转派发。定时推进的基础间隔 20 秒，会话每次 `tick()` 返回的秒数会重设下一次间隔。启动时首次间隔取 `session.next_wake()`，有首轮自驱待办时按它提前唤醒，不再固定等满 20 秒。

回执唤醒不能无条件排队：等方阻塞在主线程时，排空本身也跑不起来，会等满超时。`call()` 记下发起线程是否为主线程，是则 `_on_message` 就地 `set()`，否则交给 `reply_waker`。主线程的 `tick()` 走缓存快照，不再发起桥调用，这条分支是防回归用的兜底。

### 3.2 推进点

`pump()` 是唯一推进点，不递归，停摆时不产生日志。

```python
def pump(self) -> None:
    if self._pumping:
        self._again = True
        return
    self._pumping = True
    try:
        while True:
            self._again = False
            if not (self._step() or self._again):
                break
    finally:
        self._pumping = False
```

`_step()` 的判定顺序固定：

```python
def _step(self) -> bool:
    if not self._active:
        return False
    if self._run_controls():        # 控制条目先于事件轮次
        return True
    if self._busy:                  # 在途时只搬运插话
        self._steer_urgent()
        return False
    if not self.hold and self._can_start_run():
        self._start_run()
        return True
    return False
```

控制条目先执行，因此结束会话不必等当前这一轮跑完。在途期间新到的急件搬进插话箱，等本次模型调用结束、工具批结算后，由 `turn` 在下一次模型调用前取走。

三条性质：

| 性质 | 表现 |
|---|---|
| 不递归 | 圈内再来的推进请求只置 `_again`，由同一圈接着走，调用栈不随步数变深 |
| 停摆静默 | 只有真正开轮或执行控制条目时写活动流水 |
| 幂等 | 急件判定只读队列状态，重复调用答案一致 |

### 3.3 开轮条件

`_can_start_run()` 依次过三道判断，都返回真才开轮：

| 判断 | 内容 |
|---|---|
| 有没有开轮理由 | 墙之前有 `PRIORITY_EVENT` 急件；没有事件急件时看 `PRIORITY_SELF` 急件 |
| 两次调用间隔 | 距 `_last_turn_at` 达到 `min_turn_gap_ms` |
| 同类急件重入窗口 | 按 `adapter.urgent_gap_ms(type)` 计算，窗口内的同类急件不开新轮 |

间隔未到时排一次性定时器（`_gap_pending`），重入窗口未走完时另排一条（`_urgent_pending`），两条定时器各只排一条，到期调用 `pump()`。没有“结束会话时补排定时器”的路径：间隔与窗口的唤醒都由这两处负责。

### 3.4 在途插话

| 环节 | 实现 |
|---|---|
| 搬运 | `_steer_urgent()` 从队列取墙之前的 `PRIORITY_EVENT`、`urgent`、`joins=ANY_CALL` 条目，追加进 `_steering` |
| 取件 | `turn` 每次模型调用前调 `take_steering(token)`；非在途或令牌失效返回空，条目留在箱里 |
| 归还 | `_set_busy(False)` 时把没用上的条目 `restore()` 回队列，已用掉的序号从事件映射里删掉 |

## §4 会话状态

### 4.1 依赖注入

`PlaytogetherSession` 的构造参数全部可替换，测试用同步替身即可跑完整流程，不依赖 Qt。

| 参数 | 作用 |
|---|---|
| `dispatch` | 把回调排到主线程；缺省直接调用 |
| `schedule` | 延迟执行一次；缺省不执行 |
| `inbox` | 输入队列；缺省按适配器上限新建 |
| `min_turn_gap_ms` | 两次模型调用最短间隔；缺省取适配器配置，再缺省 3000 |
| `now` | 单调时钟 |
| `speak` / `show_emotion` | 台词与表情播出 |
| `finish` | 收场回调，参数是结束原因 |
| `adapter` | 游戏适配器 |
| `turn` | 单轮计算入口 |
| `record_turn` / `record_entry` / `record_completion` | 写事件日志；`record_completion` 绑工具上下文的完成接口 |
| `run_in_background` | 后台线程派发，模型调用、摘要与桥释放都走它 |
| `busy` | 在途状态回调，桌面用加载粒子 |

### 4.2 发起与收场

发起由面板或终端命令触发，顺序如下：

| 步骤 | 动作 |
|---|---|
| 1 | `launcher.start_playtogether()` 检查是否有过期回合、会话是否已激活、运行时是否已装配 |
| 2 | 读该游戏私有配置，建适配器，`session.use_adapter()` 与 `wiring.use_adapter()` |
| 3 | `check_dependencies()` 校验 Node、npm 与 `node_packages`、`python_modules` |
| 4 | 校验桥目录存在，调 `adapter.preflight()` |
| 5 | `wiring.begin()` 切到游戏会话窗口，写开局通知，记下父会话 |
| 6 | 回收遗留桥进程，拉起桥子进程并等就绪行 |
| 7 | WS 握手，等 `ready` 事件取得 op 清单 |
| 8 | `adapter.attach_tools(client)` 登记会话方法，`wiring.mark_started()` 记摘要起点，`session.attach()` 开始推进 |

`session.attach()` 记录桥进程与客户端，把 `client.on_event` 指向 `on_bridge_event`，再调 `start()`：清空 hold 与自驱状态，读回该游戏的计划，启停定时器。

`end(reason)` 的顺序：

| 顺序 | 动作 |
|---|---|
| 1 | 作废当前轮令牌，调桥的 `cancel`，结束在途状态 |
| 2 | 清两种 hold，`_active=False`，清间隔与探测计数 |
| 3 | 清本轮条目与插话，清空队列 |
| 4 | 断开 WS 客户端、关闭桥子进程、摘掉会话方法，后台执行 |
| 5 | 关闭计划库连接，停定时器 |
| 6 | `reason` 非空时调 `finish(reason)`，由 `wiring` 切回桌面会话并在后台写摘要 |

`shutdown()` 等于 `end(reason="")`：进程退出时不写摘要，只释放资源与切回桌面会话。

### 4.3 一轮的边界

`_start_run()` 在开轮时一次做完：记 `_last_turn_at`、置在途、`run_id` 自增、生成新令牌、取件、记历史跳过段、判本轮是否自驱、取丢弃记账、记同类急件时刻、写活动流水，然后把计算交给工作线程。

| 状态 | 含义 |
|---|---|
| `_busy` | 有模型调用或工具批在跑 |
| `_run_id` | 当前轮编号，异步回调据此判断是否仍属于本轮 |
| `_run_token` | 本轮的协作式取消令牌，工作线程在模型调用前与工具批后检查 |
| `_entries` / `_skip` / `_note` | 本轮取走的条目、历史跳过的事件序号、队列丢弃提示 |

工作线程算完经 `dispatch` 回到 `_finish_turn(run_id, output)`：编号对不上即丢弃；输出为空调 `on_call_failed()`；否则写台词与表情、记事件、结束在途、清本轮条目，并在队列里还有唤醒条目时按间隔立即推进或排定时器。

`on_call_failed()` 只重试一次，第二次失败把端点置为挂起。作废一轮用 `abort_current(reason)`：令牌置空、结束在途、清本轮条目、调桥的 `cancel`，在飞请求照跑，回调因编号对不上被丢弃。

### 4.4 hold

`hold` 为空即能动，非空是动不了的原因。两种来源：

| 来源 | 进入 | 解除 |
|---|---|---|
| 适配器 `hold_note(rhythm)` | 每轮 `tick()` 按读数判 | 下一次读数返回空串 |
| 会话自己 `set_model_hold(True)` | 同一轮连续两次调用失败 | 用户说话、紧急条目到达，或每 3 次推进自动探测一次 |

状态切换时写一行活动记录；进入挂起同时作废在途那一轮。挂起期间定时推进的间隔压到 2 秒，以便尽快看到状态恢复。

### 4.5 tick

宿主每次触发调 `session.tick()`，返回距下次推进的秒数。

| 顺序 | 动作 |
|---|---|
| 1 | 会话不在运行则返回 0 |
| 2 | 端点挂起时按 `_PROBE_TICKS=3` 计数，到点自动解除一次 |
| 3 | 没有适配器时直接 `pump()` 并返回 0 |
| 4 | 读 `adapter.rhythm()`（读缓存，不发桥调用），异常按空字典处理 |
| 5 | `set_game_hold(adapter.hold_note(rhythm))` |
| 6 | `adapter.terminal(rhythm)` 非空则结束会话 |
| 7 | `_maybe_self_start(rhythm)` 判断自驱 |
| 8 | `pump()`，返回 `adapter.next_delay(rhythm)`；游戏挂起时不超过 2 秒 |

### 4.6 面板

每款游戏自带面板，位于 `<game>/panel.py`，与工具面板同形。

| 区域 | 内容 |
|---|---|
| 连接设置 | 服务器地址、端口、游戏内名字、协议版本、主人名单、登录账号与登录按钮 |
| 运行参数 | 上下文条数、token 预算、服务器指令开关 |
| 状态 | 运行状态与一行消息 |
| 操作 | 开始、结束 |
| 活动记录 | 只读流水，每类有行首符号，同一秒只在首行带时间 |

面板每秒刷新一次读会话快照；会话运行期间禁用设置区，只留结束按钮。开始与结束在线程里调 `launcher`，结果经 Qt 信号回主线程。

`activity.py` 保存最近 200 条记录，分四类：连接（`connect`）、模型决策（`model`）、工具（`tool`）、事件（`event`）。快照带版本号，面板据此判断要不要重绘。

## §5 输入类型与队列

### 5.1 投递档

| 档 | wakes | joins | escalates | 语义 |
|---|---|---|---|---|
| `STEER` | 是 | `ANY_CALL` | 否 | 需要当场应对的输入 |
| `FOLLOW_UP` | 是 | `OWN_CALL` | 否 | 只随自己那次调用走；当前没有类型使用 |
| `CONTROL` | 否 | `NONE` | 否 | 不是给模型的文本，循环闲时执行；它和它后面的等它执行完 |
| `AMBIENT` | 否 | `ANY_CALL` | 否 | 该知道但不值得叫醒，随下一次调用捎带 |
| `NOTICE` | 否 | `ANY_CALL` | 是 | 常态捎带，发送方标急时按 `STEER` 办 |

`wakes` 决定能否成为急件，`joins` 决定随哪次调用交出，`escalates` 决定发送方的急件标记是否算数。三者构造时自检，违背任一组合立即抛错：

| 组合 | 结果 |
|---|---|
| `wakes=True` 且 `joins=NONE` | 抛错：会唤醒却取不出来 |
| `joins=OWN_CALL` 且 `wakes=False` | 抛错：只随自己那次走却叫不醒 |
| `escalates=True` 且唤醒或 `joins!=ANY_CALL` | 抛错：升格只适用于不唤醒的捎带档 |

### 5.2 系统内置类型

`input_types.py` 只放跨游戏通用的类型，四个内置类型在首次查表时构造：

| type_id | 档 | 恒急 | 玩家话语 | 只活一轮 | 优先级 | completion | 开关 | 日志标题 |
|---|---|---|---|---|---|---|---|---|
| `normal_chat` | `STEER` | 是 | 是 | 否 | 事件 | 否 | 无 | 玩家发言 |
| `end` | `CONTROL` | 否 | 否 | 是 | 事件 | 否 | `session.end("user")` | 结束会话 |
| `tick` | `AMBIENT` | 否 | 否 | 是 | 事件 | 否 | 无 | 提醒 |
| `self_start` | `STEER` | 是 | 否 | 是 | 自驱 | 否 | 无 | 自驱 |

开轮优先级与投递档正交：`PRIORITY_EVENT=0` 先于 `PRIORITY_SELF=1`，有事件急件时自驱不开轮。`self_start` 是唯一使用自驱优先级的类型。

`label` 与 `hint` 是 user 段的分块标题与应对方向；`end` 没有分块标题，不交给模型。

### 5.3 游戏事件类型

Minecraft 子包在 `register()` 里登记 22 个类型，名字是游戏概念，换游戏时由那款游戏的子包自己登记。

| 类型 | 档 | 恒急 | 打断 | 玩家话语 | 只活一轮 | 日志标题 |
|---|---|---|---|---|---|---|
| `minecraft_chat` | `STEER` | 是 | 是 | 是 | 否 | 玩家发言 |
| `chat overheard` | `AMBIENT` | 否 | 否 | 否 | 是 | 旁人闲聊 |
| `hurt` | `STEER` | 是 | 否 | 否 | 是 | 角色受伤 |
| `targeted` | `STEER` | 是 | 否 | 否 | 是 | 被敌对生物锁定 |
| `death` | `STEER` | 是 | 否 | 否 | 是 | 角色死亡 |
| `respawn` | `STEER` | 是 | 否 | 否 | 是 | 角色重生 |
| `inventory` | `AMBIENT` | 否 | 否 | 否 | 是 | 背包变化 |
| `advancement` | `AMBIENT` | 否 | 否 | 否 | 是 | 达成进度 |
| `reaction` | `NOTICE` | 否 | 否 | 否 | 是 | 本能反应 |
| `hurt_source` | `AMBIENT` | 否 | 否 | 否 | 是 | 伤害来源 |
| `daytime` | `AMBIENT` | 否 | 否 | 否 | 是 | 昼夜变化 |
| `player_near` | `STEER` | 是 | 否 | 否 | 是 | 玩家靠近 |
| `owner_hurt` | `STEER` | 是 | 否 | 否 | 是 | 玩家受击 |
| `bridge_error` | `NOTICE` | 否 | 否 | 否 | 是 | 控制故障 |
| `totem_pop` | `STEER` | 是 | 否 | 否 | 是 | 图腾触发 |
| `minecraft_whisper` | `STEER` | 是 | 是 | 是 | 否 | 玩家私聊 |
| `player_joined` | `AMBIENT` | 否 | 否 | 否 | 是 | 玩家上线 |
| `player_left` | `AMBIENT` | 否 | 否 | 否 | 是 | 玩家离线 |
| `weather` | `AMBIENT` | 否 | 否 | 否 | 是 | 天气变化 |
| `teleport` | `STEER` | 是 | 否 | 否 | 是 | 位置突变 |
| `durability` | `NOTICE` | 否 | 否 | 否 | 是 | 工具或护甲低耐久 |
| `dusk` | `AMBIENT` | 否 | 否 | 否 | 是 | 天色将暗 |

登记接口：

```python
def register(type_id: str, delivery: Delivery, *, always_urgent: bool = False,
             from_owner: bool = False, ephemeral: bool = False, interrupts: bool = False,
             handler: Callable | None = None, owner: str = "",
             priority: int = PRIORITY_EVENT, completion: bool = False,
             label: str = "", hint: str = "", log_title: str = "") -> None: ...
```

同一 id 只能登记一次；控制档必须登记 handler，其余档位不得登记。

### 5.4 队列

队列只回答“有没有急件”并提供取件口，能不能取由会话判断。容量取 `adapter.inbox_cap()`，默认 200。

| 概念 | 规则 |
|---|---|
| 条目 | `seq`、`type`、`text`、`ts`、`urgent`；`wakes` 与 `priority` 实时查表 |
| 急件 | 类型表的恒急声明与发送方标记合并；恒急类型忽略发送方标记 |
| 墙 | 第一条 `joins=NONE` 的控制条目；墙及墙之后不参与急件判定与取件 |
| 超限 | 先丢最老的“不唤醒且可取”条目，再丢最老的可取条目，最后才丢控制条目 |
| 丢弃记账 | 计入累计条数与未读条数，取件时交给模型一句“其间还有约 N 件事没有记下” |

| 方法 | 行为 |
|---|---|
| `push(type, text, urgent=False)` | 建条目并淘汰超限项；未登记类型抛 `KeyError` |
| `urgent_pending(priority=None)` | 墙之前有无急件，可按优先级过滤 |
| `urgent_types()` | 墙之前急件的类型集合 |
| `wants_answer()` | 墙之前有无唤醒条目 |
| `take_for_call(answer_due)` | 取墙之前的 `ANY_CALL`，`OWN_CALL` 只在 `answer_due` 时取 |
| `take_steer()` | 取墙之前的事件急件，供在途插话 |
| `restore(entries)` | 未用上的插话放回队列，按 `seq` 重排 |
| `next_controls()` / `take_controls()` | 只读 / 取走墙上的控制条目 |
| `clear_types(*types)` / `clear_all()` | 清指定类型 / 清空，序号进丢弃列表 |
| `take_evicted()` | 取走被丢弃的序号，供会话清理事件映射 |
| `snapshot()` | `size`、`waking`、`urgent`、`dropped` |

### 5.5 事件接收

桥推来的事件经 `on_bridge_event(name, payload)` 转派到主线程，`_accept_bridge_event` 按固定顺序处理：

| 顺序 | 判断 |
|---|---|
| 1 | 会话不在运行，丢弃 |
| 2 | `ready` 由客户端处理，忽略 |
| 3 | `bridge_give_up` / `bridge_gone` 直接结束会话，原因取事件名 |
| 4 | 有适配器时调 `hear_filter(name, payload)`；返回 `None` 丢弃，返回新名字时把 `urgent` 置假 |
| 5 | 正文取 `headline`、`text`，都没有则用事件名 |
| 6 | `push()` 入队，带 `tool_call_id` 与 `ok`；`KeyError` 记一条“未登记的游戏事件被丢弃” |
| 7 | 命中打断类型时在后台调桥的 `cancel` |
| 8 | `pump()` |

打断只补一次取消，不打断模型调用；脚本已在桥侧停下，不必等这一轮结束。

### 5.6 事件日志映射

类型登记决定条目写不写事件日志、写成什么：

| 声明 | 事件 type | 当前使用 |
|---|---|---|
| `ephemeral=True` | 不写 | 世界事件、`tick`、`self_start`、`end` |
| `completion=True` | `tool_result` | 没有类型使用 |
| `from_owner=True` | `user_msg` | `normal_chat`、`minecraft_chat`、`minecraft_whisper` |
| 其余 | `system_note` | 没有类型使用 |

世界事件不写日志：它们只在触发它的那一轮由 user 段分块呈现，写入后会在后续每轮以上下文备注重现，与实时状态冲突。玩家话语要跨轮可见，因此写入。`end` 不产生模型可见文本，记录只会污染历史。

`from_owner` 的类型在落库时另写一条 `chat_history` 的 `user` 行，与事件日志分开：事件日志是会话历史投影的来源，`chat_history` 只供聊天历史窗口展示。桌面聊天、游戏内公屏、私聊与递进来的画面文字都走这条，不再由调用方各自补写。

### 5.7 控制条目

控制条目不是给模型的文本，循环闲时自己执行。它的“急”不是开轮理由：结束会话不该因为结束这条本身而调模型。`end` 执行后按 §4.2 的收场顺序释放资源。

## §6 单轮计算

### 6.1 上下文组装

`PlaytogetherTurn` 在工作线程执行，只读快照，不修改会话状态。

| 构造参数 | 作用 |
|---|---|
| `complete` | 一次流式补全，返回原始文本与工具调用 |
| `playtogether_name` | 游戏显示名，写进系统提示 |
| `guide` / `tools` | 游戏提示块与工具声明 |
| `observe` | 实时场面文本 |
| `history` | 本会话历史投影 |
| `record_tool_events` | 工具调用与结果记账 |
| `memory` | 长期记忆召回正文 |
| `narrate` / `speak_aside` | 工具轮中间台词与 `aside` 通道 |
| `max_rounds` | 工具轮次上限，缺省读 `LLM_TOOL_MAX_ROUNDS` |
| `owns` / `steer` | 令牌校验与在途插话取件 |
| `note` / `plan` / `user_prompt` | 活动流水、计划正文、user 段游戏侧内容 |

消息顺序固定为 system、历史对话、本轮 user：

```text
system: 身份 / 当前模式 / 人格 / 游戏提示块 / 表达底线 / 输入可信度 / 一起玩 / 记忆 / 输出格式
history: 本会话投影出的对话与工具消息
user:
  ## 当前状态
  （实时读数；下方事件可能早于此刻，以时间前缀为准）
  <场面与计划>
  ## 你需要关注的信息
  ### <类型分块标题>
  [N 秒前] <条目正文>
  <该类应对方向>
  <队列丢弃提示>
  <行动步骤>
```

历史里的 `system` 消息并进主 system 的 `[上下文备注]` 段，部分后端要求 system 唯一且位于首位。

### 6.2 工具轮次

工具轮次循环在每次请求前检查令牌与上下文压力，在每次响应后决定是否继续：

| 条件 | 行为 |
|---|---|
| 请求前令牌失效 | 返回已解析的内容，不再请求 |
| 上下文压力命中 | 返回已解析的内容 |
| 响应没有工具调用 | 返回解析结果，本轮结束 |
| 拿到工具调用后令牌失效 | 丢弃这批调用，返回已解析的内容 |
| 非元工具且轮次耗尽 | 返回已解析的内容 |
| 连续元工具达到 99 轮 | 返回已解析的内容 |

元工具指 `plan__create` 与 `plan__update`，它们不占轮次配额。`LoopBudget` 负责上下文压力与工具正文裁剪，`RepeatGuard` 对重复调用追加一条提醒。

每批工具调用的执行：

| 步骤 | 实现 |
|---|---|
| 1 | 追加 `assistant` 消息，正文非空才带 `content` |
| 2 | `execute_tool_batch()` 并行或串行执行，串行看 `ToolDef.serial` |
| 3 | 每条结果写成 `role: tool` 消息，正文按预算裁剪 |
| 4 | 工具返回的图片在下一次请求前加成一条 user 消息；模型无视觉能力时不加 |
| 5 | 每个调用写一行活动流水，脚本类列出调用的 op 名 |

工具轮的 `Summary` 只记 debug，不进结果与历史；台词与表情由 `narrate` 立即播出。

### 6.3 输出写入

`wiring._record_turn` 把输出写成 `assistant_turn`，字段只有 `summary`、`emotion`、`speech_parts` 与版本号，同时写两行活动流水，再检查是否该压滚动摘要。

台词与表情不经工具上下文：`session._emit_output` 调注入的 `speak` 与 `show_emotion`，`wiring` 接到 `agent.apply_speech_and_emotion()`。原因是一次性通道无法拦截迟到台词，而会话结束标记在宿主这一层。

### 6.4 计划与游戏状态

| 组件 | 职责 |
|---|---|
| `PlanBoard` | 当前计划：最多 5 步，节点状态 `pending` / `in_progress` / `completed`；同一时刻只允许一步在进行中；按游戏名存 `pet.db` 两张表 |
| 游戏自持状态 | 由 `<game>/` 自己持有，通用层只调 `sync()` 与 `notice_text()`；Minecraft 的生存危机表见 §8.6 |

计划正文逐轮注入 user 段的 `## 当前状态`，格式是“当前计划（状态；N/M 完成；目标：…）”加编号步骤。`sync()` 报回已结束的状态时 `notice` 记一句“复核计划”，由下一次 `plan_text()` 取走一次。

## §7 控制桥协议

### 7.1 进程与就绪行

桥是 Node 子进程，由 `PlaytogetherBridgeProcess` 拉起。

| 项 | 内容 |
|---|---|
| 命令 | `node <dir>/src/index.js --port 0 --game <id>`，工作目录是桥目录，`CREATE_NO_WINDOW` |
| 环境变量 | `KOISHI_BRIDGE_TOKEN`（必填）、`KOISHI_BRIDGE_GAME`（默认 `stub`）、`KOISHI_BRIDGE_SETTINGS`（JSON） |
| 端口 | 传 `--port 0` 由系统分配，桥监听 `127.0.0.1` |
| 就绪行 | stdout 单行：`KOISHI_BRIDGE_READY {"port":<n>,"game":"<名>","protocol":1}` |
| 日志 | 全部走 stderr，一行一条 `[HH:MM:SS] [scope] msg` |
| 启动超时 | 30 秒读不到就绪行即停进程并抛 `bridge_start_failed`，原因带 stderr 末 5 行 |
| 参数错误 | 未知参数、缺 token、配置不是合法 JSON 时 stderr 打印用法并退出码 2 |
| 父进程看门狗 | 每 5 秒检查父进程是否还在，父进程退出即自行收场 |

stdout 只认带固定前缀的那一行，`npm install` 一类输出不会混进就绪判定。

### 7.2 消息与握手

一条 WS 连接，单行 JSON，四类消息：

| 方向 | type | 字段 |
|---|---|---|
| 客户端到桥 | `hello` | `id`、`token`、`version` |
| 客户端到桥 | `call` | `id`、`op`、`args`、`tool_call_id` |
| 桥到客户端 | `reply` | `id`、`ok`，另带 `code` / `reason` / `data` / `game` / `supported` |
| 桥到客户端 | `event` | `event` 与事件字段 |

握手顺序与错误码：

| 情况 | 桥的响应 | 客户端处理 |
|---|---|---|
| 不是 JSON、不是对象、缺 `type`、`hello` 缺 `id` 或 `token` | `bad_message` | 丢弃并结束握手 |
| 版本不是 1 | `version_mismatch`，带 `supported: [1]` | 判定为版本不符 |
| token 不符 | `unauthorized` 后关闭连接 | 抛错并销毁启动流程 |
| 游戏名未登记 | `unknown_op`，原因“未登记的游戏：x” | 抛错 |
| 握手成功 | `reply ok {game}`，随后连接游戏 | 等 `ready` |

游戏连接结果经两个事件回传：`ready` 带 `{game, catalog}`，`ready_failed` 带 `headline`。客户端 `start()` 最多等 90 秒，`ready_failed` 转成 `connect_failed` 抛出。

`not_connected` 是 `call` 的回复：握手完成但游戏实现尚未建立连接时返回。

### 7.3 能力发现

`ready` 的 `catalog` 是 op 表全量投影，服务端按它校验入站 `call` 的 op 名：

```jsonc
{"type":"event","event":"ready","game":"minecraft","catalog":[
  {"name":"goto",
   "args":{"x":"number","y":"number","z":"number","range":"number?",
           "position":"object?","timeoutMs":"number?"},
   "returns":"{position:{x,y,z}}","signature":"x,y,z num?:range obj?:position",
   "ret":"position","brief":"走到坐标旁","scriptable":true,"timeout":10}
]}
```

| 字段 | 含义 |
|---|---|
| `name` / `args` | op 名与参数表；所有 op 隐式接受 `timeoutMs` |
| `returns` / `ret` | 返回结构描述与前 5 个顶层字段，多余写 `+N` |
| `signature` | 压好的一行签名：数字不标类型，`str` / `bool` / `obj` / `arr` 标注其它类型，`?` 为可选 |
| `brief` | 一行用途 |
| `scriptable` | 是否进脚本沙箱与提示里的 op 清单 |
| `timeout` | 桥内部预算秒数，0 表示不设 |

Python 侧把 catalog 逐行写进系统提示的游戏段。

### 7.4 op 清单

Minecraft 的 op 表共 58 个，按用途分组。参数与返回结构以 `catalog` 与 `guidance` 主题为准，下表只列名称、桥内预算与用途。

| 分组 | op | 秒 | 用途 |
|---|---|---|---|
| 查询 | `state` | 5 | 坐标、血量、饥饿、护甲、背包、附近实体 |
| 查询 | `env_snapshot` | 5 | 八块结构化环境读数 |
| 查询 | `players` | 5 | 列出在线玩家 |
| 查询 | `find_blocks` | 8 | 找最近的若干处目标方块 |
| 查询 | `nearest_block` | 8 | 找最近的一处目标方块 |
| 查询 | `vein` | 8 | 从一格沿同种方块跟出整条矿脉 |
| 查询 | `inspect` | 5 | 查一格或几格的方块、六面、能否放置与卡点 |
| 查询 | `recipe` | 8 | 查做一件物品需要的原料 |
| 查询 | `scoreboard` | 5 | 读计分板 |
| 查询 | `read_sign` | 8 | 读告示牌文字 |
| 移动 | `goto` | 10 | 走到坐标旁 |
| 移动 | `goto_block` | 30 | 走到最近的某种方块旁 |
| 移动 | `explore` | 120 | 朝一个方向分段走一段 |
| 移动 | `follow` | 0 | 持续跟着玩家 |
| 移动 | `stop_follow` | 5 | 停止跟随 |
| 移动 | `mount` | 30 | 走到载具旁坐上去 |
| 移动 | `dismount` | 10 | 从载具上下来 |
| 采集 | `dig` | 30 | 挖掉一格 |
| 采集 | `collect` | 30 | 找、走、挖、捡，成批采一种方块 |
| 采集 | `dig_area` | 40 | 清空长方体，最多 32 格 |
| 采集 | `pickup` | 20 | 捡掉落物，背包满先丢杂物 |
| 采集 | `harvest` | 30 | 收成熟作物，掉落物一起捡 |
| 采集 | `fish` | 45 | 找水域钓一次鱼 |
| 建造 | `place` | 25 | 放方块，目标格有东西先挖掉 |
| 建造 | `fill` | 30 | 填长方体，最多 32 格 |
| 建造 | `place_many` | 40 | 按坐标列表放方块，最多 24 格 |
| 建造 | `pillar` | 20 | 边跳边往脚下垫方块上升 |
| 农业 | `till` | 60 | 按 area 或 cells 锄成耕地 |
| 农业 | `plant` | 60 | 按 area 或 cells 在空耕地补种 |
| 农业 | `sow` | 120 | 按 area 或 cells 清草、锄地、播种、放水 |
| 农业 | `bonemeal` | 15 | 用骨粉催熟作物 |
| 农业 | `breed` | 15 | 喂两只同类动物繁殖 |
| 物品 | `equip` | 8 | 穿护甲或拿到手上 |
| 物品 | `toss` | 8 | 把东西丢在脚下 |
| 物品 | `container` | 15 | 开箱子取放东西 |
| 物品 | `craft` | 20 | 合成物品 |
| 物品 | `smelt` | 30 | 烧炼 |
| 物品 | `enchant` | 20 | 用附魔台附魔，消耗青金石与经验 |
| 物品 | `anvil` | 20 | 铁砧修耐久、合并同名装备或改名 |
| 物品 | `smith` | 20 | 锻造台升级装备，默认换下界合金 |
| 物品 | `eat` | 10 | 吃东西回饥饿 |
| 物品 | `sleep` | 120 | 找空床睡到天亮 |
| 交互 | `attack` | 20 | 打 16 格内目标直到倒下或到时限 |
| 交互 | `use` | 8 | 右键方块、实体或手上的物品 |
| 交互 | `trades` | 12 | 开村民界面读在售项、价格与剩余次数 |
| 交互 | `trade` | 20 | 按序号或目标物品与村民成交 |
| 交互 | `look` | 5 | 按角度转向 |
| 交互 | `look_at` | 5 | 看向玩家或坐标 |
| 交互 | `chat` | 5 | 发一句游戏内聊天 |
| 交互 | `command` | 10 | 执行服务器指令 |
| 交互 | `give_to_player` | 30 | 走到玩家身边把东西丢给他 |
| 姿态 | `sneak` | 15 | 原地蹲起，最多 10 次 |
| 姿态 | `jump` | 15 | 原地跳，最多 10 次 |
| 姿态 | `wait` | 25 | 等条件成立再往下走 |
| 脚本 | `script` | 300 | 一段 JS 在沙箱里按序调用 op |
| 脚本 | `cancel` | 5 | 中止正在跑的脚本 |
| 脚本 | `voxel_snapshot` | 10 | 采样体素，只有 `view` 工具使用 |

`scriptable=false` 的四个 op 是 `env_snapshot`、`voxel_snapshot`、`script`、`cancel`，它们不进脚本沙箱，也不进提示里的 op 清单。

### 7.5 调用语义与工具面

桥内没有任务队列：`call` 查到 op 后实例化并 `await run()`，执行完才回 `reply`。同步 op 与长动作在协议上同形，区别只是 op 自身的超时预算。

| 层 | 超时 | 触发后果 |
|---|---|---|
| WS 客户端 `call` | 默认 10 秒 | 等不到 `reply` 抛 `timeout`；`script` 传 305 秒，`view` 传 30 秒，`cancel` 用默认值 |
| 服务端兜底 | `max(10 秒, op.timeout + 1 秒)` | 超时回 `timeout` 并调一次 `cancel` |
| 工具方法 | `max(op.timeout, 10) + 5` | `ToolExecutor` 的守护线程返回 `timeout` |

桥的超时必须短于工具超时，否则工具先超时，`reply` 到达时已无人接收。

会话期的工具方法是 `script`、`cancel`、`view`、`guidance`，由 `attach_tools()` 在握手后登记，`detach_tools()` 在收场时移除；`start` 与 `stop` 在装配时登记，不属于会话期方法。

| 方法 | 工具超时 | 调用的 op |
|---|---|---|
| `script` | 310 秒 | `script`，客户端超时 305 秒 |
| `cancel` | 15 秒 | `cancel` |
| `view` | 35 秒 | `voxel_snapshot`，客户端超时 30 秒，本地渲染 PNG |
| `guidance` | 10 秒 | 不调桥，读 `guidance_docs/*.md` |

模型的实际工具面由 Python 决定：`wiring._tools()` 取分组 `minecraft` 与 `playtogether` 的声明。前者是 `minecraft` 工具的全部方法，含 `start`、`stop` 与上述四个；后者是 `recall`、`memorize`、`plan` 三个元工具。

### 7.6 跨 op 数据约定

| 约定 | 位置 | 说明 |
|---|---|---|
| 坐标 | `position: {x, y, z}` | 带位置的返回都用这个键 |
| 坐标入参 | `structures.point(args)` | 收 `{x,y,z}`、`{position:{x,y,z}}` 与数组；取不到完整坐标时报错并给出两种写法 |
| 长方体入参 | `structures.box(args)` | `area` 写六个角坐标，也可平铺在 `args` 上；两角无序，返回 `{low, high}` |
| 多格入参 | `cells` | 目标格不止一个时写坐标列表；单格用 `position` 或平铺 `x`、`y`、`z` |
| 方块与物品名 | `util.nameOf(args)` | `name` / `item` / `block` 同义 |
| 实体名 | `util.nameOf(args)` | `name` / `player` / `username` 同义 |
| 数量 | `count` | 成功数量统一叫 `count` |
| 物品列表 | `items: [{name, count}]` | 背包、箱子、拾取结果同形 |

脚本里相邻 op 直接传值：前一个 op 的 `position` 可以原样交给下一个收坐标的 op。

### 7.7 输出契约

桥的 `reply.data` 统一映射成三字段，`view` 另带图片：

```jsonc
{
  "type": "object",
  "required": ["headline"],
  "properties": {
    "headline": {"type": "string", "x-role": "headline"},
    "body": {"type": "string", "x-role": "body"},
    "data": {"type": "object", "x-role": "data"},
    "hint": {"type": "string", "x-role": "hint"}
  }
}
```

`tools._session_handler()` 收桥的 `data`，取 `headline` 与 `body`，`data` 原样透传；桥侧失败时 `BridgeError` 转成 `error`、`code` 与一条 `hint`，`hint` 按错误码查表给出下一步。`headline` 进历史，`body` 与 `data` 只供当轮与界面使用。

### 7.8 事件节流

节流按事件紧迫性分三档，窗口值来自游戏配置，分档表在 `events.js`。

| 档 | 行为 | 窗口键 | 默认 |
|---|---|---|---|
| `immediate` | 逐条推送 | 无 | 未登记的事件走这一档 |
| `urgent` | 窗口内同类合并，保留 `severity` 更大的一条 | `event_urgent_ms` | 1000 毫秒 |
| `normal` | 窗口内同类只留最后一条 | `event_merge_ms` | 2000 毫秒 |

| 档 | 事件 |
|---|---|
| 立即 | `minecraft_chat`、`minecraft_whisper`，以及表外事件 `spawn`、`disconnected`、`bridge_error`、`bridge_give_up`、`reaction` |
| 短窗合并 | `player_near`、`owner_hurt`、`hurt`、`targeted`、`death`、`respawn`、`totem_pop`、`teleport` |
| 合并 | `inventory`、`advancement`、`daytime`、`dusk`、`hurt_source`、`player_joined`、`player_left`、`weather`、`durability` |

合并键取事件的去重键（`chat:<用户名>`、`hurt`、`durability:<物品名>` 等），未给键时用事件名。窗口在首次入队时固定，后续合并不延长；窗口为 0 时直接推送。合窗后的 flush 去掉内部字段 `__event`，保留 `__delivery`。

位置与血量不走事件：它们是 `env_snapshot` 的字段，每轮读取；做成事件会随移动高频唤醒。

### 7.9 服务器指令

`allow_commands` 打开后，`command` op 的边界由 `commands.js` 决定：

| 规则 | 内容 |
|---|---|
| 白名单 | `give`、`tp`、`time`、`weather`、`summon`、`locate`、`effect`、`enchant`、`setblock`、`list`、`seed` |
| 选择器 | 除 `list` 外拒绝带 `@` 的参数 |
| 长度 | 200 字以内 |
| 回执 | 等指令后的服务器消息，任一行命中失败措辞即判失败，原文带回执 |

`fill`、`kill`、`gamerule`、`op`、`ban` 不在白名单：区域填充走 `fill` op，其余属于改服或影响他人的操作。`spawn` 之后桥发一次 `/seed` 探权限，结果写进 `extras.commands`。

### 7.10 安全与连接生命周期

| 项 | 做法 |
|---|---|
| 网络 | 只绑 `127.0.0.1`，端口 0 由系统分配 |
| token | 经环境变量传给子进程，不走命令行；Python 侧默认 `secrets.token_hex(16)` |
| 单连接 | 已有客户端时新连接以 1013 `busy` 关闭 |
| 帧大小 | 客户端上限 4 MiB，体素快照的 base64 不会撞上默认 1 MiB |
| 遗留进程 | 启动前回收命令行位于桥目录、且父进程不是 Python 的 node 进程 |
| stderr | 常驻排空，避免管道写满导致桥假死；含错误关键字的行升到 warning |

### 7.11 模组适配

状态：设计，未落地。

方块、实体、物品的判据现在散在各模块，各持一份名字、正则或名单。接一款模组要逐处改，改动面随判据数量增长。

这里先把信息按来源分层，再定哪几层走登记。

**信息的五层**

| 层 | 判据 | 例子 | 走登记吗 |
|---|---|---|---|
| 原始事实 | 协议与数据表直接给的 | 坐标、朝向、维度、时间、天气、血量、饥饿、氧气、效果、背包、方块状态、实体类型 | 不走 |
| 几何推导 | 由碰撞盒、硬度、材料组、工具 id 推出 | 地形网格的平地与台阶、挖掘时长、空位、触及 | 不走，实现里不许掺名字 |
| 原版语义 | 要认出“这是什么”才知道 | 伤害种类、容器、工作站、作物、敌对、可食、燃料 | 走登记 |
| 策略与校准 | 我们定的阈值与偏好 | 血量收手线、威胁分级、垃圾物品、扫描半径、缓存时长 | 不走 |
| 动作绑定 | 怎么把一件事做出来 | 挖、放、烧炼、交易、寻路 | 走 op 登记，见 §7.12 |

分界落在第二与第三层。同样一个“这格能不能站”，从碰撞盒推出来是几何，从方块名叫什么推出来才是知识。

**模组数据的三档来路**

模组的数据能不能到桥，分三档。

| 档 | 数据在哪 | 桥现在能不能拿到 | 接法 |
|---|---|---|---|
| 知识 | 方块是原版方块，或 id 与数据表对得上 | 能 | 补特征 |
| 协议 | 自定义方块、实体、物品组件 | 不能，状态 id 与数据表对不上 | 适配层解析或映射 |
| 服务端 | 只存在于服务端的数据 | 不能 | 指令回传或服务端插件推送 |

这一轮只做知识这一档，也就是五层表里的第三层。协议档是另一个子系统的活，服务端档要另一侧配合，两者现在没有可挂的对象，只在《协议与服务端两档》里定形状。

**特征表与供给者**

五张表，字段是类别，不是某一件东西。

| 表 | 字段 | 谁在问 |
|---|---|---|
| `BLOCKS` | `water`、`lava`、`hazard`（`lava` / `fire` / `damage` / `null`）、`log`、`foliage`、`door`、`useable`、`container`、`station`、`bed`、`job_site`、`soil`、`clearable`、`ore` | 地形网格、风险、周边扫描、容器与工作站类 op、农事、村庄 |
| `ENTITIES` | `hostile`、`threat`（`high` / `medium` / `none`）、`animal`、`villager`、`explosive`、`unmeleeable`、`breeds_with` | 附近列表与排序、农事、村民、战斗 |
| `ITEMS` | `food`、`weapon`、`light`、`bucket`（`{kind, of}`：落到方块、生成生物或饮用） | 背包摘要、进食、战斗、装桶倒桶 |
| `FUELS` | 名字到燃烧秒数 | 烧炼 |
| `FARM` | `crops`（名字到成熟 age）、`seeds`（种子到作物）、`drops`（作物到掉落物）、`animals`（名字列表） | 种植、收获、农事扫描 |

`station` 的取值是工作站种类：`furnace`、`crafting`、`enchanting`、`anvil`、`smithing`、`brewing`、`grindstone`、`loom`、`stonecutter`、`cartography`、`fletching`、`beacon`、`lectern`、`composter`、`jukebox`。三种炉同取 `furnace`，`smelt` 不必分辨是哪一种。这个值同时是 §7.12 的挂点：模组的机器给自己的种类，配套的 op 认领同一个名字。

`light` 覆盖能照亮的一类：火把、灵魂火把、灯、南瓜灯、萤石、海晶灯、营火。只认火把会让灯、南瓜灯与模组光源漏掉，回执字段因此叫 `has_light`。

`FUELS` 与另外几张形状不同：值是秒数不是特征。木类燃料按 `_planks`、`_log`、`_wood` 归到同一个秒数，其余逐个登记。

单件的判据不进表。`has_pickaxe` 是工具问题，工具类别由 `dig_time` 按数据表回答。`building` 也不进表：它只有八个精确名字，Python 侧读背包摘要时没有渲染这一项。

方块级不设火把字段。火把右键没有含义，列进 `interactables` 会让模型读到并不存在的交互。

`FARM` 要枚举名字：农事扫描按名字调 `findBlocks`，没有名单就扫不了。其余四张按名字查。

对外接口只有这几个，读的一方不需要别的。

| 名称 | 签名 | 作用 |
|---|---|---|
| `contribute` | `(table, source, supplier)` | 登记一个供给者，返回撤回它的函数 |
| `version` | `()` | 表变过几次 |
| `blockTraits` / `entityTraits` / `itemTraits` | `(name)` | 合并后的特征，按名字缓存 |
| `farmKinds` | `()` | 作物与动物的并集 |

`supplier` 是 `(name) => 部分特征 | null`。`source` 是来源名，小写字母开头，只含小写字母、数字与下划线；一张表里不重名，只进日志与去重。

| 规矩 | 内容 |
|---|---|
| 只添不改 | 来源按登记先后，空位才填。模组能补原版没说的，改不了原版说过的 |
| 逐个隔离 | 一个供给者抛异常只丢它那一条，日志点来源名，其余照常 |
| 版本作废 | `version()` 一变，按名字缓存与周边扫描的位置缓存都重算 |

原版是第一个供给者，来源名 `vanilla`。它与将来的适配层用同一个 `contribute`，没有内部通道。

```js
// 适配层的写法，与原版登记是同一个函数
contribute(BLOCKS, 'mymod', (name) => (name === 'mymod_spikes' ? { hazard: 'damage' } : null));
```

**读的一方**

| 位置 | 现在 | 改成 |
|---|---|---|
| `perception.isHostile` | 自持敌对名单 | `entityTraits(name).hostile` |
| `perception.blockSemantics` | 自持流体、伤害、树木的正则 | `blockTraits(name)` |
| `perception.farmOf` | 自持作物与动物名单 | `farmKinds()` |
| `perception.surveyOf` | 树木、作物、矿石三条正则 | `blockTraits(name)` |
| `snapshot.threatOf` | 自持威胁分级 | `entityTraits(name).threat` |
| `snapshot.nearbyBlocks` | 五个正则，火把算可交互 | `blockTraits(name)`；可交互只认容器与门 |
| `snapshot.inventoryState` | 武器、照明、建材三个正则 | `itemTraits(name)` 的 `weapon` 与 `light` |
| `util.isEdible` / `isVillager` / `treeLike` | 自持名单与正则 | `itemTraits` / `entityTraits` / `blockTraits` |
| `ops/blocks.js` 的 `CONTAINER_BLOCKS`、`WINDOW_BLOCKS` | 两张名单 | `blockTraits` 的 `container` 与 `station` |
| `ops/workstations.js` 的 `FUEL_SECONDS`、`WOOD_FUEL` | 一张表加一条正则 | `fuels(name)` |
| `ops/farming.js` 的 `CROP_SEEDS`、`CROP_BLOCKS`、`SOIL`、`CLEARABLE` | 两张表加两条正则 | `farmKinds().seeds`、`farmKinds().crops`、`blockTraits` 的 `soil` 与 `clearable` |
| `primitives.js` 的 `MATURE_AGE`、`CROP_DROPS`、`ANIMAL_FOOD`、`INTERACTIVE_BLOCK` | 三张表加一条正则 | `farmKinds()`、`entityTraits` 的 `breeds_with`、`blockTraits` 的 `useable` |
| `ops/life.js` 的 `MONSTER_NAMES`、`UNMELEEABLE`、`EXPLOSIVE` | 一条正则加两张名单 | `entityTraits` 的 `hostile`、`unmeleeable`、`explosive` |
| `ops/fluids.js` 的 `LIQUID_ITEMS`、`BUCKET_EFFECTS` | 两张表 | `itemTraits(name).bucket` |
| `village.js` 的 `JOB_SITES`、`BED` | 一张名单加一条正则 | `blockTraits` 的 `job_site` 与 `bed` |

`util.TREE_BLOCK` 是导出给三个 op 文件用的正则。改成带 `test(name)` 的对象，内部读表，调用点不动。

Python 侧只有一处跟着改：`core.py` 渲染背包摘要时把「有火把」改成「有光源」，读 `has_light`。

**几何层不掺名字**

下面三处判据现在看名字，要改成看方块状态本身。

| 位置 | 现在的判据 | 目标判据 |
|---|---|---|
| `primitives.js` 的 `REPLACEABLE_BLOCK`、`isEmptySpot` | 正则认 `air`、`cave_air`、`void_air`、`water`、`lava` | 碰撞盒为空，再看流体 |
| `reactions.js` 的 `AIR_NAMES` | 三个空气名 | 同上 |
| `snapshot.js` 的空位与流体判定 | 名字含 `water`、`lava` | 碰撞盒与流体状态 |

`prismarine-block` 的方块对象带 `boundingBox`、`shapes` 与流体状态，够判。例外是碰撞盒为空却不可替换的方块，例如火把、告示牌这类细杆与贴片。验收定五种情形：空气、水、岩浆、草、火把，前四种算可覆盖，火把不算。

**不动的部分**

| 位置 | 理由 |
|---|---|
| `dig_time.js` | 已按数据表算，模组工具只要有 id 与倍率条目就命中 |
| 动作的执行过程 | 挖、放、烧炼的流程照旧；进表的是它们认方块用的判据，不是流程 |
| 策略与校准 | 血量收手线、威胁分级、垃圾物品、扫描半径、缓存时长 |
| 协议与服务端两档 | 见下一节 |

**协议与服务端两档**

只定形状，不写代码。

| 档 | 落点 | 与特征表的关系 |
|---|---|---|
| 协议 | `game-bridge/src/games/minecraft/adapters/`，由 `index.js` 在 `inject_allowed` 之后装载 | 适配层回答“这个名字从哪来”，特征表回答“这个名字意味着什么”，两件事正交 |
| 服务端 | `command` op 或服务端插件推事件 | 外部事实进快照的一个字段，同样不碰特征表 |

这样排的结果：协议档做好之前，知识层已经能接整合包里以原版方块出现的模组内容；协议档做好之后只是多一个名字来源，读的一方不用再改。

**验证**

单测覆盖两处契约。特征表：登记生效、撤回恢复、只添不改、抛异常只丢自己、名字不合规与重名报错。op 注册：进 `catalog()`、重名报错、撤回后不再列出。几何层的空位判定按空气、水、岩浆、草、火把五种情形断言。读的一方不写测试。现有 `snapshot`、`util`、`village` 的测试跑一遍确认没有回归。

### 7.12 op 注册入口

状态：设计，未落地。

基础 op 由桥自带：寻路、挖掘、放置、背包、容器、战斗。它们写在 `OPS` 表里，跟着版本走，不经过登记。模组的特有操作没有对应流程，靠登记接入。

**登记**

```js
registerOp('press', {
  op: PressOp,                  // Op 的子类
  args: { position: 'object' },
  brief: '按一下模组的压力机',
  returns: '{item, count}',
  timeout: 20,
});
```

条目形状与 `OPS` 里现有的条目一致。`registerOp` 返回撤回它的函数。

**进表之后三处自动生效**，因为三者都读 `catalog()`：

| 用途 | 位置 | 依据 |
|---|---|---|
| 能力发现 | `server.js` 的 `ready` 事件 | `catalog()` 投影 |
| 接受调用 | `server.js` 收到 `call` 时按名字查 | 查不到回 `unknown_op` |
| 脚本里可调 | `script_sandbox.js` 生成的 `bot.<名>` | 沙箱按传入的 op 表生成 |

Python 侧不用改。提示里的 op 按用途分组，未分组的落在「其他」一栏。

**与特征表的分工**

| 问题 | 谁回答 |
|---|---|
| 这是什么 | 特征表，例如 `BLOCKS.station = 'press'` |
| 拿它能做什么 | op，认领同一个 `station` 值 |

模组加一台机器，两件事都要做：给它一个 `station` 种类，再登记一个认领该种类的 op。少一件的结果是模型看到一个不认识的工作站，或者一个对不上的动作。

**规矩**

| 规矩 | 内容 |
|---|---|
| 名字 | 同现有 op：小写字母开头，只含小写字母、数字与下划线 |
| 重名 | 与自带 op 或已登记的 op 重名，登记时抛错 |
| 必备项 | `op` 是 `Op` 的子类；`args`、`brief`、`returns` 照现有条目写 |
| 撤回 | 随适配层一起撤；撤回后 `catalog()` 不再列它，调用回 `unknown_op` |

**不做的**

- 基础 op 不搬进注册表。
- Python 侧的分组表不动，要分组时再加字段。

## §8 游戏适配契约

### 8.1 基类

`PlaytogetherAdapter` 提供通用默认实现，具体游戏覆盖语义相关的项。

| 方法 | 契约 |
|---|---|
| `register(registry=None)` | 登记工具载体、命令与输入类型；装配时调用一次 |
| `connect(settings, client)` / `disconnect()` | 注入私有配置与桥客户端 / 释放客户端 |
| `attach_tools(client)` / `detach_tools()` | 会话开始登记方法 / 结束时移除 |
| `option(key, default)` | 读私有配置，`None` 取默认值 |
| `observe()` | 返回 `{headline, body, data}`，读桥缓存 |
| `scene_text(observation)` / `feeling_text(observation)` | 实时场面文本 / 状态压线时的方向提示 |
| `system_prompt_insert()` | 系统提示的游戏块 |
| `user_prompt(dialog=False)` | user 段游戏侧内容 `{notice, steps}`：前者排在触发条目之前，后者接在末尾 |
| `bridge_settings(settings)` | 交给桥的配置，补路径与派生键 |
| `preflight(settings)` | 起桥前的前置检查，返回 `None` 表示可启动 |
| `hear_filter(kind, payload)` | 他人发言的去留，返回新类型名或 `None` |
| `rhythm()` / `hold_note(rhythm)` | 轻量节奏状态 / 挂起原因 |
| `next_delay(rhythm)` | 距下次推进的秒数 |
| `terminal(rhythm)` | 非空即收场 |
| `urgent_gap_ms(type_id)` / `min_turn_gap_ms()` / `inbox_cap()` | 同类急件窗口 / 调用间隔 / 队列上限 |
| `context_quota()` | `{entries, tokens}`，私有配置优先 |
| `self_start_interval(rhythm)` / `self_start_max_interval()` / `self_start_ready(rhythm)` | 自驱间隔、封顶、是否适合自驱 |
| `self_start_prompt(rhythm)` | 自驱注入文本 |
| `sync(rhythm, now)` | 刷新游戏自持的跨轮状态，返回已结束那些的正文 |

### 8.2 接入一款游戏

| 位置 | 内容 |
|---|---|
| `<game>/__init__.py` | `register()`：工具载体、`start` / `stop` 方法、`:<game>` 命令、输入类型、游戏登记 |
| `<game>/core.py` | 适配器实现 |
| `<game>/tools.py` | 会话期方法的登记与移除 |
| `<game>/minecraft_prompt.py` | 系统提示游戏块、op 清单、事件分块标题与应对方向、紧急事项文案；名字随游戏改 |
| `<game>/emergencies.py` | 生存危机表与每轮注入块，按需拆分；没有这类状态的游戏不建 |
| `<game>/panel.py` | 设置与操作面板 |
| `<game>/config.example.json` | 私有配置模板；首次使用复制为 `config.json` |
| `game-bridge/src/games/<game>/` | op 表、Op 子类、感知、事件映射与反射 |
| `game-bridge/src/index.js` 的 `loadGame()` | 增加该游戏名到子包的映射 |

子包由 `playtogether_catalog.load_playtogethers()` 自动导入：目录下有 `__init__.py` 且导出 `register()` 即被调用。

### 8.3 Minecraft 的实现

| 项 | 实现 |
|---|---|
| 观察 | `observe()` 调 `env_snapshot(mode="standard")`，headline 由坐标、血量拼；`scene_text()` 把八块快照压成“自身、世界、附近实体、地形、周边、背包、交互、导航、风险”若干行，地形栏是自我中心字符网格加图例 |
| 数值提示 | 血量 ≤6 很低、≤12 偏低；饥饿 ≤6 太低、≤12 偏饿；只在压线时给方向 |
| 节奏 | `rhythm()` 只读缓存，不发桥调用；后台线程每 2 秒调 `env_snapshot(mode="standard")` 刷新，单次超时 5 秒，失败写空。还原字段为 `position`、`health`、`food`、`inventory`、`time`、`danger`、`effects`、`boss_bars`、`chat`、`commands`、`entities`、`players_online` |
| 挂起 | 读不到状态为“读不到游戏状态，等重连”；没有位置为“还没进世界”；血量 ≤0 为“倒地不起，等重生” |
| 收场 | `terminal()` 判 `bridge_gone`、`reconnect_exhausted`、`observe_failures>=3`，实际键见 §12 |
| 间隔 | `next_delay()` 读 `wake_s`（2 秒）与 `idle_s`（20 秒），条件字段见 §12 |
| 同类急件窗口 | `hurt` 5000 毫秒、`targeted` 10000、`player_near` 30000、`owner_hurt` 8000，其余 0 |
| 自驱 | 开关 `self_start_enabled`；夜晚 20 秒、白天 30 秒；封顶 120 秒；没有位置或血量为 0 不自驱 |
| 发言过滤 | `spawn` / `disconnected` 丢弃；`owner_names` 为空时丢弃四个发言类事件；非主人公共聊天改记为 `chat overheard`，带 `addressed` 的仍算对话；非主人的私聊、靠近、受击丢弃 |
| 桥配置 | 补 `event_merge_ms=2000`、`event_urgent_ms=1000`；正版认证补 `profiles_folder` |
| 前置检查 | 正版认证缺账号或没有缓存时返回 `auth_required`，离线模式直接放行 |
| 步骤 | `user_prompt()` 的 `steps` 按本轮是否有玩家话语，选“对话”或“自驱”两份 |

### 8.4 自驱

纯事件驱动下没人说话就没有输入，会话会一直不动。`session._maybe_self_start()` 在每次 `tick()` 里判三道闸：

| 闸 | 条件 | 行为 |
|---|---|---|
| 退避 | 挂起，或正在跑一轮 | 不开轮，只记 `drive_deferred`，事件轮结束后不补跑 |
| 让位 | 队列里有事件急件 | 不开轮，也不往队列里排自驱 |
| 到点 | 首轮距连接成功满 5 秒，之后距上次活动满间隔，且 `self_start_ready()` 为真 | 推一条 `self_start` 开轮 |

首轮只等 `_FIRST_DRIVE_S=5` 秒，不走翻倍周期；开过一轮后转入 `base * 2 ** 连续自驱次数`，封顶 `self_start_max_interval`。首轮待办由 `next_wake()` 提前唤醒定时器，玩家发言会清掉它，进世界、天亮这类系统事件不会。任何非自驱输入入队都会把计数与上次时刻归零，并清掉队列里攒着的自驱条目。

注入文本由游戏给：`self_start_prompt(rhythm)` 返回自驱提示，会话在 user 段按 `self_start` 类型成块。自驱轮不依赖生存危机：计划主导日常行动，没有计划或计划已完成时由模型新建一份。

### 8.5 游戏提示块

会话每轮 tick 调一次 `sync(rhythm, now)`，让游戏刷新自持的跨轮状态，返回值是这一轮结束的状态正文，交给 `PlanBoard.note_cleared()` 记一句“复核计划”，由下一次 `plan_text()` 取走一次。

`user_prompt(dialog)` 返回两段内容。`notice` 是已经拼好的提示块，自带块标题，原样放进 `## 你需要关注的信息` 的第一个位置；`steps` 是行动步骤，接在整条 user 消息末尾。`dialog` 表示本轮有玩家话语，由类型登记表的 `from_owner` 判定后传入，游戏据此取不同的步骤段落。对话轮、事件轮和自驱轮都会带这两段。块里的文案与排序归游戏，通用层不认识块名。

### 8.6 Minecraft 的生存危机表

`minecraft/emergencies.py` 的 `EmergencyBoard` 只在 Minecraft 子包内使用，通用层不引用。

| 方法 | 行为 |
|---|---|
| `refresh(rhythm, now)` | 并入本轮提议、丢掉已解除与过期的，返回丢掉那些的正文 |
| `text()` | 优先级最小的一条正文，没有返回空串 |

生命周期跟着适配器：`adapter_factory()` 每局新建适配器，表随之从空开始。

提议字段为 `key`、`text_key`、`params`、`priority`、`ttl_s`；同 `key` 刷新文案与期限，超过 8 条按优先级截断。

| key | 何时出现 | 优先级 | 解除判定 |
|---|---|---|---|
| `escape` | 岩浆里，或在水里且氧气 ≤6 | 0 | 脱离这两种状态 |
| `heal` | 血量 ≤8；8 格内有敌对生物时文案换成先脱身 | 1 | 血量 ≥14 |
| `feed` | 血量 >8 且饥饿 ≤8 | 2 | 饥饿 ≥14 |

生存危机只覆盖岩浆、溺水、低血与饥饿。`danger` 提供岩浆、水、氧气与敌对生物读数。天黑不算危机，夜间照常行动，要不要避险由模型按计划判。日常行动由计划驱动。

## §9 提示词与输出

### 9.1 系统提示

`build_system_prompt()` 按固定顺序拼接，空段跳过。前缀逐轮不变，这是 prompt 缓存生效的前提。

| 顺序 | 段 |
|---|---|
| 1 | 身份：桌宠在游戏里陪玩，身体在游戏内，一直在连麦 |
| 2 | `[当前模式]`：一起玩中的游戏名，桌面动作暂停 |
| 3 | `[人格设定]` 与 `[人格台词范例]`，没有配置时整段不出现 |
| 4 | 游戏提示块：Minecraft 为 `[Minecraft游戏说明]`、`[脚本规范]`、op 清单、操作指引索引 |
| 5 | `[表达底线]` |
| 6 | `[输入可信度]` |
| 7 | `[一起玩]` |
| 8 | `[记忆]` |
| 9 | `[输出格式]` |
| 10 | `[关于用户的记忆]`，只在召回非空时出现 |

身份段是游戏会话专用版本，不复用桌面 `_IDENTITY_GUIDE`（那里把身份固定成“生活在电脑桌面上”）。

### 9.2 user 段

| 部分 | 内容 |
|---|---|
| `## 当前状态` | 固定说明一句，加 `scene_text()` 与 `plan_text()` |
| `## 你需要关注的信息` | 按类型分块，块序按首次出现；同类型多条合成一块 |
| 块标题 | `### <label>`，`label` 由该游戏的 `event_hint()` 给出；`label` 为空的类型不进这一段 |
| 时间前缀 | 排队超过 5 秒的条目在正文前加 `[N 秒前]`、`[N 分钟前]`、`[N 小时前]` |
| 块尾 | 该类型的 `hint`，即到达时的应对方向 |
| 丢弃提示 | 队列溢出记的那句“其间还有约 N 件事没有记下” |
| 行动步骤 | 游戏给的 `user_prompt().steps`，接在整段末尾 |
一次调用会带走队列里所有可带的条目，因此一批里常混有不同时刻发生的事。状态是这一轮现读的，事件是排队时发生的，时间前缀与 `## 当前状态` 的说明共同给出先后关系：以状态为当前值，带前缀的条目是历史。

### 9.3 输出规范

游戏会话有独立的一套输出标签，只认三个：

| 标签 | 必填 | 去向 |
|---|---|---|
| `Summary:` | 是 | 进历史，作为这一步的打算 |
| `Speech:` | 否 | 台词，经 `speak` 播出 |
| `Emotion:` | 否 | 头顶表情，经 `show_emotion` 播出 |

`Action`、`Mood`、`Vitals` 是桌面规范的标签，出现即结束当前字段的续行，其正文不入输出。未知标签与没有标签的正文一律丢弃。`Emotion` 取 `none`、`null`、`无` 时视为空；多个表情名合并成逗号串。

调工具的轮次不写标签：正文留空，只给工具调用，台词写进该次调用的 `aside`。收尾轮次才按标签输出。

`PlaytogetherSessionOutput` 只有 `summary`、`speech`、`emotion`、`raw` 四个字段；写入事件日志时转成 `summary`、`emotion`、`speech_parts` 与版本号。

### 9.4 会话窗口与投影

事件按 `session_id` 隔离，切会话即切窗口。四个 meta 键：

| 键 | 作用 |
|---|---|
| `playtogether_parent` | 进入游戏前的桌面会话 id |
| `playtogether_active` | 正在进行的游戏会话 id；为空表示没有进行中的会话 |
| `playtogether_session` | 游戏会话 id，下一局接着用同一条历史 |
| `playtogether_round_start` | 本局摘要的起点序号；正常收场写完摘要才清 |

`enter_session()` 记下父会话，复用或新建游戏会话，写 `playtogether_active`，两侧各写一条开局 `system_note`。`leave_session()` 切回桌面会话，清 `playtogether_active`，两侧各写一条收场 `system_note`，时长满 60 秒才带分钟数。`recover_on_startup()` 在启动时读 `playtogether_active`，非空即切回父会话并清空该键。

历史投影沿用 `build_history()` 与 `profile=tool_channel:native`。配额由 `playtogether_budget()` 给出：条数取 `context_quota()["entries"]` 经 `elastic_cap()` 放大 40%，token 取 `context_quota()["tokens"]`，淘汰边界取 `now - CONTEXT_HALF_LIFE_S`。

### 9.5 滚动摘要

每轮写完后检查未覆盖的对话，达到触发线就在后台压一次：

| 项 | 值 |
|---|---|
| 保留条数 `keep` | `context_quota()["entries"]` |
| 触发线 | `elastic_cap(keep)` |
| 范围 | 最旧一段对话与工具结果；末尾未闭合的工具组不压 |
| 写回 | `append_summary(store, session_id, text, covers)`，覆盖区间内的原文在投影时隐藏 |
| 模型调用 | `max_tokens=512`，正文是这一段摊平后的对话行 |
| 并发 | 同一段只让一路压，按 `session_id:covers[0]` 占位，完成即释放 |
| 线程 | 后台线程，不阻塞轮次结算 |

滚动摘要写进游戏会话，解决局内记不住；结束摘要写进桌面会话，解决局后全忘。

### 9.6 结束摘要

会话时长不足 120 秒不写摘要。写入流程：

| 步骤 | 做法 |
|---|---|
| 1 | `mark_started()` 记摘要起点；上一局没有正常收场时沿用它的起点，两局并进同一条摘要 |
| 2 | 收场时先 `leave_session()` 切回桌面会话，再把摘要派到后台 |
| 3 | 取本局 `seq > start_seq` 的事件，按“已压摘要 + 对话”摊平 |
| 4 | 调一次模型，`max_tokens=512`，提示词要求三到五句、第三人称、只写记录里的事实 |
| 5 | 写成功才清 `playtogether_round_start`；失败保留，下一局一并压 |

摘要正文写 `EventStore`，同时另存一条 `event`、`L2`、`importance=3` 的长期记忆；会话内记下的长期记忆由模型用 `memorize` 主动写，落库类别固定 `game_memory`。

## §10 配置

### 10.1 全局键

进 `_KEY_META`，由 `gen_docs.py` 生成到 `docs/reference/config.md`。

| 键 | 默认 | 作用 |
|---|---|---|
| `PLAY_BRIDGE_NODE` | `node` | 桥的 node 可执行文件 |
| `PLAY_BRIDGE_DIR` | 空 | 桥目录；空时按包位置解析 `game-bridge/` |
| `PLAYTOGETHER_CONTEXT_ENTRIES` | 50 | 上下文基础条数，弹性上限与摘要触发线的基数 |
| `PLAYTOGETHER_CONTEXT_TOKENS` | 32768 | 上下文 token 预算 |
| `LLM_TOOL_MAX_ROUNDS` | 99 | 工具轮次上限，范围 10 到 99 |
| `LLM_STREAM_TIMEOUT` | 120 | 流式调用总超时秒数 |
| `CONTEXT_HALF_LIFE_S` | 1800 | 投影评分半衰期 |
| `NATIVE_REPLAY_ARGS` | `minimal` | 历史工具参数的回放方式 |

桥的 node 路径与目录与具体游戏无关，所有游戏共用一份。

### 10.2 游戏私有

子包目录下 `config.json` 优先，缺失时用 `config.example.json`；`config.json` 进 `.gitignore`，与工具私有配置同一套约定。

```jsonc
{
    "host": "127.0.0.1",
    "port": 25565,
    "username": "Koishi",
    "version": "",
    "auth": "offline",
    "auth_account": "",
    "owner_names": [],
    "reconnect_max": 5,
    "event_merge_ms": 2000,
    "event_urgent_ms": 1000,
    "min_turn_gap_ms": 3000,
    "inbox_cap": 200,
    "context_entries": 50,
    "context_tokens": 32768,
    "allow_commands": false,
    "wake_s": 2.0,
    "idle_s": 20.0,
    "self_start_enabled": true,
    "self_start_interval_s": 30.0,
    "self_start_night_interval_s": 20.0,
    "self_start_max_interval_s": 120.0
}
```

| 键 | 默认 | 读取方 | 说明 |
|---|---|---|---|
| `host` / `port` | `127.0.0.1` / 25565 | 桥 | 服务器地址与端口 |
| `username` | `Koishi` | 桥 | 游戏内名字 |
| `version` | 空 | 桥 | 协议版本；空则自动探测 |
| `auth` | `offline` | 桥 | `offline` 离线，`microsoft` 正版 |
| `auth_account` | 空 | Python | 正版登录账号 |
| `owner_names` | 空 | Python | 主人名单，决定发言与靠近叫不叫醒 |
| `reconnect_max` | 5 | 桥 | 重连上限 |
| `event_merge_ms` | 2000 | 桥 | 合并档窗口 |
| `event_urgent_ms` | 1000 | 桥 | 急件档窗口 |
| `min_turn_gap_ms` | 3000 | Python | 两次模型调用的最短间隔 |
| `inbox_cap` | 200 | Python | 队列上限条数 |
| `context_entries` | 50 | Python | 投影对话条数 |
| `context_tokens` | 32768 | Python | 投影 token 预算 |
| `allow_commands` | false | 桥 | 是否允许 `command`；边界见 §7.9 |
| `wake_s` | 2.0 | Python | 事件到达后的唤醒间隔，条件见 §12 |
| `idle_s` | 20.0 | Python | 无事可做时的基础间隔 |
| `self_start_enabled` | true | Python | 是否允许自驱 |
| `self_start_interval_s` | 30.0 | Python | 白天自驱间隔 |
| `self_start_night_interval_s` | 20.0 | Python | 夜晚自驱间隔 |
| `self_start_max_interval_s` | 120.0 | Python | 翻倍封顶 |

连接参数在会话启动时拼成环境变量交给桥；运行期改动需要重新发起会话。

### 10.3 配置入口

全局 `PLAY_*` 与该游戏私有配置都在该游戏的会话面板，不放桌宠设置页。`gen_docs.py` 不扫描子包配置：它是游戏实现的一部分，与工具私有配置同等对待。

## §11 与现有模块的边界

### 11.1 复用

| 模块 | 复用方式 |
|---|---|
| `brain.llm_gateway` / `providers` | 流式补全、失败重试与输出预算沿用 |
| `brain.events.EventStore` | 按 `session_id` 隔离窗口，`append()` 写摘要，`load()` 读本会话 |
| `brain.projection` / `brain.history` | 历史投影与配额构造 |
| `brain.tool_batch.execute_tool_batch` | 工具批的派发、执行与记账 |
| `tools.registry` / `tools.executor` / `tools.output` | 工具注册、执行与输出契约 |
| `brain.summary` | `next_batch`、`append_summary`、占位与释放 |
| `config` | 全局键与生成文档 |

### 11.2 不共用

| 模块 | 原因 |
|---|---|
| `brain.parsing` | 标签与动作名校验指向桌面动作表 |
| `brain.output.BehaviorOutput` | 字段集与桌面行为绑定，游戏会话用 `PlaytogetherSessionOutput` |
| `brain.context_builder` | 每种用途一套 prompt 拼装，游戏会话的上下文组成不同 |
| `brain.behavior` | 会话生命周期、模式矩阵与锁都不适用 |
| `brain.base.BrainMixin._context` | 桌面场景的调试快照，游戏会话不写入 |
| `TOOL_CTX.speech` | 无条件发信号，拦不住迟到台词；游戏会话走注入的 `speak` |

### 11.3 让位

会话期间桌面机制不参与，共 10 处判断，统一读 `desktop_yield.session_active()`。

| 位置 | 行为 |
|---|---|
| `pet/agent/scheduled_tasks.py` 的 `_autonomous` | 跳过 `mid` tick 的自主决策 |
| 同文件的 `_brain_watchdog` | 跳过脑线程挂死检测 |
| 同文件的 `_unconsciousness` | 跳过无意识动作，并清空待机计时 |
| 同文件的 `_mood_check` | 跳过自然衰减，阈值检查照常 |
| `pet/brain/base.py` 的 `maintenance()` | 跳过 `compact()`；artifact 清理与未闭合组扫描照常 |
| `pet/agent/pet_agent.py` 的 `_on_dock_changed` | 只同步觅食工具，不写事件、不打断当前调用 |
| 同文件的 `trigger_once` | 跳过启动时的自主决策 |
| 同文件的 `_trigger_interact` | `request_interact` 转成 `tick` 入队；`grabbed`、`released`、`window_lost` 忽略并记日志 |
| 同文件的 `_trigger_chat` | 投递 `normal_chat`，再 `pump()`；对话历史由会话统一写 |
| 同文件的 `_trigger_analyze` | 拒绝并说明会话期间看不了文件 |

`maintenance()` 这一条后果最重：`compact()` 的 `session_id` 缺省取当前会话，会话期间正指向游戏会话，放任执行会把正在进行的上下文折叠成快照。

用户输入改道后 `PetState` 不进 `INTERACTING`，看门狗的两个前置状态都不成立；`is_game_active()` 的判断保留为第二道保险。

### 11.4 工具注册与可见性

| 项 | 何时注册 | 可见性 |
|---|---|---|
| `:minecraft start` / `:minecraft stop` 命令 | 装配时由子包 `register()` 登记 | 命令本身不依赖桥 |
| `minecraft` 工具载体 | 装配时注册，`meta=True`、`side_effect=True`、`serial=True` | 不进右键工具菜单与 `tool_search` 管理列表 |
| `minecraft__start` / `stop` | 装配时登记，超时 45 秒 / 15 秒 | 会话内也可调用；重复开始返回“已经在一起玩” |
| `minecraft__script` / `cancel` / `view` / `guidance` | 握手后由 `attach_tools()` 登记 | 会话结束由 `detach_tools()` 移除 |
| `recall` / `memorize` / `plan` | 全局登记，分组含 `playtogether` | 会话内随分组下发 |

会话内下发的工具声明取 `minecraft` 与 `playtogether` 两组；桌面场景不激活这两组。

### 11.5 不碰

`Scheduler` 的间隔与暂停、`PetState` 的取值、`Behavior` 的模式矩阵与锁、`ToolExecutor` 的超时语义、`pet/game/` 的回合制游戏。实时会话不进入这些路径，因此不为它们增加实时语义。

## §12 已知限制

| 项 | 现状 |
|---|---|
| 异步动作回执 | 桥侧只有测试桩 `stub.js` 的 `goto` 会发 `task_done`；Minecraft 桥的 op 全部执行完才回 `reply`。Python 的系统类型表没有 `task_done`，该事件到达时在 `InputQueue.push()` 的查表处抛 `KeyError`，被 `_accept_bridge_event` 捕获并记一条“未登记的游戏事件被丢弃”，条目不入队 |
| 完成回执字段 | `InputType.completion` 与 `record_completion` 的注入都在，没有类型声明 `completion=True`，写 `tool_result` 的分支不可达 |
| 能力发现的 `async` 字段 | 只有 `stub.js` 的 catalog 声明；Minecraft 的 catalog 无此字段，Python 也不读取 |
| 桥内无任务队列 | `src/runtime/` 只有 `context.js` 与 `op.js`；`call` 查到 op 后 `await run()`，长动作靠 op 自身超时与 §7.5 的服务端兜底 |
| `follow` 的时限 | op 声明 `timeout: 0`，自身不设超时；服务端按 `max(10 秒, 0 + 1 秒)` 取 10 秒，超时后回 `timeout` 并调 `cancel` |
| 脚本进度 | 没有 `script_status` op；成功回执只给 `headline`、`result` 与日志末 20 行，失败回执才附已跑步骤的摘要 |
| 节奏字段 | `next_delay()` 读 `event_pending` 走 `wake_s` 分支，`terminal()` 读 `bridge_gone`、`reconnect_exhausted`、`observe_failures`；这些键都不在 `rhythm()` 的返回里。实际推进间隔固定 `idle_s`（20 秒），挂起时压到 2 秒；收场由宿主的桥存活检查与 `bridge_give_up` 事件承担 |
| 轮次上限 | 会话本身不设上限；单轮工具循环受 `LLM_TOOL_MAX_ROUNDS=99` 与上下文压力判定约束 |
| 队列上限 | 200 条；超限按 §5.4 的优先级丢弃并记账，提示随下一次取件交给模型 |
| 单连接 | 第二个 WS 连接以 1013 `busy` 关闭；同一时刻只服务一个游戏账号 |
| 切断不是真取消 | 令牌作废，在飞模型请求照跑照计费，迟到回调因编号或令牌不符被丢弃 |
| 摘要延迟写回 | 结束摘要在后台生成，桌面场景可能先开始自主行动 |
| 视觉输入 | 不截游戏窗口；`view` 用体素采样渲染图片，看不到实体外观与界面 |
| 蓝图建造 | 未接：`mineflayer-builder` 停在 2022 年，`prismarine-schematic` 只是 .schem 读写库，见 [playtogether 子系统](../subsystems/playtogether.md) 的建造一节 |
