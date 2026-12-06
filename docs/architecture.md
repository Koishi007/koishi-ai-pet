# 架构总览

本文是理解这个项目的入口：进程与线程怎么组织、一次决策从头到尾经过哪些环节、哪些文件负责什么。

- 本文**手写**，事实以代码为准；函数名与结构变化时需同步更新这里。
- 机械展开的参考表由脚本生成，见 [reference/](reference/)（配置项 / 动作 / 工具 / 粒子特效 / 提示词块 / 模块清单）。
- 术语（vitals、mood、needs、outcome、aside…）见 [glossary.md](glossary.md)。
- 子系统深入见 [subsystems/](subsystems/)：记忆、数值、动作动画、提示词、素材规格。
- 发布流程见 [operations/release.md](operations/release.md)，排障见 [operations/troubleshooting.md](operations/troubleshooting.md)。
- 某个设计「为什么这么做」见 [decisions/](decisions/README.md)。
- 参与开发看 [../CONTRIBUTING.md](../CONTRIBUTING.md)。

## 1. 一分钟速览

桌宠是单进程 GUI 程序：一个 Qt 主线程负责界面，一条「脑线程」按需发起 LLM 请求，
三档定时器驱动生理/心理数值、自主决策与后台维护。

```mermaid
flowchart TB
    subgraph sense[感知]
        W[窗口探测<br/>window_detector]
        S[截图<br/>screen_reader]
    end
    subgraph decide[决策]
        C[上下文组装<br/>context_builder]
        B[LLM 调用与输出解析<br/>behavior]
        T[工具调用<br/>tools/executor]
    end
    subgraph act[表达]
        P[宠物窗口与气泡<br/>ui/*]
        A[动作队列<br/>action/action_queue]
        FX[粒子特效<br/>ui/particle]
    end
    subgraph state[状态]
        V[生理数值<br/>pulse/vitals]
        M[心理数值<br/>pulse/mood]
        MM[记忆<br/>brain/memory]
    end
    W & S --> C --> B --> T
    B --> P & A
    A --> FX
    A --> V
    B --> M & MM
    V & M --> C
    MM --> C
```

分层的边界是：`ui` 只管画与点，`agent` 管编排，`brain` 管与模型交互与记忆，`action` 管动作执行，
`pulse` 管数值，`tools` 是被 LLM 调用的外部能力。另有三个**外围模块**：`food`（觅食玩法）、
`game`（小游戏）、`voice`（语音输入） - 它们只依赖 `config` 与 `tools.context`，要让桌宠说话、记一笔
或弹面板时一律走 `TOOL_CTX` 或注入回调，**不得**直接 import `ui` / `agent`（依赖方向见 §11.13）。

贯穿全项目的几条取向，改动时可以拿它们当尺子：

- **简单优先**：单进程、无 asyncio、无线程池；能用一个定时器解决的不要引入调度框架。
- **真源优先**：每类事实只写一处（配置 `_KEY_META`、动作 `REGISTRY`、特效 `_SPAWNERS`、工具注册表），
  其余由 `scripts/gen_docs.py` 生成，靠 CI 防漂移。
- **隔离优先**：测试与文档脚本必须能在不碰用户配置、不装 Qt、不联网的前提下跑起来
  （临时目录 + offscreen + 空模块顶替）。
- **缓存优先**：system prompt 的静态前缀（身份 → 感知段 → 任务段）必须逐轮保持不变；
  时间、窗口原始数据、用户消息、截图放 user 段；感受、需求、旧事、事件、召回记忆等受控运行时块
  只排在静态前缀之后（`<<FEELING>>` 锚点位置），这样服务端缓存仍能命中前缀。
- **装配集中**：跨层协作靠模块级单例（`config` / `TOOL_REGISTRY` / `TOOL_CTX` / `GAME`）在 `main()`
  里接线，下层不反向 import 上层，详见
  [0009](decisions/0009-layering-by-singletons-and-deferred-imports.md)。

## 2. 进程与线程模型

单进程、无 `asyncio`、无线程池、无 multiprocessing。跨线程协作靠 Qt 信号；需要长耗时又不想占线程的
操作（记忆落库、摘要、单个工具）另起 daemon 线程。

| 执行体 | 职责 | 关键文件 |
|---|---|---|
| GUI 主线程 | 所有 QWidget/QObject；定时器回调；动作队列推进；状态迁移；LLM 结果落 UI | `pet/app.py`、`pet/ui/` |
| 脑线程（同一时刻最多一条） | 一次决策全流程：组装上下文 → 调 LLM → 解析输出 → 执行工具轮次 | `pet/agent/pet_agent.py`、`pet/brain/behavior.py` |
| 调度器 fast（默认 1s） | 看门狗、生理 tick、待机动画、粒子 | `pet/agent/scheduler.py`、`pet/agent/scheduled_tasks.py` |
| 调度器 mid（默认 300s） | 自主决策触发 | 同上 |
| 调度器 slow（默认 600s） | 数值落库、数值衰减、记忆维护、对话清理 | 同上 |
| 一起玩会话（会话存活期间） | 游戏输入队列推进、急件判定、`run`/`hold` 迁移；只在 GUI 主线程执行 | `pet/playtogether/session.py`、`pet/playtogether/qt_host.py` |
| daemon 线程 | 记忆写入、摘要生成、单个工具执行、语音识别、定时提醒取 @、一起玩的模型调用与工具轮次、游戏会话结束摘要 | `pet/brain/memory*.py`、`pet/tools/executor.py`、`pet/tools/bilibili/schedule.py`、`pet/voice/`、`pet/playtogether/turn.py`、`pet/playtogether/session_window.py` |

