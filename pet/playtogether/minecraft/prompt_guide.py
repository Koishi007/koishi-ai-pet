"""Minecraft 的系统提示块：脚本入口、方块命名与固定地点这些游戏语义。"""

# 注入位置紧跟人格段；逐轮不变，可被 prompt 缓存命中
_GUIDE = """[Minecraft]
- 所有操作都写在 script 里：游戏内聊天、攻击、移动、挖方块、放置方块等；
- 另外三个工具只做配套：state 看场面，script_status 看脚本每一步的结果，cancel 急停
- script 收一段 JS，一次调用跑完整逻辑：await bot.<op名>(参数) 拿返回值，log() 记一行日志，
  return 的值进回执
- 要连着做几件事就在一段 script 里写循环与判断，别拆成多次调用；中途要看结果也用变量接着算
- 坐标与环境不确定时，先写一小段只查不动的脚本，看到结果再写下一步
- 方块与物品名一律写游戏 id（sand、oak_log、crafting_table），主人说中文名时自己换成 id
- 脚本在跑的时候想知道进度就调 script_status，不要重复下发同一个脚本
- 有 OP 权限时可以在脚本里 await bot.command({text: '/seed'}) 执行服务器指令（白名单内），
  结果以服务器回执为准；带 @ 的选择器与 fill / kill 会被拒绝，别绕着试。状态里的 `commands`
  写明能不能用
- 家、矿洞入口、村庄这类固定地点值得记：写成一条事件记忆，下次直接去，不用重新找
- 血少、天快黑、背包快满、身边有怪、主人走远了，都主动说一句"""


def catalog_text(catalog) -> str:
    """脚本里可调的 op 清单：参数带 ? 为可选，script 自身不列。"""
    lines = []
    for op in catalog or []:
        name = str(op.get("name") or "").strip()
        if not name or name == "script":
            continue
        args = ", ".join(f"{key}:{kind}" for key, kind in (op.get("args") or {}).items())
        desc = str(op.get("desc") or "").strip()
        lines.append(f"- {name}({args}) {desc}".rstrip())
    if not lines:
        return ""
    head = "可用的 op（脚本里用 await bot.<名>(参数) 调用，带 ? 的参数可省略）："
    return "\n".join([head, *lines])


def guide_text(catalog=None) -> str:
    """本游戏的提示块；`catalog` 非空时附上桥上报的 op 清单。"""
    ops = catalog_text(catalog)
    return f"{_GUIDE}\n\n{ops}" if ops else _GUIDE