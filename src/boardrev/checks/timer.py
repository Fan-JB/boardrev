"""定时器类规则。

555 的三条问题都来自同一个缺口：网表只说"谁连到谁"，不说"电压多少、
负载多大"。所以这几条规则要么需要调用方标注电源范围（`Board.set_rail`），
要么要按手册自己算一遍。两边都缺的时候规则保持沉默，不猜。

三条规则的共同出处是 TI TLC555 数据手册 SLFS043K：
§5.3 推荐工作条件、§6.3.2 无稳态公式、§7.3 电源建议。
"""

from __future__ import annotations

from ..model import Board
from .base import Finding, Severity, rule
from .util import parse_resistance

# 硅三极管基极-发射极导通压降的工程近似。真正的 Vbe 随电流变化，
# 这里的判定只需要确认"钳位点远低于阈值"，0.7V 足够；规则说明里要写明。
VBE = 0.7

_TIMER_PARTS = ("TLC555", "LMC555", "ICM7555", "NE555")


def _timers(board: Board) -> list:
    found = []
    for part in _TIMER_PARTS:
        found.extend(board.by_part(part))
    return found


def min_supply(part: str) -> tuple[float, str] | None:
    """按型号后缀取数据手册的最低供电电压。

    TLC555 的四个温度等级下限不同（C 2V、I 3V、Q 5V、M 5V），
    后缀不写清楚就返回 None——猜错等级比不判更糟。
    """
    upper = part.upper()
    if upper.startswith("TLC555"):
        grade = upper[6:7]
        table = {
            "C": (2.0, "C 级，0~70°C"),
            "I": (3.0, "I 级，−40~85°C"),
            "Q": (5.0, "Q 级，−40~125°C"),
            "M": (5.0, "M 级，−55~125°C"),
        }
        return table.get(grade)
    if upper.startswith(("LMC555", "ICM7555")):
        return (2.0, "CMOS 555")
    if upper.startswith("NE555"):
        return (4.5, "双极型 555")
    return None


def _timing_net(board: Board, ic) -> str | None:
    for pin in ("TRIG", "THRES"):
        net = board.net_of(ic.ref, pin)
        if net:
            return net
    return None


def _charge_resistance(board: Board, ic, timing_net: str) -> float | None:
    """VDD → DISCH → 定时节点 的充电电阻之和（欧姆）。"""
    vdd = board.net_of(ic.ref, "VDD")
    disch = board.net_of(ic.ref, "DISCH")
    if not vdd or not disch:
        return None

    to_vdd = None
    to_timing = None
    for ref in board.components_on(disch):
        component = board.components[ref]
        if not component.is_resistor:
            continue
        other = board.other_end(disch, ref)
        ohm = parse_resistance(component.value)
        if other == vdd:
            to_vdd = ohm
        elif other == timing_net:
            to_timing = ohm

    if not to_vdd or not to_timing:
        return None
    return to_vdd + to_timing


def _base_loads(board: Board, timing_net: str) -> list[tuple[str, float, str]]:
    """定时节点经电阻接到三极管基极的负载：[(电阻位号, 阻值, 晶体管位号)]。"""
    loads: list[tuple[str, float, str]] = []
    for ref in board.components_on(timing_net):
        component = board.components[ref]
        if not component.is_resistor:
            continue
        ohm = parse_resistance(component.value)
        if ohm is None:
            continue
        base_net = board.other_end(timing_net, ref)
        if not base_net:
            continue
        for target, pin in sorted(board.pins_of(base_net)):
            if target == ref:
                continue
            if pin.upper() in {"B", "BASE"}:
                loads.append((ref, ohm, target))
    return loads


@rule(
    id="timer.supply_grade",
    title="555 供电与型号等级",
    severity=Severity.ERROR,
    source="TI TLC555 数据手册 SLFS043K §5.3 推荐工作条件：TLC555C 最低 2V、I 级 3V、M/Q 级 5V；NE555 最低 4.5V。等级由型号后缀决定",
)
def check_supply_grade(board: Board) -> list[Finding]:
    findings: list[Finding] = []
    for ic in _timers(board):
        spec = min_supply(ic.part)
        if spec is None:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref} 的型号是 {ic.part}，后缀认不出等级，"
                        "查不到数据手册的最低供电电压，这条判不了；"
                        "把型号补全（如 TLC555C / TLC555I / TLC555Q）才能判"
                    ),
                    evidence=(f"{ic.ref}-{ic.part}",),
                    unverifiable=True,
                )
            )
            continue
        minimum, grade = spec
        vdd = board.net_of(ic.ref, "VDD")
        span = board.rail_range(vdd)
        if span is None:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref} 的 VDD 接在 {vdd or '（未连接）'}，但没有该网络的电压标注，"
                        f"无法和 {minimum:g}V 的下限比较；在 rails 文件里补 {vdd} 的范围即可判定"
                    ),
                    evidence=(f"{ic.ref}-VDD → {vdd}",),
                    unverifiable=True,
                )
            )
            continue
        low, high = span
        if high < minimum:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref}（{ic.part}，{grade}）的最低供电是 {minimum:g}V，"
                        f"而 {vdd} 的范围是 {low:g}~{high:g}V，全程低于数据手册下限"
                    ),
                    evidence=(f"{ic.ref}-VDD 在 {vdd}", f"供电范围 {low:g}~{high:g}V"),
                )
            )
        elif low < minimum:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref}（{ic.part}，{grade}）的最低供电是 {minimum:g}V，"
                        f"而 {vdd} 的范围是 {low:g}~{high:g}V，低压端低于数据手册下限"
                    ),
                    severity=Severity.WARNING,
                    evidence=(f"{ic.ref}-VDD 在 {vdd}", f"供电范围 {low:g}~{high:g}V"),
                )
            )
    return findings


