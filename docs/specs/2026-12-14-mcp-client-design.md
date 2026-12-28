# MCP 客户端接入设计

> 在 `pet/tools/mcp/` 新增一个工具插件，把外部 MCP server 的工具翻译注册进现有工具系统：stdio 与 streamable HTTP 两种传输、一个 `mcp` 分组、确认策略由工具 annotations 驱动；客户端支持 MCP form elicitation，把 DSH CUA 的应用与系统输入授权转给确认卡片。MCP handler 在 `timeout_s` 预算内等待 `tools/call` 最终结果；`ToolContext` 与 `ToolExecutor` 提供通用异步回执通道，投影按 final 优先兼容旧事件。同分支另含元工具拆分（见 §6 末尾说明）。

## §0 现状

| 项 | 现状 | 位置 |
|---|---|---|
| 工具加载 | 后台线程按目录名排序扫描 `pet/tools/` 子目录，导入模块，校验 `TOOL_NAME` 与启用名单后调用 `register(registry)`；单工具失败只记日志跳过 | `pet/tools/__init__.py` |
| 私有配置与依赖 | 子目录有 `config.example.json` 时自动复制为 `config.json`；`requirements.txt` 自动安装，`sys.frozen` 时跳过 | `pet/tools/__init__.py` |
| 注册契约 | `register(tool_name, description, group, meta, side_effect, serial)`，同名直接覆盖；`add_method(tool_name, method_name, description, handler, args, timeout, output=...)`，output 必填 | `pet/tools/registry.py` |
| 调用名 | `工具__方法`，`get_method` 按第一个 `__` 切分；分组缺省 `default`，其余分组经 `tool_search` 按需激活 | `pet/tools/registry.py` |
| 参数校验 | args spec 逐参数声明 type/required/default/enum/desc，执行器校验与强制转换，`None` 按缺参处理，未声明参数透传给 handler | `pet/tools/executor.py` |
| 执行模型 | handler 在子线程同步执行，执行器以方法超时 join；超时返回错误，子线程继续运行。确认等待发生在 handler 内，同样计入方法超时 | `pet/tools/executor.py` |
| 批次派发 | 批内任一调用为 serial 时整批串行，否则并行；serial 只约束单个批次，跨批跨轮不互斥 | `pet/brain/tool_batch.py` |
| 方法超时口径 | 终端工具把排队、确认倒计时、执行与收尾全部算进 method_timeout | `pet/terminal/runner.py` |
| 输出契约 | handler 返回规范 dict，output schema 以 x-role 标注 headline/body/data/images 等角色，框架负责投影渲染 | `pet/tools/output.py` |
| 确认通道 | `TOOL_CTX.confirm(request)` 入队等待用户决定，卡片倒计时缺省 60s、排队宽限 10s；请求展示字段由生产方填充 | `pet/tools/context.py`、`pet/confirm.py`、`pet/config.py` |
| 异步回执通道 | `TOOL_CTX` 的 `begin_async`、`wait_async`、`abandon_async`、`complete_async` 提供实时回执；`complete_async` 有等待者时交付 `output`，否则落成同 id 的 `tool_result` 事件；超时、取消或提前退出会移除等待槽并登记有界过期墓碑，迟到回执丢弃 | `pet/tools/context.py`、`pet/tools/executor.py` |
| 批次落库 | `tool_batch` 在整批执行完后按调用写入 `tool_call` 与 `tool_result` 事件，每次调用一条结果 | `pet/brain/tool_batch.py` |
| Windows 命令解析 | 终端用 `shutil.which` 解析程序，`.bat/.cmd` 经 cmd 解释，子进程带 `CREATE_NO_WINDOW` | `pet/terminal/policy.py`、`pet/terminal/core.py` |
| HTTP 客户端 | httpx 为直接依赖，同步客户端已在 provider 与 bilibili 工具中使用 | `pyproject.toml` |

现状的限制：工具只能来自仓库内代码。外部 MCP server 生态（文件系统、浏览器、数据库等现成 server）没有接入入口，用户想扩展能力只能等项目内新增工具。

## §1 目标

