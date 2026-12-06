<!-- 由 scripts/gen_docs.py 生成，请勿手工编辑 -->

# 内置工具参考

工具分组与方法的机械展开；怎么写一个新工具见 [工具开发指南](../tool-development.md)，测试与提交规范见 [CONTRIBUTING.md](../../CONTRIBUTING.md)。
工具调用名是 `工具名__方法名`（双下划线），参数里的 `aside` 由注册表统一追加。

## 分组

| 分组 | 工具 |
|---|---|
| `creative` | `pixel_art` |
| `default` | `tool_search`、`food`、`game`、`terminal` |
| `default/playtogether` | `recall` |
| `file` | `file_ops` |
| `info` | `bilibili`、`system_monitor`、`weather` |
| `knowledge` | `knowledge` |
| `playtogether` | `memorize`、`plan` |
| `productivity` | `timer`、`todo` |
| `web` | `browser`、`web_search` |

## 独立工具（`pet/tools/<目录>/`）

### `bilibili`

- 目录：`pet/tools/bilibili/`
- 分组：`info`
- 说明：B 站：按关键词、BV号刷视频、读字幕，点赞、投币、评论、私信；拿到 BV 号时用 browse 的 bvid 参数，不要附带关键词

| 方法 | 参数 | 说明 |
|---|---|---|
| `browse` | `bvid`（str, 默认 ""） 视频 BV 号；给了就只取该视频，与 keyword 二选一<br>`keyword`（str, 默认 ""） 关键词或 BV 号；多个关键词用逗号分隔，最多 3 个。只传 BV 时直接取该视频，不要附带关键词；留空时从关注列表随机选一个 | 刷一轮 B 站：按关键词搜最近几天的视频，随机取几部连同字幕交给你。拿到 BV 号时传 bvid，直接取该视频，不用附带关键词。靠字幕（若有）、标题、简介与封面判断。只读，不自动点赞、投币或评论；要不要互动由随后调用 like / coin / comment 决定。传关键词前可先用 status 查看关注列表。 |
| `status` | 无参数 | 查看 B 站账号状态：昵称、UID、等级、硬币、关注关键词，以及今日各项操作次数与开关。 |
| `like` | `bvid`（str, 必需） 视频 BV 号 | 给最近一轮刷到的某个视频点赞。目标必须在最近一轮的候选里。 |
| `coin` | `bvid`（str, 必需） 视频 BV 号 | 给最近一轮刷到的某个视频投一枚硬币。受每日额度与硬币余额下限约束。 |
| `comment` | `bvid`（str, 必需） 视频 BV 号<br>`text`（str, 必需） 评论正文 | 在最近一轮刷到的某个视频下留一条评论。该视频有未回复的 @ 时，评论会挂在那条 @ 评论下。内容会经过长度、链接、隐私与重复检查，被拦下时不发送。发出约一分钟后自动核对是否公开可见。 |
| `dm` | `text`（str, 必需） 私信正文 | 给主人在 B 站发一条私信。收件人取配置里的 dm_uid，未配置时不发送。 |
| `verify` | `limit`（int, 默认 10） 最多检查几条 | 按未登录视角复核待确认的评论是否公开可见。未核到的保持待确认，不会重发。 |

**`browse` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 关键词与刷到的部数 |
| `body` | string | 否 | body | 每部：标题、网址、字幕全文 |
| `images` | array | 否 | images | 图片列表 |
| `data` | object | 否 | data | 略过与统计 |
| `hint` | string | 否 | hint | 下一步提示 |

**`status` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 操作结果的一句话 |
| `data` | object | 否 | data | 结构化明细 |
| `hint` | string | 否 | hint | 下一步提示 |

**`like` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 操作结果的一句话 |
| `data` | object | 否 | data | 结构化明细 |
| `hint` | string | 否 | hint | 下一步提示 |

**`coin` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 操作结果的一句话 |
| `data` | object | 否 | data | 结构化明细 |
| `hint` | string | 否 | hint | 下一步提示 |

**`comment` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 操作结果的一句话 |
| `data` | object | 否 | data | 结构化明细 |
| `hint` | string | 否 | hint | 下一步提示 |

