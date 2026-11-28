"""配置系统：`_KEY_META` 是所有配置项的唯一真源，`settings.json` 存用户覆盖（路径见 `pet/settings.py`）。

`category` 用来判断改配置的副作用（connection 重建 LLM 客户端、behavior 刷新调度器），
和设置界面的页签归属不是一回事。参考表由 `scripts/gen_docs.py` 生成为 `docs/reference/config.md`。
"""

import json
import logging
import os
from pet.settings import load_user_settings, save_user_setting, delete_user_settings, settings_path

logger = logging.getLogger(__name__)


PET_BASE_SIZE = 125  # 基准边长(px)
PET_SCALE_STEPS = {"50%": 0.5, "75%": 0.75, "100%": 1.0,
                   "125%": 1.25, "150%": 1.5, "200%": 2.0}


# auto 档默认免确认的只读命令；设置页可改，留空即全部询问
_TERMINAL_DEFAULT_ALLOW = [
    "dir *", "ls *", "where *", "whoami *", "hostname *",
    "git status", "git log", "git rev-parse", "git describe",
]


# key: 包含 type, default, category, needs_restart, hidden, description[, enum, placeholder, minimum, maximum] 键的字典
# type: "str", "int", "float", "bool", "str_list"
# category: "connection", "behavior", "appearance", "personality"
# hidden: False = 在 UI 中显示, True = 高级设置（仅 settings.json）
_KEY_META = {
    "BRAIN":                     {"type": "str",      "default": "local",       "category": "connection", "needs_restart": False, "hidden": False, "description": "LLM 调用模式",                           "enum": ["local", "api", "ollama"]},
    "LLM_PROVIDER":              {"type": "str",      "default": "openai",      "category": "connection", "needs_restart": False, "hidden": False, "description": "首选通道",                               "enum": ["openai", "gemini"]},
    "LLM_PROVIDER_ALT":          {"type": "str",      "default": "openai",      "category": "connection", "needs_restart": False, "hidden": False, "description": "备选通道",                               "enum": ["openai", "gemini"]},
    "LLM_REASONING_EFFORT":      {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "首选推理强度：留空交给模型默认，可选值受端点支持范围限制", "enum": ["", "minimal", "low", "medium", "high", "xhigh", "max"]},
    "LLM_REASONING_EFFORTS":     {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": True,  "description": "首选端点支持的推理档位，逗号分隔；留空按模型预设"},
    "LLM_MODEL":                 {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "首选 LLM 模型名称",                       "placeholder": "mimo-v2.6-flash"},
    "LLM_KEY":                   {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "首选 API Key"},
    "LLM_URL":                   {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "首选 API 地址；gemini 通道留空用官方端点，自建代理可填根地址"},
    "LLM_MODEL_ALT":             {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "备选 LLM 模型名称；填齐该通道要求的字段后才参与调用", "placeholder": "mimo-v2.6-flash"},
    "LLM_REASONING_EFFORT_ALT":  {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "备选推理强度",                             "enum": ["", "minimal", "low", "medium", "high", "xhigh", "max"]},
    "LLM_REASONING_EFFORTS_ALT": {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": True,  "description": "备选端点支持的推理档位，逗号分隔；留空按模型预设"},
    "LLM_KEY_ALT":               {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "备选 API Key；填齐该通道要求的字段后才参与调用"},
    "LLM_URL_ALT":               {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "备选 API 地址；gemini 通道留空用官方端点，自建代理可填根地址"},
    "LLM_ACTIVE_PROFILE":        {"type": "str",      "default": "primary",     "category": "connection", "needs_restart": False, "hidden": False, "description": "当前启用的模型方案",                     "enum": ["primary", "alternative"]},
    "LLM_FALLBACK_ENABLED":      {"type": "bool",     "default": True,          "category": "connection", "needs_restart": False, "hidden": False, "description": "调用报错或超时重试时自动切换到备选模型"},
    "OLLAMA_BASE_URL":           {"type": "str",      "default": "http://localhost:11434/v1", "category": "connection", "needs_restart": False, "hidden": False, "description": "Ollama 服务地址"},
    "OLLAMA_LLM_MODEL":          {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "Ollama 档首选模型名称；留空按默认模型", "placeholder": "llama3.2"},
    "OLLAMA_LLM_MODEL_ALT":      {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "Ollama 档备选模型名称；留空按默认模型", "placeholder": "llama3.2"},
    "OLLAMA_LLM_REASONING_EFFORT":     {"type": "str", "default": "",           "category": "connection", "needs_restart": False, "hidden": False, "description": "Ollama 档首选推理强度",                 "enum": ["", "minimal", "low", "medium", "high", "xhigh", "max"]},
    "OLLAMA_LLM_REASONING_EFFORT_ALT": {"type": "str", "default": "",           "category": "connection", "needs_restart": False, "hidden": False, "description": "Ollama 档备选推理强度",                 "enum": ["", "minimal", "low", "medium", "high", "xhigh", "max"]},
    "OLLAMA_LLM_REASONING_EFFORTS":     {"type": "str", "default": "",          "category": "connection", "needs_restart": False, "hidden": True,  "description": "Ollama 档首选端点支持的档位，逗号分隔；留空按模型预设"},
    "OLLAMA_LLM_REASONING_EFFORTS_ALT": {"type": "str", "default": "",          "category": "connection", "needs_restart": False, "hidden": True,  "description": "Ollama 档备选端点支持的档位，逗号分隔；留空按模型预设"},
    "LLM_TIMEOUT":               {"type": "float",    "default": 20,            "category": "connection", "needs_restart": False, "hidden": True, "description": "LLM 请求超时(秒)"},
    "LLM_STREAM_TIMEOUT":        {"type": "float",    "default": 120,           "category": "connection", "needs_restart": False, "hidden": True, "description": "流式调用总超时(秒)，超过后降级到本地决策"},
    "LLM_CREATE_TIMEOUT":        {"type": "float",    "default": 30,            "category": "connection", "needs_restart": False, "hidden": True, "description": "建流超时(秒)：等待响应头超过该时长即放弃，避免服务端无响应时卡死"},
    "LLM_MAX_RETRIES":           {"type": "int",      "default": 2,             "category": "connection", "needs_restart": False, "hidden": True, "description": "LLM 最大重试次数"},
    "LLM_RETRY_DELAY":           {"type": "float",    "default": 1,             "category": "connection", "needs_restart": False, "hidden": True,  "description": "重试延迟(秒)"},
    "LLM_RETRY_MAX_DELAY":       {"type": "float",    "default": 4,             "category": "connection", "needs_restart": False, "hidden": True,  "description": "最大重试延迟(秒)"},
    "LLM_CACHE_PROMPT":          {"type": "bool",     "default": False,         "category": "connection", "needs_restart": False, "hidden": True,  "description": "启用 Prompt 缓存标记：给 system 段加 cache_control，供识别该键的端点使用"},
    "LLM_THINKING_DISABLED":     {"type": "bool",     "default": False,         "category": "connection", "needs_restart": False, "hidden": False, "description": "关闭思考模式"},
    "LLM_TEMPERATURE":            {"type": "float",    "default": 0.7,           "category": "connection", "needs_restart": False, "hidden": False, "description": "LLM 采样温度"},
    "LLM_TOOL_PARALLEL":          {"type": "bool",     "default": True,          "category": "connection", "needs_restart": False, "hidden": True,  "description": "LLM 工具并行调用"},
    "LLM_TOOLS_ENABLED":          {"type": "bool",     "default": True,          "category": "connection", "needs_restart": False, "hidden": False, "description": "是否可使用工具"},
    "LLM_TOOL_MAX_ROUNDS":        {"type": "int",      "default": 99,            "category": "connection", "needs_restart": False, "hidden": False, "description": "工具调用最大轮次（二十问等长流程游戏需要 ≥22 轮）", "minimum": 10, "maximum": 99},
    "LLM_TOOL_ROLE_MODE":         {"type": "str",      "default": "auto",        "category": "connection", "needs_restart": False, "hidden": True,  "description": "历史工具记录通道：auto 默认 native，端点明确拒绝时逐档降级", "enum": ["auto", "native", "user-note", "system-note", "minimal"]},
    "NATIVE_REPLAY_ARGS":         {"type": "str",      "default": "minimal",     "category": "connection", "needs_restart": False, "hidden": True,  "description": "native 通道回放工具参数的还原方式", "enum": ["minimal", "empty"]},
    "LLM_TOOL_ROLE_OVERRIDE":     {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": True,  "description": "按模型前缀强制指定工具通道，形如 qwen2.5=system-note,glm=user-note"},
    "LLM_ACTION_MIN_DIVISOR":     {"type": "int",      "default": 25,            "category": "connection", "needs_restart": False, "hidden": True,  "description": "动作权重最小除数"},
    "SCHEDULER_FAST_MS":         {"type": "int",      "default": 1000,          "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "fast_tick 间隔(毫秒)"},
    "SCHEDULER_MID_MS":          {"type": "int",      "default": 300000,        "category": "behavior",   "needs_restart": False, "hidden": False, "description": "自主决策间隔(毫秒)"},
    "SCHEDULER_SLOW_MS":         {"type": "int",      "default": 600000,        "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "slow_tick 间隔(毫秒)"},
    "SCHEDULER_AUTO_START_FAST": {"type": "bool",     "default": True,          "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "自动启动 fast_tick"},
    "SCHEDULER_AUTO_START_MID":  {"type": "bool",     "default": True,          "category": "behavior",   "needs_restart": False, "hidden": False, "description": "自动启动 mid_tick(自主决策)"},
    "SCHEDULER_AUTO_START_SLOW": {"type": "bool",     "default": True,          "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "自动启动 slow_tick"},
    "SCHEDULER_IDLE_TIMEOUT_MS": {"type": "int",      "default": 900000,        "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "空闲超时(毫秒)，超过后进入休眠"},
    "EDGE_DOCK_ENABLED":         {"type": "bool",     "default": True,          "category": "behavior",   "needs_restart": False, "hidden": False, "description": "贴边吸附总开关（拖拽松手或甩飞撞边时贴住屏幕左右边缘）"},
    "EDGE_DOCK_SNAP_PX":         {"type": "int",      "default": 24,            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "拖拽松手判定贴边的距离阈值(px)"},
    "ACTION_TIMEOUT_MS":         {"type": "int",      "default": 90000,         "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "单个动作超时(毫秒)"},
    "BRAIN_STUCK_TIMEOUT":       {"type": "int",      "default": 300,           "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "脑线程无进展超时(秒)：autonomous/interacting 状态下持续无输出、无工具进展超过该时长才判定挂死（进行中的游戏对局不计时）"},
    "SANITY_CRITICAL_THRESHOLD": {"type": "int",      "default": 20,            "category": "behavior",   "needs_restart": False, "hidden": False, "description": "理智临界值，低于该值导致异常行为"},
    "UNCONSCIOUS_IDLE_SECONDS":  {"type": "int",      "default": 60,            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "连续待机秒数，超过后自动播放无意识化动作"},
    "FALL_DOWN_SECONDS":         {"type": "float",    "default": 1.5,           "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "下落超过该秒数，落地先播放 fall_down 动作再恢复队列"},
    "MOOD_DECAY_ENABLED":        {"type": "bool",     "default": True,          "category": "behavior",   "needs_restart": False, "hidden": True, "description": "心理数值自然衰减总开关（愉悦/好感随时间回落）"},
    "MOOD_JOY_BASELINE":         {"type": "float",    "default": 50.0,          "category": "behavior",   "needs_restart": False, "hidden": True, "description": "愉悦度回归基线，长期不互动会缓慢回落到此值"},
    "MOOD_JOY_DECAY_PER_TICK":   {"type": "float",    "default": 2.0,           "category": "behavior",   "needs_restart": False, "hidden": True, "description": "愉悦度每 tick 回归速率(点/600秒)"},
    "MOOD_AFFECTION_BASELINE":   {"type": "float",    "default": 50.0,          "category": "behavior",   "needs_restart": False, "hidden": True, "description": "好感度回归基线，长期疏远会缓慢回落到此值"},
    "MOOD_AFFECTION_DECAY_PER_TICK": {"type": "float","default": 0.2,           "category": "behavior",   "needs_restart": False, "hidden": True, "description": "好感度每 tick 回归速率(点/600秒)"},
    "MOOD_GRACE_SECONDS":        {"type": "int",      "default": 60,            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "互动后免衰减秒数（防抖，避免刚被哄好又回落）"},
    "INTERACT_GRABBED_PROMPT":      {"type": "str",   "default": "",            "category": "behavior",   "needs_restart": False, "hidden": False, "description": "被抓取时的自定义回复 prompt"},
    "INTERACT_RELEASED_PROMPT":     {"type": "str",   "default": "",            "category": "behavior",   "needs_restart": False, "hidden": False, "description": "被放下时的自定义回复 prompt"},
    "INTERACT_WINDOW_DISAPPEARED_PROMPT": {"type": "str", "default": "",        "category": "behavior",   "needs_restart": False, "hidden": False, "description": "窗口消失时的自定义回复 prompt"},
    "INTERACT_FED_PROMPT":          {"type": "str",   "default": "",            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "喂食交互的自定义 prompt 模板"},
    "GRAB_SWING_ENABLED":        {"type": "bool",     "default": True,          "category": "appearance", "needs_restart": False, "hidden": False, "description": "拖拽时身体惯性摆动开关"},
    "GRAB_SWING_MAX_DEG":        {"type": "int",      "default": 12,            "category": "appearance", "needs_restart": False, "hidden": True,  "description": "拖拽摆角上限(度)"},
    "FILE_DROP_ENABLED":         {"type": "bool",     "default": True,          "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "拖入文件交互总开关"},
    "FILE_DROP_READ_CONTENT":    {"type": "bool",     "default": True,          "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "读取文件内容开关，关闭后所有文件只传元信息"},
    "FILE_DROP_MAX_CHARS":       {"type": "int",      "default": 1500,          "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "单文件进入 prompt 的字符上限"},
    "FILE_DROP_TASTE_CHARS":     {"type": "int",      "default": 300,           "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "尝一口路径的字符上限"},
    "FILE_DROP_MAX_FILE_MB":     {"type": "int",      "default": 10,            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "单文件体积上限(MB)"},
    "FILE_DROP_MAX_FILES":       {"type": "int",      "default": 5,             "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "单次拖入数量上限"},
    "FILE_DROP_MAX_PIXELS":      {"type": "int",      "default": 40000000,      "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "draft 之后的像素上限，判据为大于等于"},
    "FILE_DROP_DENY_PATTERNS":   {"type": "str_list", "default": [".env*", "*.key", "*.pem", "*.pfx", "*.p12", ".npmrc", ".netrc", ".pgpass", ".git-credentials", "id_rsa*", "id_ed25519*"], "category": "behavior", "needs_restart": False, "hidden": True, "description": "拒收名单，按文件名 glob 匹配"},
    "FILE_DROP_BUBBLE_TIMEOUT_S": {"type": "int",     "default": 12,            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "文件气泡无操作收起秒数"},
    "INTERACT_TAKE_A_BITE_PROMPT": {"type": "str",    "default": "",            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "尝一口交互的自定义 prompt 模板"},
    "INTERACT_FILE_REJECT_PROMPT": {"type": "str",    "default": "",            "category": "behavior",   "needs_restart": False, "hidden": True,  "description": "拒收台词的自定义 prompt 模板"},
    "VISION_ENABLED":            {"type": "bool",     "default": False,         "category": "appearance", "needs_restart": False, "hidden": False, "description": "启用视觉理解(需多模态模型支持)"},
    "VISION_SCALE":              {"type": "float",    "default": 0.7,          "category": "appearance", "needs_restart": False, "hidden": False, "description": "截图缩放比例(0.1~1.0)"},
    "SCREENSHOT_FORMAT":         {"type": "str",      "default": "jpeg",       "category": "appearance", "needs_restart": False, "hidden": False, "description": "截图编码格式", "enum": ["jpeg", "png"]},
    "TOOLS_ENABLED":            {"type": "str_list", "default": ["*"],         "category": "appearance", "needs_restart": True,  "hidden": False, "description": "启用的工具插件(逗号分隔, *=全部)"},
    "PET_SCALE":                 {"type": "str",      "default": "100%",        "category": "appearance", "needs_restart": False, "hidden": False, "description": "宠物大小挡位（100% = 125×125，宽高恒为 1:1）", "enum": list(PET_SCALE_STEPS)},
    "PET_FPS":                   {"type": "int",      "default": 15,            "category": "appearance", "needs_restart": True,  "hidden": True,  "description": "动画帧率"},
    "BUBBLE_MAX_WIDTH":          {"type": "int",      "default": 300,           "category": "appearance", "needs_restart": False, "hidden": False, "description": "气泡最大宽度(px)"},
    "BUBBLE_FONT_SIZE":          {"type": "int",      "default": 14,            "category": "appearance", "needs_restart": True,  "hidden": False, "description": "气泡字号"},
    "SHOW_TRAY":                 {"type": "bool",     "default": True,          "category": "appearance", "needs_restart": True,  "hidden": False, "description": "显示托盘图标"},
    "NOTIFY_ENABLED":            {"type": "bool",     "default": True,          "category": "appearance", "needs_restart": False, "hidden": False, "description": "允许发送通知（定时器、待办、来电等）"},
    "AUTO_START_ON_BOOT":        {"type": "bool",     "default": False,         "category": "appearance", "needs_restart": False, "hidden": False, "description": "开机自动启动"},
    "HIDE_CONSOLE":              {"type": "bool",     "default": True,          "category": "appearance", "needs_restart": True,  "hidden": True,  "description": "启动时隐藏控制台窗口"},
    "LOG_LEVEL":                 {"type": "str",      "default": "DEBUG",       "category": "appearance", "needs_restart": False, "hidden": True,  "description": "日志级别(DEBUG/INFO/WARNING/ERROR)"},
    "CRASH_REPORT_ENABLED":      {"type": "bool",     "default": True,          "category": "appearance", "needs_restart": True,  "hidden": True,  "description": "启用崩溃信息收集(写入 logs/crash 目录)"},
    "PET_PERSONALITY":           {"type": "str",      "default": "",            "category": "personality", "needs_restart": False, "hidden": False, "description": "宠物人格描述(注入 system prompt)"},
    "PET_PERSONALITY_EXAMPLES":  {"type": "str",      "default": "",            "category": "personality", "needs_restart": False, "hidden": False, "description": "人格台词范例(每行一句,注入 system prompt 校准语感)"},
    "XF_APPID":                  {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "讯飞语音听写 APPID"},
    "XF_API_KEY":                {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "讯飞语音听写 API Key"},
    "XF_API_SECRET":             {"type": "str",      "default": "",            "category": "connection", "needs_restart": False, "hidden": False, "description": "讯飞语音听写 API Secret"},
    "VOICE_INPUT_ENABLED":       {"type": "bool",     "default": False,         "category": "behavior",   "needs_restart": False, "hidden": False, "description": "启用语音输入"},
    "VOICE_HOTKEY":              {"type": "str",      "default": "alt_l",       "category": "behavior",   "needs_restart": False, "hidden": False, "description": "语音输入全局热键"},
    "VOICE_TRIGGER_MODE":        {"type": "str",      "default": "double",      "category": "behavior",   "needs_restart": False, "hidden": False, "description": "语音输入的触发方式：single 按一次即录，double 需先短按再按住", "enum": ["single", "double"]},
    "EMBEDDING_ENABLED":         {"type": "bool",     "default": False,          "category": "memory",   "needs_restart": True,  "hidden": False, "description": "启用向量记忆(需配置下方 API)"},
    "EMBEDDING_URL":             {"type": "str",      "default": "",             "category": "memory",   "needs_restart": True,  "hidden": False, "description": "Embedding API 地址(需兼容 OpenAI 格式)", "placeholder": "https://open.bigmodel.cn/api/paas/v4"},
    "EMBEDDING_KEY":             {"type": "str",      "default": "",             "category": "memory",   "needs_restart": True,  "hidden": False, "description": "Embedding API Key"},
    "EMBEDDING_MODEL":           {"type": "str",      "default": "",             "category": "memory",   "needs_restart": True,  "hidden": False, "description": "Embedding 模型名", "placeholder": "embedding-3"},
    "EMBEDDING_DIM":             {"type": "int",      "default": 256,           "category": "memory",   "needs_restart": True,  "hidden": False, "description": "向量维度(需与模型匹配)", "minimum": 64, "maximum": 8192},
    "EMBEDDING_DEDUP_THRESHOLD": {"type": "float",    "default": 0.6,            "category": "memory",   "needs_restart": False, "hidden": True,  "description": "向量语义去重距离阈值(0~1)"},
    "MEMORY_MAX_CAPACITY":       {"type": "int",      "default": 200,            "category": "memory",   "needs_restart": False, "hidden": False, "description": "记忆最大容量"},
    "MEMORY_RECALL_COUNT":       {"type": "int",      "default": 15,             "category": "memory",   "needs_restart": False, "hidden": False, "description": "每次对话召回的记忆条数"},
    "MEMORY_EVENT_RECALL_COUNT": {"type": "int",      "default": 1,              "category": "memory",   "needs_restart": False, "hidden": False, "description": "「你惦记着的事」随机注入的 event 记忆条数(0=关闭)"},
    "MEMORY_EVENT_MERGE_ENABLED": {"type": "bool",     "default": False,          "category": "memory",   "needs_restart": False, "hidden": False, "description": "整点汇总事件与对话记忆(会删除被合并的旧条目)"},
    "MEMORY_MERGE_URL":           {"type": "str",     "default": "",             "category": "memory",   "needs_restart": False, "hidden": False, "description": "事件汇总的 API 地址(三项齐全才生效)", "placeholder": "留空沿用当前模型方案"},
    "MEMORY_MERGE_KEY":           {"type": "str",     "default": "",             "category": "memory",   "needs_restart": False, "hidden": False, "description": "事件汇总的 API Key(三项齐全才生效)"},
    "MEMORY_MERGE_MODEL":         {"type": "str",     "default": "",             "category": "memory",   "needs_restart": False, "hidden": False, "description": "事件汇总的模型名(三项齐全才生效)", "placeholder": "留空沿用当前模型方案"},
    "MEMORY_RECALL_COOLDOWN_S":  {"type": "int",      "default": 300,            "category": "memory",   "needs_restart": False, "hidden": True,  "description": "记忆召回冷却时间(秒)"},
    "MEMORY_RERANK_WEIGHT_SIM":  {"type": "float",    "default": 0.7,            "category": "memory",   "needs_restart": False, "hidden": True,  "description": "重排序-语义相似度权重"},
    "MEMORY_RERANK_WEIGHT_IMP":  {"type": "float",    "default": 0.2,            "category": "memory",   "needs_restart": False, "hidden": True,  "description": "重排序-有效重要性权重"},
    "MEMORY_RERANK_WEIGHT_RECENCY": {"type": "float", "default": 0.1,           "category": "memory",   "needs_restart": False, "hidden": True,  "description": "重排序-时效性权重"},
    "CONTEXT_HISTORY_ENTRIES":   {"type": "int",      "default": 15,              "category": "behavior", "needs_restart": False, "hidden": False, "description": "每轮注入上下文数量上限(同时也是候选池容量)"},
    "CONTEXT_HALF_LIFE_S":       {"type": "int",      "default": 1800,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "上下文评分半衰期(秒)"},
    "CONTEXT_TOKEN_BUDGET":      {"type": "int",      "default": 8192,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "上下文token预算上限"},

    "TERMINAL_ENABLED":             {"type": "bool",     "default": True,           "category": "behavior", "needs_restart": True,  "hidden": False, "description": "允许模型执行命令"},
    "TERMINAL_MODE":                {"type": "str",      "default": "ask",          "category": "behavior", "needs_restart": False, "hidden": False, "description": "终端命令放行策略", "enum": ["deny", "ask", "auto"]},
    "TERMINAL_ALLOW":         {"type": "str_list", "default": list(_TERMINAL_DEFAULT_ALLOW), "category": "behavior", "needs_restart": False, "hidden": False, "description": "auto 档免确认的命令，逗号分隔，空为全部询问"},
    "TERMINAL_SANDBOX_ROOT":        {"type": "str",      "default": "",             "category": "behavior", "needs_restart": False, "hidden": False, "description": "默认工作目录根：终端初始目录，模型默认跟随终端当前目录，留空为桌面"},
    "TERMINAL_DENY_PATTERNS":       {"type": "str_list", "default": [],             "category": "behavior", "needs_restart": False, "hidden": True,  "description": "危险命令正则，空为内置清单"},
    "TERMINAL_ALLOW_SHELL":    {"type": "bool",     "default": False,          "category": "behavior", "needs_restart": False, "hidden": True,  "description": "允许整条命令交给系统 shell"},
    "TERMINAL_ENV_ALLOW":           {"type": "str_list", "default": [],             "category": "behavior", "needs_restart": False, "hidden": True,  "description": "额外透传的环境变量名"},
    "TERMINAL_COMMAND_TIMEOUT_S":   {"type": "int",      "default": 30,             "category": "behavior", "needs_restart": True,  "hidden": True,  "description": "单条命令默认超时秒数"},
    "TERMINAL_MAX_COMMAND_TIMEOUT_S": {"type": "int",    "default": 120,            "category": "behavior", "needs_restart": True,  "hidden": True,  "description": "模型可传的命令超时上限"},
    "TERMINAL_CONFIRM_TIMEOUT_S":   {"type": "int",      "default": 60,             "category": "behavior", "needs_restart": True,  "hidden": True,  "description": "确认卡片倒计时秒数"},
    "TERMINAL_QUEUE_WAIT_S":        {"type": "int",      "default": 10,             "category": "behavior", "needs_restart": True,  "hidden": True,  "description": "执行闸门等待上限"},
    "TERMINAL_MAX_CAPTURE_BYTES":   {"type": "int",      "default": 131072,         "category": "behavior", "needs_restart": False, "hidden": True,  "description": "每流捕获字节上限"},
    "TERMINAL_MAX_OUTPUT_CHARS":    {"type": "int",      "default": 4000,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "进入模型的输出上限，两流合计"},
    "FOOD_ENABLED":              {"type": "bool",     "default": True,           "category": "behavior", "needs_restart": True,  "hidden": True, "description": "觅食总开关（桌宠自主生成食物并吃掉），修改后需重启生效"},
    "FOOD_TTL_SECONDS":          {"type": "int",      "default": 300,            "category": "behavior", "needs_restart": False, "hidden": True, "description": "觅食食物存活秒数，超时未吃自动消失"},
    "ATTENTION_THRESHOLDS":      {"type": "str_list", "default": ["10", "20", "30"], "category": "behavior", "needs_restart": False, "hidden": True, "description": "连续未互动轮次阈值，达到后向桌宠注入求关注提示（如10/20/30轮）"},
    "RECENT_EVENT_WINDOW_S":     {"type": "int",      "default": 900,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "「最近发生了什么」事件保鲜窗口(秒)，超过后不再注入"},
    "PLAY_ENABLED":              {"type": "bool",     "default": False,         "category": "behavior", "needs_restart": False, "hidden": True,  "description": "启用实时陪玩，入口在游戏面板"},
    "PLAY_WAKE_S":               {"type": "float",    "default": 2.0,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "桥事件到达后到下一轮的最短延迟(秒)"},
    "PLAY_TASK_POLL_S":          {"type": "float",    "default": 8.0,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "游戏动作在跑时的复查间隔(秒)"},
    "PLAY_IDLE_S":               {"type": "float",    "default": 20.0,          "category": "behavior", "needs_restart": False, "hidden": True,  "description": "无事可做时的基础复查间隔(秒)"},
    "PLAY_BRIDGE_NODE":          {"type": "str",      "default": "node",        "category": "behavior", "needs_restart": False, "hidden": True,  "description": "控制桥的 node 可执行文件路径", "placeholder": "node"},
    "PLAY_BRIDGE_DIR":           {"type": "str",      "default": "",            "category": "behavior", "needs_restart": False, "hidden": True,  "description": "控制桥目录；留空按包位置解析仓库内 game-bridge/"},
    "PLAY_INBOX_CAP":            {"type": "int",      "default": 200,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "会话输入队列上限条数，超出按捎带条目优先丢弃"},
    "PLAY_INITIATIVE":           {"type": "int",      "default": 2,             "category": "behavior", "needs_restart": False, "hidden": True,  "description": "陪玩主动性档位 1~10，攒批条数等于档位，最长等待按 60000*level²/3 毫秒", "minimum": 1, "maximum": 10},
    "PLAY_MIN_TURN_GAP_MS":      {"type": "int",      "default": 3000,          "category": "behavior", "needs_restart": False, "hidden": True,  "description": "两次模型调用的最短间隔(毫秒)"},
    "PLAY_CONTEXT_ENTRIES":      {"type": "int",      "default": 200,           "category": "behavior", "needs_restart": False, "hidden": True,  "description": "会话投影的对话条目上限"},
    "PLAY_CONTEXT_TOKENS":       {"type": "int",      "default": 32768,         "category": "behavior", "needs_restart": False, "hidden": True,  "description": "会话投影的 token 预算，要求模型窗口至少 64K"},
    "PLAY_CONTEXT_GROUPS":       {"type": "int",      "default": 40,            "category": "behavior", "needs_restart": False, "hidden": True,  "description": "会话投影的工具组配额，不按条目数派生以免低估 token"},
}


def _convert(raw, type_name):
    """按类型转换字符串/原始值。"""
    if type_name == "bool":
        if isinstance(raw, bool):
            return raw
        return str(raw).lower() in ("1", "true", "yes")
    if type_name == "int":
        return int(raw)
    if type_name == "float":
        return float(raw)
    if type_name == "str_list":
        if isinstance(raw, list):
            return raw
        return [s.strip() for s in str(raw).split(",") if s.strip()] if raw else []
    return str(raw)


class Config:

    def __init__(self):
        self._load_defaults()
        self._load_user_settings()
        self._sync_pet_size()
        self._generate_schema()

    def _load_defaults(self):
        """从 _KEY_META 加载所有默认值到实例属性。"""
        for key, meta in _KEY_META.items():
            default = meta["default"]
            if meta["type"] == "str_list" and isinstance(default, list):
                default = list(default)
            setattr(self, key, default)

    _TYPE_MAP = {"str": "string", "int": "integer", "float": "number", "bool": "boolean", "str_list": "array"}

    def _generate_schema(self):
        """将 settings-schema.json 写入与 settings.json 相同的目录。"""
        schema = {
            "$schema": "https://json-schema.org/draft-07/schema#",
            "title": "KoishiAI Settings",
            "description": "KoishiAI 桌面宠物全部配置项说明。\nhidden: true 的字段不在 UI 显示，可直接编辑 settings.json。\nneeds_restart: true 的字段修改后需重启生效。",
            "properties": {},
        }
        for key, meta in _KEY_META.items():
            entry = {
                "type": self._TYPE_MAP.get(meta["type"], "string"),
                "default": meta["default"],
                "description": meta.get("description", ""),
                "category": meta["category"],
                "needs_restart": meta["needs_restart"],
                "hidden": meta["hidden"],
            }
            if meta.get("enum"):
                entry["enum"] = meta["enum"]
            if meta.get("minimum") is not None:
                entry["minimum"] = meta["minimum"]
            if meta.get("maximum") is not None:
                entry["maximum"] = meta["maximum"]
            schema["properties"][key] = entry

        path = os.path.join(os.path.dirname(settings_path()), "settings-schema.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(schema, f, ensure_ascii=False, indent=2)
        except OSError as e:
            logger.warning(f"[Config] Failed to write schema: {e}")

    def _load_user_settings(self):
        """从 settings.json 读取覆盖值并更新实例属性。"""
        data = load_user_settings()
        self._user_settings = data
        for key, value in data.items():
            if key not in _KEY_META:
                continue
            type_name = _KEY_META[key]["type"]
            try:
                setattr(self, key, _convert(value, type_name))
            except (ValueError, TypeError):
                pass  # 跳过类型转换失败的条目

    def _sync_pet_size(self):
        """按挡位推导窗口宽高；PET_WIDTH / PET_HEIGHT 是派生属性。"""
        if self.PET_SCALE not in PET_SCALE_STEPS:
            logger.warning(f"[Config] 未知大小挡位 {self.PET_SCALE!r}，回落 100%")
            self.PET_SCALE = "100%"
        size = max(1, int(PET_BASE_SIZE * PET_SCALE_STEPS[self.PET_SCALE] + 0.5))
        self.PET_WIDTH = self.PET_HEIGHT = size

    def save(self, key: str, value) -> tuple[bool, list[str]]:
        """将单个设置保存到 settings.json 并更新实例属性。

        返回 (applied, needs_restart):
          applied: 当前实例是否已更新
          needs_restart: 需要重启才能生效的键列表（可能包含当前键）
        """
        type_name = _KEY_META[key]["type"]
        converted = _convert(value, type_name)
        if key == "PET_SCALE":
            self.PET_SCALE = converted if converted in PET_SCALE_STEPS else "100%"
            self._sync_pet_size()
            converted = self.PET_SCALE
        else:
            setattr(self, key, converted)
        save_user_setting(key, converted)
        needs_restart = [key] if _KEY_META[key]["needs_restart"] else []
        return (True, needs_restart)

    def reset(self, keys: list[str]):
        """从 settings.json 移除指定键并回退到 _KEY_META 的默认值。"""
        delete_user_settings(keys)
        self._load_defaults()
        self._load_user_settings()
        self._sync_pet_size()


config = Config()