要点：

- **脑线程单例**：`PetAgent._async_brain()` 在启动新线程前会取消并「退休」旧线程；`_retire()`
  绝不析构仍在运行的 QThread，只是持引用等它自己结束，避免 Qt 崩溃。
- **抢锁失败即降级**：流式决策要抢 `Behavior` 内部的一把 `RLock`，同一时刻只允许一条管线真正
  跑 LLM。autonomous / interact 抢不到锁就降级本地兜底（`pet/brain/local_fallback.py`），chat 抢不到直接
  回一句固定台词加 `look_around`，都不排队；非流式路径不抢锁。
- **数值只在主线程改**：`vitals`/`mood` 的修改与落库都发生在主线程（定时器回调或 `_on_brain_result`），
  脑线程只回传 delta。
- **取消靠协作**：脑线程不会被杀掉，靠调用令牌 `_call_token` 让旧管线在下一个轮询点自行退出；令牌在派发时固定，中断与新调用都作废旧令牌，旧管线的流式分片与结果回调随之丢弃。
- **一起玩独占主线程**：`pet/playtogether/session.py` 的 `pump()` 只在 GUI 主线程执行，`_pumping`、`_again`、`_busy`、`hold` 都是无锁字段，跨线程访问即数据竞争。桥的 WS 回调一律经 `qt_host.py` 注入的 `dispatch` 回到主线程再入队；一次调用的取件也在主线程完成，计算交给 daemon 线程，结果再经 `dispatch` 回主线程结算。定时推进器随会话启停，不在无会话时空转。会话期间 `Scheduler` 的 `mid` 自主决策让位，看门狗不接管。

## 3. 启动与退出

启动（`pet/app.py` 的 `main()`）：

1. 配置加载与控制台日志：`LOG_LEVEL` 决定控制台与日志窗口的级别。
2. 单实例锁：`QLockFile`（与 `settings.json` 同目录）；已被占用则弹提示并退出，锁不可用则放行并告警。
3. 应用上一次更新遗留的 `update.*.new` 脚本（`pet/self_update.py`）。
4. 挂上文件日志 `logs/koishiai.log`（按天轮转，保留 3 份，固定 DEBUG，不受 `LOG_LEVEL` 影响）；崩溃钩子在 `pet/__init__.py`
   导入期就装好了，`main()` 里只按配置开关。
5. 加载工具插件：`load_tools(config.TOOLS_ENABLED)`（缺依赖的工具首次会 pip 安装）。
6. 创建 `QApplication` → `PetAgent` → `PetWindow` → 气泡/托盘 → 信号互联。
7. `window.show()` → `agent.start()`（启动 5 秒后触发第一轮自主决策）→ 托盘 → 延迟 5 秒做版本检查 → `app.exec()`。

退出：`aboutToQuit` 清日志 handler 与启动标记、释放单实例锁；`_do_quit()` 保存上下文与统计、`agent.stop()`；
若仍有脑线程在跑，用 `os._exit()` 跳过解释器清理，避免退出期崩溃。

## 4. 数据流：一次决策的全过程

以自主决策为例，环节与归属：

1. **感知**：窗口探测 `context_builder.build_window_context()`（分平台后端在 `pet/brain/*_detector.py`，
   过滤遮挡后取前若干个窗口，输出中文文本）；截图 `pet/agent/screen_reader.py`（受 `VISION_ENABLED` 控制）。
2. **上下文组装**：`pet/brain/context_builder.py`。三个入口 `build_autonomous_decide` / `build_chat_decide` /
   `build_interact`，内部按「静态块 + 运行时块 + 记忆」拼装，详见第 5 节。
3. **LLM 调用**：`pet/brain/behavior.py` 的流式路径 `*_decide_stream`（首选）与非流式 `*_decide`（回退），
   请求本身经 `pet/brain/llm_gateway.py` 的 `complete()` / `stream()` 发出，输出上限由 `pet/brain/budget.py` 按模式/思考/工具算
   （基线 + 思考预留 + 工具预留，统一硬上限封顶，用户不参与）。客户端 `pet/brain/llm_client.py`
   维护首选/备选两套方案，每套方案持有一个 provider；通道的编码、异常映射与思考判据在
   `pet/brain/providers/` 下，见 [provider 抽象设计](specs/2026-11-23-llm-provider-abstraction-design.md)。
   重试与降级策略在 `pet/brain/llm_retry.py`，只针对中性错误族分类。
   请求链开始时 `reset_effective()` 落到一套有 provider 的方案：首选建不起来时直接使用完整备选，
   两套都不可用才走本地兜底。连接是否完整由 `llm_client.profile_complete` 读配置组装后判定，
   规则来自 `PROVIDER_SPECS` 的 `url_optional`；设置页手里只有界面值，走同一规则的
   `llm_client.connection_complete`。