**`dm` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 操作结果的一句话 |
| `data` | object | 否 | data | 结构化明细 |
| `hint` | string | 否 | hint | 下一步提示 |

**`verify` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 操作结果的一句话 |
| `data` | object | 否 | data | 结构化明细 |
| `hint` | string | 否 | hint | 下一步提示 |

### `browser`

- 目录：`pet/tools/browser/`
- 分组：`web`
- 说明：无头浏览器（Playwright）：读取网页正文、截图；搜索靠加载搜索引擎页面解析结果，较慢

| 方法 | 参数 | 说明 |
|---|---|---|
| `search` | `query`（str, 必需） 搜索关键词<br>`count`（int, 默认 10） 返回结果数量(1-10) | 打开 DuckDuckGo / Bing / 百度页面解析搜索结果（标题、URL、摘要，最多10条），比直连搜索 API 慢 |
| `read_url` | `url`（str, 必需） 要读取的网页地址（包含 http/https）<br>`max_chars`（int, 默认 10000） 最大提取字符数<br>`wait_seconds`（float, 默认 3.0） 页面加载等待时间(秒)<br>`page`（int, 默认 1） 分页页码，从1开始<br>`page_size`（int, 默认 3000） 每页字符数 | 用无头浏览器打开URL并提取页面正文文本，支持分页（默认每页3000字），返回当前页内容及总页数 |
| `screenshot_url` | `url`（str, 必需） 要截图的网页地址（包含 http/https）<br>`width`（int, 默认 1280） 视口宽度(px)<br>`height`（int, 默认 800） 视口高度(px)<br>`wait_seconds`（float, 默认 3.0） 页面加载等待时间(秒)<br>`full_page`（bool, 默认 False） 是否截取整页（默认仅可视区域） | 用无头浏览器打开URL并截图，可以'看到'网页外观 |
| `close` | 无参数 | 关闭浏览器，释放内存（所有网页操作完成后调用） |

**`search` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 搜索词与命中条数 |
| `body` | string | 否 | body | 每条结果三行：标题、网址、摘要 |

**`read_url` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 网页标题与分页概况 |
| `body` | string | 否 | body | 当前页正文 |
| `pagination` | object | 否 | pagination | 分页信息 |

**`screenshot_url` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 截图对象与尺寸 |
| `images` | array | 否 | images | 图片列表 |

**`close` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 关闭结果 |

### `file_ops`

- 目录：`pet/tools/file_ops/`
- 分组：`file`
- 说明：文件操作（读写、列目录、查看图片，限桌面/文档）

| 方法 | 参数 | 说明 |
|---|---|---|
| `list_dir` | `path`（str, 默认 "~/Desktop"） 目录路径，默认桌面<br>`page`（int, 默认 1） 页码，从1开始 | 列出指定目录内容（限桌面/文档，分页每页50项） |
| `read_file` | `path`（str, 必需） 文件路径<br>`max_chars`（int, 默认 1000） 本次读取最大字符数<br>`offset`（int, 默认 0） 读取起始位置（字符偏移），从0开始，上限5000 | 读取文件（文本文件、图片，路径限桌面/文档）。文本分页读取：每次最多1000字符，用 offset 继续，offset 上限5000；图片不分页，直接返回图像，可查看。 |
| `write_note` | `filename`（str, 必需） 文件名（含扩展名）<br>`content`（str, 必需） 写入内容 | 在桌面创建一个文本笔记 |
| `write_file` | `path`（str, 必需） 文件路径<br>`content`（str, 必需） 写入内容<br>`mode`（str, 默认 "w", 可选：w/a） 写入模式: w=覆盖, a=追加 | 写入/覆盖/追加文件内容（限桌面/文档。追加时 mode='a'，覆盖 mode='w'） |

**`list_dir` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 文件名列表，每行一项 |
| `pagination` | object | 否 | pagination | 分页信息 |

**`read_file` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 文本内容 |
| `images` | array | 否 | images | 图片列表 |
| `hint` | string | 否 | hint | 如何继续读取，如用 offset 翻页 |

**`write_note` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |

**`write_file` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |

### `knowledge`

- 目录：`pet/tools/knowledge/`
- 分组：`knowledge`
- 说明：RAG 知识库。可语义检索用户手动录入的知识和文档，只读。