- 用户在 `pet/tools/mcp/config.json` 配置 server，启动后其工具出现在 `mcp` 分组，模型经 `tool_search` 发现并调用，调用链与内置工具一致。
- stdio 与 streamable HTTP 两种传输都支持，共用一套 JSON-RPC 核心。
- 配置格式对齐 `mcpServers` 的常用写法，用户可粘贴其他客户端的现成配置。
- 确认策略由 MCP annotations 驱动，配置可按 server 覆盖；确认等待计入方法超时预算。
- 支持 MCP form elicitation 的单项审批表单，把应用与系统输入授权转给确认卡片，只提供重启前允许与拒绝。
- 长耗时 MCP 调用在 `timeout_s` 预算内等待最终结果，取消可及时中断，结果与图片完整返回。
- 单个 server 配置错误、连接失败、进程崩溃不影响其他工具与桌宠启动；连接并行进行，阻塞加载器的时间有上界（见 §4.4）。

## §2 非目标

- 不做 resources、prompts、sampling、roots。elicitation 只处理 `decision` 单项枚举的表单审批，其他表单和 URL 模式回 `cancel`。
- 不提供始终允许、始终拒绝入口，也不维护应用权限列表。
- 不做 server 的发现、安装与市场。command 指向的程序由用户自行准备，`npx`、`uvx` 等启动器只按命令执行。
- 不做设置界面。v1 只读配置文件，改配置后重启生效。
- 不做 OAuth 授权流程。HTTP server 只支持静态 headers 认证。
- 不处理 audio 内容块，出现时在 body 中以占位文本说明。
- 不把动态注册的 MCP 工具写入 `docs/reference/tools.md`。生成文档只收录静态工具。

## §3 决策

| 问题 | 决策 | 依据 |
|---|---|---|
| 传输范围 | stdio 与 streamable HTTP 一起做 | 本地 server 以 stdio 为主，远程 server 以 streamable HTTP 为主，只做一种覆盖面缺一半 |
| 协议实现 | 手写 JSON-RPC 核心加两种传输，不引入官方 SDK | 执行模型是同步多线程，官方 SDK 为 asyncio，需事件循环线程桥接；两种传输的帧格式简单，手写约数百行，零新依赖 |
| 确认策略 | annotations 驱动，配置可覆盖 | server 对自身工具的读写性质最清楚；annotations 缺失时按需确认处理，不裸奔 |
| 应用授权 | 经 MCP form elicitation 转确认卡片，只回传重启前允许或拒绝 | DSH CUA 负责应用身份匹配、会话授权与每次操作前复查；始终允许与始终拒绝不开放 |
| 分组 | 全部 server 进一个 `mcp` 分组 | 分组是按需激活单位，server 数量由用户配置决定，逐 server 分组会让分组列表随配置膨胀 |
| server 工具映射 | 每 server 一个工具、每 MCP 工具一个方法 | 调用名 `filesystem__read_file` 与现有格式一致，tool_search 的搜索文本天然包含 server 与方法描述 |
| 串行保证 | per-server 锁，方法不标 serial | serial 只约束单批次且会让整批失去并行；同 server 的互斥与重启安全由锁保证，跨 server 调用保持并行 |
| 长耗时调用 | handler 在 `timeout_s` 内同步等待 `tools/call` 最终结果；取消由 `cancel_check` 中断 | MCP `tools/call` 是请求与响应；模型只看到最终结果，避免占位文本触发重复调用与锁等待堆积 |
| 异步回执兼容 | 显式返回占位的工具由 `ToolExecutor` 等待实时回执；投影对同 call_id 的旧事件优先 final、其次 seq 最大 | 通用异步工具仍可延后交付结果；历史事件数据保持可读 |

## §4 设计

### §4.1 模块布局

```
pet/tools/mcp/
├── __init__.py          # TOOL_NAME / TOOL_GROUP / register()
├── config.py            # 读取并校验 config.json，产出 ServerConfig 列表
├── client.py            # JSON-RPC 核心、StdioTransport、HttpTransport、McpClient
├── schema.py            # inputSchema 转 args spec，调用结果转规范输出，名字归一化
├── bridge.py            # 注册桥接、handler 工厂、确认判定、per-server 锁
└── config.example.json
```

