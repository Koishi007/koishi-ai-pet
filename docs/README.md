# 文档索引

## 按目的选路径

| 目标 | 读这些 |
|---|---|
| 安装、配置模型、用内置工具 | [../README.md](../README.md) |
| 建立整体心智模型：线程怎么跑、一次决策经过什么 | [architecture.md](architecture.md) |
| 查某个配置项的类型/默认值/是否需重启 | [reference/config.md](reference/config.md) |
| 查动作、工具、粒子特效、提示词块的清单 | [reference/](reference/) |
| 搞懂 system prompt 是怎么拼出来的 | [subsystems/context-and-prompts.md](subsystems/context-and-prompts.md) + [reference/prompt-blocks.md](reference/prompt-blocks.md) |
| 给桌宠加一项工具能力 | [tool-development.md](tool-development.md) |
| 让桌宠陪着玩游戏 | [subsystems/playtogether.md](subsystems/playtogether.md) |
| 深入某一子系统（记忆、数值、动作、提示词、素材） | [subsystems/](subsystems/) |
| 参与开发：环境、测试、提交、PR | [../CONTRIBUTING.md](../CONTRIBUTING.md) |
| 发版、理解更新脚本行为 | [operations/release.md](operations/release.md) |
| 排查问题（日志、崩溃报告在哪） | [operations/troubleshooting.md](operations/troubleshooting.md) |
| 看懂 vitals / mood / needs / outcome 这些词 | [glossary.md](glossary.md) |
| 知道某个设计「为什么这么做」 | [decisions/](decisions/) |
| 看一次较大改动的设计取舍与实施计划 | [specs/](specs/) |
| 看某个版本改了什么 | [../CHANGELOG.md](../CHANGELOG.md) |

## 文档地图