| 方法 | 参数 | 说明 |
|---|---|---|
| `search` | `query`（str, 必需） 搜索查询文本<br>`limit`（int, 默认 3） 返回结果数量(1~10) | 语义检索知识库，返回与查询最相关的知识片段。当用户询问你之前学过的知识、你录入的笔记、或你需要参考已存储的文档来回答问题时调用此工具。 |
| `list` | `page`（int, 默认 1） 页码(从1开始) | 分页列出知识库中的条目。 |

**`search` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 查询词与命中条数 |
| `body` | string | 否 | body | 命中的知识片段 |

**`list` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 知识库总量与分页概况 |
| `body` | string | 否 | body | 每条一行：编号与标题 |
| `pagination` | object | 否 | pagination | 分页信息 |

### `pixel_art`

- 目录：`pet/tools/pixel_art/`
- 分组：`creative`
- 说明：像素画/点阵画：新建、打开、列举、改名、删除画布；用像素矩阵或图元算子绘制，可后处理、预览、导出 PNG/SVG/JSON。画布按 id 存库，重启后仍可继续编辑。已有画布用 list 查看、open 按 id 继续；名字只作标识、允许重名。16 档整图给 rows，32/64 档用 paint 的 ops。

| 方法 | 参数 | 说明 |
|---|---|---|
| `create` | `name`（str, 必需） 画布名，1-24 字符，可用中文；允许重名，标识以 id 为准<br>`size`（str, 必需, 可选：16/32/64） 正方形边长，三档之一<br>`preset`（str, 默认 "pico8", 可选：pico8/gameboy/nes/db32） 预设色板：pico8 16 色、gameboy 4 色、nes 16 色、db32 32 色；与 palette 互斥<br>`palette`（list） 自定义色板，#RRGGBB 数组，最多 32 色<br>`background`（str） 底色：色索引字符 0-9a-v 或 #RRGGBB；透明请省略该参数，`.` 只是矩阵里的透明符，不是合法底色 | 新建画布：命名、定尺寸与色板，立即落库并显示窗口 |
| `open` | `canvas_id`（str, 必需） 画布 id，用 list 查 | 按 id 把库内已有画布载入内存并设为当前，窗口切换显示 |
| `list` | `page`（int, 默认 1） 页码，从 1 起<br>`page_size`（int, 默认 20） 每页条数，1-50 | 分页列举已有画布：id、名字、尺寸、revision、更新时间 |
| `rename` | `canvas_id`（str） 画布 id；省略时作用于当前画布<br>`name`（str, 必需） 新名字，1-24 字符 | 修改画布名 |
| `delete` | `canvas_id`（str） 画布 id；省略时作用于当前画布 | 删除画布，同时清除内存缓存 |
| `set` | `canvas_id`（str） 画布 id；省略时作用于当前画布<br>`revision`（int） 乐观锁；省略则不校验<br>`rows`（list） 每行一个字符串，长度必须等于区域宽<br>`rle`（str） 整图游程，格式 <数量>:<字符>，如 12:.4:a<br>`region`（list） [x, y, w, h]，四整数，必须在画布内<br>`mirror_x`（bool, 默认 False） 以画布中线镜像落笔 | 提交像素矩阵：16 档可整图给 rows；32/64 档必须带 region（面积不超过 1024）。字符 0-9a-v 为色索引（最多 32 色），. 透明，? 保留原值；也可用 rle 整图覆盖 |
| `paint` | `canvas_id`（str） 画布 id；省略时作用于当前画布<br>`revision`（int） 乐观锁；省略则不校验<br>`ops`（list, 必需） 算子数组，最多 200 条；每项是对象，按 op 取字段<br>`mirror_x`（bool, 默认 False） 每个 op 再按中线镜像执行一次 | 批量落笔：ops 是对象数组，字段按 op 取。图元 point(x,y,c)、line(x1,y1,x2,y2,c)、rect/ellipse(x,y,w,h,c,fill)、polygon/path(points=[[x,y],…],c)、erase(x,y,w,h)、clear。过程式 gradient(region,from,to,dither,mask)、noise(region,c,ratio,seed)、pattern(region,tile,c)、mask(region,shape,c)、scatter(region,c,count,seed)。ellipse 用 x/y/w/h，没有 cx/cy/rx/ry；c 为色索引字符 0-9a-v 或 #RRGGBB，region 为 [x,y,w,h]。示例 [{"op":"rect","x":8,"y":4,"w":16,"h":12,"c":4},{"op":"line","x1":0,"y1":0,"x2":31,"y2":31,"c":1}] |
| `postprocess` | `canvas_id`（str） 画布 id；省略时作用于当前画布<br>`revision`（int） 乐观锁；省略则不校验<br>`op`（str, 必需） outline 描边、dither 抖动、mirror_x/y、rotate90、shade、cleanup、invert<br>`region`（list） [x, y, w, h]；省略为整图<br>`params`（dict） 参数：c、steps 等，随 op 而定 | 整图或区域级变换 |
| `preview` | `canvas_id`（str） 画布 id；省略时作用于当前画布<br>`mode`（str, 默认 "text", 可选：text/image/both） text 文本矩阵、image 图片、both 两者<br>`region`（list） [x, y, w, h]；省略为整图<br>`scale`（int） 图片放大倍数，上限 32 | 自检预览：默认返回 16 列字符矩阵，有视觉能力时可附最近邻放大的图片 |
| `export` | `canvas_id`（str） 画布 id；省略时作用于当前画布<br>`format`（str, 必需, 可选：png/svg/json/rle） 导出格式<br>`path`（str） 文件名或绝对路径；只允许桌面与文档目录<br>`scale`（int） 整数放大倍数，默认 256/size<br>`transparent`（bool, 默认 True） 保留透明背景<br>`grid_overlay`（bool, 默认 False） 叠加 1px 网格 | 导出 PNG/SVG/JSON/RLE，默认落桌面 |
| `palette` | `canvas_id`（str） 画布 id；省略时作用于当前画布<br>`revision`（int） 乐观锁；省略则不校验<br>`action`（str, 默认 "get", 可选：get/set/quantize） get 查询、set 换色值、quantize 重映射<br>`colors`（list） 新色板，#RRGGBB 数组，最多 32 色 | 查看或替换色板；quantize 按最近色重映射已有像素 |

