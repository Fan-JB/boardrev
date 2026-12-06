"""USB-C 5V 受电块。

最小可用的一块：接口、两颗 CC 下拉、输入去耦。它的存在是为了让"供电"
这件事在块图上有明确的责任人——后续所有需要 5V 的块，都从它这里取电。
"""

from __future__ import annotations

from .base import BlockDef, PowerPort

POWER_USB_C = BlockDef(
    key="power.usb_c",
    name="USB-C 5V 受电",
    provides_power=(
        PowerPort(
            name="vbus",
            voltage=5.0,
            current_typ_ma=0.0,
            current_peak_ma=500.0,
            source_note="USB 2.0 默认供电上限 500mA，未做 PD 协商",
        ),
    ),
    parts=(
        "C165948",  # Type-C 16P 母座
        "C23186",   # 5.1kΩ CC 下拉 ×2
        "C19702",   # 10µF 输入去耦
    ),
    checks=(
        "power.cc_pulldown",        # CC1/CC2 必须各有 5.1k 下拉
        "power.input_decoupling",   # VBUS 必须有去耦
    ),
    limits=(
        "仅支持 5V 受电，不支持 PD 高压协商",
        "不提供电池充放电能力，需要电池时改用 power.liion",
    ),
)
