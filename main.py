"""周易金钱卦：抽取卦象并以纯文本输出。

图片内容已离线转成 gua_data.json，运行时不依赖 AI，也无需 OCR。
"""
from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register

from .buttons import build_keyboard, is_own_button, send_with_buttons

PLUGIN_DIR = Path(__file__).parent
IMAGE_DIR = PLUGIN_DIR / "64gua"
DATA_FILE = PLUGIN_DIR / "gua_data.json"

# 各栏目在输出时的显示名，顺序即展示顺序。
SECTIONS = [
    ("xiang", "象曰"),
    ("career", "事业"),
    ("business", "经商"),
    ("fame", "求名"),
    ("travel", "外出"),
    ("marriage", "婚恋"),
    ("decision", "决策"),
]

# Unicode 六十四卦符号块 U+4DC0～U+4DFF，按文王卦序排列，与卦号严格一一对应。
GUA_SYMBOL_BASE = 0x4DC0
# 铜钱符号，用于标题点缀。
COIN = "🪙"

# 铜钱正反面：字面为阳，幕面为阴。用可辨识的符号表示，避免设备缺字。
COIN_HEAD = "◉"   # 正面（字面/阳）
COIN_TAIL = "○"   # 背面（幕面/阴）

# 三爻（自下而上）组合 -> 八卦
BAGUA = {
    (1, 1, 1): "乾",
    (1, 1, 0): "兑",
    (1, 0, 1): "离",
    (1, 0, 0): "震",
    (0, 1, 1): "巽",
    (0, 1, 0): "坎",
    (0, 0, 1): "艮",
    (0, 0, 0): "坤",
}

# (上卦, 下卦) -> 卦名，与 gua_data.json 中的 name 字段完全一致。
GUA_TABLE = {
    ("乾", "乾"): "乾为天", ("乾", "兑"): "天泽履", ("乾", "离"): "天火同人",
    ("乾", "震"): "天雷无妄", ("乾", "巽"): "天风姤", ("乾", "坎"): "天水讼",
    ("乾", "艮"): "天山遁", ("乾", "坤"): "天地否",
    ("兑", "乾"): "泽天夬", ("兑", "兑"): "兑为泽", ("兑", "离"): "泽火革",
    ("兑", "震"): "泽雷随", ("兑", "巽"): "泽风大过", ("兑", "坎"): "泽水困",
    ("兑", "艮"): "泽山咸", ("兑", "坤"): "泽地萃",
    ("离", "乾"): "火天大有", ("离", "兑"): "火泽睽", ("离", "离"): "离为火",
    ("离", "震"): "火雷噬嗑", ("离", "巽"): "火风鼎", ("离", "坎"): "火水未济",
    ("离", "艮"): "火山旅", ("离", "坤"): "火地晋",
    ("震", "乾"): "雷天大壮", ("震", "兑"): "雷泽归妹", ("震", "离"): "雷火丰",
    ("震", "震"): "震为雷", ("震", "巽"): "雷风恒", ("震", "坎"): "雷水解",
    ("震", "艮"): "雷山小过", ("震", "坤"): "雷地豫",
    ("巽", "乾"): "风天小畜", ("巽", "兑"): "风泽中孚", ("巽", "离"): "风火家人",
    ("巽", "震"): "风雷益", ("巽", "巽"): "巽为风", ("巽", "坎"): "风水涣",
    ("巽", "艮"): "风山渐", ("巽", "坤"): "风地观",
    ("坎", "乾"): "水天需", ("坎", "兑"): "水泽节", ("坎", "离"): "水火既济",
    ("坎", "震"): "水雷屯", ("坎", "巽"): "水风井", ("坎", "坎"): "坎为水",
    ("坎", "艮"): "水山蹇", ("坎", "坤"): "水地比",
    ("艮", "乾"): "山天大畜", ("艮", "兑"): "山泽损", ("艮", "离"): "山火贲",
    ("艮", "震"): "山雷颐", ("艮", "巽"): "山风蛊", ("艮", "坎"): "山水蒙",
    ("艮", "艮"): "艮为山", ("艮", "坤"): "山地剥",
    ("坤", "乾"): "地天泰", ("坤", "兑"): "地泽临", ("坤", "离"): "地火明夷",
    ("坤", "震"): "地雷复", ("坤", "巽"): "地风升", ("坤", "坎"): "地水师",
    ("坤", "艮"): "地山谦", ("坤", "坤"): "坤为地",
}