**`create` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 新建画布的名字、尺寸与色数 |
| `data` | object | 否 | data | canvas_id、name、revision、palette_size |

**`open` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 结构化明细：canvas_id、revision、bbox、变化格数等 |

**`list` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 画布总数与页码 |
| `body` | string | 否 | body | 每行一张：id、名字、尺寸、revision、更新时间 |
| `pagination` | object | 否 | pagination | 分页信息 |

**`rename` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 结构化明细：canvas_id、revision、bbox、变化格数等 |

**`delete` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 结构化明细：canvas_id、revision、bbox、变化格数等 |

**`set` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 结构化明细：canvas_id、revision、bbox、变化格数等 |

**`paint` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 结构化明细：canvas_id、revision、bbox、变化格数等 |

**`postprocess` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 结构化明细：canvas_id、revision、bbox、变化格数等 |

**`preview` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 画布名、尺寸、revision 与填充度 |
| `body` | string | 否 | body | 16 列字符矩阵，行首两位行号；0-9a-v 为色索引，. 为透明 |
| `images` | array | 否 | images | 图片列表 |
| `hint` | string | 否 | hint | 下一步提示 |

**`export` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 格式、尺寸与落点 |
| `data` | object | 否 | data | path、width、height、bytes |

**`palette` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 色板状态或重映射结果 |
| `body` | string | 否 | body | get 时逐条列出 索引:十六进制值 |
| `data` | object | 否 | data | palette_size 与 remapped_cells |

### `system_monitor`

- 目录：`pet/tools/system_monitor/`
- 分组：`info`
- 说明：系统资源监控（CPU、内存、磁盘、电池、进程）

| 方法 | 参数 | 说明 |
|---|---|---|
| `get_overview` | 无参数 | 获取系统整体概况（CPU、内存、磁盘、电池、运行时长） |
| `get_top_processes` | `count`（int, 默认 5） 返回进程数量（1-20） | 获取占用CPU最高的前N个进程 |
| `get_memory_detail` | 无参数 | 获取详细内存信息（物理内存+交换分区） |
| `get_network` | 无参数 | 获取网络流量统计（累计发送/接收字节数） |

