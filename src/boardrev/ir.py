"""需求 IR。

IR（中间表示）是自然语言与电路之间的那一层，也是整个系统的支点：
它让"许愿"变得可校验、可复现、可 diff。

一次改版的本质，就是两份 IR 的差异比较：改了哪个字段，就意味着块图上
哪一部分要重做，其余部分原样保留。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class PowerSource(str, Enum):
    """供电方式。"""

    USB_C = "usb_c"
    LIION = "liion"
    BOTH = "both"


class BusType(str, Enum):
    """外设总线类型。"""

    I2C = "i2c"
    SPI = "spi"
    UART = "uart"
    GPIO = "gpio"
    ANALOG = "analog"


@dataclass
class Battery:
    capacity_mah: int
    runtime_days: float | None = None

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.capacity_mah <= 0:
            errors.append("电池容量必须为正数")
        if self.runtime_days is not None and self.runtime_days <= 0:
            errors.append("续航天数必须为正数")
        return errors


@dataclass
class PowerSpec:
    source: PowerSource
    battery: Battery | None = None

    def validate(self) -> list[str]:
        errors: list[str] = []
        needs_battery = self.source in (PowerSource.LIION, PowerSource.BOTH)
        if needs_battery and self.battery is None:
            errors.append(f"供电方式为 {self.source.value}，但缺少电池参数")
        if not needs_battery and self.battery is not None:
            errors.append("供电方式为 USB 供电，却给出了电池参数")
        if self.battery is not None:
            errors.extend(self.battery.validate())
        return errors


@dataclass
class Peripheral:
    type: str
    bus: BusType
    required: bool = True
    attrs: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.type.strip():
            errors.append("外设缺少类型标识")
        return errors


@dataclass
class Constraints:
    cost_cny_max: float | None = None
    board_size_mm: tuple[int, int] | None = None

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.cost_cny_max is not None and self.cost_cny_max <= 0:
            errors.append("成本上限必须为正数")
        if self.board_size_mm is not None:
            width, height = self.board_size_mm
            if width <= 0 or height <= 0:
                errors.append("板子尺寸必须为正数")
        return errors


@dataclass
class DesignIR:
    intent: str
    power: PowerSpec
    peripherals: list[Peripheral]
    constraints: Constraints = field(default_factory=Constraints)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.intent.strip():
            errors.append("缺少意图描述")
        errors.extend(self.power.validate())
        for peripheral in self.peripherals:
            errors.extend(peripheral.validate())
        errors.extend(self.constraints.validate())
        errors.extend(self._validate_i2c_addresses())
        return errors

    def _validate_i2c_addresses(self) -> list[str]:
        """同一条 I2C 总线上不允许出现重复地址。"""
        errors: list[str] = []
        seen: dict[int, str] = {}
        for peripheral in self.peripherals:
            if peripheral.bus is not BusType.I2C:
                continue
            address = peripheral.attrs.get("address")
            if address is None:
                continue
            if address in seen:
                errors.append(
                    f"I2C 地址 0x{address:02X} 被 {seen[address]} 和 {peripheral.type} 同时占用"
                )
            else:
                seen[address] = peripheral.type
        return errors

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["power"]["source"] = self.power.source.value
        for item, peripheral in zip(data["peripherals"], self.peripherals):
            item["bus"] = peripheral.bus.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DesignIR":
        power_data = data["power"]
        battery_data = power_data.get("battery")
        battery = Battery(**battery_data) if battery_data else None
        return cls(
            intent=data["intent"],
            power=PowerSpec(
                source=PowerSource(power_data["source"]),
                battery=battery,
            ),
            peripherals=[
                Peripheral(
                    type=item["type"],
                    bus=BusType(item["bus"]),
                    required=item.get("required", True),
                    attrs=item.get("attrs", {}),
                )
                for item in data.get("peripherals", [])
            ],
            constraints=Constraints(**data.get("constraints", {})),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    sample = DesignIR(
        intent="桌面温湿度小屏",
        power=PowerSpec(source=PowerSource.USB_C),
        peripherals=[
            Peripheral(type="temp_humidity", bus=BusType.I2C, attrs={"address": 0x44}),
            Peripheral(type="display", bus=BusType.SPI, attrs={"size_inch": 1.3}),
        ],
        constraints=Constraints(cost_cny_max=25.0, board_size_mm=(50, 40)),
    )

    problems = sample.validate()
    print("校验通过" if not problems else "校验失败：\n" + "\n".join(problems))
    print(sample.to_json())