# 默认按钮：摇完一卦后可直接再摇、查易经，或让机器人解读
DEFAULT_BUTTONS = [
    {
        "__template_key": "button",
        "id": "again",
        "label": "再摇一卦",
        "action": "command",
        "value": "/金钱卦",
        "style": "primary",
        "row": 0,
    },
    {
        "__template_key": "button",
        "id": "ask",
        "label": "问问卦象",
        "action": "input",
        "value": "帮我解读一下这卦",
        "style": "success",
        "row": 0,
    },
]


def gua_symbol(no: int) -> str:
    """按卦号取对应的六十四卦符号；超出范围返回空串。"""
    try:
        index = int(no) - 1
    except (TypeError, ValueError):
        return ""
    if 0 <= index < 64:
        return chr(GUA_SYMBOL_BASE + index)
    return ""


def toss_coins() -> tuple[int, bool, str]:
    """掷三枚铜钱，返回 (爻的阴阳, 是否动爻, 文字说明)。

    传统规则：三枚铜钱，字面为阳、幕面为阴。
      三正 -> 老阳（阳爻，动）
      三背 -> 老阴（阴爻，动）
      两正一背 -> 少阳（阳爻，静）
      一正两背 -> 少阴（阴爻，静）
    """
    faces = [random.random() < 0.5 for _ in range(3)]  # True=正面
    heads = sum(faces)
    shown = " ".join(COIN_HEAD if f else COIN_TAIL for f in faces)
    if heads == 3:
        return 1, True, f"{shown}\u3000三正 · 老阳（动）"
    if heads == 0:
        return 0, True, f"{shown}\u3000三背 · 老阴（动）"
    if heads == 2:
        return 1, False, f"{shown}\u3000两正一背 · 少阳"
    return 0, False, f"{shown}\u3000一正两背 · 少阴"


def cast_hexagram() -> tuple[list[int], list[int], list[str]]:
    """摇六次铜钱成一卦。

    返回 (六爻阴阳，自下而上, 动爻位置, 每爻的摇卦记录)。
    """
    lines: list[int] = []
    moves: list[int] = []
    records: list[str] = []
    for index in range(6):
        yang, moving, note = toss_coins()
        lines.append(yang)
        if moving:
            moves.append(index)
        records.append(note)
    return lines, moves, records


def lines_to_name(lines: list[int]) -> str:
    """由六爻（自下而上）推出卦名。"""
    lower = BAGUA.get(tuple(lines[0:3]), "乾")
    upper = BAGUA.get(tuple(lines[3:6]), "乾")
    return GUA_TABLE.get((upper, lower), "")


def render_lines(lines: list[int], moves: list[int]) -> str:
    """把六爻画成卦象图，自下而上，动爻标 ○。"""
    out = []
    for index in range(5, -1, -1):  # 从上往下显示
        yang = lines[index]
        bar = "▅▅▅▅▅" if yang else "▅▅　▅▅"
        mark = "　○" if index in moves else ""
        out.append(f"{bar}{mark}")
    return "\n".join(out)