**`get_overview` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 原始数值 |

**`get_top_processes` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 进程条数 |
| `body` | string | 否 | body | 每个进程一行 |

**`get_memory_detail` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 原始数值 |

**`get_network` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论 |
| `data` | object | 否 | data | 原始数值 |

### `timer`

- 目录：`pet/tools/timer/`
- 分组：`productivity`
- 说明：倒计时定时器，设定后宠物会在指定时间后主动提醒。

| 方法 | 参数 | 说明 |
|---|---|---|
| `set` | `duration`（int, 必需） 倒计时秒数(1~86400)<br>`label`（str, 默认 "时间到"） 提醒内容标题 | 设置一个倒计时定时器。当用户说「提醒我X分钟后Y」「X分钟后喊我」时调用。 |
| `list` | 无参数 | 查看当前所有活跃的定时器。 |
| `cancel` | `timer_id`（str, 必需） 定时器ID | 取消指定定时器。 |
| `cancel_all` | 无参数 | 取消所有活跃的定时器。 |

**`set` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 确认设定的一句话 |
| `data` | object | 否 | data | 定时器 id 与秒数 |

**`list` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 活跃定时器数量 |
| `body` | string | 否 | body | 每个定时器一行 |

**`cancel` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 取消结果 |
| `data` | object | 否 | data | 定时器 id |

**`cancel_all` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 取消数量 |

### `todo`

- 目录：`pet/tools/todo/`
- 分组：`productivity`
- 说明：待办事项管理。支持添加、查看、完成、删除任务。

| 方法 | 参数 | 说明 |
|---|---|---|
| `add` | `title`（str, 必需） 任务标题 | 添加新待办事项 |
| `list` | `status`（str, 默认 "pending", 可选：pending/done/all） 状态: pending/done/all | 查询任务列表 |
| `toggle` | `todo_id`（int, 必需） 任务ID | 切换任务完成状态（已完成↔恢复待办） |
| `delete` | `todo_id`（int, 必需） 任务ID | 删除指定任务 |
| `update` | `todo_id`（int, 必需） 任务ID<br>`title`（str, 必需） 新标题 | 修改已有任务的标题 |

**`add` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 确认添加的一句话 |
| `data` | object | 否 | data | 任务 id 与标题 |

**`list` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 待办条数 |
| `body` | string | 否 | body | 每条一行，含状态标记 |

**`toggle` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 状态变化与任务名 |
| `data` | object | 否 | data | 任务 id、标题与新状态 |

**`delete` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 删除结果 |

**`update` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 更新结果 |
| `data` | object | 否 | data | 任务 id |

### `weather`

- 目录：`pet/tools/weather/`
- 分组：`info`
- 说明：天气查询（当前天气、未来预报）

| 方法 | 参数 | 说明 |
|---|---|---|
| `get_current` | `city`（str, 默认 "Beijing"） 城市名（中英文均可，如 Beijing/北京/Tokyo/東京） | 查询指定城市当前天气（含未来3日简要预报） |
| `get_forecast` | `city`（str, 默认 "Beijing"） 城市名（中英文均可）<br>`days`（int, 默认 3） 预报天数（1-7） | 查询指定城市未来N日天气预报 |

**`get_current` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 城市、天气与气温 |
| `body` | string | 否 | body | 湿度、风速与未来简报 |
| `data` | object | 否 | data | 原始数值 |

**`get_forecast` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 城市与预报天数 |
| `body` | string | 否 | body | 每日一行 |

### `web_search`

- 目录：`pet/tools/web_search/`
- 分组：`web`
- 说明：网络搜索与网页抓取：搜索直接请求搜索服务返回标题与摘要，抓取网页正文转为纯文本

| 方法 | 参数 | 说明 |
|---|---|---|
| `search` | `query`（str, 必需） 搜索关键词<br>`count`（int, 默认 5） 返回结果数量（1-10）<br>`language`（str, 默认 "zh-CN", 可选：zh-CN/en-US/ja-JP） 语言/区域代码（zh-CN / en-US / ja-JP 等）<br>`page`（int, 默认 1） 页码，从1开始（结果不够时翻页获取更多） | 搜索网络获取最新信息（返回标题和摘要），直接请求搜索 API，速度快 |
| `fetch` | `url`（str, 必需） 要抓取的网页地址（含 http:// 或 https://）<br>`max_chars`（int, 默认 10000） 正文最大字符数 | 抓取指定 URL 的网页正文并转为纯文本，不支持 JS 渲染页面 |