| 文件 | 角色 | 类型 | 内容 | 维护方式 |
|---|---|---|---|---|
| [architecture.md](architecture.md) | 架构解释 | 手写 | 分层与线程模型、启动链路、数据流、状态机、模块职责、红线与常见改动入口 | 改架构时人工更新 |
| [glossary.md](glossary.md) | 事实参考 | 手写 | 项目专有术语表 | 新增术语时人工补充 |
| [tool-development.md](tool-development.md) | 操作指南 | 手写 | 工具开发：目录约定、`register()` 模板、参数与输出契约（`output.schema` 与 `x-role`）、`TOOL_CTX` 能力、`aside`、启用方式 | 改工具约定时人工更新 |
| [reference/config.md](reference/config.md) | 事实参考 | 生成 | 配置项全量（按设置页签分组）+ 字段含义 | `pet/config.py` 的 `_KEY_META` |
| [reference/actions.md](reference/actions.md) | 事实参考 | 生成 | 动作表：分类、参数、示例、时长范围 | `pet/action/registry.py` |
| [reference/tools.md](reference/tools.md) | 事实参考 | 生成 | 工具分组、方法、参数，以及已声明方法的返回字段表 | `pet/tools/**/__init__.py` 与 `pet/tools/registry.py` |
| [reference/effects.md](reference/effects.md) | 事实参考 | 生成 | 粒子特效名、生成函数、默认位置 | `pet/ui/particle.py` 的 `_SPAWNERS` |
| [reference/prompt-blocks.md](reference/prompt-blocks.md) | 事实参考 | 生成 | 提示词块、感知段/任务段组合、合法组合白名单 | `pet/brain/prompts.py` |
| [reference/modules.md](reference/modules.md) | 事实参考 | 生成 | 每个模块的一句话职责 | 模块 docstring |
| [subsystems/context-and-prompts.md](subsystems/context-and-prompts.md) | 架构解释 | 手写 | 上下文与提示词组装、三条任务的差异、动态块生命周期 | 改提示词结构时人工更新 |
| [subsystems/memory.md](subsystems/memory.md) | 架构解释 | 手写 | 记忆数据模型、写入与召回、维护与容量、陷阱 | 改记忆策略时人工更新 |
| [subsystems/vitals-and-mood.md](subsystems/vitals-and-mood.md) | 架构解释 | 手写 | 数值来源、衰减、阈值信号、到提示词的映射 | 改数值手感时人工更新 |
| [subsystems/actions-and-animation.md](subsystems/actions-and-animation.md) | 架构解释 | 手写 | 动作链路、队列与超时、帧动画的加载与运行、粒子 | 改动作系统时人工更新 |
| [subsystems/playtogether.md](subsystems/playtogether.md) | 操作指南 | 手写 | 一起玩：准备与操作、面板、配置、决策节奏、上下文与摘要、已知限制、排查 | 改一起玩行为或配置时人工更新 |
| [subsystems/assets-pipeline.md](subsystems/assets-pipeline.md) | 事实参考 | 手写 | 素材规格、目录与命名、配置字段契约、入库检查清单 | 改素材规格或流程时人工更新 |
| [operations/release.md](operations/release.md) | 操作指南 | 手写 | 版本与 tag、更新脚本行为、发布检查清单、变更记录 | 改发布流程时人工更新 |
| [operations/troubleshooting.md](operations/troubleshooting.md) | 操作指南 | 手写 | 现象对照表、诊断命令、上报所需信息 | 遇到新问题时补充 |
| [decisions/](decisions/README.md) | 决策记录 | 手写 | 设计决策记录（ADR），索引见该目录的 README | 做出取舍时新增一条 |
| [specs/2026-09-29-context-injection-pool-unify-design.md](specs/2026-09-29-context-injection-pool-unify-design.md) | 设计文档 | 手写 | 候选池容量与每轮注入上限合并的根因、方案取舍、被否决的备选方案 | 动手前写，落地后补齐结论 |
| [specs/2026-09-29-context-injection-pool-unify-plan.md](specs/2026-09-29-context-injection-pool-unify-plan.md) | 实施计划 | 手写 | 该改动拆成的任务、每步的命令与验收标准 | 执行时逐项勾选 |
| [specs/2026-09-30-agent-oriented-architecture-feedback-design.md](specs/2026-09-30-agent-oriented-architecture-feedback-design.md) | 设计文档 | 手写 | 把架构红线做成面向 Agent 的契约测试：规则表、失败格式、误报缓解、allowlist 收敛边界 | 动手前写，落地后补齐结论 |
| [specs/2026-10-06-file-drop-intake-design.md](specs/2026-10-06-file-drop-intake-design.md) | 设计文档 | 手写 | 拖入文件交互：可读判定与解码链、动作通道映射、拒绝与降级规则 | 动手前写，落地后补齐结论 |
| [specs/2026-10-06-file-drop-intake-plan.md](specs/2026-10-06-file-drop-intake-plan.md) | 实施计划 | 手写 | 该改动拆成的七个任务：纯逻辑包、判定层、气泡、事件转发、附件参数、工具扩展点、收尾 | 执行时逐项勾选 |
| [specs/2026-10-13-higher-lower-design.md](specs/2026-10-13-higher-lower-design.md) | 设计文档 | 手写 | 猜高低对赌：牌堆与赔率、双人下注的回合时序、判定与计分、面板载荷、轮次预算 | 动手前写，落地后补齐结论 |
| [specs/2026-10-14-grab-swing-design.md](specs/2026-10-14-grab-swing-design.md) | 设计文档 | 手写 | 拖拽惯性钟摆：阻尼单摆模型、激励估计、渲染接入与裁剪约束 | 动手前写，落地后补齐结论 |
| [specs/2026-10-16-output-budget-design.md](specs/2026-10-16-output-budget-design.md) | 设计文档 | 手写 | 输出预算与截断处理：三段配额与数值依据、结束原因链路、只在 length 截断时关闭思考 | 动手前写，落地后补齐结论 |
| [specs/2026-10-18-screen-edge-dock-design.md](specs/2026-10-18-screen-edge-dock-design.md) | 设计文档 | 手写 | 屏幕边缘吸附：贴边状态与触发、镜像与点击掩膜、动作本地路由、贴边 user 提示词与觅食工具开关 | 动手前写，落地后补齐结论 |
| [specs/2026-10-19-memory-event-recall-design.md](specs/2026-10-19-memory-event-recall-design.md) | 设计文档 | 手写 | 事件记忆随机注入的时效处理：整点定时汇总、读取侧取同主题最新、注入文案标注时效；含合并模型连接与记忆面板类别筛选 | 动手前写，落地后补齐结论 |
| [specs/2026-10-21-bili-video-browse-design.md](specs/2026-10-21-bili-video-browse-design.md) | 设计文档 | 手写 | 独立账号刷 B 站：扫码登录与凭证、wbi 签名、一轮流程、点赞投币评论私信的限额与内容 filter、台账幂等与复核、记忆落点 | 动手前写，落地后补齐结论 |
| [specs/2026-10-22-session-event-log-projection-design.md](specs/2026-10-22-session-event-log-projection-design.md) | 设计文档 | 手写 | 会话事件日志与消息投影：只追加事件表、纯函数投影、工具组原子裁剪、四档工具通道、传输编码层 | 动手前写，落地后补齐结论 |
| [specs/2026-10-22-tool-output-projection-design.md](specs/2026-10-22-tool-output-projection-design.md) | 设计文档 | 手写 | 工具输出声明与投影：output.schema 与 x-role 角色标注、当轮与历史两条投影、严格校验、旧键去向 | 改契约时人工更新 |
| [specs/2026-11-04-terminal-design.md](specs/2026-11-04-terminal-design.md) | 设计文档 | 手写 | 桌宠终端环境：内建命令路由与读线程捕获、参数模式白名单与程序解析、并行调用的确认队列与执行闸门、超时口径推导、终端窗口与审计记录 | 动手前写，落地后补齐结论 |
| [specs/2026-11-04-terminal-plan.md](specs/2026-11-04-terminal-plan.md) | 实施计划 | 手写 | 该改动拆成的七个任务：纯逻辑包与策略、执行核心、元工具注册、确认通道、界面、本地命令、文档收尾 | 执行时逐项勾选 |
| [specs/2026-11-19-pixel-art-design.md](specs/2026-11-19-pixel-art-design.md) | 设计文档 | 手写 | 点阵画工具：三档画布与有限色板、矩阵与算子两套落笔、revision 乐观锁与并行串行化、文本矩阵自检、只读画布窗口与最近邻导出 | 动手前写，落地后补齐结论 |
| [specs/2026-11-20-ui-style-refactor-design.md](specs/2026-11-20-ui-style-refactor-design.md) | 设计文档 | 手写 | 手绘风 UI 样式改造：令牌分层、QSS 表达边界、28 个文件的内联样式收敛、工具样式自包含约定 | 动手前写，落地后补齐结论 |
| [specs/2026-11-23-llm-provider-abstraction-design.md](specs/2026-11-23-llm-provider-abstraction-design.md) | 设计文档 | 手写 | 模型供应商抽象：中性消息与错误类型、provider 协议与工厂、OpenAI 与 Gemini 的编码映射、配置面与界面派生 | 改供应商边界或新增通道时对照 |
| [specs/2026-11-25-reasoning-effort-design.md](specs/2026-11-25-reasoning-effort-design.md) | 设计文档 | 手写 | 通用推理强度：中性档位词表、模型预设与端点清单、通道协议值映射、逐字段降级阶梯、界面派生 | 改推理强度或新增通道的档位时对照 |
| [specs/2026-11-28-playtogether-runtime-design.md](specs/2026-11-28-playtogether-runtime-design.md) | 设计文档 | 手写 | 一起玩运行时：`pet/playtogether/` 独立成包的分层理由、单队列与投递档、单推进点 pump、run 边界与 hold、输入类型与事件日志映射、自建 WS 控制桥、上下文按 session 隔离、滚动与结束摘要、Qt 按导入链隔离 | 接入游戏或调整唤醒节奏时对照 |
| [specs/2026-11-29-game-bridge-layering-design.md](specs/2026-11-29-game-bridge-layering-design.md) | 设计文档 | 手写 | 控制桥分层：协议层、运行时层与游戏子包的边界、`RuntimeContext` 的共享字段、Op 生命周期与超时取消、游戏子包的五项导出、op 表取代分发链、目录结构与状态边界 | 改动 `game-bridge/` 结构时对照 |
| [specs/2026-11-30-playtogether-capability-gaps.md](specs/2026-11-30-playtogether-capability-gaps.md) | 实施计划 | 手写 | 五类能力与事件的逐条实现状态、按序排列的待办与验收方式、暂缓与不做的事项 | 落地一项就更新对应行 |
| [../CHANGELOG.md](../CHANGELOG.md) | 事实参考 | 生成 | 按版本分组的变更记录 | `python scripts/gen_changelog.py` |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) | 操作指南 | 手写 | 开发流程、测试、提交与 PR 规范 | 流程变化时人工更新 |