4. **输出解析**：按行前缀分派 - `Summary` / `Speech` / `Action` / `Memory` / `Emotion` / `Mood` / `Vitals`
   （`pet/brain/parsing.py`，流式与非流式共用一套行标签，聚合为 `BehaviorOutput`）。
   同一字段出现多行时，`Summary` / `Memory` / `Mood` / `Vitals` 只取第一条，`Speech` 全部保留且按换行分段。
   解析出的字段与原文一起写入会话事件日志（`BehaviorOutput.assistant_fields`）：字段供投影，
   原文（≤4KB）只作审计；投影按协议顺序还原字段行（见[投影设计](specs/2026-10-22-session-event-log-projection-design.md) §3.2）。
   结束原因（`finish_reason`）由解析器回传给编排方；本轮没有拿到可用输出时由
   `pet/brain/repair.py` 的 `retry_if_incomplete` 重试一次，按原因分两条路：
   `BehaviorOutput.call_failed`（调用异常、流式总超时）原样重发，不发格式修复提示；
   缺必填字段（`Summary`、`Action`）走修复模式，修复提示点明缺了哪个字段，并按任务给出 Action 数量要求，
   上一轮原文（截断后）作为待修复数据回传，要求保留已符合协议的字段行、只补齐缺失字段；流式与非流式都回传；
   流式重试前先作废已流出的半截台词（`speak_stream_discard` → `SpeechBubble.discard_stream`），避免补写后重复播出；
   有副作用的工具轮次不重试。只有上一轮 `length`（上限被思考占满）才在修复轮关掉思考，其余失败保持调用方与用户设定。
   两次都缺 `Action` 时入口补 `sit 5s`（`Behavior._decide_with_repair`，流式与非流式一致）；
   工具轮的最终解析关掉动作兜底（`action_fallback=False`），缺字段才能被这条重试看见。
5. **工具轮次**：`pet/brain/tool_loop.py` 循环执行 LLM 请求的工具，最多 `LLM_TOOL_MAX_ROUNDS` 轮；
   元工具（`tool_search`、`recall` 等）不占配额。单个工具在 `pet/tools/executor.py` 里带超时执行。
6. **动作执行**：`BehaviorOutput` 里的动作交给 `ActionQueue`（`pet/action/action_queue.py`）串行播放，
   实际动作方法在 `pet/action/action.py`；重力与「站在窗口上」由 `pet/action/gravity.py` 负责。
   动作正常结束后结算产出（`pet/action/outcome.py`），钓鱼等玩法由此接入。
7. **数值更新**：LLM 给出的 `Mood`/`Vitals` 增量落到 `pet/pulse/mood.py`、`pet/pulse/vitals.py`；
   动作本身也消耗精力（`Vitals.apply_action_delta`，fast tick）；自然衰减在 slow tick。
8. **持久化**：数值与上下文、记忆、对话历史写 SQLite（`pet/db.py` 统一连接），见第 10 节。

## 5. 上下文与提示词组装

system prompt 由三段拼起来：

1. **静态块**：`pet/brain/prompts.py` 的 `build_system_prompt(mode, task)` 生成：身份、独立生活设定、
   输入可信度、人格、称呼、表达底线、记忆格式、感知段（含动作表）、任务段。
2. **运行时块**：`context_builder._build_system()` 生成后替换 `<<FEELING>>` 锚点：
   `[你现在的状态]`、`[你惦记着的事]`、`[最近发生了什么]`。
   锚点排在感知段与任务段之后，运行时块因此落在静态前缀末尾，不破坏前缀缓存。
3. **记忆检索**：`[你对用户的记忆]`，由 `pet/brain/memory.py` 的召回策略给出。

`mode` 决定感知段、`task` 决定任务段；合法组合是白名单，写错直接抛 `ValueError`。

块的顺序、每条任务的差异、动态块的生命周期与拼装取舍见
[subsystems/context-and-prompts.md](subsystems/context-and-prompts.md)；
块的机械清单见 [reference/prompt-blocks.md](reference/prompt-blocks.md)；
数值如何被译成感受与需求阈值见 [subsystems/vitals-and-mood.md](subsystems/vitals-and-mood.md) §4。
「为什么这么切分」（system 稳定换 prompt 缓存、数值不直接进提示词、做法只写一处、交互不注入需求）
的理由见 [decisions/](decisions/) 的 0001 / 0003 / 0004。

## 6. 四条任务路径

| | autonomous | chat | analyze | interact |
|---|---|---|---|---|
| 触发 | mid tick；启动 5 秒后 | 用户发送消息 | 文件气泡的看一看 | 抓起/放下/站立窗口消失/投喂/工具请求 |
| 入口 | `PetAgent._autonomous_pipeline` | `_trigger_chat` → `_dialogue_pipeline` | `_trigger_analyze` → `_dialogue_pipeline` | `_trigger_interact` → `_interact_pipeline` |
| 提示词 | `autonomous_vision` / `autonomous_non_vision` | `chat_vision` / `chat_non_vision` | `analyze` | `interact` |
| 状态 | 需 IDLE 才能进入 AUTONOMOUS | 进入 INTERACTING，交互中被忽略 | 同 chat | 进入 INTERACTING，15 秒 hint 级冷却（文件动作、投喂、觅食、工具播报传 `cooldown_ms=0` 关闭） |
| 产出 | 气泡、动作、数值变化、记忆 | 同上 + 对话历史 | 摘要与判断，动作可选 | 通常只有一句话 |

补充：**鼠标悬停不发 LLM 请求**，只显示聊天气泡、喂食与音乐按钮；真正触发决策的是拖拽、放置、
窗口消失、投喂等事件。四条路径共享同一个工具轮次预算与看门狗。贴边时 user 段追加 `[贴边状态]`，
system 动作表换成 `EDGE_ACTION_NAMES` 的八个贴边动作；调度器、状态机、气泡与粒子不变。