**`search` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 搜索词与结果条数 |
| `body` | string | 否 | body | 每条三行：标题、摘要、网址 |
| `pagination` | object | 否 | pagination | 分页信息 |

**`fetch` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 网页标题与字符数 |
| `body` | string | 否 | body | 正文纯文本 |

## 元工具（注册在 `pet/tools/registry.py`）

元工具由系统内置，不可禁用，也不出现在工具管理列表中。

### `tool_search`

- 分组：`default`
- 说明：工具发现：浏览和搜索可用的工具

| 方法 | 参数 | 说明 |
|---|---|---|
| `list_groups` | 无参数 | 【优先使用】列出所有可用的工具分组，含每组下的工具名称和功能描述。先调用此方法了解全局有哪些工具可用，再决定用哪个。仅需1次调用，无需参数，始终返回完整列表。 |
| `search` | `keyword`（str） 一个或多个关键词，用空格分隔，如 '文件'、'天气 提醒' | 按关键词搜索工具，匹配工具名、方法名、描述与分组名。多个关键词用空格分开，返回命中全部关键词的工具；都不满足时退回命中任一关键词的工具。搜索返回的分组会在后续请求中自动变为可用。命中后必须直接调用返回的函数，不要为同一件事重复搜索。单次最多返回 5 个工具；无匹配时返回全部分组清单，请换个词再搜。提示：要浏览全部工具用 list_groups。 |

**`list_groups` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 按分组列出的工具清单 |

**`search` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 命中的工具与方法清单 |
| `hint` | string | 否 | hint | 下一步该直接调用哪个函数 |
| `groups` | array | 否 | suppress | 命中的工具分组，供行为层激活 |

### `food`

- 分组：`default`
- 说明：觅食：在桌面上生成食物，或查询食物状态与距离

| 方法 | 参数 | 说明 |
|---|---|---|
| `spawn` | `food_type`（str, 可选：蛋糕/饭团/苹果/拉面/鸡腿/甜甜圈/披萨/草莓/饺子/寿司） 想要的食物类型；不填则随机 | 在肚子饿了的时候调用，在桌面随机位置生成食物，返回需要移动的水平距离 dx、方向 direction 和建议跳高 bounce_height；用 walk/drive 接近、bounce 原地跳起来吃，走到附近自动开吃；已有食物时不重复生成。 |
| `status` | 无参数 | 查询当前食物状态：实时偏移 dx/dy/bounce_height、是否到达、剩余过期时间；无食物则确认是否需要生成。 |

**`spawn` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `data` | object | 否 | data | 食物位置与相对宠物的偏移 |

**`status` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `data` | object | 否 | data | 食物位置与相对宠物的偏移 |

### `game`

- 分组：`default`
- 说明：游戏：玩回合制小游戏，如猜数字

| 方法 | 参数 | 说明 |
|---|---|---|
| `list` | 无参数 | 列出当前可玩的游戏及规则。想玩游戏时先调用此方法了解可选游戏。 |
| `init` | `game_name`（str, 必需） 要初始化/重新初始化的游戏名 | 开始（或重新开始）一局游戏：传 game_name 创建新对局。所有游戏必须先调用 game__init 开启，再通过 game__play 推进；游戏结束（ended=True）或返回『未开始/已结束』后，需要再次调用 game__init 才能开新局。 |
| `play` | 无参数 | 玩一回合游戏：需先调用 game__init 开启对局，再传 game_name 和该游戏需要的动作参数（参数因游戏而异，见 game_name 枚举及参数说明），返回本回合结果。游戏未结束（ended=False）前必须继续调用 game__play 推进游戏，不要提前输出最终答复；结束（ended=True）时会自动结算，也可以主动调 game__stop 结束不想玩的游戏。你可以在一次输出里连续调用多次 game__play，根据每次返回结果继续，直到某次返回 ended=True。 |
| `stop` | `game_name`（str, 必需） 要结束的游戏名 | 主动结束某个进行中的游戏。游戏自然结束后无需调用。 |

