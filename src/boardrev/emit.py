"""块 → design.json。

这一层只做一件事：把"选中的块"翻译成官方 easyeda-eprj3-skill 认识的
`design.json`。格式的细节（符号、坐标、导线）不在我们这里生成，交给官方
写入器；我们只保证电路定义和一块经过验证的版面。

为什么版面也写死在块里：官方明确不做原理图自动布局（`docs/ai-layout.md`），
而"块"的定义就是"一份经过验证的电路模块"。所以每个块的符号位置和导线
在录入时人工排一次、跑过 lint 100 分，之后原样复用。这不是自动布局，
是模板。

`power.usb_c` 与 `power.liion` 都已录入，两块版面都跑过 lint 100。锂电块的
8205A 引脚按 LCSC C181100 原厂手册核对（见 `docs/datasheets/`），不凭记忆写。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .ir import DesignIR, PowerSource


class UnsupportedBlock(RuntimeError):
    """选中的块还没有录入电路片段。"""


@dataclass(frozen=True)
class Part:
    id: str
    symbol: Any            # 预置符号名，或 {"name", "designator", "pins"} 内联定义
    pins: dict[str, str]   # 引脚号 → 网络名
    value: str = ""
    name: str | None = None
    # 真实芯片的引脚定义必须给出来源：官方意图检查 I007 会拦"凭空写的引脚"。
    # 我们填的是能复核的出处（原厂手册或客户端符号实测），不是"我记得是这样"。
    pinout_source: str | None = None

    def as_design(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "symbol": self.symbol,
            "pins": self.pins,
        }
        if self.value:
            data["value"] = self.value
        if self.name:
            data["name"] = self.name
        if self.pinout_source:
            data["pinoutSource"] = self.pinout_source
        return data


@dataclass(frozen=True)
class Fragment:
    """一个块的电路 + 版面。坐标单位是原理图的 10mil sheet unit。"""

    key: str
    title: str
    parts: tuple[Part, ...]
    powers: dict[str, str]
    place: dict[str, list[int]]
    wires: tuple[dict[str, Any], ...] = ()
    flags: tuple[dict[str, Any], ...] = ()
    expect: dict[str, Any] = field(default_factory=dict)


USB_C = Fragment(
    key="power.usb_c",
    title="USB-C 受电",
    parts=(
        Part(
            id="J1",
            symbol={
                "name": "USB_C_PWR",
                "designator": "J",
                "pitch": 30,
                "pins": [
                    "A4B9:VBUS",
                    "B4A9:VBUS",
                    "A1B12:GND",
                    "B1A12:GND",
                    "A5:CC1",
                    "B5:CC2",
                ],
            },
            pins={
                "A4B9": "VBUS",
                "B4A9": "VBUS",
                "A1B12": "GND",
                "B1A12": "GND",
                "A5": "CC1",
                "B5": "CC2",
            },
            value="USB-C 16P",
        ),
        Part(id="C1", symbol="CAP", pins={"1": "VBUS", "2": "GND"}, value="10uF"),
        Part(id="R1", symbol="RES", pins={"1": "CC1", "2": "GND"}, value="5.1k"),
        Part(id="R2", symbol="RES", pins={"1": "CC2", "2": "GND"}, value="5.1k"),
    ),
    powers={"VBUS": "up", "GND": "down"},
    place={"J1": [300, 400, 0], "R1": [600, 300, 0], "R2": [600, 200, 0], "C1": [600, 100, 0]},
    wires=(
        # CC1 / CC2 下拉
        {"net": "CC1", "points": [[250, 410], [240, 410], [240, 350], [580, 350], [580, 300]]},
        {"net": "CC2", "points": [[350, 410], [380, 410], [380, 160], [580, 160], [580, 200]]},
        # VBUS：两个 VBUS 引脚在 y=60 的主干上汇合，再上到 C1
        {"net": "VBUS", "points": [[250, 390], [220, 390], [220, 60], [370, 60]]},
        {"net": "VBUS", "points": [[370, 60], [580, 60], [580, 100]]},
        {"net": "VBUS", "points": [[350, 390], [370, 390], [370, 60]]},
        # GND：两侧引脚先下到 y=20，再沿 x=700 的竖干接三只器件的下端
        {"net": "GND", "points": [[250, 400], [230, 400], [230, 20], [360, 20]]},
        {"net": "GND", "points": [[350, 400], [360, 400], [360, 20]]},
        {"net": "GND", "points": [[360, 20], [700, 20], [700, 100]]},
        {"net": "GND", "points": [[700, 100], [700, 200], [700, 300]]},
        {"net": "GND", "points": [[620, 100], [700, 100]]},
        {"net": "GND", "points": [[620, 200], [700, 200]]},
        {"net": "GND", "points": [[620, 300], [700, 300]]},
    ),
    flags=(
        {"net": "GND", "at": [700, 20], "kind": "down"},
        {"net": "VBUS", "at": [220, 60], "kind": "up"},
    ),
    expect={"decoupling": True},
)

LIION = Fragment(
    key="power.liion",
    title="锂电池充电与保护",
    parts=(
        Part(
            id="J2",
            symbol={
                "name": "CONN_2P", "designator": "J", "pitch": 30,
                "pins": ["1:BAT+", "2:BM"],
            },
            pins={"1": "VBAT", "2": "BM"},
            value="XH2.54-2P",
        ),
        Part(
            id="U2",
            symbol={
                "name": "TP4056_ESOP8", "designator": "U", "pitch": 30,
                "pins": ["1:TEMP", "2:PROG", "3:GND", "4:VCC", "5:BAT", "6:STDBY", "7:CHRG", "8:CE"],
            },
            pins={"1": "GND", "2": "PROG", "3": "GND", "4": "VBUS", "5": "VBAT", "6": "STDBY", "7": "CHRG", "8": "VBUS"},
            value="TP4056",
            pinout_source="LCSC C16581（TP4056-42-ESOP8）引脚定义，取自练习板 EasyEDA 符号实测（TP4056 数据手册 SOP-8 标准脚位）",
        ),
        Part(
            id="U3",
            symbol={
                "name": "DW01A_SOT23_6", "designator": "U", "pitch": 30,
                "pins": ["1:OD", "2:CSI", "3:OC", "4:TD", "5:VDD", "6:VSS"],
            },
            pins={"1": "OD", "2": "CSI", "3": "OC", "4": "NC", "5": "VDD_DW", "6": "BM"},
            value="DW01A",
            pinout_source="LCSC C2927799（DW01A SOT-23-6）引脚定义，取自练习板 EasyEDA 符号实测（DW01A 数据手册标准脚位）",
        ),
        Part(
            id="Q1",
            symbol={
                "name": "8205A_TSSOP8", "designator": "Q", "pitch": 30,
                "pins": ["1:D1", "2:S1", "3:S1", "4:G1", "5:G2", "6:S2", "7:S2", "8:D2"],
            },
            pins={"1": "DRAIN", "2": "BM", "3": "BM", "4": "OD", "5": "OC", "6": "GND", "7": "GND", "8": "DRAIN"},
            value="8205A",
            pinout_source="LCSC C181100（8205A TSSOP-8）原厂手册：docs/datasheets/8205A_HKT_C181100.md",
        ),
        Part(id="R3", symbol="RES", pins={"1": "PROG", "2": "GND"}, value="2.4k"),
        Part(id="R8", symbol="RES", pins={"1": "CHRG_K", "2": "CHRG"}, value="1k"),
        Part(id="R9", symbol="RES", pins={"1": "STDBY_K", "2": "STDBY"}, value="1k"),
        Part(id="R10", symbol="RES", pins={"1": "VDD_DW", "2": "VBAT"}, value="330"),
        Part(id="R11", symbol="RES", pins={"1": "CSI", "2": "GND"}, value="1k"),
        Part(id="C2", symbol="CAP", pins={"1": "VBUS", "2": "GND"}, value="10uF"),
        Part(id="C3", symbol="CAP", pins={"1": "VBAT", "2": "GND"}, value="10uF"),
        Part(id="C5", symbol="CAP", pins={"1": "VDD_DW", "2": "GND"}, value="0.1uF"),
        Part(id="LED1", symbol="LED", pins={"1": "VBAT", "2": "CHRG_K"}, value="RED"),
        Part(id="LED2", symbol="LED", pins={"1": "VBAT", "2": "STDBY_K"}, value="RED"),
    ),
    powers={"VBAT": "up", "VDD_DW": "up", "VBUS": "up", "GND": "down"},
    place={"J2": [300, 800, 0], "U2": [500, 800, 0], "U3": [700, 800, 0], "Q1": [900, 800, 0], "R3": [1100, 800, 0], "R8": [1300, 800, 0], "R9": [1500, 800, 0], "R10": [1700, 800, 0], "R11": [1900, 800, 0], "C2": [2100, 800, 0], "C3": [2300, 800, 0], "C5": [2500, 800, 0], "LED1": [2700, 800, 0], "LED2": [2900, 800, 0]},
    wires=(
        {"net": "BM", "points": [[320, 800], [330, 800]]},
        {"net": "BM", "points": [[330, 800], [330, 880]]},
        {"net": "BM", "points": [[745, 810], [760, 810]]},
        {"net": "BM", "points": [[760, 810], [760, 880]]},
        {"net": "BM", "points": [[860, 795], [845, 795]]},
        {"net": "BM", "points": [[845, 795], [845, 880]]},
        {"net": "BM", "points": [[940, 785], [950, 785]]},
        {"net": "BM", "points": [[950, 785], [950, 880]]},
        {"net": "BM", "points": [[330, 880], [760, 880]]},
        {"net": "BM", "points": [[760, 880], [845, 880]]},
        {"net": "BM", "points": [[845, 880], [950, 880]]},
        {"net": "CHRG", "points": [[445, 815], [420, 815]]},
        {"net": "CHRG", "points": [[420, 815], [420, 720]]},
        {"net": "CHRG", "points": [[1320, 800], [1330, 800]]},
        {"net": "CHRG", "points": [[1330, 800], [1330, 720]]},
        {"net": "CHRG", "points": [[420, 720], [1330, 720]]},
        {"net": "CHRG_K", "points": [[1280, 800], [1270, 800]]},
        {"net": "CHRG_K", "points": [[1270, 800], [1270, 900]]},
        {"net": "CHRG_K", "points": [[2720, 800], [2730, 800]]},
        {"net": "CHRG_K", "points": [[2730, 800], [2730, 900]]},
        {"net": "CHRG_K", "points": [[1270, 900], [2730, 900]]},
        {"net": "CSI", "points": [[745, 790], [755, 790]]},
        {"net": "CSI", "points": [[755, 790], [755, 700]]},
        {"net": "CSI", "points": [[1880, 800], [1870, 800]]},
        {"net": "CSI", "points": [[1870, 800], [1870, 700]]},
        {"net": "CSI", "points": [[755, 700], [1870, 700]]},
        {"net": "DRAIN", "points": [[860, 785], [850, 785]]},
        {"net": "DRAIN", "points": [[850, 785], [850, 920]]},
        {"net": "DRAIN", "points": [[940, 815], [965, 815]]},
        {"net": "DRAIN", "points": [[965, 815], [965, 920]]},
        {"net": "DRAIN", "points": [[850, 920], [965, 920]]},
        {"net": "GND", "points": [[445, 795], [430, 795]]},
        {"net": "GND", "points": [[430, 795], [430, 680]]},
        {"net": "GND", "points": [[445, 785], [435, 785]]},
        {"net": "GND", "points": [[435, 785], [435, 680]]},
        {"net": "GND", "points": [[860, 815], [835, 815]]},
        {"net": "GND", "points": [[835, 815], [835, 680]]},
        {"net": "GND", "points": [[940, 805], [960, 805]]},
        {"net": "GND", "points": [[960, 805], [960, 680]]},
        {"net": "GND", "points": [[1120, 800], [1130, 800]]},
        {"net": "GND", "points": [[1130, 800], [1130, 680]]},
        {"net": "GND", "points": [[1920, 800], [1930, 800]]},
        {"net": "GND", "points": [[1930, 800], [1930, 680]]},
        {"net": "GND", "points": [[2120, 800], [2130, 800]]},
        {"net": "GND", "points": [[2130, 800], [2130, 680]]},
        {"net": "GND", "points": [[2320, 800], [2330, 800]]},
        {"net": "GND", "points": [[2330, 800], [2330, 680]]},
        {"net": "GND", "points": [[2520, 800], [2530, 800]]},
        {"net": "GND", "points": [[2530, 800], [2530, 680]]},
        {"net": "GND", "points": [[430, 680], [435, 680]]},
        {"net": "GND", "points": [[435, 680], [835, 680]]},
        {"net": "GND", "points": [[835, 680], [960, 680]]},
        {"net": "GND", "points": [[960, 680], [1130, 680]]},
        {"net": "GND", "points": [[1130, 680], [1930, 680]]},
        {"net": "GND", "points": [[1930, 680], [2130, 680]]},
        {"net": "GND", "points": [[2130, 680], [2330, 680]]},
        {"net": "GND", "points": [[2330, 680], [2530, 680]]},
        {"net": "GND", "points": [[2530, 680], [2560, 680]]},
        {"net": "OC", "points": [[655, 800], [640, 800]]},
        {"net": "OC", "points": [[640, 800], [640, 940]]},
        {"net": "OC", "points": [[860, 805], [840, 805]]},
        {"net": "OC", "points": [[840, 805], [840, 940]]},
        {"net": "OC", "points": [[640, 940], [840, 940]]},
        {"net": "OD", "points": [[655, 790], [645, 790]]},
        {"net": "OD", "points": [[645, 790], [645, 660]]},
        {"net": "OD", "points": [[940, 795], [955, 795]]},
        {"net": "OD", "points": [[955, 795], [955, 660]]},
        {"net": "OD", "points": [[645, 660], [955, 660]]},
        {"net": "PROG", "points": [[555, 785], [565, 785]]},
        {"net": "PROG", "points": [[565, 785], [565, 960]]},
        {"net": "PROG", "points": [[1080, 800], [1070, 800]]},
        {"net": "PROG", "points": [[1070, 800], [1070, 960]]},
        {"net": "PROG", "points": [[565, 960], [1070, 960]]},
        {"net": "STDBY", "points": [[555, 805], [575, 805]]},
        {"net": "STDBY", "points": [[575, 805], [575, 640]]},
        {"net": "STDBY", "points": [[1520, 800], [1530, 800]]},
        {"net": "STDBY", "points": [[1530, 800], [1530, 640]]},
        {"net": "STDBY", "points": [[575, 640], [1530, 640]]},
        {"net": "STDBY_K", "points": [[1480, 800], [1470, 800]]},
        {"net": "STDBY_K", "points": [[1470, 800], [1470, 980]]},
        {"net": "STDBY_K", "points": [[2920, 800], [2930, 800]]},
        {"net": "STDBY_K", "points": [[2930, 800], [2930, 980]]},
        {"net": "STDBY_K", "points": [[1470, 980], [2930, 980]]},
        {"net": "VBAT", "points": [[280, 800], [270, 800]]},
        {"net": "VBAT", "points": [[270, 800], [270, 620]]},
        {"net": "VBAT", "points": [[445, 805], [425, 805]]},
        {"net": "VBAT", "points": [[425, 805], [425, 620]]},
        {"net": "VBAT", "points": [[1720, 800], [1730, 800]]},
        {"net": "VBAT", "points": [[1730, 800], [1730, 620]]},
        {"net": "VBAT", "points": [[2280, 800], [2270, 800]]},
        {"net": "VBAT", "points": [[2270, 800], [2270, 620]]},
        {"net": "VBAT", "points": [[2680, 800], [2670, 800]]},
        {"net": "VBAT", "points": [[2670, 800], [2670, 620]]},
        {"net": "VBAT", "points": [[2880, 800], [2870, 800]]},
        {"net": "VBAT", "points": [[2870, 800], [2870, 620]]},
        {"net": "VBAT", "points": [[270, 620], [425, 620]]},
        {"net": "VBAT", "points": [[425, 620], [1730, 620]]},
        {"net": "VBAT", "points": [[1730, 620], [2270, 620]]},
        {"net": "VBAT", "points": [[2270, 620], [2670, 620]]},
        {"net": "VBAT", "points": [[2670, 620], [2870, 620]]},
        {"net": "VBAT", "points": [[2870, 620], [2930, 620]]},
        {"net": "VBUS", "points": [[555, 795], [570, 795]]},
        {"net": "VBUS", "points": [[570, 795], [570, 1000]]},
        {"net": "VBUS", "points": [[555, 815], [580, 815]]},
        {"net": "VBUS", "points": [[580, 815], [580, 1000]]},
        {"net": "VBUS", "points": [[2080, 800], [2070, 800]]},
        {"net": "VBUS", "points": [[2070, 800], [2070, 1000]]},
        {"net": "VBUS", "points": [[570, 1000], [580, 1000]]},
        {"net": "VBUS", "points": [[580, 1000], [2070, 1000]]},
        {"net": "VBUS", "points": [[2070, 1000], [2135, 1000]]},
        {"net": "VDD_DW", "points": [[655, 810], [635, 810]]},
        {"net": "VDD_DW", "points": [[635, 810], [635, 600]]},
        {"net": "VDD_DW", "points": [[1680, 800], [1670, 800]]},
        {"net": "VDD_DW", "points": [[1670, 800], [1670, 600]]},
        {"net": "VDD_DW", "points": [[2480, 800], [2470, 800]]},
        {"net": "VDD_DW", "points": [[2470, 800], [2470, 600]]},
        {"net": "VDD_DW", "points": [[635, 600], [1670, 600]]},
        {"net": "VDD_DW", "points": [[1670, 600], [2470, 600]]},
        {"net": "VDD_DW", "points": [[2470, 600], [2540, 600]]},
    ),
    flags=(
        {"net": "GND", "at": [2560, 680], "kind": "down"},
        {"net": "VBAT", "at": [2930, 620], "kind": "up"},
        {"net": "VBUS", "at": [2135, 1000], "kind": "up"},
        {"net": "VDD_DW", "at": [2540, 600], "kind": "up"},
    ),
    expect={"decoupling": True},
)

FRAGMENTS: dict[str, Fragment] = {USB_C.key: USB_C, LIION.key: LIION}

# 还没录入的块登记在这里，select_blocks 会带着说明报错。
# 现在两块都录了，留空是刻意保留的扩展点。
PENDING_BLOCKS: dict[str, str] = {}


def select_blocks(ir: DesignIR) -> list[str]:
    """按 IR 的供电方式选块。"""
    if ir.power.source is PowerSource.USB_C:
        return ["power.usb_c"]
    if ir.power.source is PowerSource.LIION:
        return ["power.liion"]
    if ir.power.source is PowerSource.BOTH:
        return ["power.usb_c", "power.liion"]
    return []


def _merge(fragments: list[Fragment]) -> tuple[list[Part], list[str], dict[str, str], dict[str, Any]]:
    parts: list[Part] = []
    titles: list[str] = []
    powers: dict[str, str] = {}
    expect: dict[str, Any] = {}
    seen: set[str] = set()

    for fragment in fragments:
        for part in fragment.parts:
            if part.id in seen:
                raise UnsupportedBlock(f"两个块占用了同一个位号 {part.id}，需要先改位号规则")
            seen.add(part.id)
            parts.append(part)
        titles.append(fragment.title)
        for net, direction in fragment.powers.items():
            if net in powers and powers[net] != direction:
                raise UnsupportedBlock(f"电源网络 {net} 的方向冲突：{powers[net]} / {direction}")
            powers[net] = direction
        expect.update(fragment.expect)

    return parts, titles, powers, expect


def emit(ir: DesignIR, name: str = "boardrev") -> dict[str, Any]:
    """IR → design.json 的 dict。调用前会校验 IR。"""
    problems = ir.validate()
    if problems:
        raise ValueError("需求 IR 校验失败：\n" + "\n".join(problems))

    keys = select_blocks(ir)
    fragments = [FRAGMENTS[key] for key in keys]
    parts, titles, powers, expect = _merge(fragments)

    place: dict[str, list[int]] = {}
    wires: list[dict[str, Any]] = []
    flags: list[dict[str, Any]] = []
    for fragment in fragments:
        place.update(fragment.place)
        wires.extend(fragment.wires)
        flags.extend(fragment.flags)

    design: dict[str, Any] = {
        "name": name,
        "notes": [f"由 boardrev 生成；块：{'、'.join(keys)}"],
        "parts": [part.as_design() for part in parts],
        "blocks": [{"title": title, "parts": [p.id for p in f.parts]} for title, f in zip(titles, fragments)],
        "powers": powers,
        "expect": expect,
        "pcb": False,
        "sch": {"place": place, "wires": wires, "flags": flags},
    }
    return design


def write(ir: DesignIR, path: str | Path, name: str = "boardrev") -> Path:
    """把 design.json 写到磁盘，返回路径。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(emit(ir, name=name), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    return target