## 7. 状态机与看门狗

状态只有三个：`IDLE`、`AUTONOMOUS`、`INTERACTING`（`pet/agent/state.py`）。
合法迁移是三者之间相互转换，`can_decide`（空闲）才允许发起自主决策；`chat`、`analyze` 与 `interact`
共用 `INTERACTING`，因此三者互斥。`force()` 绕过校验，只给看门狗恢复用。

看门狗（fast tick `_brain_watchdog`）：

- 只在 `AUTONOMOUS`/`INTERACTING` 下检查，阈值 `BRAIN_STUCK_TIMEOUT`（默认 300 秒无进展）；
- 有进行中的游戏对局时视为有进展，避免等玩家落子的正常等待被误判；
- 「进展」由 `Behavior` 在收到 chunk、执行工具轮次等时机上报（`Behavior.note_progress`）；
- 判定挂死后：取消脑线程（退休延迟到下一次 `_async_brain` 或 `stop()` 再做）→ 强制回 `IDLE`
  → 关闭加载态 → 托盘提示。

崩溃与异常：`pet/crash_reporter.py` 写 `logs/startup.state` 标记运行状态，异常时落
`logs/crash/crash_*.json|.txt`（保留最近 10 份），下次启动若发现上次异常退出会补写报告。

### 一起玩会话

`pet/playtogether/` 是与会话同生命周期的长活运行时，不进入上面的三态状态机。
会话是否存活由 `desktop_yield.session_active()` 回答，它是所有让位判断的唯一入口。

| 环节 | 位置 | 说明 |
|---|---|---|
| 输入入队 | `input_queue.py` | 用户对话、游戏事件、桥推送进同一个队列；按第一条控制条目划「墙」 |
| 开轮 | `input_queue.py` / `session.py` | 墙之前有急件即开轮；同类型急件的重入窗口由游戏适配器给 |
| 推进 | `session.py` 的 `pump()` | 唯一推进点，只在 GUI 主线程；`run` 在跑时不重入，`run.id` 对不上的回调丢弃 |
| 挂起 | `session.py` 的 `hold` | 空串即能动；那句话由游戏适配器 `hold_note()` 按状态读数报，模型端点连续失败时由会话自己置 |
| 输出 | `playtogether_output.py` | 独立规范：调工具的轮次只给工具调用、台词写 `aside`；收尾轮 `Summary` 必填，`Speech`/`Emotion` 可选，不定义 `Action`/`Mood`/`Vitals`/`Goal`/`Memory` |
| 上下文 | `session_window.py` | 切 `session_id` 得独立窗口；结束时摘要写回桌面会话 |
| 控制桥 | `bridge.py` + `game-bridge/` | 四类消息（`hello`/`call`/`reply`/`event`），`ready` 带 op 清单；桥内分协议层、运行时层与游戏子包，见 [游戏桥分层](specs/2026-11-29-game-bridge-layering-design.md) |

会话期间桌面管线让位（`desktop_yield.py` 判定）：`_autonomous`、`trigger_once`、`_unconsciousness`、
`_brain_watchdog` 跳过；`_mood_check` 只跳过衰减；`_on_dock_changed` 静默；
`Behavior.maintenance()` 跳过 `compact()`。用户对话改道为 `query` 进会话队列，
`request_interact` 转 `tick`，桌面窗口事件与文件分析在会话期间不支持。

`pump()` 的单步边界有一条隐含约束：一次调用必须先取件再交给模型，取件后队列里的急件自然不再成立，
循环因此必然收敛。若单步不取件，同步派发下 `pump` 会反复开轮。

## 8. 定时任务

| 档位 | 任务 | 作用 |
|---|---|---|
| fast | `_brain_watchdog` | 脑线程看门狗 |
| fast | `_vitals_tick` | 动作驱动的精力/饱食消耗；理智低时的表情与粒子 |
| fast | `_update_idle_anim`、`_spawn_particles` | 待机动画与粒子刷新 |
| mid | `_autonomous` | 自主决策触发 |
| slow | `_vitals_save`、`_mood_save` | 数值落库 |
| slow | `_vitals_check`、`_mood_check` | 阈值检查与自然衰减 |
| slow | `_memory_maintenance` | 记忆打分与容量清理、事件 artifact 清理 |
| slow | `_conversation_cleanup` | 对话历史清理 |

调度器会在系统空闲超过 `SCHEDULER_IDLE_TIMEOUT_MS` 时暂停全部定时器，用户回来再恢复；
`schedule_at()` 提供一次性闹钟（工具侧通过 `TOOL_CTX.register_alarm` 使用）。

## 9. 模块职责