**`list` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `hint` | string | 否 | hint | 下一步该传什么参数 |
| `ended` | boolean | 否 | data | 本局是否结束 |
| `won` | - | 否 | data | 胜负：true 获胜，false 失败，null 平局或未分胜负 |
| `data` | object | 否 | data | 对局状态与游戏专属字段 |

**`init` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `hint` | string | 否 | hint | 下一步该传什么参数 |
| `ended` | boolean | 否 | data | 本局是否结束 |
| `won` | - | 否 | data | 胜负：true 获胜，false 失败，null 平局或未分胜负 |
| `data` | object | 否 | data | 对局状态与游戏专属字段 |

**`play` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `hint` | string | 否 | hint | 下一步该传什么参数 |
| `ended` | boolean | 否 | data | 本局是否结束 |
| `won` | - | 否 | data | 胜负：true 获胜，false 失败，null 平局或未分胜负 |
| `data` | object | 否 | data | 对局状态与游戏专属字段 |

**`stop` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `hint` | string | 否 | hint | 下一步该传什么参数 |
| `ended` | boolean | 否 | data | 本局是否结束 |
| `won` | - | 否 | data | 胜负：true 获胜，false 失败，null 平局或未分胜负 |
| `data` | object | 否 | data | 对局状态与游戏专属字段 |

### `recall`

- 分组：`default/playtogether`
- 说明：回忆：主动检索你关于用户的长期记忆。系统每轮自动注入的记忆条数有限；当你感觉记忆不完整、想不起细节，或看到/听到的线索（画面里的人、物、地点、照片、应用，对话中的人名、事件、话题）与用户有关、而注入段中没有时，主动用此工具补齐。

| 方法 | 参数 | 说明 |
|---|---|---|
| `search` | `query`（str, 必需） 回忆的线索：画面或对话中的关键词，如人名、地点、事件、话题、应用名<br>`limit`（int, 默认 5） 返回条数(1~10) | 按语义或关键词回忆与线索相关的记忆。以下情况应主动调用：① 线索似曾相识——画面里的人/物/地点/照片/应用，或窗口标题里的应用名、文档名、项目名——想确认是否与用户有关；② 用户提到过去的人/事/地点，而注入的记忆段中没有；③ 想不起细节，或用户问『你还记得…吗』『我之前说过什么』。结果直接使用即可，同一话题无需重复检索；想起来的记忆本来就在库里，自然说出来就行，不必再写一遍。没检索到就是你没有这段记忆，如实说想不起来，不要顺着话题编。 |
| `browse` | `start_date`（str, 默认 ""） 开始日期(YYYY-MM-DD)，含当天；不填=不限<br>`end_date`（str, 默认 ""） 结束日期(YYYY-MM-DD)，含当天；不填=不限<br>`keyword`（str, 默认 ""） 内容/关键词模糊匹配<br>`page`（int, 默认 1） 页码(从1开始) | 分页翻阅你关于用户的全部记忆，可按创建日期范围/关键词筛选。日期均为 YYYY-MM-DD 且含首尾两天，可只填一端表示不限。想回忆某一天或某段时间发生了什么、或想按时间顺序把记过的东西过一遍时用它；按具体线索（人名/地点/话题）查记忆用 recall__search。没翻阅到就是你没有那段记忆，如实说想不起来，不要编。 |

**`search` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 每条记忆一行 |
| `pagination` | object | 否 | pagination | 分页信息 |

**`browse` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 每条记忆一行 |
| `pagination` | object | 否 | pagination | 分页信息 |

### `memorize`

- 分组：`playtogether`
- 说明：一起玩时保存记忆的工具。

| 方法 | 参数 | 说明 |
|---|---|---|
| `write` | `content`（str, 必需） 记忆内容，一句完整的话，例如「用户怕黑，天黑前先造床」或「河东岸自己搭过一间木屋，箱子里有石头」<br>`category`（str, 默认 "event", 可选：user_fact/user_preference/conversation/event） 类别：user_fact 个人信息、user_preference 偏好、conversation 对话、event 事件与自己记下的地点<br>`keywords`（str, 默认 ""） 检索关键词，逗号分隔，例如「家,猫,城市」<br>`importance`（int, 默认 3） 重要度 1-5，5 为核心身份，3 为中长期，1 为闲聊<br>`level`（str, 默认 "L2", 可选：L1/L2/L3） 衰减层级：L1 事实不衰减、L2 情景慢衰减、L3 临时快衰减 | 写一条长期记忆。用户说过的稳定事实与偏好、你们的约定，以及自己在游戏里需要记下来的事。 |

