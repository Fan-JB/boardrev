"""块 → design.json。

这一层只做一件事：把"选中的块"翻译成官方 easyeda-eprj3-skill 认识的
`design.json`。格式的细节（符号、坐标、导线）不在我们这里生成，交给官方
写入器；我们只保证电路定义和一块经过验证的版面。

为什么版面也写死在块里：官方明确不做原理图自动布局（`docs/ai-layout.md`），
而"块"的定义就是"一份经过验证的电路模块"。所以每个块的符号位置和导线
在录入时人工排一次、跑过 lint 100 分，之后原样复用。这不是自动布局，
是模板。

当前只录入 `power.usb_c`。锂电块要等 8205A 的引脚编号核实后再录，
不凭记忆写真实芯片的引脚。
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

FRAGMENTS: dict[str, Fragment] = {USB_C.key: USB_C}

# 锂电块还没有电路片段：8205A 的引脚编号在厂商之间不一致，
# 必须按 LCSC C181100 的实际数据手册核对后才能录入。
PENDING_BLOCKS: dict[str, str] = {
    "power.liion": "锂电块的电路片段尚未录入：需要先按 C181100 的数据手册核对 8205A 引脚",
}


def select_blocks(ir: DesignIR) -> list[str]:
    """按 IR 的供电方式选块。"""
    if ir.power.source is PowerSource.USB_C:
        return ["power.usb_c"]
    if ir.power.source in (PowerSource.LIION, PowerSource.BOTH):
        raise UnsupportedBlock(PENDING_BLOCKS["power.liion"])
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
        encoding="utf-8",
    )
    return target