| 包 | 职责 | 主要文件 |
|---|---|---|
| `pet/agent/` | 编排层：`PetAgent` 管线、三速调度、状态机、截图 | `pet_agent.py`、`scheduler.py`、`scheduled_tasks.py`、`state.py` |
| `pet/brain/` | 决策与记忆：上下文组装、LLM 客户端与重试、输出解析、会话事件日志与投影、记忆库与事件汇总、窗口探测、对话历史 | `behavior.py`、`context_builder.py`、`prompts.py`、`memory.py`、`memory_merge.py`、`events.py`、`projection.py`、`history.py` |
| `pet/action/` | 动作系统：动作定义与注册、帧动画播放队列、重力与站立、动作产出 | `registry.py`、`action.py`、`action_queue.py`、`gravity.py` |
| `pet/pulse/` | 数值引擎：生理（饱食/精力）与心理（好感/愉悦/理智），含衰减、阈值与落库 | `vitals.py`、`mood.py` |
| `pet/file_intake/` | 拖入文件的纯逻辑：类型嗅探、解码链、截断与额度、图片闸门与缩放、拒绝名单、目录摘要；桌面与文档目录解析及写入白名单 | `sniff.py`、`text.py`、`image.py`、`paths.py` |
| `pet/tools/` | 工具层：注册表（含终端命令登记）、执行器、上下文、输出契约、加载器，以及各工具子包 | `registry.py`、`executor.py`、`context.py`、`output.py` |
| `pet/terminal/` | 终端能力：命令解析与内建路由、执行核心、策略与沙箱、两个入口共用的 `TerminalRunner`，不依赖 Qt | `core.py`、`policy.py`、`runner.py`、`confirm.py` |
| `pet/cli/` | 终端本地命令：冒号前缀分发、内建命令、输出排版与帮助；工具命令来自注册表登记，不写死具体工具，不依赖 Qt | `__init__.py`、`catalog.py`、`dispatch.py`、`builtins.py`、`format.py`、`types.py` |
| `pet/ui/` | 界面层：宠物窗口、各类气泡、表情、粒子、拖拽惯性钟摆、贴边几何、设置/调试/记忆面板、托盘、终端窗口与命令确认卡片 | `pet_window.py`、`particle.py`、`swing.py`、`edge_dock.py`、`settings_window.py`、`terminal_window.py`、`confirm_card.py` |
| `pet/food/` | 觅食：需求驱动的地面食物生成与食用 | `food.py` |
| `pet/game/` | 小游戏：猜数字、猜拳、井字棋、二十问、猜高低 | `gamebase.py` 与各游戏 |
| `pet/playtogether/` | 一起玩：输入队列与投递档、急件判定、挂起与推进、会话窗口切换与摘要写回、单轮计算与工具轮次、WS 控制桥客户端与依赖安装通道；每款游戏一个子包，游戏语义（含系统提示块、跨轮状态表与登录前置检查）在子包里，业务零 Qt，Qt 只在 `qt_host.py` 与 `<game>/panel.py` | `session.py`、`input_queue.py`、`input_types.py`、`plan.py`、`turn.py`、`bridge.py`、`bridge_install.py`、`qt_host.py`、`playtogether_catalog.py`、`launcher.py`、`minecraft/core.py`、`minecraft/emergencies.py`、`minecraft/minecraft_prompt.py`、`minecraft/panel.py` |
| `pet/voice/` | 语音输入：热键、麦克风采集、讯飞听写 | `voice_session.py` |
| `assets/` | 素材：每个动作一个目录（`<name>.json` + 帧 webp） | `assets/actions/` |
| `tests/` | pytest 用例（CI 在 ubuntu + windows 上跑） | 见 `CONTRIBUTING.md`；结构红线见 [test_architecture_contracts.py](../tests/test_architecture_contracts.py) |

`pet/brain/` 内一次决策的分工（各模块的公开入口见 [reference/modules.md](reference/modules.md)）：

| 模块 | 职责 |
|---|---|
| `behavior.py` | 编排中枢：六个决策入口、抢锁与降级、上下文与工具会话装配 |
| `llm_gateway.py` | LLM 请求：`complete()` 与 `stream()` 两个入口、工具通道降级、prompt 规模统计 |
| `llm_types.py` | 供应商边界的中性类型：工具调用、用量、补全结果、流式事件 |
| `llm_errors.py` | 供应商边界的异常族：鉴权、参数、未找到、限流、服务端、超时、连接、通道不可用 |
| `providers/` | 供应商边界：对话协议与能力声明、通道登记表 `registry.py`、各通道的编码与异常映射 |
| `budget.py` | 输出预算：按模式/思考/工具算 `max_tokens`，统一封顶（不给用户自定义） |
| `parsing.py` | 输出解析：行标签、字段取值、流式消费（流式与非流式共用一套规则） |
| `repair.py` | 空响应修复重试：无动作无台词时追加格式修复提示、改写 messages 再跑一次 |
| `tool_loop.py` | 工具轮次：执行、分组激活、轮次预算与最终行为解析 |
| `local_fallback.py` | 本地兜底：LLM 不可用或抢锁失败时的降级产出 |
| `summary.py` | 摘要执行端：取事件日志里未压缩的旧对话 → LLM 压缩或拼接 → 写回上下文 |
| `output.py` | 输出契约：`BehaviorOutput` / `ActionStep` / `CancelledError` |
| `events.py` | 会话事件日志：只追加写入、会话切换与旧会话回收 |
| `projection.py` | 投影：把事件还原成模型可见的 messages（纯函数） |
| `history.py` | 历史投影入口：读事件日志、回读 artifact 参数、构造配额并调投影；桌面与游戏共用 |
| `tool_channel.py` | 工具通道：native 优先，端点明确拒绝时按 user-note / system-note / none 降级并缓存；降档状态由 `ToolChannelState` 实例持有 |
| `conversation_store.py` | 对话历史：`chat_history` 表的读写与按天清理 |