**角色边界**（防止同一件事在多处各写一遍）：

- **架构解释**回答「是什么 / 为什么这样切分」，只保留能建立心智模型的那一层，细节一律链接出去；
- **操作指南**承载可执行步骤（命令、检查清单、排错流程），面向「我要做某件事」；
- **事实参考**承载会随代码变化的清单与字段（默认值、字段表、特效名），尽量由脚本生成；
- **决策记录**只写取舍的理由与代价，不复述做法。

复述别处的细节时，只保留「结论 + 链接」，权威定义放回上面对应的那一类。

## 文档如何更新

- **生成物**：`python scripts/gen_docs.py` 重新生成 [reference/](reference/)；
  `python scripts/gen_docs.py --check` 只校验，不一致返回退出码 1（CI 里跑的就是它，见 `tests/test_docs.py`）。
  生成文件开头有「请勿手工编辑」标记，手工改动会被下一次生成覆盖。
- **手写文档**：没有生成式校验，改动相关代码时需同步更新；`tests/test_docs.py` 会保证
  每个包都在 `architecture.md` 的模块职责表里出现过、文档内的相对链接都指向存在的文件，
  文风约定（无人称、陈述句、破折号写法）由 `tests/test_docs.py` 的 `test_handwritten_docs_style` 检查。
