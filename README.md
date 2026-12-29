# Koishi AI Pet 

![image1](image1forReadMe.png)
![image2](image2forReadMe.png)

> 基于 PySide6 + LLM 的桌面 AI 虚拟宠物，形象来自东方Project的古明地恋，能感知屏幕、与窗口互动、与用户对话。

## 项目功能

- **自主行动**：通过模型调用控制恋恋行动，有自己的生活节奏，也可以沉默不语；接口报错或超时时自动切换到备选模型
- **视觉感知**：截图分析 + 窗口探测，理解屏幕上正在发生什么
- **物理交互**：模拟重力下落，可站立在其他窗口顶部；可拖拽、点击；松手或甩飞撞边时贴到屏幕左右边缘
- **主动对话**：可以键盘输入、语音输入（需要配置讯飞API），与恋恋对话
- **文件投递**：把文件拖到恋恋身上，可让它尝一口、看一看，文本文件还能收进知识库
- **持久记忆**：使用SQLite实现持久记忆，带可视化记忆管理窗口（浏览/搜索/筛选/编辑）；部分近期事件会注入上下文
- **宠物状态**：有生理（饱食、精力）和心理（好感、愉悦、理智）参数，会影响恋恋的行为
- **互动游戏**：内置猜数字、猜拳、井字棋、二十问、猜高低，可以和恋恋游玩
- **自主觅食**：饿了会自己寻找食物、跳起来吃掉
- **音乐控制**：悬停恋恋可控制系统媒体播放/暂停、切歌、音量与静音
- **终端**：右键打开终端窗口执行命令，模型发起的命令按策略弹确认卡片，与恋恋共用工作目录
- **工具系统**：内置网页搜索、浏览器、天气、待办、定时器、文件操作、系统监控、知识库、B 站、像素画等工具，参照指南可以自行拓展
- **MCP 工具**：在配置文件中接入外部 MCP server，支持 stdio 与 streamable HTTP，调用前按风险确认

## 项目结构

```
koishi-ai-pet/
├── pyproject.toml              # 项目配置 & 依赖
├── tests/                      # 单元测试（pytest，dev 可选依赖）
├── scripts/                    # 文档与变更记录生成脚本
├── docs/                       # 开发文档（索引见 docs/README.md）
├── assets/actions/             # 帧动画素材（idle、walk_left、sit、sleep…）
└── pet/
    ├── app.py                  # 主入口
    ├── config.py               # 全局配置
    ├── action/                 # 动作系统：注册、ActionQueue、重力模拟
    ├── agent/                  # 调度层：PetAgent、Scheduler、StateMachine
    ├── brain/                  # LLM 集成：Behavior、prompts、memory、providers（通道抽象）
    ├── pulse/                  # 心理数值引擎：Mood（好感/愉悦/理智）、Vitals（饱食/精力）
    ├── food/                   # 觅食系统：食物生成、过期、自主进食
    ├── game/                   # 回合制游戏：GameBase 容器 + 猜数字/猜拳/井字棋/二十问/猜高低
    ├── terminal/               # 终端执行核心：策略判定、确认队列、进程输出捕获
    ├── cli/                    # 终端本地命令：命令目录、分发、补全与输出格式
    ├── file_intake/            # 拖入文件：类型嗅探、解码链、额度与拒绝名单
    ├── tools/                  # 工具系统：Registry、Executor、内置工具
    ├── ui/                     # Qt 界面：宠物窗口、气泡、聊天框、托盘、设置、终端与游戏面板
    └── voice/                  # 语音输入：麦克风采集、讯飞 STT
```

## 文档

