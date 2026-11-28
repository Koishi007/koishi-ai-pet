# 实时陪玩：全阶段执行计划

## 启动前须知

在 `feat/game-session` 分支上工作，该分支已有设计文档提交 `fafeb8c` 与阶段计划 `aa474e0`。

**唯一权威来源是设计文档**，执行时以它为准：
[docs/specs/2026-11-28-game-session-runtime-design.md](../specs/2026-11-28-game-session-runtime-design.md)

本计划是 12 个阶段的执行拆解，含每步的文件、要点、验收命令与禁区。文档与本计划冲突时以文档为准。

## 全局约束

这四条贯穿所有阶段，违反任一条都会挂测试或留下架构债。

| 约束 | 检查 | 说明 |
|---|---|---|
| 内核模块的导入链不得走到 Qt | `ARCH005`（`tests/test_architecture_contracts.py:634-641`） | 放行名单只有 `pet/ui/`、`pet/app.py`、「恰四段且末段 `panel.py`」。`pet/playtogether/` 不在名单里，靠导入隔离满足：只有 `host.py` 与 `panel.py` 顶层导入 Qt，其余模块不导入它们 |
| 无模块级构造函数调用 | `ARCH009`（`tests/test_architecture_contracts.py:846-867`） | 单例用 `get_game_session()` 惰性工厂 |
| 不反向依赖上层 | `ARCH001` | `pet/playtogether/` 不得顶层 import `pet.ui` 或 `pet.agent`；驱动上层用注入回调，接线在 `pet/app.py` |
| 新包必须进架构文档 | `test_docs.py:82-95` | 阶段 1 同步 `architecture.md` |
| 文档漂移会被拦 | `scripts/gen_docs.py --check` | 改配置/工具/动作后重新生成 |

