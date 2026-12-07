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

    def to_dict(self) -> dict:
        """序列化成 `from_dict` 能吃回去的结构，方便存档与对照。

        引脚按位号和引脚名排序，保证同一张网表每次导出的文件逐字节一致——
        案例要"同一输入重跑结果一致"，这一条是前提。
        """
        components: dict[str, dict] = {}
        for ref in sorted(self.components):
            item = self.components[ref]
            components[ref] = {
                "value": item.value,
                "part": item.part,
                "package": item.package,
                "kind": item.kind,
            }
        nets = {
            net: [[ref, pin] for ref, pin in sorted(pins)]
            for net, pins in sorted(self.nets.items())
        }
        voltages = {
            net: [low, high] for net, (low, high) in sorted(self.voltages.items())
        }
        return {"components": components, "nets": nets, "voltages": voltages}

    @classmethod
    def from_dict(cls, data: dict) -> "Board":
        """从 JSON 结构还原一张网表。

        结构：

            {
              "components": {"R1": {"value": "5.1kΩ", "kind": "resistor"}},
              "nets": {"CC1": [["J1", "A5"], ["R1", "1"]]},
              "voltages": {"VBAT": [2.4, 4.2]}
            }

        引脚必须写成 `[位号, 引脚]` 的两元组；位号里本来就可能带连字符，
        所以不接受 "R1-1" 这种拼起来的字符串，避免解析歧义。
        """
        if not isinstance(data, dict):
            raise ValueError("board 必须是一个对象")

        board = cls()
        components = data.get("components") or {}
        if not isinstance(components, dict):
            raise ValueError("components 必须是 {位号: 描述} 的对象")

        allowed = {"value", "part", "package", "kind"}
        for ref, spec in components.items():
            if isinstance(spec, str):
                spec = {"value": spec}
            if not isinstance(spec, dict):
                raise ValueError(f"器件 {ref} 的描述必须是对象或字符串")
            unknown = set(spec) - allowed
            if unknown:
                raise ValueError(f"器件 {ref} 有未知字段：{', '.join(sorted(unknown))}")
            board.add(Component(ref=str(ref), **spec))

        nets = data.get("nets") or {}
        if not isinstance(nets, dict):
            raise ValueError("nets 必须是 {网络名: 引脚列表} 的对象")
        for net, pins in nets.items():
            for item in pins:
                if not isinstance(item, (list, tuple)) or len(item) != 2:
                    raise ValueError(
                        f"网络 {net} 的引脚必须写成 [位号, 引脚]，收到 {item!r}"
                    )
                ref, pin = item
                board.connect(str(net), str(ref), str(pin))

        voltages = data.get("voltages") or {}
        if not isinstance(voltages, dict):
            raise ValueError("voltages 必须是 {网络名: [最低, 最高]} 的对象")
        for net, span in voltages.items():
            if not isinstance(span, (list, tuple)) or len(span) != 2:
                raise ValueError(f"电压范围 {net} 必须写成 [最低, 最高]")
            low, high = float(span[0]), float(span[1])
            if low > high:
                raise ValueError(f"电压范围 {net} 的最低值大于最高值")
            board.set_rail(str(net), low, high)

        return board

    @staticmethod
    def is_ground(net: str | None) -> bool:
        return bool(net) and net.upper().startswith("GND")