- 完整开发文档索引（按目的选路径、文档地图、架构与子系统、ADR、运维手册、术语表）：
  [koishi-ai-pet · docs/README.md](https://github.com/Koishi007/koishi-ai-pet/blob/master/docs/README.md)；
  需要与本包版本严格对应时，在该页面切换到同版本的 tag
- 按版本分组的变更记录：[CHANGELOG.md](CHANGELOG.md)（在包内）

## 快速开始

### Windows

1. 安装 Python 3.11~3.14：[python.org/downloads](https://www.python.org/downloads/)（勾选 **"Add Python to PATH"**；须为 **64 位标准版**，不支持 32 位及 free-threaded 版本）
2. 在右侧下载**最新**的release版本
3. **双击 `setup.bat`**，自动完成安装和桌面快捷方式创建
4. 双击桌面 **"Koishi AI Pet"** 快捷方式启动

### macOS / Linux

```bash
# 一键安装
chmod +x setup.sh && ./setup.sh

# 或手动安装
python3 -m venv venv
source venv/bin/activate
pip install -e .

# 启动
./venv/bin/koishi
# 或
python -m pet
```

### API 是什么？

恋恋的"智商"来自大模型（LLM）。模型通过 **API**（理解为"网络接口"）接收消息与屏幕截图，思考后返回对话和动作指令。

配置流程：在模型供应商注册账号 → 获取 **API Key**（一串密钥）→ 填到恋恋设置中。API 按使用量计费，单次互动大概几厘。

### 三种调用模式

在设置 →「连接」页的「调用模式」中可选：

| 模式 | 说明 | 适合 |
|------|------|------|
| `local` | 离线模式，不调用 LLM，随机执行预设动作 + 固定台词 | 无需 API 配置，快速体验恋恋的交互和动作 |
| `api` | 调用 LLM，按「首选通道」连接（`LLM_PROVIDER`：OpenAI 兼容接口或 Google Gemini） | 正常使用，选购第三方 API（Mimo、硅基流动、DeepSeek 等）或使用 Gemini |
| `ollama` | 调用 LLM，连接本机 Ollama 服务（填 `OLLAMA_BASE_URL`，默认 `http://localhost:11434/v1`；模型名在 Ollama 区块单独填写，留空用默认 `llama3.2`） | 已有 Ollama 本地部署的用户 |

> 需要完整对话与智能交互时选 `api` 或 `ollama`；只需看恋恋跑起来的样子时选 `local`，无需任何配置。

### 配置步骤

1. 启动恋恋，打开托盘菜单 → **设置**
2. **「连接」页签**：确认**首选通道**（默认 OpenAI 兼容接口），填入**首选 API 地址**（Base URL）和**首选 API Key**（密钥），首选模型名称设为供应商对应的模型名，如 `mimo-v2.6-flash`。选 Gemini 时填 API Key 与模型名，API 地址留空用官方端点
3. 点「测试连接」验证，成功后右下角保存

> 推荐方案：**deepseek-flash** - 支持视觉的多模态模型，推荐首选（查看 [DeepSeek 开放平台](https://platform.deepseek.com/) 获取 API 信息）
>
> 推荐方案：**mimo-v2.6-flash** - 原生多模态、价格便宜（查看 [Mimo 官网](https://mimo.mi.com/docs/zh-CN/quick-start/summary/first-api-call/) 获取 API 信息）
>
> 记忆系统推荐 **智谱 embedding-3** - 便宜且快速；不配置也能用基础的关键词匹配记忆

### 首选与备选模型

「连接」页签提供两套模型方案，用于接口不稳定时兜底：

| 配置项 | 首选 | 备选（独立的一套配置，填齐该通道要求的字段才生效） |
|--------|------|------------------------------|
| 通道 | `LLM_PROVIDER` | `LLM_PROVIDER_ALT` |
| API 地址 | `LLM_URL` | `LLM_URL_ALT` |
| API Key | `LLM_KEY` | `LLM_KEY_ALT` |
| 模型名称 | `LLM_MODEL` | `LLM_MODEL_ALT` |
| 推理强度 | `LLM_REASONING_EFFORT` | `LLM_REASONING_EFFORT_ALT` |

- 推理强度下拉的选项由通道与模型名派生，留空用模型默认值；端点拒绝该档位时按默认档位重发
- **模型方案**区可一键在首选与备选之间切换（`LLM_ACTIVE_PROFILE`），当前启用的方案与模型名实时显示
- 勾选「调用报错/超时重试时自动切换到备选模型」（`LLM_FALLBACK_ENABLED`，默认开启）后，请求报错、读超时、建流超时时会在重试前自动换到备选模型继续，每条请求链结束后回到所选方案
- Ollama 档使用独立的一套键：`OLLAMA_BASE_URL` 与 `OLLAMA_LLM_MODEL` / `OLLAMA_LLM_MODEL_ALT`、`OLLAMA_LLM_REASONING_EFFORT` / `OLLAMA_LLM_REASONING_EFFORT_ALT`，与 API 档的取值互不影响；固定走 OpenAI 兼容接口

> 只有一套 API 时无需配置备选，留空即可，行为与只填首选时一致。

### 恋恋基本设置

- **「提示词」页签**：设置角色人格（可参考项目目录下的 `预设人格提示词.md`），并填写「人格台词范例」 - 每行一句真实台词，注入后用于校准说话语感，只参考风格不照搬内容（抓起、释放、窗口消失等提示词有默认值，可选填）
- **「连接」页生成设置**：采样温度、关闭思考模式、工具调用开关与最大轮次；「测试连接」按当前填写值与调用模式发请求，测通再保存
- **「行为」页**：自主行动间隔、视觉理解与截图缩放、记忆容量与向量检索、事件汇总
- **宠物大小**：「通用」页选 50%~200% 挡位，宽高按挡位推导，保存后立即生效
- **语音输入**：如需语音对话，在「通用」页签填讯飞听写 API 并开启语音输入（热键默认左 `Alt`，触发方式默认「双击」，即先短按再按住；可在设置页改成「单击」或换热键，保存后立即生效）
- **通知**：不需要系统弹窗时，在「通用」页签取消「允许发送通知」。

> 默认通道是 OpenAI 兼容接口，硅基流动、DeepSeek 等均可直接填入。切到 Google Gemini 填 AI Studio 的 API Key 与模型名即可，API 地址留空用官方端点。Ollama 本地部署同样支持，固定走 OpenAI 兼容接口。

## 开发与测试

跑测试需要 **PySide6（运行时依赖）+ pytest（dev 依赖）**，用 `[dev]` 一次装齐：

```bash
# Windows (PowerShell)
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m pytest

# macOS / Linux
python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"
python -m pytest
```

> 只装 `pip install -e .`（不带 `[dev]`）会缺少 pytest，测试无法运行。
> 测试范围由 `pyproject.toml` 的 `[tool.pytest.ini_options]` 决定（`testpaths = ["tests"]`）。

## 更新

项目提供一键更新脚本，会自动从 GitHub 下载最新 Release 源码并更新依赖，**保留虚拟环境、配置与数据**。
> 更新脚本要访问 GitHub 的 Release 接口与源码包，需保证网络可达。
### Windows

双击 `update.bat` 即可。脚本会：

1. 对比本地版本与最新 Release 版本，已是最新则跳过
2. 下载最新 Release 源码包并同步到项目目录
3. 激活虚拟环境，更新依赖

### macOS / Linux

```bash
chmod +x update.sh && ./update.sh
```

> 如果本地有未提交的源码改动，更新脚本会以 Release 源码覆盖同名文件；但 `venv`、`logs`、`config.json`、数据库等用户数据不会被删除。

更新和启动时会自动清理已不在当前 Release 中的官方废弃文件。`update.bat` 与 `update.sh` 在下次启动桌宠时自动替换到最新版；
若本地 `update.sh` 与不含自举逻辑的官方脚本完全一致，启动时也会自动修复；哈希白名单只限制这一自动修复分支，手动修改过的脚本不会被自动修复覆盖。常规更新生成的 `update.sh.new` 仍会在下次启动时替换现有 `update.sh`。

## 内置工具

| 分组 | 工具 | 方法 | 说明 |
|------|------|------|------|
| `default` | `tool_search` | `list_groups` / `search` | 工具发现：列出分组、按关键词搜索并自动激活匹配分组 |
| `default` | `food` | `spawn` / `status` | 觅食：在桌面生成食物、查询食物位置与过期状态 |
| `default` | `game` | `list` / `init` / `play` / `stop` | 回合制小游戏：列出游戏、开局、玩一回合、主动结束 |
| `default` | `recall` | `search` / `browse` | 回忆：主动检索恋恋关于用户的长期记忆（语义回忆、分页翻阅） |
| `default` | `terminal` | `run` / `list` | 终端命令执行：运行系统命令、查询策略快照 |
| `web` | `browser` | `search` / `read_url` / `screenshot_url` / `close` | 多引擎网页搜索、读取网页正文（分页）、截图 |
| `web` | `web_search` | `search` / `fetch` | SearXNG / Tavily / DeepSeek / Bing 搜索与网页正文抓取 |
| `info` | `bilibili` | `browse` / `status` / `like` / `coin` / `comment` / `dm` / `verify` | 独立 B 站账号：刷视频、读字幕、点赞投币评论私信 |
| `info` | `weather` | `get_current` / `get_forecast` | 基于 Open-Meteo 的免费天气查询 |
| `info` | `system_monitor` | `get_overview` / `get_top_processes` / `get_memory_detail` / `get_network` | CPU、内存、磁盘、电池、进程 |
| `file` | `file_ops` | `list_dir` / `read_file` / `write_note` / `write_file` | 列目录、读写文件、查看图片（限桌面/文档） |
| `productivity` | `timer` | `set` / `list` / `cancel` / `cancel_all` | 倒计时定时器，到时恋恋主动提醒 |
| `productivity` | `todo` | `add` / `list` / `toggle` / `delete` / `update` | 待办事项管理 |
| `knowledge` | `knowledge` | `search` / `list` | RAG 知识库：语义检索、知识条目管理 |
| `creative` | `pixel_art` | `create` / `open` / `list` / `rename` / `delete` / `set` / `paint` / `postprocess` / `preview` / `export` / `palette` | 像素画：建画布、矩阵与算子落笔、后处理、预览与导出 |
| `mcp` | `mcp` | `list_servers` | 外部 MCP server 接入：列出已配置的 server 与连接状态 |

### food

觅食系统：恋恋饱食度低时会主动生成食物并走过去吃掉，也可以从悬停按钮或直接投喂触发。

- `spawn(food_type)`：在桌面随机位置生成食物（10 种 emoji，可指定类型），返回坐标与偏移
- `status`：查询当前食物的实时位置、是否到达、剩余过期时间
- 食物会随时间过期变质，恋恋到达后自动"吃掉"并触发互动台词

### game

回合制小游戏系统。

| 游戏 | 玩法 |
|------|------|
| `guess_number` | 猜数字：随机生成 1-100 的数，恋恋每回合猜一个，给恋恋反馈"大了/小了"，7 次内猜中算赢 |
| `rps` | 猜拳：石头剪刀布，恋恋先出拳、玩家后出，三局两胜，15 秒未出拳判负 |
| `tic_tac_toe` | 井字棋：3×3 棋盘，随机先后手，先连成三子获胜，15 秒未落子判负 |
| `twenty_questions` | 二十问：玩家心想一个东西，恋恋问最多 20 个"是/否"问题猜出它，在面板点"是/否/不确定"作答；恋恋可随时给出最终猜测由玩家确认对错，20 问用完未猜中算恋恋输 |
| `higher_lower` | 猜高低：0-9 十张牌，双方各押下一张比基准更高还是更低，抽牌后按剩余张数的赔率计分，先得 6 分者获胜，15 秒未下注本局结束 |

游戏流程：`game__list` 了解可选游戏 → `game__init` 开局 → `game__play` 每回合推进 → 返回 `ended=True` 即结束。猜拳、井字棋、二十问和猜高低有可视化交互面板，点击按钮/格子即可操作。

### recall

记忆检索元工具：每轮自动注入的记忆条数有限（按核心/最近/语义匹配分槽），当恋恋感觉记忆不完整、或用户提到过去的事而注入段中没有相关内容时，可主动检索自己的长期记忆补齐。

- `search(query, limit)`：按语义或关键词回忆与查询相关的记忆（向量检索可用时走语义检索，否则降级关键词匹配）
- `browse(start_date, end_date, keyword, page)`：分页翻阅全部记忆，可按创建日期范围（`YYYY-MM-DD`，闭区间、可只填一端）、关键词筛选，每页 10 条

检索到的记忆进入召回冷却（防止随后输出重复的 Memory 行）并获得回忆强化（L3 高频访问自动升级 L2）。

### terminal

终端命令执行，`TERMINAL_ENABLED` 默认开启，`TERMINAL_MODE` 默认 `ask`；开关、放行策略、免确认清单与工作目录根在「通用」页的终端组，右键菜单的**终端**入口始终显示，不受上述开关影响。

- `run(command, cwd, timeout, shell)`：执行一条命令，返回退出码与截断后的输出；模型发起的命令按 `TERMINAL_MODE` 判定，需确认时弹出确认卡片
- `list()`：返回平台、共享工作目录、免确认命令与安装情况、解释器名单、危险模式类别

`TERMINAL_MODE` 三档：`deny` 不允许执行任何命令，`ask` 任何命令都要询问，`auto` 免确认清单内的命令自动执行、其余询问。解释器（python、node、cmd 等）在 `auto` 档也询问。免确认清单就是 `TERMINAL_ALLOW`，默认填了一组只读命令（`dir`、`ls`、`where`、`whoami`、`hostname` 与 git 只读子命令），可在设置页增删，留空时 `auto` 档全部询问；条目格式为「程序名 + 参数前缀」，`git status` 匹配 `git status --short`，`git *` 匹配任意参数。用户自己在终端输入的命令不做策略判定。终端回显只存在内存，不额外落盘；模型命令的记录在事件日志里。用户与恋恋共用工作目录：打开时取 `TERMINAL_SANDBOX_ROOT`（留空为桌面），终端里 `cd` 后恋恋的默认目录跟着变；恋恋自己不能切换目录。

终端还认一组冒号前缀的本地命令，由窗口自己处理，不启动子进程（工具类命令由工具自己登记，关掉工具后对应命令随之消失）：`:help` 列出全部命令，`:check <命令>` 按模型身份试算策略判定（排查免确认清单为什么没生效），`:status` 与 `:policy` 看当前策略，`:timer`、`:todo`、`:memory search`、`:knowledge search` 分别对接定时器、待办、记忆与知识库，`:clear` 清屏。命令名与子命令支持 `Tab` 补全。

### bilibili

独立 B 站账号的刷视频与互动。首次使用在右键恋恋的工具子菜单里打开 `bilibili` → **设置** 扫码登录；凭证存 `%APPDATA%/KoishiAI/bilibili_credential.json`（macOS/Linux 见 `pet/settings.py` 的 `app_dir()`），不进入版本库。

首次加载会自动安装工具私有依赖 `qrcode`（生成登录二维码用）；它缺失时 `bilibili` 不加载，可手动 `python -m pip install qrcode` 后重启。

- `browse(keyword, bvid)`：按关键词搜最近几天的视频，随机取几部连同字幕交给模型；无字幕的视频照常返回，靠标题、简介与封面判断；`bvid` 直接指定视频、`keyword` 可临时指定关键词或 BV 号，只给 BV 时直接取该视频；是否点赞、投币、评论由恋恋自己决定
- `status`：账号昵称、UID、等级、硬币、关注关键词与今日各项次数
- `like(bvid)` / `coin(bvid)` / `comment(bvid, text)` / `dm(text)`：单条互动，目标必须在最近一轮的候选里
- `verify(limit)`：按未登录视角复核评论是否公开可见；登录可见但公开不可见的标记为隐藏

面板里可改功能开关、关注关键词与定时提醒间隔，改动写回 `pet/tools/bilibili/config.json`。配置文件：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `keywords` | list | `东方Project`、`古明地觉`、`古明地恋`、`猫`、`狗`、`动物` | 关注关键词，面板里可编辑，留空回退默认；填 BV 号时直接读取该视频 |
| `per_run` | int | 2 | 一轮刷到的视频条数 |
| `scan_days` | int | 30 | 只取最近多少天内发布的视频 |
| `order` | str | `"totalrank"` | 搜索排序：`totalrank` 综合 / `click` 播放量 / `pubdate` 最新 |
| `allow_browse` | bool | `true` | 刷视频总开关 |
| `allow_like` / `allow_coin` / `allow_comment` / `allow_dm` | bool | `false` | 四个写操作开关 |
| `comment_per_day` | int | 7 | 每日评论上限 |
| `comment_max_chars` | int | 100 | 单条评论字数上限 |
| `comment_blocklist` | list | `[]` | 内容黑名单，评论与私信命中即拦下 |
| `coin_per_day` | int | 2 | 每日投币上限 |
| `coin_floor` | int | 1 | 硬币余额低于或等于该值时不再投币 |
| `dm_uid` | int | 0 | 私信收件人 UID，面板里填写，0 表示不发 |
| `dm_max_chars` | int | 400 | 单条私信字数上限 |
| `schedule_enabled` | bool | `false` | 定时提醒总开关 |
| `schedule_interval_minutes` | int | 180 | 两次提醒的最小间隔，面板里可改，范围 10-1440 |
| `schedule_active_hours` | str | `09:00-23:00` | 允许触发的作息窗口 |
| `schedule_backoff_base_minutes` | int | 5 | 恋恋忙碌时的退避起点 |
| `schedule_pause_hours` | str | 空 | 禁用时段，逗号分隔多个区间；非空且格式正确时生效 |
| `schedule_pause_weekdays_only` | bool | `true` | 禁用时段只作用于工作日 |
| `mention_enabled` | bool | `false` | 每次提醒前同步主人的 @，未回复的会一直带出；评论可能被 B 站折叠，默认关闭 |
| `mention_per_day` | int | 3 | 每轮带出的未回复 @ 上限 |
| `min_interval_s` | float | 3.0 | 两次请求的最小间隔 |
| `timeout_s` | float | 15.0 | 单次接口请求超时（秒） |

定时任务的执行内容写在 `pet/tools/bilibili/schedule.md`：可用工具、@ 处理与这一轮必做的事都在这里，可直接编辑，每次触发时重新读取，不需要重启；文件读不到时只保留工具发现与必做任务。

评论会经过长度、链接、隐私、内部术语、重复等检查，被拦下时不发送。同一视频最多保留 3 条有效评论。主人在评论里 @ 了恋恋时，回复会挂在那条评论下。两条评论之间至少间隔 120 秒；账号未绑定手机时不发评论。

### browser

内嵌 Playwright 无头浏览器，每次调用独立实例，用完自动回收。

**前置依赖**：

```bash
pip install playwright
playwright install chromium
```

Playwright 及浏览器二进制缺失时，工具加载直接报错。

**反爬措施**：
- 原生 `add_init_script`：隐藏 `navigator.webdriver`、伪造 `window.chrome`、`navigator.plugins`、`navigator.languages`
- 自定义桌面 Chrome UA + `--disable-blink-features=AutomationControlled` 启动参数
- Bing/百度/搜狗使用「模拟真人」搜索（进首页 → 填搜索框 → 敲回车），避免直接 URL 跳转触发反爬

**安全限制**：`read_url` / `screenshot_url` 仅接受 `http://` 或 `https://` 开头的 URL，拒绝 `file://` 等协议。

**配置**（`pet/tools/browser/config.json`）：

| 字段 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `headless` | bool | `true` | 无头模式；`false` 可见窗口便于调试 |
| `search_engine` | str | `"bing"` | 搜索引擎：`"bing"` / `"baidu"` / `"sogou"` / `"duckduckgo"` |
| `user_agent` | str | Chrome 桌面 UA | 自定义 UA，用于反爬 |
| `ignore_https_errors` | bool | `false` | 忽略 HTTPS 证书错误 |
| `no_sandbox` | bool | `false` | 禁用 Chrome 沙箱（仅容器等特殊环境需开启） |

### web_search

通过 SearXNG、Tavily、DeepSeek 或 Bing API 搜索网页；`fetch` 抓取指定网页正文时按后端顺序尝试 Tavily Extract、DeepSeek Fetch，未配置时用 trafilatura 本地提取。

**配置**（`pet/tools/web_search/config.json`）：

| 字段 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `backend` | str | `"auto"` | 搜索后端：`"auto"` 自动选 / `"searxng"` / `"deepseek"` / `"tavily"` / `"bing"` |
| `searxng_url` | str | `""` | SearXNG 实例地址 |
| `searxng_key` | str | `""` | SearXNG API Key（如需要） |
| `deepseek_search_key` | str | `""` | DeepSeek API Key，与模型调用共用同一套（[搜索接口文档](https://api-docs.deepseek.com/zh-cn/guides/search)） |
| `tavily_api_key` | str | `""` | Tavily API Key（[搜索](https://docs.tavily.com/documentation/api-reference/endpoint/search) / [抓取](https://docs.tavily.com/documentation/api-reference/endpoint/extract) 接口文档） |
| `bing_search_key` | str | `""` | Bing Web Search API Key |

`backend: "auto"` 按 SearXNG → Tavily → DeepSeek → Bing 的顺序调用；配置了多个后端时启动会逐个探测，显式指定后端时只用该后端。至少配置一个后端，否则工具加载失败。

### knowledge

RAG 知识库，支持语义检索。可配置向量嵌入以启用语义搜索；未配置时使用关键词匹配。

**配置**（`pet/tools/knowledge/config.json`）：

| 字段 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `chunk_size` | int | `500` | 文本分块大小 |
| `chunk_overlap` | int | `50` | 分块重叠字符数 |
| `embedding_enabled` | bool | `false` | 启用向量嵌入 |
| `embedding_url` | str | `""` | Embedding API 地址 |
| `embedding_key` | str | `""` | Embedding API Key |
| `embedding_model` | str | `""` | Embedding 模型名 |
| `embedding_dim` | int | `256` | 向量维度（需与模型匹配） |

### pixel_art

点阵画：有限色板 + 矩阵与算子两套落笔，画布按 id 存库，重启后可继续编辑。右键恋恋 → 工具 → `pixel_art` → **画布** 打开只读画布窗口，跟着每次落笔刷新，窗口内不提供编辑操作。

- `create(name, size, preset, palette, background)`：新建画布，边长取 `16` / `32` / `64`。`preset` 可选 `pico8`（16 色）、`gameboy`（4 色）、`nes`（16 色）、`db32`（32 色），也可用 `palette` 传自定义色板（最多 32 色，`#RRGGBB`），两者互斥
- `set(rows, rle, region, revision)`：提交像素矩阵。字符 `0-9a-v` 为色索引，`.` 透明，`?` 保留原值；16 档可整图给 `rows`，32/64 档必须带 `region`（面积不超过 1024），也可用 `rle` 整图覆盖
- `paint(ops, revision)`：批量落笔，单次最多 200 条。图元 `point` / `line` / `rect` / `ellipse` / `polygon` / `path` / `erase` / `clear`，过程式 `gradient` / `noise` / `pattern` / `mask` / `scatter`
- `postprocess(op, region, params)`：`outline`、`dither`、`mirror_x` / `mirror_y`、`rotate90`、`shade`、`cleanup`、`invert`
- `preview(mode, region, scale)`：文本矩阵自检；开启视觉时可附最近邻放大的图片
- `export(format, path, scale, transparent, grid_overlay)`：导出 `png` / `svg` / `json` / `rle`，默认落桌面，路径只允许桌面与文档目录
- `palette(action, colors)`：查看、替换色板，或 `quantize` 按最近色重映射已有像素
- `list` / `open` / `rename` / `delete`：按 id 管理画布，名字允许重名

写入类方法都接受 `revision` 做乐观锁，省略则不校验。名字只作标识，引用画布一律用 `list` 查到的 id。

### weather

基于 [Open-Meteo](https://open-meteo.com/) 免费 API，无需 API Key。支持中英文城市名。

无需额外配置。

### system_monitor

依赖 `psutil`，首次加载时自动安装。

无需额外配置。

### file_ops

所有文件操作限定在桌面和文档目录内，保证安全。

`read_file` 的图片读取需要开启视觉理解（设置 → 行为 → 视觉），所用模型也需支持多模态；文本读取无需任何配置。

### timer

倒计时定时器，支持持久化（重启后仍有效）。到时恋恋主动说话提醒。

无需额外配置。

### todo

待办事项管理，右键菜单可打开管理面板。

无需额外配置。

### mcp

通过 `pet/tools/mcp/config.json` 接入外部 MCP server，支持 stdio 与 streamable HTTP。首次加载会把 `config.example.json` 复制为 `config.json`，修改配置后重启桌宠生效。外部工具进入 `mcp` 分组，经 `tool_search` 搜索并激活后调用；`TOOLS_ENABLED` 收窄为白名单时名单须包含 `mcp`。

每个 server 的 `command` / `args` / `env` 与 `url` / `headers` 二选一；`enabled`、`timeout_s`、`connect_timeout_s`、`confirm`、`confirm_required`、`keywords`、`guide` 均可选。`confirm` 可选 `annotations` / `always` / `never`；`confirm_required` 按方法名强制确认，优先于 `confirm`。

MCP server 能执行的命令不受终端策略约束，只接入可信 server；server 请求的应用授权只提供本次运行期间的允许与拒绝，调用超时或取消后不会回传批准。

## 悬停交互与右键菜单

### 悬停

鼠标靠近恋恋时，顶部浮现三个快捷按钮：

- **对话**：点击展开聊天输入框
- **喂食**：点击弹出喂食气泡，输入想喂的食物
- **音乐**：点击展开音乐控制条 - 上一首 / 播放·暂停 / 下一首、音量加减、静音

### 拖入文件

把文件直接拖到恋恋身上，落下后弹出文件气泡，按动作按钮决定恋恋怎么处理：

- **尝一口**：轻量判断「这是什么」：文本只取开头 300 字，图片在开启视觉时送入一张
- **看一看**：读文件内容交给恋恋分析（单文件默认上限 1500 字），图片走视觉通道
- **收进知识库**：文本类文件的工具动作，由 `knowledge` 工具提供，需启用该工具

图片的「尝一口」「看一看」需要开启视觉（设置 → 行为 → 视觉），关闭时两个按钮置灰并标注原因。

限制与规则：

- 单次最多 5 项，单文件不超过 10 MB；目录按一层摘要处理，不递归
- 文件名命中拒收名单时拒收，默认名单是密钥类文件（`.env*`、`*.key`、`*.pem`、`id_rsa*` 等），配置项为 `FILE_DROP_DENY_PATTERNS`
- 放下的文件只读：不移动、不改名、不删除、不写回原文件
- 数量、体积、名单不通过时不弹气泡，恋恋直接做出即时反应

上述额度与开关位于高级设置（`settings.json`）的 `FILE_DROP_*` 项，默认值见 [docs/reference/config.md](https://github.com/Koishi007/koishi-ai-pet/blob/master/docs/reference/config.md)。

### 恋恋身体右键

右键点击恋恋本体，弹出完整功能菜单：

| 菜单项 | 功能 | 用法 |
|--------|------|------|
| **开启/关闭自主行动** | 控制 AI 是否自动思考、说话、走动。开启后恋恋会定时观察屏幕并自主产生行为 | 想让恋恋自由活动时开启；专心工作时关闭让恋恋安静挂机 |
| **中断当前调用** | 中止恋恋正在进行的这一次 LLM 调用，立刻回到待机 | 觉得恋恋想偏了或不想等时点一下 |
| **调试面板** | 打开实时状态窗口，显示饥饿、精力、心情等内部数值 | 开发调试用；普通用户一般不需要 |
| **日志** | 打开运行日志窗口，实时查看 LLM 调用、工具执行、错误等信息 | 排查问题或了解内部发生了什么 |
| **终端** | 打开命令行终端，直接输入并执行命令 | 跑脚本、查目录；与恋恋共用同一把执行闸门 |
| **对话历史** | 查看与 LLM 的完整对话记录 | 回顾之前的互动；了解模型如何理解上下文 |
| **记忆管理** | 打开记忆管理面板，按级别、重要性、类别与日期筛选，查看、搜索、编辑、删除已存储的记忆条目 | 清理不准确的记忆；搜索"恋恋记住了什么" |
| **设置** | 打开设置窗口，配置模型连接、提示词、语音等 | 同托盘"设置"入口 |

**工具子菜单**：展开后列出所有已注册的工具，每个工具旁边有**勾选框**，可随时启用或禁用某个工具。

部分工具有专属面板入口：

| 工具 | 子菜单项 | 作用 |
|------|----------|------|
| `knowledge` | **知识库管理** | 手动添加/删除/搜索知识条目，管理 RAG 知识库 |
| `bilibili` | **设置** | 扫码登录 B 站账号，编辑关注关键词与功能开关、定时提醒间隔 |
| `pixel_art` | **画布** | 打开只读画布窗口，查看当前画布与每次落笔后的画面 |
| `todo` | **查看待办** | 打开待办面板，查看、添加、勾选、删除待办事项 |

底部控制项：

| 菜单项 | 功能 |
|--------|------|
| **关闭/开启互动反应** | 关闭后拖拽、释放恋恋不再触发 LLM 对话，默认关闭|
| **贴到屏幕边缘** / **离开边缘** | 贴边时换成侧面姿势，动作表只保留贴边动作；贴边后该项变为「离开边缘」 |
| **隐藏桌宠** | 隐藏桌面窗口（可通过托盘重新显示） |
| **退出** | 退出应用程序 |

### 系统托盘右键

| 菜单项 | 功能 |
|--------|------|
| **隐藏/显示** | 切换恋恋窗口的可见状态 |
| **开启/关闭鼠标穿透** | 开启后鼠标可穿透恋恋，不影响点击下方窗口 |
| **切到新会话** | 丢弃当前会话的上下文，开始新会话；长期记忆不受影响 |
| **设置** | 打开设置窗口 |
| **重启** | 退出并重新启动应用（部分设置修改后需重启生效） |
| **退出** | 退出应用程序 |

## 许可

GPL-3.0