**每阶段收尾都跑**：

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_docs.py tests/test_architecture_contracts.py -q
.\venv\Scripts\python.exe scripts\gen_docs.py --check
```

**开发纪律**：不为旧行为留兼容分支；测试只断言真实契约（错误码、状态、字段存在性），不断言文案。

---

## 阶段 1：骨架、类型表与队列

**目标**：建 `pet/playtogether/` 包，实现 `types.py` 与 `inbox.py`，过三项架构测试。不涉及网络、Node、模型调用。

### 步骤

1. **先补 `architecture.md`**。在 §9 模块职责表的 `pet/game/` 之后加一行（`architecture.md` 已按本设计补好，执行时核对是否在位）：

   ```
   | `pet/playtogether/` | 实时陪玩：输入队列与投递档、熟度判定、`run`/`hold` 推进、上下文切换与摘要写回、WS 控制桥客户端；每款游戏一个子包（业务零 Qt，`<game>/panel.py` 带 Qt），Qt 另在 `host.py` | `session.py`、`inbox.py`、`types.py`、`game_bridge.py`、`host.py`、`minecraft/core.py`、`minecraft/panel.py` |
   ```

   先改文档再建包，避免中途测试红。

2. **建包骨架**：

   | 文件 | 阶段 1 内容 | 顶层 Qt |
   |---|---|---|
   | `__init__.py` | `get_game_session()` 惰性工厂，不导入 `host` / `panel` | 否 |
   | `types.py` | 完整实现 | 否 |
   | `inbox.py` | 完整实现 | 否 |
   | `session.py` | 只留类骨架，`pump()` 空实现 | 否 |
   | `context.py`、`output.py`、`game_bridge.py` | 只留模块 docstring 标注所属阶段 | 否 |
   | `minecraft/__init__.py`、`minecraft/core.py` | 只留模块 docstring 标注所属阶段 | 否 |

   `host.py` 到阶段 2 才建，`minecraft/panel.py` 到阶段 11 才建，阶段 1 不占位：一旦创建就必须自带 Qt 导入才能通过语法检查，没有实际内容的 Qt 文件只会让人误以为已完成。

   占位文件不写半成品代码，只留 docstring。

3. **惰性工厂**（`__init__.py`）：

   ```python
   _session = None


   def get_game_session():
       """取会话单例；首次调用时创建。"""
       global _session
       if _session is None:
           from pet.playtogether.session import GameSession
           _session = GameSession()
       return _session
   ```

   模块级 `_session = None` 是常量，不触发 `ARCH009`。

4. **`types.py`**：`Delivery` 五档 + 登记机制 + 四个通用类型（`query` / `end` / `tick` / `task_done`）。游戏专属事件由子包在阶段 10 的 `register()` 里登记。

   | 档 | wakes | joins |
   |---|---|---|
   | `STEER` | True | `ANY_CALL` |
   | `FOLLOW_UP` | True | `OWN_CALL` |
   | `CONTROL` | False | `NONE` |
   | `AMBIENT` | False | `ANY_CALL` |
   | `NOTICE` | False | `ANY_CALL` |

   构造时两条自检，违反即抛异常：
   - `wakes=True` 而 `joins=NONE` 非法（会唤醒却取不出来）
   - `joins=OWN_CALL` 而 `wakes=False` 非法（只随自己那次走却叫不醒）

   系统包只登记四个通用类型，见文档 §6.1。Minecraft 的 `chat` / `hurt` / `targeted` / `death` / `respawn` / `inventory` / `advancement` 等由子包在阶段 10 提交时登记，不写进 `types.py`。

   每行含：档、恒急、打断时清、落库事件 type、说明。

   **`task_done` 落库是 `system_note` 不是 `tool_result`**（文档 §6.2：孤儿 `tool_result` 会被投影渲染成空的「（环境记录）」）。

5. **`inbox.py`**：队列 + 熟度 + 取件。

   | 方法 | 职责 |
   |---|---|
   | `push(type, text, ts, urgent)` | 入队，按类型表定急件，超 200 条按 §6.5 丢最老 `AMBIENT` 并记账 |
   | `ripeness(now, level)` | 有急件即熟；否则攒够 `level` 条或最老一条等够 `60000*level²/3` 毫秒 |
   | `wants_answer()` | 墙之前有没有 `wakes` 的条目 |
   | `take_for_call(answer_due, now)` | 按 `joins` 声明取件 |
   | `next_controls()` / `take_controls()` | 墙上的控制条目 |
   | `dropped_count()` | 丢弃计数 |

   「墙」= 第一条控制条目的位置，没有则队尾。`ripeness`、`wants_answer`、`take_for_call` 三处都只看墙之前那一段，这是「空轮结构上不存在」的保证。队列不加锁。

6. **单测** `tests/test_playtogether_inbox.py`、`tests/test_playtogether_types.py`：

   | 断言 | 内容 |
   |---|---|
   | 档位声明可推出全部行为 | 遍历五档，验证 `wakes`/`joins` 能推出熟度参与与取件包含关系 |
   | 熟度成立时取件必非空 | 构造满足 `ripe()` 的队列，断言 `take_for_call` 非空 |
   | 超限如实记账 | 塞 200 条以上，断言丢弃计数与补句提示 |
   | 非法组合抛异常 | 两条自检各一个负向用例 |

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_docs.py tests/test_architecture_contracts.py -q
.\venv\Scripts\python.exe -m pytest tests/test_playtogether_inbox.py tests/test_playtogether_types.py -q
```

### 禁区

不实现 `pump`；不碰 `pet_agent.py`；不改 `ToolDef`；不写 Node 代码。

---

## 阶段 2：会话内核与推进

**目标**：实现 `session.py` 的 run / hold / pump，以及 `pet/playtogether/host.py` 的 `dispatch` 注入。仍不依赖网络与模型。

### 步骤

1. **`session.py` 的 `GameSession`**：不继承 `QObject`，不 import Qt。

   ```python
   @dataclass
   class Run:
       id: int
       phase: str            # "MODEL" | "TOOLS"
       retried: bool = False
   ```

   `run is None` 即闲。回调带 `run.id` 回来，对不上即丢。取消靠 `id` 不靠令牌对象。

