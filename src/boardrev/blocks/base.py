"""功能块接口定义。

一个功能块 = 一份经过验证的电路模块，不是模型临场生成的。块库的覆盖范围
决定了工具能生成什么：要扩品类，是加块，不是改架构。

每个块必须把"对外接口"和"资源占用"说清楚，装配逻辑只依赖这些声明，
不需要读原理图细节。这是整个系统能做到确定性的前提。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Bus(str, Enum):
    """功能块对外暴露或占用的总线。"""

    I2C = "i2c"
    SPI = "spi"
    UART = "uart"
    GPIO = "gpio"
    ANALOG = "analog"


@dataclass(frozen=True)
class PowerPort:
    """电源端口。

    电流必须给出典型值和峰值，并注明数据来源。没有来源的电流等于编的，
    算出来的续航也就没有意义。
    """

    name: str
    voltage: float
    current_typ_ma: float
    current_peak_ma: float
    source_note: str = ""


@dataclass(frozen=True)
class BusPort:
    name: str
    bus: Bus
    address: int | None = None  # I2C 设备地址


@dataclass
class BlockDef:
    key: str
    name: str
    provides_power: tuple[PowerPort, ...] = ()
    consumes_power: tuple[PowerPort, ...] = ()
    buses: tuple[BusPort, ...] = ()
    gpio_pins: int = 0
    parts: tuple[str, ...] = ()   # 真实 LCSC 编号，必须可采购
    checks: tuple[str, ...] = ()  # 该块自带的自检规则名
    limits: tuple[str, ...] = ()  # 已知限制，装配时据此拒绝非法组合

    def validate(self) -> list[str]:
        """检查块定义本身是否完整。块库的质量直接决定生成结果的质量。"""
        errors: list[str] = []

        if not self.key or "." not in self.key:
            errors.append(f"块 {self.key!r} 的 key 应形如 类别.名称")
        if not self.name:
            errors.append(f"块 {self.key!r} 缺少名称")

        for port in self.consumes_power:
            if not port.source_note:
                errors.append(f"块 {self.key!r} 的电源端口 {port.name} 缺少电流数据来源")
            if port.current_peak_ma < port.current_typ_ma:
                errors.append(f"块 {self.key!r} 的电源端口 {port.name} 峰值电流小于典型值")

        for port in self.provides_power:
            if port.voltage <= 0:
                errors.append(f"块 {self.key!r} 的输出端口 {port.name} 电压非法")

        for pin in self.parts:
            if not (pin.startswith("C") and pin[1:].isdigit()):
                errors.append(f"块 {self.key!r} 的器件编号 {pin!r} 不是合法的 LCSC 编号")

        return errors

    def total_current_typ_ma(self) -> float:
        return sum(port.current_typ_ma for port in self.consumes_power)

    def total_current_peak_ma(self) -> float:
        return sum(port.current_peak_ma for port in self.consumes_power)