@register("astrbot_plugin_64gua", "yuweitk", "周易金钱卦插件", "1.1.0")
class GuaPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        # 框架在插件没有配置文件时只传 context，这里必须允许 config 为空。
        self.config = config if config is not None else {}
        self.gua_data: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        if not DATA_FILE.is_file():
            logger.error(f"[金钱卦] 卦象数据缺失：{DATA_FILE}")
            return
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as handle:
                self.gua_data = json.load(handle)
            logger.info(f"[金钱卦] 加载卦象 {len(self.gua_data)} 条")
        except Exception as exc:
            logger.error(f"[金钱卦] 卦象数据读取失败：{exc}")

    @staticmethod
    def _clean(text: Any) -> str:
        """清理 OCR 常见噪声：多余空格、全角空格、连续换行。"""
        raw = str(text or "").strip()
        raw = raw.replace("\u3000", " ").replace("\xa0", " ")
        raw = raw.replace("\r", "")
        lines = [line.strip() for line in raw.split("\n")]
        out, blank = [], False
        for line in lines:
            if not line:
                if not blank:
                    out.append("")
                blank = True
            else:
                out.append(line)
                blank = False
        return "\n".join(out).strip()

    def _format(
        self,
        item: dict[str, Any],
        lines: list[int] | None = None,
        moves: list[int] | None = None,
        records: list[str] | None = None,
    ) -> str:
        """把一条卦象拼成易读文本，带铜钱摇卦过程与卦象图。"""
        no = item.get("no")
        name = self._clean(item.get("name"))
        symbol = self._clean(item.get("symbol"))
        luck = self._clean(item.get("luck"))
        glyph = gua_symbol(no)

        # 标题：铜钱 + 卦号 + 卦符（严格对应卦象）
        head = f"{COIN} 周易金钱卦 · 第{no}卦"
        if glyph:
            head += f" {glyph}"
        out = [head, ""]

        # 摇卦过程：六次掷币记录 + 成卦图
        if records:
            out.append("【起卦】三枚铜钱，字面为阳、幕面为阴，自下而上摇六次")
            for index, note in enumerate(records):
                position = ["初爻", "二爻", "三爻", "四爻", "五爻", "上爻"][index]
                out.append(f"\u3000{position}\u3000{note}")
            if lines:
                out.append("")
                out.append("【卦象】")
                out.append(render_lines(lines, moves or []))
            if moves:
                names = ["初爻", "二爻", "三爻", "四爻", "五爻", "上爻"]
                out.append("")
                out.append(
                    "【动爻】" + "、".join(names[i] for i in moves if i < len(names))
                )
            out.append("")

        out.append(f"【卦名】{name}" + (f"（{symbol}）" if symbol and symbol != name else ""))
        if luck:
            out.append(f"【吉凶】{luck}")
        out.append("")

        for key, label in SECTIONS:
            body = self._clean(item.get(key))
            if not body:
                continue
            out.append(f"【{label}】")
            out.append(body)
            out.append("")

        return "\n".join(out).rstrip()

    def _find_by_name(self, name: str) -> dict[str, Any] | None:
        """按卦名查找卦库条目。"""
        for item in self.gua_data.values():
            if self._clean(item.get("name")) == name:
                return item
        return None

    @filter.command("金钱卦")
    async def send_random_gua(self, event: AstrMessageEvent):
        """掷三枚铜钱摇六次成卦，输出完整卦辞（不限次数）。"""
        event.stop_event()
        if not self.gua_data:
            yield event.plain_result("卦象数据未加载，请联系管理员检查插件配置")
            return

        try:
            # 真正摇卦：六次掷三枚铜钱，由爻象推出卦名
            lines, moves, records = cast_hexagram()
            name = lines_to_name(lines)
            item = self._find_by_name(name)
            if item is None:
                logger.error(f"[金钱卦] 卦库中找不到「{name}」，回退为随机抽取")
                item = random.choice(list(self.gua_data.values()))

            text = self._format(item, lines, moves, records)
            logger.info(
                f"[金钱卦] 用户 {event.get_sender_id()} 摇出 {name}"
                f"（动爻 {len(moves)} 个）"
            )
            # 优先带按钮发送；平台不支持时自动回退纯文本
            sent = await send_with_buttons(
                event,
                text,
                self.config.get("buttons"),
                callback_prefix="gua",
                fallback=DEFAULT_BUTTONS,
                log=logger.warning,
            )
            if not sent:
                yield event.plain_result(text)
        except Exception as exc:
            logger.error(f"[金钱卦] 摇卦失败：{exc}")
            yield event.plain_result(f"卦象推算异常：{exc}")

    @filter.button_action()
    async def on_button(self, event: AstrMessageEvent):
        """处理本插件按钮的 callback 动作。"""
        interaction = event.get_button_interaction()
        if interaction is None:
            return
        if not is_own_button(interaction.action_id, "gua"):
            return
        event.stop_event()
        data = interaction.data or {}
        value = str(data.get("c") or "").strip()
        if not value:
            return
        try:
            if value.startswith("/金钱卦"):
                async for item in self.send_random_gua(event):
                    yield item
            else:
                yield event.plain_result(f"未知动作：{value}")
        except Exception as exc:
            logger.error(f"[金钱卦] 按钮处理失败：{exc}")
            yield event.plain_result(f"执行失败：{exc}")

    async def terminate(self):
        logger.info("[金钱卦] 插件已卸载")