2. **`Hold`** 四档：`DEAD`、`DISCONNECTED`（断线且仍在重连）、`BLOCKED`、`FAILED`。`DEAD` 与 `DISCONNECTED` 优先。没有暂停档。

3. **`pump()`** 单推进点，不递归：

   ```python
   def pump(self):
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

   `_step()` 四种分支：run 在跑返回 False；停牌返回 False；熟度成立且间隔已到则开 run；否则执行控制条目。

4. **调用间隔闭环**：`_start_run` 记 `_last_turn_at`；`end()` 时若距上次不足 `PLAY_MIN_TURN_GAP_MS`，调注入的 `schedule(delay, pump)` 排一个定时器。定时器只在需要时存在。

5. **`dispatch` 注入**：构造函数接收 `dispatch(callable)` 与 `schedule(delay, callable)`。`pet/playtogether/` 不关心它们的实现。

6. **`pet/playtogether/host.py`**：Qt 边界。实现 `dispatch = QTimer.singleShot(0, fn)`、`schedule = QTimer.singleShot(ms, fn)`，并持有 `QTimer` 的引用防止被回收。

7. **单测**：用同步的假 `dispatch`（直接调用）。

   | 断言 |
   |---|
   | 急件到达即开 run |
   | 非急件攒够 `level` 条才开 |
   | 最老条目等够时长才开 |
   | 间隔未到时不开，定时器到期后开 |
   | 停牌期间 `pump()` 无输出（用 caplog 断言无新日志） |
   | `pump` 重入只记一次 `_again`，不递归 |
   | 失败重试一次后进 `FAILED` |
   | `run.id` 不匹配的回调被丢弃 |

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_playtogether_session.py -q
.\venv\Scripts\python.exe -m pytest tests/test_docs.py tests/test_architecture_contracts.py -q
```

### 禁区

不写具体模型调用逻辑（阶段 3 之后接入）；不碰 `Behavior`。

---

## 阶段 3：输出规范

**目标**：`GameSessionOutput` 与标签解析，系统提示的身份段与输出规范段。

### 步骤

1. **`pet/playtogether/output.py`**：

   | 字段 | 是否定义 |
   |---|---|
   | `Summary` | 必填 |
   | `Speech` | 可选 |
   | `Emotion` | 可选 |
   | `Goal` | 可选，新增 |
   | `Action` | 不定义 |
   | `Mood` / `Vitals` | 不定义 |
   | `Memory` | 不定义 |

   解析器新写，不复用 `parsing._TAGS`（它绑 `ACTION_NAMES` 校验）。

2. **`Goal` 的存储方式**：不进 `assistant_turn` 结构化字段（`sanitize_assistant_fields` 与 `_render_assistant_fields` 白名单只有 7 项），而是在落库前拼进 `summary`，形如 `Summary: 挖矿收集木材 | 目标: 采满 64 个原木`。

3. **系统提示**：新写身份段与输出规范段。

   **不能复用 `build_system_prompt`**：它的 `_IDENTITY_GUIDE` 固定为「桌面宠物，生活在电脑桌面上」（`pet/brain/prompts.py:51`）。游戏会话只取 `PET_PERSONALITY`、`PET_PERSONALITY_EXAMPLES`、称谓、说话规则这些配置项，另写身份描述。