@rule(
    id="timer.timing_load",
    title="定时节点上的非线性负载",
    severity=Severity.ERROR,
    source="TI TLC555 数据手册 §6.3.2：无稳态公式默认定时节点没有额外直流负载。节点经电阻接三极管基极时，基极-发射极二极管会把节点钳住；充不到 2/3 VDD 就不起振",
)
def check_timing_load(board: Board) -> list[Finding]:
    findings: list[Finding] = []
    for ic in _timers(board):
        timing_net = _timing_net(board, ic)
        if timing_net is None:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref} 的 TRIG/THRES 没有接到任何网络，找不到定时节点，"
                        "这条判不了"
                    ),
                    evidence=(f"{ic.ref}",),
                    unverifiable=True,
                )
            )
            continue
        charge = _charge_resistance(board, ic, timing_net)
        if charge is None:
            findings.append(
                Finding(
                    message=(
                        f"找不到从 {ic.ref} 的 VDD 经 DISCH 到定时节点 {timing_net} 的充电电阻，"
                        "或电阻读不到阻值，算不出钳位点；补上 R1/R2 的阻值才能判"
                    ),
                    evidence=(f"定时节点 {timing_net}",),
                    unverifiable=True,
                )
            )
            continue
        vdd_net = board.net_of(ic.ref, "VDD")
        span = board.rail_range(vdd_net)
        if span is None:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref} 的 VDD 接在 {vdd_net or '（未连接）'}，但没有电压标注，"
                        f"算不出上阈值 2/3 VDD（充电电阻 {charge / 1000:.0f}kΩ 已读到）；"
                        f"在 rails 文件里补 {vdd_net} 的范围即可判定"
                    ),
                    unverifiable=True,
                )
            )
            continue
        high = span[1]

        for ref, base_ohm, transistor in _base_loads(board, timing_net):
            clamp = (base_ohm * high + charge * VBE) / (base_ohm + charge)
            threshold = 2.0 * high / 3.0
            if clamp >= threshold:
                continue
            required = charge * (2.0 * high - 3.0 * VBE) / high
            findings.append(
                Finding(
                    message=(
                        f"{timing_net} 经 {ref}={board.components[ref].value} 接 {transistor} 基极，"
                        f"基极-发射极把节点钳在约 {clamp:.2f}V（{high:g}V 供电），"
                        f"低于上阈值 2/3×{high:g}V={threshold:.2f}V，定时电容充不到阈值，555 不起振。"
                        f"要让节点升到阈值，{ref} 至少需要 {required / 1000:.0f}kΩ（按 Vbe≈{VBE}V 估），"
                        "或改用缓冲/运放取三角波"
                    ),
                    evidence=(
                        f"{ref}-1 在 {timing_net}",
                        f"充电电阻 {charge / 1000:.0f}kΩ",
                        f"{transistor} 基极经 {ref} 接定时节点",
                    ),
                )
            )
    return findings


@rule(
    id="timer.vdd_decoupling",
    title="555 的电源去耦",
    severity=Severity.WARNING,
    source="TI TLC555 数据手册 §7.3 电源建议：VDD 与 GND 之间至少 0.1µF 陶瓷并联 1µF 电解，并尽量靠近器件",
)
def check_vdd_decoupling(board: Board) -> list[Finding]:
    findings: list[Finding] = []
    for ic in _timers(board):
        vdd = board.net_of(ic.ref, "VDD")
        if vdd is None:
            continue
        decoupling = [
            ref
            for ref in board.components_on(vdd)
            if board.components[ref].is_capacitor
            and board.is_ground(board.other_end(vdd, ref))
        ]
        if not decoupling:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref} 的 {vdd} 上没有到 GND 的电容；"
                        "手册要求 0.1µF 陶瓷并联 1µF 电解，并尽量靠近 VDD/GND"
                    ),
                    evidence=tuple(
                        f"{ref}-{pin} 在 {vdd}" for ref, pin in sorted(board.pins_of(vdd))
                    ),
                )
            )
    return findings