模块只依赖标准库、httpx 与 `pet.tools.context`、`pet.tools.output`、`pet.confirm`。不依赖 Qt，不依赖 brain。Windows 命令解析在 client.py 内实现，规则与终端一致，不跨层引用 `pet.terminal`。

### §4.2 配置

`config.json` 结构：

```json
{
  "servers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/docs"],
      "env": {},
      "enabled": true
    },
    "remote": {
      "url": "https://example.com/mcp",
      "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
      "enabled": true,
      "timeout_s": 60,
      "confirm": "annotations"
    }
  }
}
```

| 字段 | 适用传输 | 说明 |
|---|---|---|
| `command` / `args` / `env` | stdio | 子进程命令、参数与附加环境变量 |
| `url` / `headers` | streamable HTTP | 端点地址与附加请求头 |
| `enabled` | 两者 | 缺省 true |
| `timeout_s` | 两者 | 单次 MCP 调用的总时长上限，缺省 30 |
| `connect_timeout_s` | 两者 | 连接与取工具列表的超时，缺省 30，首次经启动器下载安装时可调大 |
| `confirm` | 两者 | `annotations` 缺省；`always` 全部确认；`never` 全部免确认 |
| `confirm_required` | 两者 | 方法名列表，命中者强制确认，优先于 `confirm` 模式；与 `never` 组合即仅列出的方法弹卡 |
| `keywords` | 两者 | 可选关键词列表，追加到 server 工具描述，供 `tool_search` 搜索命中 |
| `guide` | 两者 | 可选使用说明，追加到 server 工具描述，随工具提供给模型 |

校验规则，违反任一条的 server 记日志并跳过，状态保留在锚点工具中（见 §4.4），不影响其他 server：

- server 名只允许字母、数字、下划线与连字符，不包含连续下划线 `__`，长度不超过 32。
- server 名不与既有工具名重名。校验集合为 `pet/tools/` 下全部子目录名与注册表已注册名的并集：目录名覆盖排在 mcp 之后注册的插件（加载器按目录名排序，只查已注册表会漏掉它们），已注册名覆盖不占目录的内置元工具（tool_search、food、game、recall、terminal）。同名注册是直接覆盖，任一集合命中都跳过该 server。保留名 `mcp` 同样不可用。
- `command` 与 `url` 恰好出现一个。
- `env` 与 `headers` 的值支持 `${VAR}` 展开，变量未定义时按空串处理并记日志。
- 配置文件不存在或 JSON 解析失败时按无 server 处理，工具照常加载。

用户把 `TOOLS_ENABLED` 收窄为白名单时，名单必须包含 `mcp`，否则整个插件不加载。config.example.json 的注释中写明这一点。

### §4.3 协议核心

`client.py` 分三层：

- JSON-RPC 核心：请求 id 分配、响应按 id 配对、错误对象转异常。同步阻塞调用，调用方线程等待响应。入站消息分三类处理：response 交给等待方；request 必须回响应，`ping` 立即回空 result，其余请求交给注册的处理器在独立线程执行，处理器返回 `None` 时回 method not found（-32601），未注册处理器时直接回 method not found；notification 只记日志，`notifications/tools/list_changed` 额外注明需重启才可见。
- `StdioTransport`：子进程 stdin/stdout 逐行 JSON，读线程分发入站消息。stdio 按 UTF-8 传输，子进程环境默认注入 `PYTHONIOENCODING=utf-8`，配置 `env` 可覆盖。stderr 逐行进日志，带 server 名前缀。进程退出时所有等待方收到连接关闭异常；入站请求的回复绑定读取该消息的子进程，进程更换后丢弃旧回复。
- `HttpTransport`：httpx 同步客户端 POST JSON-RPC 消息，请求头带 `Accept: application/json, text/event-stream`。响应为 JSON 时直接解析；为 `text/event-stream` 时逐事件解析，事件中的入站 request 按上条回响应（以独立 POST 发回），取 id 匹配的响应为本次结果。保存 `Mcp-Session-Id` 响应头并在后续请求带上。通知类消息收到 202 按成功处理。入站请求的回复使用原请求捕获的会话头和会话编号，且必须在原调用截止时间内送达；超时、会话失效或非 2xx 响应明确记录未送达。
- elicitation：`McpClient` 接受可选 `request_handler(method, params)` 并传给传输层；提供处理器时在 initialize 声明 `elicitation.form` 能力。`elicitation/create` 的处理器结果作为 JSON-RPC result 回传，处理在独立线程运行，不阻塞传输读循环。每次 `call_tool` 登记 `ApprovalGuard`，调用结束、超时或连接重建时作废；bridge 为该调用保留审批有效期与截止时间。