4. **单测**：
   - 合法输出能解析出完整 `GameSessionOutput`
   - 未知标签被忽略不报错
   - `Goal` 拼进 `summary` 后能被投影读回

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_playtogether_output.py -q
```

---

## 阶段 4：输出落地

**目标**：台词与表情落地，从 `_on_brain_result` 提取可复用方法。

### 步骤

1. **提取边界**（文档 §11.4）。从 `_on_brain_result`（`pet/agent/pet_agent.py:843`）抽出「应用一次输出」的方法：

   | 提取 | 不提取 |
   |---|---|
   | 台词播放（含 `speech_parts` 分流） | `_stop_loading()` 与状态机转 `IDLE` |
   | `conversation_store.add` | `add_assistant_turn` |
   | 表情发射 | `reset_active_tool_groups` |
   | | `flush_summaries` |
   | | mood / vitals / memory 更新 |
   | | `action_batch_started` 与 `_emit_action` |

   提取后的方法签名只接收输出对象，**不读 `self.state_machine`、不读 `self._thread`**。这是「行为不变」的可验证判据。

2. **台词通道修正**：游戏会话的台词**不走 `TOOL_CTX.speech()`**，因为它无条件发 `speak_requested`（`pet/tools/context.py:44-59`），拦不住迟到台词。改为经宿主注入的 `speak(text)`，宿主内部查「本会话已结束」标记。

3. **不走流式**：`pet/app.py:345-356` 的 `speak_stream_*` 接线硬绑 `agent.is_current_call(token)`，游戏会话没有该令牌。台词一次性播出。

4. **单测**：提取前后既有测试全绿；新增用例断言游戏会话能说出台词并显示表情。

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/ -q -k "not slow"
.\venv\Scripts\python.exe scripts\gen_docs.py --check
```

---

## 阶段 5：上下文隔离

**目标**：`new_session()` 切换、两个 meta 键、投影配额、启动恢复。

### 步骤

1. **切换**：`GameSession` 启动时记下 `current_session_id()` 作为桌面会话 id，写 `meta_set("playtogether_parent", 桌面 id)`；调 `new_session()` 后写 `meta_set("playtogether_active", 游戏 id)`。

   **两个键必须配对写入**：只写 `playtogether_active` 会导致崩溃恢复时找不到桌面 id。

2. **投影配额**（文档 §9.6）：`Budget` 传四个值。

   | 参数 | 值 |
   |---|---|
   | `max_entries` | `PLAY_CONTEXT_ENTRIES`，默认 200 |
   | `max_tokens` | `PLAY_CONTEXT_TOKENS`，默认 32768 |
   | `max_groups` | `PLAY_CONTEXT_GROUPS`，默认 40 |
   | `max_summaries` | 同桌面派生 |

   **`max_groups` 不派生**：`_Item.text()` 对 group 只返回 `aside_text`，不计参数与结果，`0.4` 派生会低估 token。

3. **启动恢复**：`PetAgent` 初始化后、`Scheduler` 启动前，读一次 `playtogether_active`。存在则把 `current_session` 切回 `playtogether_parent` 并删键。

4. **单测**：游戏事件不进桌面投影；配额生效（造 250 条断言裁到 200）；模拟崩溃后能切回。

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_playtogether_context.py -q
```

---

## 阶段 6：会话结束

**目标**：结束流程四步，摘要后台生成。

### 步骤

1. **四步顺序**（文档 §5.4）：

   | 步骤 | 动作 | 线程 |
   |---|---|---|
   | 1 | 收掉在飞调用，未结算工具标记作废 | 主线程 |
   | 2 | 关桥、切回桌面 `session_id`、`has_active_session()` 变假、注销单例 | 主线程 |
   | 3 | 摊平游戏事件，发起摘要模型调用 | 后台 |
   | 4 | 摘要回来 `append("summary", ..., session_id=桌面 id)` | 后台 |

   **摘要不在主线程做**：`end` 由 `pump()` 在主线程执行，同步 LLM 调用会冻结界面。

2. **跳过条件**：会话时长低于 2 分钟不写摘要。

3. **只写 `EventStore`**，不写 `MemoryStore`（文档 §9.5 有理由）。

4. **单测**：结束后桌面会话多一条 `summary` 事件；结束调用不阻塞主线程（断言立即返回）；摘要失败不影响收场。

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_playtogether_end.py -q
```

---

## 阶段 7：WS 控制桥

**目标**：Node 侧桥骨架与 Python 侧客户端，桩桥联调。

### 步骤

1. **`game-bridge/`**：

   | 文件 | 职责 |
   |---|---|
   | `package.json` | 依赖 `ws`；`mineflayer` 阶段 9 才加 |
   | `src/index.js` | 参数解析、`--port 0` 绑端口、stdout 单行就绪、退出清理 |
   | `src/server.js` | WS 服务端、token 校验、路由、事件广播 |
   | `src/protocol.js` | 四类消息格式与校验 |
   | `src/games/registry.js` | 游戏名到实现的登记 |

