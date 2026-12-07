"""告别语判定（对应 Android 版 ``AssistantService.isFarewell``）。

光看字面分不清「再见」和「帮我把微信退了」，所以：
1. 先把句首的称呼、铺陈剥掉（「小智」「那就」「你先」…）；
2. 句尾的语气词一层层剥，每剥一次判一遍（「挂了吧」→「挂了」）；
3. 只认「整句就是告别词」或「以它收尾」，且整句不能太长；
4. 「把…」「帮…」开头的是让别人退，直接放过。
"""

from __future__ import annotations

import re

# 句首的称呼和铺陈，剥掉之后才看主句
FAREWELL_PREFIX = (
    "小智小智", "小智", "你", "我先", "我", "好吧", "好了", "行吧", "行", "嗯好", "嗯", "哦", "哎",
)

# 这些开头是在指挥我去操作别的应用，不是在告别
FAREWELL_OBJECT_PREFIX = ("把", "帮", "给我", "替我", "麻烦")

# 句尾语气词，一层层剥着判
FAREWELL_TAIL = set("吧了啦啊呀哦哈嘛呢哇")

# 收尾语。只认「整句就是它」或「以它收尾」，免得「退出高德地图」也中招。
FAREWELL_WORDS = (
    # 退出 / 关掉
    "退出", "退下", "退出去", "关掉", "关闭", "关了",
    # 再见
    "再见", "拜拜", "88", "八八", "886",
    "回见", "回头见", "下次见", "改天聊", "晚点聊", "再聊", "下次聊",
    # 不聊了
    "结束", "结束通话", "不聊", "不说", "先这样", "就这样", "先到这", "到此为止",
    # 挂了
    "挂断", "挂了", "挂掉",
    # 走了 / 睡了
    "走吧", "走了", "先走", "我走", "睡了", "睡觉", "晚安", "休息",
)

# 真·停机：只有这一类词才真的把服务停掉。其余告别语一律只是「回待命休眠」，
# 唤醒词照听，随时能再叫醒——这是这台机器的使用方式（挂在客厅/桌上，不用管它）。
POWEROFF_WORDS = (
    "关机", "关电源", "关闭电源", "切断电源", "断电", "关设备", "关闭设备",
)

# 标点、空白、符号：全剥掉再判
_STRIP = re.compile(r"[\s\W_]+", re.UNICODE)


def _match(t: str, words: tuple[str, ...] = FAREWELL_WORDS) -> bool:
    if not (2 <= len(t) <= 6):
        return False
    return any(t == w or t.endswith(w) for w in words)


def _clean(raw: str) -> str:
    """剥掉标点、句首称呼/铺陈，留下真正的主句。"""
    t = _STRIP.sub("", raw or "")
    if not t:
        return ""
    for _ in range(3):
        hit = next((p for p in FAREWELL_PREFIX if len(t) - len(p) >= 2 and t.startswith(p)), None)
        if hit is None:
            break
        t = t[len(hit):]
    return t


def _tail_match(t: str, words: tuple[str, ...]) -> bool:
    """整句就是它，或者以它收尾；句尾语气词一层层剥着判（「挂了吧」→「挂了」）。"""
    cur = t
    while len(cur) >= 2:
        if _match(cur, words):
            return True
        if cur[-1] not in FAREWELL_TAIL:
            return False
        cur = cur[:-1]
    return False


def is_farewell(raw: str) -> bool:
    """这句是不是「结束对话」（回待命休眠，不退出程序）。"""
    t = _clean(raw)
    if not t:
        return False
    # 「把微信退出了」「帮我把音乐关了」是让我去操作别的应用，不是告别
    if any(t.startswith(p) for p in FAREWELL_OBJECT_PREFIX):
        return False
    # 先排除关机词，免得「关机」被当成普通告别语
    if _tail_match(t, POWEROFF_WORDS):
        return False
    return _tail_match(t, FAREWELL_WORDS)


def is_poweroff(raw: str) -> bool:
    """这句是不是「关机」（真的停掉服务，不再听唤醒词）。"""
    t = _clean(raw)
    if not t:
        return False
    if any(t.startswith(p) for p in FAREWELL_OBJECT_PREFIX):
        return False
    return _tail_match(t, POWEROFF_WORDS)