`McpClient` 在传输之上提供三个方法：

| 方法 | 协议消息 | 说明 |
|---|---|---|
| `connect()` | `initialize` 后发 `notifications/initialized` | 见下方版本协商 |
| `list_tools()` | `tools/list` | 跟随 cursor 分页取全 |
| `call_tool(name, arguments)` | `tools/call` | 返回原始 result dict，错误对象抛异常 |

版本协商：客户端声明 protocolVersion `2025-11-25`。server 返回的版本在接受集合内才继续，集合按传输区分：

| 传输 | 接受版本 | 说明 |
|---|---|---|
| stdio | `2024-11-05`、`2025-03-26`、`2025-06-18`、`2025-11-25` | stdio 帧格式一致；`2025-11-25` 支持 elicitation form 能力声明 |
| streamable HTTP | `2025-03-26`、`2025-06-18`、`2025-11-25` | `2024-11-05` 的 HTTP 传输是旧的双端点 SSE，不实现；server 只支持该版本时断开并记日志 |

协商版本为 `2025-06-18` 或 `2025-11-25` 时，HTTP 请求带 `MCP-Protocol-Version` 头。server 返回接受集合之外的版本，包括更新的版本，一律断开并记日志：未验证的协议版本不接，升级时改 client.py 的版本表。

HTTP session 过期返回 404 时，清除 session id 并重新 initialize。幂等请求（initialize、tools/list）重发一次；tools/call 不重发，直接返回会话失效错误，避免有副作用的工具被执行两次。

超时口径统一如下，§4.7 与 §8 引用同一组定义：

| 量 | 定义 |
|---|---|
| 调用总时长 | `timeout_s`，约束单次 `tools/call` 从发起至结果到达，含锁等待。httpx 读超时与 stdio 等待都取此值 |
| 确认预算 | `TOOL_CTX.confirm` 先等卡片显示（上限倒计时加排队宽限），显示后再等结果（上限倒计时），最坏为 `2 × TERMINAL_CONFIRM_TIMEOUT_S + TERMINAL_QUEUE_WAIT_S`，缺省 130s，与终端 method_timeout 的口径一致 |
| 方法超时 | 确认预算 + 调用总时长 + 5s 余量，缺省 165s，注册时写入 `add_method`。免确认的工具同口径，不单独计算。调用总时长覆盖锁等待与 `tools/call`，见 §4.7 |
| 连接超时 | `connect_timeout_s`，只约束 connect 与 list_tools |

### §4.4 注册桥接

`register(registry)` 在加载器后台线程执行：

1. 读配置。启用的 server 并行连接（线程池上限 4），各自受 `connect_timeout_s` 约束；连接结果按配置顺序收集，注册顺序确定。加载器在同一线程顺序调用各插件的 register()，mcp 返回之前排在它后面的插件不开始注册；并行连接把这段阻塞压到最坏约 `ceil(N/4) × connect_timeout_s`，N 为启用的 server 数。
2. 注册锚点工具 `mcp`，含方法 `list_servers`，返回每个配置 server 的名称、传输类型、连接状态、失败原因与工具数，含校验未通过与连接失败的 server。锚点是 `TOOL_NAME` 对应工具，加载器据此把分组设为 `mcp`。
3. 连接成功的 server 各注册一个工具：工具名为 server 名，描述取 initialize 返回的 serverInfo 名称与版本，并追加配置的 `keywords` 与 `guide`（见 §4.2），`group="mcp"`，`side_effect=True`，`serial=False`。
4. 每 MCP 工具注册一个方法：方法名为归一化后的工具名（见 §4.5），描述取其 description，args 由 §4.5 转换，timeout 为 §4.3 的方法超时，output 为 §4.6 的通用契约，handler 由 bridge 工厂生成并闭包捕获 server、原始工具名与 annotations。