2. **四类消息**：`hello`、`call`、`reply`、`event`。

   `hello` 带 `id`，失败三种错误码：`unauthorized`、`version_mismatch`、`not_connected`。

   **token 经环境变量传递**，不走命令行（会出现在进程列表）。

3. **超时两层**：桥的 `reply` 10 秒；`ToolMethod.timeout` 取 `max(op.timeout, 10) + 5`，下限 15 秒。

4. **就绪行**：stdout 只认带固定前缀的那一行，`npm install` 的输出不混进去。

5. **Python 侧**：`GameBridgeProcess`（拉子进程、读就绪行、监听退出）+ `GameBridgeClient`（WS、请求 id 配对、事件分发、重连）。

6. **分档节流**（文档 §7.6）：立即档（`chat`、`task_done`）不合并；急件档 1 秒合并；普通档 2 秒合并。

7. **验收**：桩桥完成 `call` 往返、`event` 接收、三种握手失败各有错误码、急件合并生效。

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_playtogether_bridge.py -q
node game-bridge/src/index.js --help
```

---

## 阶段 8：工具注册与工具批抽取

**目标**：能力发现转工具注册、抽出 `execute_tool_batch()`、`serial` 标记、`:mc` 命令。

### 步骤

1. **抽出 `pet/brain/tool_batch.py`**（文档 §11.7）：

   ```
   execute_tool_batch(calls, executor, session, ...) -> list[RenderedResult]
     ├─ 派发     并行或串行，读 ToolDef.serial
     ├─ 执行     校验参数、跑 handler、校验输出契约、渲染失败视图
     ├─ 记账     写成 tool_call / tool_result 事件
     └─ 返回     每条结果与渲染文本
   ```

   来源是 `pet/brain/tool_loop.py` 的 `_execute_round`、`_exec_tool`、`_record_tool_events`，约 150 行。

   `run_tool_loop` 改为调用它，**对外行为不变**（既有测试全绿）。

   **记账不能漏**：`_record_tool_events` 写 `tool_call` / `tool_result` 事件，投影靠它还原工具组。漏了会导致模型反复做同一个动作。

2. **`ToolDef.serial`**：`register(..., serial=True)` 声明，删除 `_SERIAL_PREFIXES`。查找要先拆全名：

   ```python
   tool_name = full_name.split("__", 1)[0]
   tool = TOOL_REGISTRY.get_tool(tool_name)
   serial = bool(tool and tool.serial)
   ```

   未注册工具按 `serial=False`，不抛异常。

3. **`:mc` 命令**（文档 §7.8）：`add_command` 的 `resolve` 返回「方法名 + 参数」，实际由 `ToolExecutor` 调用 `minecraft__start` / `minecraft__stop`。

   **这意味着 `minecraft` 工具必须有一个可调用的方法承载命令**，不能是空方法集。注册处要在装配时（`pet/app.py`）固定注册，不依赖桥。

4. **工具可见性**：会话内 `tools_param` 只下发 `{"minecraft"}`，屏蔽 `default` 组。`minecraft` 工具注册时带 `meta=True`，不进右键工具菜单与 `tool_search` 管理列表（文档 §7.8）；不用 `set_enabled(False)`，因为 `get_method` 不查 `enabled`，禁用后命令仍可调用是隐含行为。

5. **验收**：桩桥上报的 op 自动成为工具；`run_tool_loop` 行为不变；`serial` 查对；会话结束后工具不出现在桌面工具表。

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_brain_tool_batch.py tests/test_architecture_contracts.py -q
.\venv\Scripts\python.exe -m pytest tests/ -q -k "tool_loop"
```

---

## 阶段 9：Minecraft 桥实现

**目标**：`mineflayer` 接入，状态缓存、异步任务、重连。

### 步骤