- 生成的文档里不含时间戳与版本号：内容只由代码决定，否则 `--check` 永远判定为不一致。
- **变更记录**：`python scripts/gen_changelog.py` 从 git 历史生成 [`CHANGELOG.md`](../CHANGELOG.md)，
  发布前刷新一次；它不接 CI，原因见 [operations/release.md](operations/release.md) §4。
- **ADR**：做出设计取舍时在 [decisions/](decisions/README.md) 新增一条，并在该目录 README 的索引里登记
  （`tests/test_docs.py` 会检查索引完整性）。


## 三条捷径

1. 初次阅读代码：`architecture.md` §1 的分层图与 §4 的决策数据流给出全局，`§9` 用于按包定位职责。
2. 新增功能：`architecture.md` §12「常见改动入口」给出改动位置与连带步骤。
3. 判断改动是否踩线：`architecture.md` §11「关键约定与不变量」列出红线，其中已由测试守住的部分标注了 rule id。

## 文风约定

手写文档统一遵守下面几条，评审与 `tests/test_docs.py` 都按此检查：

- **无人称**：不写「你」「您」这类第二人称，也不写命令句（「请先运行…」）；
  事实与后果用陈述句表达（「运行…会重新生成…」）。提示词章节名等被引用为术语的原文（如「你惦记着的事」）保留不变。
- **陈述优先**：规则能一句话说清时不拆成祈使步骤；确需顺序时用编号列表，条目本身仍写陈述句。
- **标题名词化**：小标题写主题（「配置项参考」「发布检查清单」），不写动作指令。
- **破折号统一为 ` - `**：行文中不用 `——` / `—`。
- **不用拟人化与口语化形容**：写机制本身，不写「打架」「白拿」「断片」「跑偏」「吞掉」「孤儿配置」
  这类比喻或俏皮话，改用准确的因果描述（「两处指令冲突」「凭空多出加成」「上下文突然中断」
  「台词偏离事件」「丢失产出」「无引用配置」）。
  已经是通用技术术语的说法保留（如饥饿 starvation、兜底、看门狗、设计债），产品文案（感受描述、台词）也不在此列。
- **单句段落合并**：相邻的单句段落能合并时合并，避免零碎断点。
- **不重复**：同一事实只在一个权威位置展开，其余位置保留结论与链接，角色分工见上文「角色边界」。
