"""游戏适配契约：一款游戏的观察、节奏、收场与配额都在这里，通用运行时不认识具体游戏。"""

from pet.config import config

class PlaytogetherAdapter:
    """一款游戏的适配器；`playtogether_id` 同时是工具分组名，配置与客户端经 `connect()` 注入。"""

    playtogether_id = ""
    tool_group = ""

    def __init__(self):
        self.settings: dict = {}
        self.client = None

    def register(self, registry=None) -> None:
        """注册工具载体、命令与输入类型；一次装配调用一次，不依赖桥连接。"""

    def connect(self, settings: dict, client) -> None:
        """注入该游戏的私有配置与桥客户端。"""
        self.settings = settings or {}
        self.client = client

    def disconnect(self) -> None:
        """释放桥客户端；会话结束调用。"""
        self.client = None

    def attach_tools(self, client) -> None:
        """会话开始：把本局要暴露的入口登记成工具方法；`client` 是已握手的桥客户端。"""

    def detach_tools(self) -> None:
        """会话结束：移除 `attach_tools` 登记的方法；静态方法不受影响。"""

    def option(self, key: str, default):
        """读该游戏的私有配置项。"""
        value = self.settings.get(key)
        return default if value is None else value

    def observe(self) -> dict:
        """读桥的状态缓存，返回 {headline, body, data}。"""
        data = self.client.call("state", {}) if self.client is not None else {}
        return {"headline": "未连接", "body": "", "data": data}

    def scene_text(self, observation: dict) -> str:
        """实时场面注入文本，供 user 段使用。"""
        return ""

    def feeling_text(self, observation: dict) -> str:
        """身体状态的感受描述，没有则返回空串。"""
        return ""

    def prompt_guide(self) -> str:
        """本游戏的系统提示块；注入位置紧跟人格段，逐轮不变的空串表示没有。"""
        return ""

    def turn_steps(self, types=()) -> str:
        """本轮 user 段末尾的行动步骤；哪些类型算玩家话语由各游戏自己定。"""
        return ""

    def bridge_settings(self, settings: dict) -> dict:
        """交给桥的配置：需要补的绝对路径与派生键由游戏自己填。"""
        return dict(settings)

    def preflight(self, settings: dict) -> dict | None:
        """起桥前的前置检查；可启动返回 None，否则返回 {headline, data} 交给界面。"""
        return None

    def hear_filter(self, kind: str, payload: dict) -> str | None:
        """游戏内他人发言的去留：返回新的类型名，返回 None 丢弃。"""
        return kind

    def rhythm(self) -> dict:
        """节奏与收场判定所需的轻量状态；读桥缓存，不产生游戏网络往返。"""
        if self.client is None:
            return {}
        return self.client.call("state", {}) or {}

    def hold_note(self, rhythm: dict | None) -> str:
        """返回一句话即挂起，空串表示能动，None 表示没读到状态。"""
        return ""

    def next_delay(self, rhythm: dict) -> float:
        """距下次推进的秒数。"""
        return float(self.option("idle_s", 20.0))

    def self_start_interval(self, rhythm: dict) -> float:
        """没人找她时自发开一轮的间隔秒数；0 表示这款游戏不自驱。"""
        return 0.0

    def self_start_max_interval(self) -> float:
        """连续自驱时间隔翻倍的封顶秒数。"""
        return 120.0

    def self_start_ready(self, rhythm: dict) -> bool:
        """是否适合自发行动：活着、空闲、没在跑动作。"""
        return True

    def self_start_wishes(self, rhythm: dict) -> list[dict]:
        """这一轮适合做的心愿，字段 key、kind、text、priority、ttl_s；文案用 text_key 与 params 表达。"""
        return []

    def wish_text(self, item: dict) -> str:
        """把一条心愿的文案键与参数换成句子；没有文案返回空串。"""
        return str(item.get("text") or "")

    def wish_done(self, wish, rhythm: dict) -> bool:
        """这条心愿是否已经达成；达成的从表里去掉。"""
        return False

    def self_start_prompt(self, rhythm: dict, wish) -> str:
        """把本轮挑中的那条心愿写成注入文本；`wish` 为空表示这次不开轮。"""
        return ""

    def terminal(self, rhythm: dict) -> str | None:
        """返回非空即收场，字符串是原因。"""
        return None

    def urgent_gap_ms(self, type_id: str) -> int:
        """同类型急件两次开轮的最小间隔；0 表示不设。"""
        return 0

    def min_turn_gap_ms(self) -> int:
        """两次模型调用的最短间隔。"""
        return int(self.option("min_turn_gap_ms", 3000))

    def inbox_cap(self) -> int:
        """会话输入队列上限条数。"""
        return int(self.option("inbox_cap", 200))

    def context_quota(self) -> dict:
        """会话基础配额；游戏私有配置优先，缺省取全局设置，注入上限与摘要触发按 `ELASTIC_RATIO` 放大。"""
        return {
            "entries": int(self.option("context_entries",
                                       config.PLAYTOGETHER_CONTEXT_ENTRIES)),
            "tokens": int(self.option("context_tokens",
                                      config.PLAYTOGETHER_CONTEXT_TOKENS)),
        }