1. **`game-bridge/src/games/minecraft.js`**：

   | 项 | 做法 |
   |---|---|
   | 连接 | `mineflayer.createBot({host, port, username, auth})` |
   | 状态缓存 | `spawn` 后维护坐标、血量、饥饿、背包、实体、聊天环形缓冲 |
   | `state` op | 读缓存，不产生网络往返 |
   | 异步任务 | 单任务串行，`busy` 时拒绝并说明在做什么 |
   | 重连 | 指数退避，最多 5 次，广播 `disconnected` / `spawn` |
   | 事件 | `chat`、`health`、`death`、`kicked`、`entityHurt` 转成对应事件 |

2. **op 清单**（文档 §7.3）：`state`、`goto`、`dig`、`place`、`find_block`、`equip`、`attack`、`chat`、`look`、`task`、`cancel`、`players`。

3. **验收**：本地局域网服中能连、能移动、能挖、断线能重连。

### 验收

```powershell
node -e "require('./game-bridge/src/games/minecraft.js')"
# 起本地 MC 后手工验证：bot 能连上、goto 生效、dig 生效、断网后重连
```

---

## 阶段 10：Minecraft 适配器

**目标**：`observe` / `next_delay` / `terminal` 三处差异。

### 步骤

1. **`pet/playtogether/minecraft/core.py`**：

   | 方法 | 内容 |
   |---|---|
   | `observe()` | 调 `state` op，解析成 `{headline, body, data}`，关键数值供实时场面注入 |
   | `next_delay(last)` | 有事件 2 秒；动作在跑 8 秒；无事 20 秒 |
   | `terminal(last)` | 桥崩溃、重连用尽、连续 3 轮观察失败、用户结束 |

2. **节奏参数**：`PLAY_WAKE_S`、`PLAY_TASK_POLL_S`、`PLAY_IDLE_S`。

3. **验收**：完整会话跑通，事件唤醒生效。

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/test_playtogether_minecraft.py -q
```

---

## 阶段 11：让位、面板与配置

**目标**：10 处让位判断、游戏面板、配置项、`setup` 脚本。

### 步骤

1. **10 处让位**（文档 §3.9、§11.3）：

   | 文件 | 检查点 | 数量 |
   |---|---|---|
   | `scheduled_tasks.py` | `_autonomous`、`_unconsciousness`、`_brain_watchdog` | 3 |
   | `scheduled_tasks.py` | `_mood_check` 跳过 `apply_decay()` | 1 |
   | `pet_agent.py` | `trigger_once`、`_trigger_chat`、`_trigger_interact`、`_trigger_analyze` | 4 |
   | `pet_agent.py` | `_on_dock_changed` 静默 | 1 |
   | `pet/brain/behavior.py` | `maintenance()` 跳过 `self._events.compact()` | 1 |

   `maintenance()` 这一条后果最重：它的 `session_id` 缺省取 `current_session_id()`（`pet/brain/events.py:222`），游戏期间会折叠正在进行的会话。

2. **输入分流**：

   | 输入 | 处理 |
   |---|---|
   | `chat` | 投递为 `query` 进会话队列，同时照原样写 `conversation_store` |
   | `interact` 的 `request_interact` | 转成 `tick` 事件 |
   | `interact` 的 `grabbed` / `released` / `window_lost` | 忽略（桌面窗口事件喂给游戏会话会错乱） |
   | `analyze` | 拒绝并提示（队列条目没有附件字段） |

3. **游戏面板**（文档 §5.6）：`pet/playtogether/minecraft/panel.py`，四区域：连接设置、运行参数、状态显示、开始/结束按钮。运行期间禁用设置区。

   **`ARCH005` 会放行它**：`_is_tool_panel()`（`tests/test_architecture_contracts.py:618-620`）的判定是 `len(parts) == 4 and parts[3] == "panel.py"`，`pet/playtogether/minecraft/panel.py` 恰四段，可以直接顶层导入 Qt。命名里带 tool 但实现只认路径形状，不检查是否在 `pet/tools/` 下。

   面板自己承担发起与操作：自己建控件、自己读写配置、自己发开始与结束请求，不向适配器要任何表单描述。适配器（`minecraft/core.py`）只管 `observe` / `next_delay` / `terminal`。

   各游戏面板各写各的，与 `pet/ui/rps_panel.py` / `pet/ui/tic_tac_toe_panel.py` 各写各的一致。当前只有一款游戏，不预造共用基类。

4. **配置项**（文档 §10）分两层：全局 `PLAY_*` 12 个登记进 `_KEY_META`；子包私有 9 个写进 `pet/playtogether/minecraft/config.example.json`，键名不带前缀、不进 `_KEY_META`、不被 `gen_docs.py` 扫描。两者入口都在面板。

5. **`setup` 脚本**：检测 Node 与 `npm install`。

6. **验收**：用户输入改道后不进 `Behavior`；看门狗不误杀；`maintenance` 不折叠游戏会话；面板能起会话与改配置；`pytest tests/test_architecture_contracts.py` 通过。

### 验收

```powershell
.\venv\Scripts\python.exe -m pytest tests/ -q -k "not slow"
.\venv\Scripts\python.exe scripts\gen_docs.py --check
```

---

## 阶段 12：文档收尾

**目标**：文档与代码一致。

### 步骤

1. 重新生成参考文档：

   ```powershell
   .\venv\Scripts\python.exe scripts\gen_docs.py
   ```

2. 在 `docs/architecture.md` 补状态机、调用模式、新配置项的说明。

3. 在 `docs/subsystems/` 或 `docs/reference/` 补游戏会话的操作说明。

4. 更新设计文档 §14，把已实现项从「未决」移出。

### 验收

```powershell
.\venv\Scripts\python.exe scripts\gen_docs.py --check
.\venv\Scripts\python.exe -m pytest tests/ -q
```

两项退出码均为 0。

---

## 阶段依赖图

```
1 ──► 2 ──► 3 ──► 4
              │
              └──► 5 ──► 6
                          │