顶层模块（`pet/*.py`）：

| 模块 | 职责 |
|---|---|
| `pet/__init__.py` | 包简介；**导入期安装崩溃收集钩子**（测试与文档脚本都用空模块顶替它） |
| `pet/__main__.py` | `python -m pet` 入口 |
| `pet/app.py` | 主入口：启动装配、Qt 对象创建、信号互联、退出流程 |
| `pet/auto_start.py` | 开机自启（Windows / macOS / Linux） |
| `pet/config.py` | 配置项真源 `_KEY_META` 与 `Config` 单例，负责合并 `settings.json` 与生成 schema |
| `pet/crash_reporter.py` | 崩溃报告、启动标记、原生崩溃（faulthandler）捕获 |
| `pet/db.py` | 数据库路径与统一 SQLite 连接配置（WAL、busy_timeout） |
| `pet/relaunch.py` | 托盘「重启」：按当前运行方式（源码 / 入口 exe / 打包）拉起新实例 |
| `pet/self_update.py` | 启动时应用上一次更新遗留的 `update.*.new` 脚本 |
| `pet/settings.py` | `settings.json` 的读写与跨平台路径、原子写入 |
| `pet/theme.py` | 界面样式令牌：色板、圆角、描边、投影、间距与字体链；供 `pet/ui` 与工具面板共用 |
| `pet/single_instance.py` | 单实例锁（`QLockFile`） |
| `pet/version_check.py` | 启动后检查 GitHub Release 版本（在后台 QThread 里跑） |
| `pet/version_utils.py` | 版本号解析与比较（纯逻辑，方便测试） |

每个 `.py` 的一句话职责见 [reference/modules.md](reference/modules.md)（生成物，随代码更新）。

## 10. 持久化与运行期文件

| 位置 | 内容 | 说明 |
|---|---|---|
| `%APPDATA%/KoishiAI/settings.json` | 用户配置（macOS/Linux 见 `pet/settings.py`） | 与默认值合并；`settings-schema.json` 是给外部编辑器的 schema |
| `<项目根>/pet.db` | SQLite：`vitals`、`mood`、`session_events`、`session_meta`、`session_artifacts`、`chat_history`、`pixel_canvases`、记忆相关表 | 连接参数统一在 `pet/db.py`（WAL、busy_timeout）；`context_entries` / `context_meta` 是旧表，代码不再读写 |
| `pet/tools/<tool>/config.json` | 工具私有配置 | 首次运行时由 `config.example.json` 复制生成 |
| `logs/` | `koishiai.log`（按天轮转 3 份）、`crash/`（崩溃报告）、`startup.state` | 排障的第一入口 |
| `KoishiAI.lock` | 单实例锁（与 settings.json 同目录） | 异常残留时可手删 |

更新流程（`update.sh` / `update.bat`）从 GitHub Release 下载源码包同步覆盖，
**保留** `venv/`、`logs/`、`*.db`、`config.json` 与更新脚本自身；用户配置在 `%APPDATA%`，不受影响。

## 11. 关键约定与不变量

改动前值得先确认的几条「红线」，它们大多没有被类型系统保护，只能靠人守：

1. **提示词块三处同步**：新增 `mode`/`task` 必须同时改 `_PERCEPTION_SECTIONS`、`_TASK_SECTIONS`
   与 `build_system_prompt` 里的组合白名单。
2. **阈值与文案档位同步**：需求判定阈值（`context_builder._NEED_THRESHOLD`）与感受描述的档位必须对齐；
   理智用 `SANITY_CRITICAL_THRESHOLD` 而非通用阈值（理智不参与自然衰减）。
3. **system 前缀逐轮不变**：时间、窗口原始数据、消息、截图放 user 段；感受/需求/旧事等运行时块
   只能通过 `<<FEELING>>` 锚点排在静态 system 前缀之后，插进前缀中间会让 prompt 缓存整段失效。
4. **被动注入的记忆不更新访问统计**：`MemoryStore.random_events()` 刻意不 `touch`，
   否则「被抽到」会提高权重，形成自我强化。
5. **动作名的唯一真源是 `ACTION_NAMES`**：LLM 输出会用它校验，未知动作被丢弃并兜底。
6. **粒子特效名唯一真源是 `_SPAWNERS`**：调试面板、动作映射都按这里的名字取。
7. **配置项唯一真源是 `_KEY_META`**：新增项要重新生成参考文档；要在设置界面显示还得在对应页签加控件。
   页签归属是界面代码手写的，和 `category` 不是一回事。通道专属键另在
   `pet/brain/providers/registry.py` 的 `PROVIDER_SPECS` 登记归属，两张表的一致性由用例守住。
8. **工具目录约定**：`pet/tools/<name>/__init__.py` 必须定义 `TOOL_NAME`、`TOOL_DESCRIPTION`、`register()`；
   `TOOL_GROUP`、`requirements.txt`、`config.example.json` 可选。
9. **素材成对**：`assets/actions/<name>/` 里的帧文件排序即播放顺序，`<name>.json` 缺失则该动作不加载。
10. **数值只在主线程改**：脑线程只回传 delta，落库在定时器里做。
11. **文档与代码同步**：改动配置/动作/工具/特效/提示词块后运行 `python scripts/gen_docs.py`，
    CI 会用 `--check` 拦截漂移。
