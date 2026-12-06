"""数值与封装的小工具。

只处理规则里实际出现的写法（5.1kΩ、10uF、C0603 之类），不做通用单位库。
认不出来的值返回 None，由规则决定怎么处理——宁可漏报，也不要瞎猜。
"""

from __future__ import annotations

import re

_RESISTANCE = re.compile(r"^\s*([\d.]+)\s*([kKM]?)\s*(?:Ω|ohm|Ohm|R)?\s*$")
_RESISTANCE_MULT = {"": 1.0, "k": 1e3, "K": 1e3, "M": 1e6}

_CAPACITANCE = re.compile(r"^\s*([\d.]+)\s*([pnuµmμPNUΜ]?)\s*[Ff]?\s*$")
_CAPACITANCE_MULT = {"p": 1e-6, "n": 1e-3, "u": 1.0, "µ": 1.0, "μ": 1.0, "m": 1e3}  # 结果单位：µF

# 片式陶瓷电容常用的英制封装代号。钽电容、铝电解一般不在这个列表里。
_CERAMIC_PACKAGE = re.compile(
    r"^(?:C|CAP|MLCC)?[-_]?(0201|0402|0603|0805|1206|1210|1812)$", re.IGNORECASE
)


def parse_resistance(text: str) -> float | None:
    """把 5.1kΩ / 100R / 2.4k 解析成欧姆。"""
    match = _RESISTANCE.match(text)
    if not match:
        return None
    number, unit = match.groups()
    try:
        return float(number) * _RESISTANCE_MULT[unit]
    except (KeyError, ValueError):
        return None


def parse_capacitance(text: str) -> float | None:
    """把 10uF / 0.1µF / 10nF 解析成微法。"""
    match = _CAPACITANCE.match(text)
    if not match:
        return None
    number, unit = match.groups()
    multiplier = _CAPACITANCE_MULT.get(unit.lower(), 1.0)
    try:
        return float(number) * multiplier
    except ValueError:
        return None


def is_ceramic_package(package: str) -> bool:
    """按封装代号判断是否为片式陶瓷电容。

    这是启发式判断：真正的介质类型要看器件参数，封装只能提供线索。
    规则输出里要把这一点说清楚，避免让用户以为已经确认过介质。
    """
    return bool(_CERAMIC_PACKAGE.match(package.strip()))