注册完成后 server 工具集固定，运行期 server 新增工具需重启桌宠才可见。

动作帧：工具调用确认放行后，按 annotations 切换执行帧，`readOnlyHint` 为真用 `read`，其余用 `operate`，帧序取 0；`list_servers` 用 `read`。

应用授权：bridge 为每个 server 提供请求处理器，只处理有在途调用时的 `elicitation/create` form 请求。表单须仅含一个 `decision` 字符串枚举字段，且首项必须是 DSH CUA 的会话允许标签 `Allow for this session`，其他表单回 `cancel`。确认卡片只提供重启前允许与拒绝两项：允许时回传该会话标签，拒绝、超时、撤销或调用失效时回 `decline`。始终允许与始终拒绝不展示，也不回传。确认卡片受原调用截止时间约束，调用失效后撤卡并拒绝迟到的批准。DSH CUA 校验标签并保存会话授权，每次原生操作前复查。

### §4.5 名字归一化与参数翻译

调用名最终进入 OpenAI 兼容端的 function name，字符集与长度按 `^[a-zA-Z0-9_-]{1,64}$` 约束：

- server 名已由 §4.2 校验保证合规。
- MCP 工具名逐字归一化：不在 `[A-Za-z0-9_-]` 内的字符替换为 `_`。归一化后为空、或与同 server 已注册方法重名的工具跳过并记日志。handler 闭包保存原始工具名，调用时用原始名。
- `server__method` 总长超过 64 的工具跳过并记日志。

inputSchema 是 JSON Schema，逐 property 转 args spec：

| JSON Schema | args spec |
|---|---|
| `string` | `str` |
| `integer` | `int` |
| `number` | `float` |
| `boolean` | `bool` |
| `array` | `list` |
| `object` | `dict` |
| 联合类型含 `null` | 取非 null 的一支 |
| `anyOf` / `oneOf` / 无法解析的 `$ref` | `any`，desc 注明按 JSON 传入 |
| 本地 `$ref`（`#/$defs/`、`#/definitions/`） | 解析一层后按目标类型转换 |

`required`、`default`、`enum`、`description` 直接搬运，description 缺失时用参数名。嵌套 object 不展开，整体按 dict 传入，desc 附带该 property 的 JSON Schema 摘要供模型构造。handler 收到的 kwargs 原样作为 arguments 转发，未声明参数由执行器透传，同样转发。

### §4.6 输出映射

全部 MCP 方法共用一份输出契约：

```python
MCP_OUTPUT = {
    "type": "object",
    "required": ["headline"],
    "properties": {
        "headline": {"type": "string", "x-role": "headline"},
        "body": {"type": "string", "x-role": "body"},
        "data": {"type": "object", "x-role": "data"},
        "images": IMAGES_SCHEMA,
    },
}
```

tools/call 结果按 content block 类型映射：

| content 类型 | 映射 |
|---|---|
| `text` | 依序拼入 body，块间空行分隔 |
| `image` | `{base64: data, mime: mimeType}` 追加到 images |
| `resource` | 文本资源拼入 body；二进制资源以占位文本说明 uri 与 mimeType |
| `resource_link` | 占位文本说明名称与 uri |
| `audio` | 占位文本说明 mimeType |
| 未知类型 | 占位文本说明类型名 |

`structuredContent` 为 dict 时原样放入 data；非 dict 时序列化为 JSON 文本拼入 body，不进 data，避免触发输出契约校验失败。headline 写 `server__tool` 与成败。结果 `isError` 为真时 handler 返回 `{"error": body 文本}`，走执行器既有的错误通道；协议层错误（JSON-RPC error、连接关闭、HTTP 非 2xx）抛异常，由执行器转 handler_error。

### §4.7 调用与取消

