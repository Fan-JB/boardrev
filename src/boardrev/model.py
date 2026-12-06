"""板级网表模型。

规则层不读原理图，只读这张表：有哪些器件、每个引脚落在哪个网络。
把"读工程"和"判对错"分开，规则才能被单元测试反复验证，也才能在不同
来源的工程上复用——不管网表是 easyeda-cli 导出的，还是手写的。

网络名沿用工程里的命名（VBAT、CC1、TRI 之类）。规则只在必要时依赖命名，
并且把这种依赖写在规则的说明里，避免变成"猜网名"。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# (位号, 引脚号或引脚名)
Pin = tuple[str, str]


# 规则用到的引脚名 → 数据手册上的引脚编号。
# 只收录当前块库覆盖的器件。新增器件时必须同时补齐这里和规则里引用的出处，
# 否则规则会在新器件上静默失效。
PIN_MAP: dict[str, dict[str, str]] = {
    "DW01A": {
        "OD": "1",
        "CSI": "2",
        "OC": "3",
        "TD": "4",
        "VDD": "5",
        "VSS": "6",
    },
    "TP4056": {
        "TEMP": "1",
        "PROG": "2",
        "GND": "3",
        "VCC": "4",
        "BAT": "5",
        "STDBY": "6",
        "CHRG": "7",
        "CE": "8",
    },
    "TLC555": {
        "GND": "1",
        "TRIG": "2",
        "OUT": "3",
        "RESET": "4",
        "CONT": "5",
        "THRES": "6",
        "DISCH": "7",
        "VDD": "8",
    },
}


def pin_map_for(part: str) -> dict[str, str] | None:
    """按型号前缀找引脚映射，如 TLC555QDRG4 → TLC555 的映射。"""
    upper = part.upper()
    for key, mapping in PIN_MAP.items():
        if upper.startswith(key):
            return mapping
    return None


@dataclass(frozen=True)
class Component:
    """一个器件。kind 用 resistor / capacitor / ic / led / connector / other。"""

    ref: str
    value: str = ""
    part: str = ""
    package: str = ""
    kind: str = "other"

    @property
    def is_resistor(self) -> bool:
        return self.kind == "resistor"

    @property
    def is_capacitor(self) -> bool:
        return self.kind == "capacitor"


@dataclass
class Board:
    components: dict[str, Component] = field(default_factory=dict)
    nets: dict[str, set[Pin]] = field(default_factory=dict)
    # 网络的工作电压范围（伏）：net → (最低, 最高)。网表里没有电压，
    # 也不从网名去猜；需要按电压判定的规则在拿不到范围时保持沉默。
    voltages: dict[str, tuple[float, float]] = field(default_factory=dict)

    def set_rail(self, net: str, low: float, high: float) -> None:
        """标注一个网络的工作电压范围。"""
        self.voltages[net] = (low, high)

    def rail_range(self, net: str | None) -> tuple[float, float] | None:
        """返回网络的工作电压范围；没有标注返回 None。"""
        if not net:
            return None
        return self.voltages.get(net)

    def add(self, component: Component) -> Component:
        self.components[component.ref] = component
        return component

    def connect(self, net: str, ref: str, pin: str) -> None:
        """把一个引脚接到网络。引脚可以是引脚名，也可以直接是引脚号。"""
        component = self.components.get(ref)
        if component is None:
            raise KeyError(f"未知位号 {ref!r}，请先 add 器件")
        self.nets.setdefault(net, set()).add((ref, self._resolve_pin(component, pin)))

    def _resolve_pin(self, component: Component, pin: str) -> str:
        mapping = pin_map_for(component.part)
        if mapping and pin in mapping:
            return mapping[pin]
        return pin

    def net_of(self, ref: str, pin: str) -> str | None:
        """返回位号某引脚所在的网络名；未连接返回 None。"""
        component = self.components.get(ref)
        if component is None:
            return None
        resolved = self._resolve_pin(component, pin)
        for name, pins in self.nets.items():
            if (ref, resolved) in pins:
                return name
        return None

    def pins_of(self, net: str) -> frozenset[Pin]:
        return frozenset(self.nets.get(net, set()))

    def components_on(self, net: str) -> set[str]:
        return {ref for ref, _ in self.nets.get(net, set())}

    def by_part(self, prefix: str) -> list[Component]:
        upper = prefix.upper()
        return [c for c in self.components.values() if c.part.upper().startswith(upper)]

    def by_kind(self, kind: str) -> list[Component]:
        return [c for c in self.components.values() if c.kind == kind]

    def resistor_on(self, net: str) -> list[Component]:
        return [
            self.components[ref]
            for ref in self.components_on(net)
            if self.components[ref].is_resistor
        ]

    def capacitor_on(self, net: str) -> list[Component]:
        return [
            self.components[ref]
            for ref in self.components_on(net)
            if self.components[ref].is_capacitor
        ]

    def other_end(self, net: str, ref: str) -> str | None:
        """两引脚器件（电阻、电容）另一端所在的网络。多于两个网络时返回 None。"""
        nets = [name for name, pins in self.nets.items() if any(r == ref for r, _ in pins)]
        remaining = [name for name in nets if name != net]
        return remaining[0] if len(remaining) == 1 else None

    @staticmethod
    def is_ground(net: str | None) -> bool:
        return bool(net) and net.upper().startswith("GND")