12. **新增 `.py` 不要引入导入期副作用**：包导入期会安装崩溃钩子，测试与文档脚本都靠顶替模块来隔离。
    模块级只允许常量、类型、函数/类定义与注册表登记；实例化对象、开文件或数据库、连网、起线程
    都要推迟到首次使用。
13. **依赖方向只有一条硬红线**：`ui` / `agent` 是上层，其余包（`brain` / `action` / `pulse` / `tools` /
    `food` / `game` / `voice` / `playtogether`）一律不得顶层 import 它们；要驱动上层（让桌宠说话、记一笔、弹面板）
    用 `TOOL_CTX` 或注入回调，实现由 `pet/app.py` 的 `main()` 装配。
    下层之间有既有的双向依赖（`brain` ↔ `action`、`brain` ↔ `tools`），新增时只要不把上面这条红线
    反向、不制造新的环（见 §14）即可。
14. **不要跨对象访问私有成员**：需要别的类的能力就给它一个公开方法，或者把协作提到调用方。
    现存的例外列在 §14，新代码不要再加。
15. **函数内延迟 import 只在两种情况下写**：打断循环依赖、推迟重依赖（Qt / 平台后端 / playwright /
    供应商 SDK）。没有理由就不要延迟，写了就在旁边注明原因。现行两处：`google-genai` 只在
    `gemini_provider` 构造时导入，避免模块级加载 SDK；provider 模块由 `providers/registry.py` 的
    `_load()` 延迟解析，使 registry 的模块级依赖只有标准库。
16. **贴边只改活动范围**：`EDGE_ACTION_NAMES` 是贴边可用动作的唯一真源；贴边时 system 动作表只列这八个，
    `PetActions` 把同名动作映射到 `*_edge`，入队处丢弃表外动作；状态机与调度节奏不变，气泡与粒子保留。
17. **终端命令由工具自己登记**：`:timer`、`:todo`、`:knowledge` 这类命令在工具的 `register(registry)` 里
    用 `add_command()` 声明，`pet/cli` 只聚合 `TOOL_REGISTRY.commands()`，不写死任何工具命令；
    命令只翻译参数，实际调用仍走 `ToolExecutor`。加工具不需要改 `pet/cli`。
18. **工具包之外不写死工具**：`pet/app.py` 等工具包之外的模块不得 import 具体工具包（`pet/tools/<name>/`），
    工具的界面与专属接线通过 `registry.add_*`（`add_menu_action` / `add_file_action` /
    `add_command`）登记后由装配层通用消费；删除整个工具目录不得影响启动。
19. **重依赖按导入链隔离**：`ARCH005` 的重依赖判定沿导入链传递（`drags_heavy`），一个模块只要
    导入链能走到 Qt 就算重模块。因此包里带 Qt 的文件要和纯逻辑文件彻底分开：`pet/playtogether/` 的
    `qt_host.py`、`panel.py` 顶层导入 Qt，其余模块（`session.py`、`input_queue.py`、`input_types.py`、
    `playtogether_output.py`、`session_window.py`、`bridge.py`、`playtogether_catalog.py`、`launcher.py`、`<game>/*`）一律不导入它们，
    也不被它们反向依赖；
    两者只通过构造函数注入的 `dispatch` / `schedule` 回调协作。

### ARCH 规则清单

`tests/test_architecture_contracts.py` 用 AST 与文件系统扫描静态检查下表的红线
（不 import 业务模块、不需要 Qt、不联网），失败消息按
「rule id / 证据 / 为什么 / 怎么修 / 示例 / 文档引用」输出：

| Rule | 守住哪条约定 |
|---|---|
| `ARCH001` | 第 13 条依赖方向（含 `pet.tools.context` 零依赖） |
| `ARCH002` | 第 15 条延迟 import：只放行打断环与推迟重依赖两类 |
| `ARCH003` | 第 8 条工具目录契约（`TOOL_NAME` 同名、`register(registry)`、`config.json` 不入库） |
| `ARCH004` | §12「三个平台保持同一接口」 |
| `ARCH005` | 第 12、15 条：纯逻辑模块不许顶层 import Qt / 平台后端 / playwright |
| `ARCH006` | 第 14 条跨对象私有访问（`obj._attr`、私有 import、`sys.modules[...]` 三种写法） |
| `ARCH007` | 第 9 条素材成对 |
| `ARCH008` | 包内不得出现模块级 import 环（见 §14） |
| `ARCH009` | 第 12 条模块级副作用：只留常量、类型、定义与注册表登记 |
| `ARCH010` | 第 18 条工具包之外不写死工具（工具贡献经注册表登记） |
| `ARCH000` | 元规则：债还清后忘删 allowlist 条目时报出 |

既有设计债登记在该测试的 allowlist 里（每条写明原因、文档依据与跟踪 issue），
**新增违规一律失败**；还清一笔就在同一次改动里删掉对应条目。
全大写真源常量（`_KEY_META`、`_SPAWNERS`、`_COLOR_*`）与标准库私有名（`os._exit`）
不算跨对象私有访问。判不了的仍然靠评审：线程亲和、Qt 信号连接类型、调用时序。

## 12. 常见改动入口