handler 的执行顺序：确认（§4.8）→ 启动子线程 → 在 `timeout_s` 内等待子线程结果 → 返回最终结果或错误。per-server 锁只在子线程内获取，handler 不取锁；锁等待与 `tools/call` 共享 `timeout_s` 预算。确认等待与调用总时长都在 §4.3 的方法超时预算内，执行器不会先于 handler 返回超时。

1. 确认通过后启动子线程，子线程获取 per-server 锁后发起 `call_tool`。子线程以启动时刻为起点计算剩余预算；锁在预算内未获取到时按失败处理，返回排队超时错误；`tools/call` 超过预算时返回调用超时错误。
2. 子线程完成：handler 按 §4.6 映射后直接返回最终 `output`，结构化输出与图片完整保留；协议或调用异常抛出，由执行器转 `handler_error`。
3. handler 每 50ms 检查一次后台完成与 `TOOL_CTX.cancelled()`：用户取消时返回 `{"error": "...", "code": "cancelled"}`，执行器转成 `cancelled` 错误结果，工具循环在工具批返回后抛出 `CancelledError`；handler 的等待超过 `timeout_s` 时返回 `code="timeout"` 的错误结果。
4. handler 离开等待时作废本次调用的 `ApprovalGuard`，已排队但未发送的调用不再发送；已发出的调用由回执线程继续等待，结束后通过 `complete_async` 写入最终 `tool_result` 事件供后续核对。
5. 执行器以 `method_timeout(cfg)` 作为 worker join 与整体预算，并把 `cancel_check` 传入工具执行线程，供 handler 与工具内等待使用；执行器提前退出时调用 `abandon_async` 作废该调用的异步槽。

异步工具：`ToolContext` 保留 `begin_async`、`wait_async`、`abandon_async`、`complete_async` 实时回执通道，供显式返回占位结果并稍后完成的工具使用。`ToolExecutor` 在 handler 返回占位且该调用已 `begin_async` 时，在方法超时和 `cancel_check` 约束下等待最终回执，用最终 `output` 替换占位后交给工具批渲染；接收事件后再次校验截止时间与取消状态，回执 `ok=False` 时保持失败结果。等待超时或取消时等待槽移除并登记有界过期墓碑，迟到回执丢弃且不写事件，保证一个 `tool_call` 至多一条 `tool_result`。执行器在超时、异常或提前返回时作废未等待的异步槽。没有等待者的 `complete_async` 仍把 `final=True` 事件写入事件日志；投影对同一 `call_id` 优先 `final`，其次取 `seq` 最大的一条，兼容历史异步事件。MCP bridge 不注册异步等待，也不返回占位结果。

### §4.8 确认策略

判定顺序：方法名命中 `confirm_required` 时强制确认（destructive 时 level 为 danger，其余 warn）；否则 server 配置 `confirm` 为 `always` 或 `never` 时直接按配置；为 `annotations` 时按下表，destructive 优先于 readOnly，冲突时按 danger 处理：

| annotations | 判定 | 卡片 level |
|---|---|---|
| `destructiveHint` 为真 | 确认 | `danger` |
| `readOnlyHint` 为真 | 免确认 | 不弹卡 |
| 其余，含 annotations 缺失 | 确认 | `warn` |

确认请求用基类 `pet.confirm.ConfirmRequest` 填充：title 写明 server 与工具名，body 为参数的 JSON 文本（超长截断），body_mono 为真，meta 写 server 名与传输类型，hint 按判定来源说明，enter_allow 为假，timeout_s 与 queue_grace_s 与终端确认取同值。用户拒绝或确认超时时 handler 返回 `{"error": "用户拒绝了这次调用"}`，不启动子线程，不发起 MCP 调用。

annotations 是 server 自报的提示，不构成安全保证。`confirm: never` 只应配置给用户完全信任的 server，config.example.json 中不出现该值。

### §4.9 并发与生命周期