7 ────────────────────────┴──► 8 ──► 10
                                │
9 ──────────────────────────────┘
                                      │
11 ───────────────────────────────────┴──► 12
```

- 1→2→3→4 严格串行（同一条输出链路）
- 5、6 依赖 2，可与 7 并行
- 7、9 是 Node 侧，可与 8、10、11 并行
- 11 依赖 1-6 全部完成
- 12 最后

## 每阶段通用流程

1. 读设计文档对应节
2. 实现 + 写测试
3. 跑本阶段验收命令
4. 跑全局约束两条命令
5. 提交，commit message 用 `feat(playtogether): <阶段> <做了什么>`

## 上下文提示

新会话若只需某阶段，读设计文档的这些节：

| 阶段 | 设计文档 |
|---|---|
| 1 | §3.4、§3.5、§6、§4.1 |
| 2 | §3.6、§5.1-5.3、§5.7 |
| 3 | §9.1、§9.2、§9.3 |
| 4 | §3.8、§9.2、§11.2、§11.4 |
| 5 | §3.3、§9.4、§9.5、§9.6 |
| 6 | §5.4、§5.5、§9.5 |
| 7 | §7.1-7.6 |
| 8 | §6.2、§7.8、§11.6、§11.7 |
| 9 | §7.5、§7.6 |
| 10 | §8.1-8.3 |
| 11 | §3.9、§5.6、§10、§11.3 |
| 12 | §14 |

## 已知的待确认项

一处执行时需回调设计：

| 项 | 现状 | 何时确认 |
|---|---|---|
| `:mc` 命令的实现载体 | `add_command` 的 `resolve` 要返回方法名（`pet/cli/dispatch.py:43-46`），`ToolExecutor` 会调 `minecraft__start`。因此该工具需要一个真实方法承载命令，与文档 §7.8 原写的「空方法集」冲突 | 阶段 8 前 |

面板位置已确认：`pet/playtogether/minecraft/panel.py` 四段且末段为 `panel.py`，被 `_is_tool_panel()` 放行，可直接导入 Qt。与 `pet/tools/<name>/panel.py` 同一形状。