| 改动目标 | 改哪里 | 连带步骤 |
|---|---|---|
| 加一个动作 | 放素材 `assets/actions/<name>/`，在 `pet/action/registry.py` 注册 | 带时长的动作要进 `_DURATION_ACTION_DEFS`；重生成 [reference/actions.md](reference/actions.md) |
| 加一个粒子特效 | `pet/ui/particle.py` 的 `_SPAWNERS` 与 `_DEFAULT_Y` | 调试面板自动列出；重生成 [reference/effects.md](reference/effects.md) |
| 加一个配置项 | `pet/config.py` 的 `_KEY_META` | 要在界面可见则同时改 `pet/ui/settings_tabs.py` 并补 `TAB_SPECS`；重生成 [reference/config.md](reference/config.md) |
| 改提示词 | `pet/brain/prompts.py`；运行时段落改 `pet/brain/context_builder.py` | 组合白名单；重生成 [reference/prompt-blocks.md](reference/prompt-blocks.md) |
| 改界面配色或圆角 | `pet/theme.py` 的令牌；公共控件样式在 `pet/ui/qss.py` | 工具面板的 QSS 只引令牌；见 [specs/2026-11-20-ui-style-refactor-design.md](specs/2026-11-20-ui-style-refactor-design.md) |
| 加一个工具 | `pet/tools/<name>/__init__.py` | 声明 `TOOL_NAME`/`TOOL_DESCRIPTION`/`register()`，可加 `TOOL_GROUP`；每个方法声明 `output` 输出契约（见 [tool-development.md](tool-development.md) §返回值与输出契约）；重生成 [reference/tools.md](reference/tools.md) |
| 加一个文件动作 | `pet/tools/<name>/__init__.py` 的 `register()` 内 `add_file_action(...)` | 拖入文件时由文件气泡渲染成按钮，工具被禁用则不出现；契约见 [tool-development.md](tool-development.md) |
| 调数值手感 | `pet/pulse/vitals.py`、`pet/pulse/mood.py` + `_KEY_META` 的阈值项 | 文案档位同步（第 11 节第 2 条） |
| 改记忆策略 | `pet/brain/memory.py` | 被动注入不要动访问统计 |
| 加/改窗口探测 | `pet/brain/window_detector.py` 与各平台后端 | 三个平台保持同一接口 |
| 改更新流程 | `update.sh` / `update.bat` | 保留用户数据清单见第 10 节 |

## 13. 已知遗留与陷阱

下面几处看起来像 bug，其实是历史包袱，改动前值得确认：

- `update.sh` / `update.bat` 的排除清单里有 `config.json`，但运行时代码不读项目根目录的 `config.json`，
  用户配置在 `%APPDATA%/KoishiAI/settings.json`，这一条是历史遗留。
- `_KEY_META` 的 `placeholder` 字段没有任何读取点，设置界面的占位符是界面里硬编码的。
- `QThreadPool` 在 `pet/agent/pet_agent.py` 被 import 但未使用；并发用的是单条 QThread + 少量 daemon 线程。
- 数值阈值信号（饿、累、理智低等）大多没有消费者，它们对模型的影响全靠「感受 → 提示词」这条路；
  唯一被消费的是好感提升时的爱心粒子。

## 14. 已知设计债

### 依赖环

当前无登记项。模块 import 图由 `ARCH008` 静态扫描，导入期副作用由 `ARCH009` 覆盖。
冻结清单与全部既有债见 `tests/test_architecture_contracts.py` 的 allowlist（§11「ARCH 规则清单」）。

函数内 import 大多正当（见 §11 第 15 条）；无理由的由 `ARCH002` 报出违规。

### 跨对象的私有访问

| 位置 | 访问了什么 |
|---|---|
| `pet/action/action.py`（46 处、8 个符号） | `gravity._vy` / `_clamp_pos()` / `_cached_effective_bottom` / `_standing_hwnd` 等 - 行走与 drive 直接读重力内部状态，是最大的一处耦合 |
| `pet/brain/behavior.py` | `_BehaviorToolSession` 读同文件 `Behavior` 的 `_build_tools_param` 与分组激活方法 |
| `pet/brain/context_builder.py` | `brain._MAX_POOL_ENTRIES`：注入条数上限由池子的拥有者决定，只读派生值，不涉及可变状态 |
| `pet/brain/memory.py` | `MemoryStore` 透读 `_MemoryRetriever` 内部，存储与检索分层不彻底 |
| `pet/action/action_queue.py` | `Actions._anim` / `_stop_drive` / `gravity._tick()`：动作收尾读内部动画器并手动跑一次重力，见 [0007](decisions/0007-action-timeout-settles.md) |
| `pet/agent/scheduled_tasks.py` | 定时任务探活与强制收尾读 `agent._pet_window` / `_thread` / `_async_brain` / `_autonomous_pipeline`；慢档清理读 `agent.conversation_store._cleanup_old()` |

`context_builder.py` 里的 11 处 `ContextBuilder._XXX` 是访问自己类的常量，不算越界。
清单之外的私有访问在改动时收敛为公开方法（或把协作提到调用方）。

「跨对象私有访问」不只 `obj._attr` 一种写法：`from pet.x.y import _Private`（导入私有类/常量）与
`sys.modules["pet.x"]._panel`（绕过 import 直接取私有模块属性）同样计入，契约检查与评审都覆盖这两种写法。

全量冻结清单（逐符号落到「文件 + 属性名」）在 `tests/test_architecture_contracts.py` 的
allowlist 里，每条带原因与文档依据，比上表多出的部分是扫描时新登记的；还清一笔就在同一次改动里
删掉对应条目，`ARCH000` 会报出忘删的陈旧条目。