- 每 server 一把锁，只在子线程内获取，覆盖单次调用全过程。同 server 的新调用在各自子线程内排队，锁等待与调用共享 `timeout_s` 预算（见 §4.7）；确认在启动子线程之前完成，排队不占用确认卡。锁的获取顺序不保证与调用发起顺序一致。
- stdio server 子进程随注册拉起。调用取锁后检查进程存活，已退出时按原配置重启并重新 initialize，重启失败返回错误。调用在途时进程崩溃，该调用以连接关闭异常失败返回，下一次调用触发重启。入站审批回执只写回读取原请求的子进程，连接更换后丢弃。
- Windows 命令解析：`shutil.which` 解析 command，解析结果为 `.bat/.cmd` 时经 `cmd /c` 执行，子进程带 `CREATE_NO_WINDOW`。解析失败按连接失败处理，状态记入锚点工具。非 Windows 平台直接执行 command。
- HTTP server 无进程管理，连接失败按调用错误返回，不做重试，session 过期的重连见 §4.3。入站审批回执沿用原请求的会话头与会话编号；session 重建后旧回执不发送并记录未送达。
- 退出清理用 `atexit.register` 注册，terminate 全部 stdio 子进程，与 browser、timer 工具的既有做法一致。

## §5 与既有设计的边界

- 工具系统：MCP 作为插件目录接入，加载器不改。锚点工具 `mcp` 满足加载器对 `TOOL_NAME` 的要求，分组覆盖只作用于锚点，其余工具经 `register(group="mcp")` 入组；锚点注册为 meta=True，不进右键菜单工具列表与提示词工具清单，各 server 仍是可开关的普通工具。工具执行器提供 `cancel_check` 透传与通用异步回执等待，工具批与工具循环透传取消检查。
- 异步回执：`ToolContext` 的实时回执通道供显式声明异步的工具使用；`complete_async` 有等待者时只交付输出，否则写 `final` 事件；投影保持 `final` 优先，兼容历史数据。MCP bridge 走同步等待路径。
- 确认通道：复用通用确认卡与队列，MCP 是继终端之后的第二个生产方。MCP 的一般工具确认与 server 发起的 elicitation 授权共用队列，终端与 MCP 的请求按到达顺序排队。
- 终端工具：两者能力重叠时由模型选择。MCP server 能执行的命令不受终端策略约束，确认卡是唯一闸门，这一点在 config.example.json 的注释中写明。
- 打包分发：插件零新依赖，PyInstaller 打包后行为不变；stdio server 依赖用户机器上的外部命令，与源码安装一致。

## §6 改动清单

| 文件 | 改动 |
|---|---|
| `pet/tools/mcp/__init__.py` | 新增，TOOL_NAME、TOOL_GROUP、register 入口 |
| `pet/tools/mcp/config.py` | 新增，配置读取与校验；解析 `keywords`、`guide` |
| `pet/tools/mcp/client.py` | 新增，JSON-RPC 核心、两种传输、form elicitation 入站请求、Windows 命令解析 |
| `pet/tools/mcp/schema.py` | 新增，名字归一化、参数与结果翻译 |
| `pet/tools/mcp/bridge.py` | 新增，注册桥接、handler、elicitation 审批转确认卡、per-server 锁；工具描述追加 `keywords` 与 `guide` |
| `pet/tools/mcp/config.example.json` | 新增，示例配置，servers 为空对象 |
| `pet/tools/context.py` | 实时异步回执通道、取消检查；`complete_async` 有等待者时交付最终输出 |
| `pet/tools/executor.py` | 透传取消检查；等待待回执调用的最终结果 |
| `pet/brain/tool_batch.py` | 透传取消检查 |
| `pet/brain/tool_loop.py` | 工具批后检查取消并抛出 `CancelledError` |
| `pet/brain/behavior.py` | `_BehaviorToolSession.cancelled()` 实现 |
| `pet/brain/projection.py` | 同 call_id 胜出规则优先 final |
| `tests/test_mcp_config.py` | 新增，配置校验 |
| `tests/test_mcp_schema.py` | 新增，名字归一化、参数翻译与结果映射 |
| `tests/test_mcp_client.py` | 新增，假 stdio server 与 HTTP 帧处理 |
| `tests/test_mcp_bridge.py` | 新增，注册、确认判定、长调用等待、排队超时、per-server 锁 |
| `tests/test_projection.py` | 补 final 优先于占位的用例，文件不存在时新建 |
| `docs/reference/modules.md`、`docs/reference/tools.md` | gen_docs 重新生成 |
| `docs/README.md` | 索引补本设计文档 |