**`write` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 写进去的那条记忆 |

### `plan`

- 分组：`playtogether`
- 说明：计划：建计划并逐节点推进

| 方法 | 参数 | 说明 |
|---|---|---|
| `create` | `goal`（string） 这份计划要达成什么，一句话<br>`steps`（list, 必需） 按顺序列出每一步要做什么，最多 5 步 | `f'新建计划，覆盖旧计划，返回各步编号。要做多步的事先建计划；最多 {PLAN_MAX_ITEMS} 步，第一步自动置为进行中。计划已全部完成时用它开新计划。'` |
| `update` | `id`（string） 要改的步骤编号，取自 create 或回执里的编号<br>`status`（string） pending 待办 / in_progress 进行中 / completed 已完成<br>`text`（string） 把这一步改成新的说法<br>`add`（string） 在末尾追加一步，写这一步要做什么 | 推进某一步：改状态、改说法，或追加一步。每做完一步就把它标成 completed；同一时刻只有一步能是 in_progress，要推进下一步先完成上一步。 |

**`create` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `plan` | object | 否 | data | 计划头与全部节点：goal、created、nodes[{id,text,status,created,updated}] |

**`update` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `plan` | object | 否 | data | 计划头与全部节点：goal、created、nodes[{id,text,status,created,updated}] |

### `terminal`

- 分组：`default`
- 说明：终端命令执行：运行系统命令并返回退出码与输出

| 方法 | 参数 | 说明 |
|---|---|---|
| `run` | `command`（str, 必需） 要执行的命令；shell 为空时按参数列表拆分<br>`cwd`（str, 默认 ""） 工作目录；留空用默认工作目录根，换目录就传它，不要执行 cd。可传绝对路径或相对默认根的路径，超出根范围返回 cwd_denied<br>`timeout`（int, 默认 30） 命令超时秒数，0 表示取默认值<br>`shell`（str, 默认 ""） 交给系统 shell 执行，留空表示按参数列表拆分 | 执行一条系统命令并返回退出码与输出。每条命令都是独立进程，没有 cd，换目录用 cwd 参数。一次只发一条命令，拿到结果后再决定下一条；按当前档位决定是否需要用户确认（ask 档逐条询问，auto 档命中免确认清单可直接执行），被拒绝或返回 busy 时不要重试。有专用工具可做同一件事时优先用专用工具。不确定本机允许哪些命令时先调用 terminal__list。 |
| `list` | 无参数 | 查询本机终端命令策略：平台、工作目录根、允许命令与安装情况、一律转询问的解释器、危险模式覆盖的类别。不确定某条命令是否允许时先调用它。 |

**`run` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 否 | body | 标准输出与标准错误，已截断 |
| `exit_code` | integer | 否 | data | 退出码，非零表示命令自己报错 |
| `hint` | string | 否 | hint | 下一步该传什么参数 |

**`list` 返回字段**

| 字段 | 类型 | 必填 | 角色 | 说明 |
|---|---|---|---|---|
| `headline` | string | 是 | headline | 一句话结论，进历史记录 |
| `body` | string | 是 | body | 允许命令、解释器与工作目录根，每行一项 |
| `platform` | string | 否 | data | Windows / Linux / macOS |
| `sandbox_root` | string | 否 | data | 模型命令的工作目录根，cwd 只能落在它及其子目录 |
| `allowed` | array | 否 | data | 默认命令与额外命令的「程序 + 参数」，附 installed 标记 |
| `interpreters` | array | 否 | data | 一律转询问的解释器名单 |
| `deny_categories` | array | 否 | data | 危险模式覆盖的类别名 |
| `shell_mode` | boolean | 否 | data | TERMINAL_ALLOW_SHELL 是否开启 |
| `mode` | string | 否 | data | 当前档位 |
