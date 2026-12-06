"""锂电池充电与保护块。

这块是从练习板上验证过的电路沉淀下来的：TP4056 负责充电，DW01A 加 8205A
负责过充过放保护。练习板上漏掉的 330Ω 与 0.1µF RC 在这里被写成了自检项，
就是为了让同一类错误不会再出现第二次。
"""

from __future__ import annotations

from .base import BlockDef, PowerPort

POWER_LIION = BlockDef(
    key="power.liion",
    name="单节锂电池充电与保护",
    consumes_power=(
        PowerPort(
            name="vbus",
            voltage=5.0,
            current_typ_ma=500.0,
            current_peak_ma=500.0,
            source_note="TP4056 线性充电，PROG=2.4kΩ 时恒流 500mA",
        ),
    ),
    provides_power=(
        PowerPort(
            name="vbat",
            voltage=3.7,
            current_typ_ma=0.0,
            current_peak_ma=1000.0,
            source_note="单节锂电 3.0–4.2V，8205A 保护后输出",
        ),
    ),
    parts=(
        "C16581",    # TP4056 ESOP-8
        "C2927799",  # DW01A SOT-23-6
        "C181100",   # 8205A TSSOP-8
        "C22940",    # 2.4kΩ PROG
        "C19702",    # 10µF 去耦
    ),
    checks=(
        "power.prog_resistor",     # PROG 电阻存在且与目标电流匹配
        "power.protection_chain",  # 必须有 DW01A + 8205A，不能裸接电芯
        "power.vdd_rc",            # VDD 必须有 330Ω + 0.1µF
        "power.charge_led",        # CHRG/STDBY 指示电路完整
    ),
    limits=(
        "仅支持单节电芯",
        "充电电流上限 1000mA，散热受限时建议不超过 500mA",
        "线性充电，输入与电池压差大时发热明显",
    ),
)