不改动：`pet/tools/__init__.py`、`pet/ui/`。

同分支附带改动（与 MCP 接入无关，按需求并入本分支）：元工具拆分 - tool_search/food/game/recall/terminal 从 `pet/tools/registry.py` 拆入 `pet/tools/meta/`，registry 只留注册表核心；`add_method` 增加 `dynamic_args` 契约承载 game 的动态参数 schema；`pet/tools/output.py` 新增 `HEADLINE_SCHEMA` 共享片段；`scripts/gen_docs.py` 元工具改解析 `meta/*.py`；架构契约 ARCH003 对 meta 包豁免，`docs/architecture.md` 同步。

## §7 测试计划

只测核心逻辑，假 server 用测试内起的 Python 子进程脚本与 httpx MockTransport，不连真实外部 server。

| 范围 | 用例 |
|---|---|
| 配置校验 | command/url 二选一、server 名含 `__`、与插件目录同名、与内置元工具同名、`${VAR}` 展开、文件缺失与 JSON 损坏 |
| 名字归一化 | 点号等非法字符替换、归一化后重名跳过、调用名总长超 64 跳过 |
| 参数翻译 | 基本类型、联合 null、enum/default/required 搬运、嵌套 object 降级、本地 $ref |
| 结果映射 | text 拼接、image 进 images、structuredContent 为 dict 进 data、非 dict 进 body、isError 转错误通道、未知 content 占位 |
| stdio 传输 | initialize 握手、tools/list 分页、call 往返、入站 ping 回响应、入站 elicitation 回响应、入站未知请求回 method not found、进程退出时等待方收到异常 |
| HTTP 传输 | JSON 响应、SSE 响应、SSE 入站 elicitation 回复、Accept 头、session id 保存与回带、404 后幂等请求重发且 tools/call 不重发、非 2xx 抛错 |
| 注册桥接 | 假 server 工具注册为 `server__tool`、连接失败状态保留在 list_servers、并行连接总时长不累加 |
| 确认判定 | destructive 优先于 readOnly、readOnly 免确认、annotations 缺失弹 warn、配置 always/never 覆盖、拒绝不发起调用、elicitation 只回传重启前允许或拒绝，非审批表单回 cancel |
| 确认判定 | destructive 优先于 readOnly、readOnly 免确认、annotations 缺失弹 warn、配置 always/never 覆盖、拒绝不发起调用、elicitation 只回传会话允许标签或拒绝，首项为始终允许等非会话标签或非审批表单回 cancel |
| 方法超时 | add_method 的 timeout 等于 2 倍倒计时加排队宽限加 timeout_s 加 5 秒余量 |
| 长调用 | 长调用在 timeout_s 内等待最终结果；锁等待超时返回错误 |
| 投影兼容 | 同 call_id 存在 final 与占位结果时投影取 final |
| 并发 | 同 server 两次调用串行、锁等待超过 timeout_s 返回错误、调用在途时重启不并发、跨 server 调用并行 |

## §8 风险

- annotations 由 server 自报，恶意或写错的 server 可把写操作标成 readOnly 绕过确认。缓解：destructive 优先判定，annotations 缺失默认确认，`confirm: always` 可逐 server 收紧；文档与示例配置写明只接入可信 server。
- stdio server 是用户配置的任意命令，启动即执行，权限与桌宠相同。缓解：示例配置 servers 为空，不预置任何 server；配置文件的存在本身即用户授权。
- HTTP server 返回的 SSE 流可能长时间不结束。缓解：httpx 读超时取 `timeout_s`，单次调用总时长以此为上限。
- 工具数量失控：单个 server 可暴露上百工具，激活 mcp 分组后全部进入模型上下文。缓解：v1 不做截断，list_servers 报告工具数；截断策略等真实使用数据再定。
- 协议版本演进：手写实现需跟随 MCP 规范变更，server 返回未接受的版本会被断开。缓解：版本协商接受已知集合，新版本发布时只改 client.py 的版本表与帧处理。
