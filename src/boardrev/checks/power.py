"""电源与保护类规则。

这几条针对的是"DRC 查不出、但会让板子失效"的问题：接口下拉、保护链路、
保护芯片的供电方式。网表里能看到连接，看不到设计意图，所以每条规则都要
在 message 里说清"为什么这是问题"，而不是只丢一句"不符合规范"。
"""

from __future__ import annotations

from ..model import Board
from .base import Finding, Severity, rule
from .util import parse_resistance

CC_PULLDOWN_OHM = 5100.0
CC_TOLERANCE = 0.05


def _members(board: Board, net: str, limit: int = 6) -> tuple[str, ...]:
    """列出网络成员，过长时截断——证据是用来定位的，不是把整张网表贴一遍。"""
    pins = [f"{ref}-{pin}" for ref, pin in sorted(board.pins_of(net))]
    if len(pins) <= limit:
        return tuple(pins)
    return tuple(pins[:limit]) + (f"……共 {len(pins)} 个引脚",)


def _find_net(board: Board, name: str) -> str | None:
    for candidate in board.nets:
        if candidate.upper() == name.upper():
            return candidate
    return None


def _is_battery_net(net: str | None) -> bool:
    return bool(net) and "BAT" in net.upper()


def _is_cc_pulldown(board: Board, net: str, resistor_ref: str) -> bool:
    component = board.components[resistor_ref]
    ohm = parse_resistance(component.value)
    if ohm is None:
        return False
    if abs(ohm - CC_PULLDOWN_OHM) > CC_PULLDOWN_OHM * CC_TOLERANCE:
        return False
    return board.is_ground(board.other_end(net, resistor_ref))


@rule(
    id="power.cc_pulldown",
    title="USB-C 受电端 CC 下拉",
    severity=Severity.ERROR,
    source="USB Type-C 规范：受电设备（sink）在 CC1 与 CC2 上各接 5.1kΩ 下拉（Rd）；主机靠它识别出「对面是一台要电的设备」，缺了就不供电",
)
def check_cc_pulldown(board: Board) -> list[Finding]:
    is_type_c_board = bool(board.by_part("TYPE-C")) or (
        _find_net(board, "CC1") is not None and _find_net(board, "CC2") is not None
    )
    if not is_type_c_board:
        return []

    findings: list[Finding] = []
    for label in ("CC1", "CC2"):
        net = _find_net(board, label)
        if net is None:
            findings.append(
                Finding(
                    message=f"网表里没有 {label} 网络，无法确认 5.1kΩ 下拉是否存在",
                    evidence=(),
                )
            )
            continue
        pulldowns = [
            ref
            for ref in board.components_on(net)
            if board.components[ref].is_resistor and _is_cc_pulldown(board, net, ref)
        ]
        if not pulldowns:
            findings.append(
                Finding(
                    message=f"{label} 上没有 5.1kΩ 下拉到 GND，主机不会给这块板供电",
                    evidence=_members(board, net),
                )
            )
    return findings


@rule(
    id="power.protection_chain",
    title="锂电保护链路",
    severity=Severity.ERROR,
    source="单节锂电保护方案（DW01A + 8205A 典型应用）：保护芯片监测电芯，双 MOS 串在电芯与负载之间；裸电芯直接带负载会过放损坏",
)
def check_protection_chain(board: Board) -> list[Finding]:
    battery_nets = [name for name in board.nets if _is_battery_net(name)]
    if not battery_nets:
        return []

    has_monitor = bool(board.by_part("DW01"))
    has_switch = bool(board.by_part("8205"))
    if has_monitor and has_switch:
        return []

    missing = []
    if not has_monitor:
        missing.append("DW01A 类保护芯片")
    if not has_switch:
        missing.append("8205A 类双 MOS 开关")

    evidence = [f"{name}：{'、'.join(_members(board, name))}" for name in sorted(battery_nets)]
    return [
        Finding(
            message=f"检测到电池网络，但缺少 {'、'.join(missing)}，电芯可能直接带负载",
            evidence=tuple(evidence),
        )
    ]


@rule(
    id="power.vdd_rc",
    title="保护芯片 VDD 的 RC",
    severity=Severity.ERROR,
    source="DW01A 数据手册 典型应用电路：VDD 经 330Ω 接电芯正极，并在 VDD 与 GND 之间接 0.1µF；两者缺一，芯片可能误动作或被浪涌打坏",
)
def check_vdd_rc(board: Board) -> list[Finding]:
    findings: list[Finding] = []
    for ic in board.by_part("DW01"):
        vdd_net = board.net_of(ic.ref, "VDD")
        if vdd_net is None:
            findings.append(
                Finding(message=f"{ic.ref} 的 VDD 没有连接到任何网络", evidence=())
            )
            continue

        series = [
            ref
            for ref in board.components_on(vdd_net)
            if board.components[ref].is_resistor
            and _is_battery_net(board.other_end(vdd_net, ref))
        ]
        if not series:
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref} 的 VDD 直接接在 {vdd_net} 上，与电芯之间没有 330Ω 串联电阻；"
                        "手册要求 VDD 经 330Ω 接电芯正极"
                    ),
                    evidence=_members(board, vdd_net),
                )
            )

        decoupling = [
            ref
            for ref in board.components_on(vdd_net)
            if board.components[ref].is_capacitor
            and board.is_ground(board.other_end(vdd_net, ref))
        ]
        if not decoupling:
            findings.append(
                Finding(
                    message=f"{ic.ref} 的 VDD 与 GND 之间没有 0.1µF 去耦电容",
                    evidence=_members(board, vdd_net),
                )
            )
    return findings


@rule(
    id="power.cs_resistor",
    title="保护芯片 CS 的串联电阻",
    severity=Severity.WARNING,
    source="DW01A 数据手册 典型应用电路：CS（CSI）脚经 1kΩ~2kΩ 接 GND，用于充电器反接或欠压时的闩锁保护；直连 GND 会失去这层保护",
)
def check_cs_resistor(board: Board) -> list[Finding]:
    findings: list[Finding] = []
    for ic in board.by_part("DW01"):
        cs_net = board.net_of(ic.ref, "CSI") or board.net_of(ic.ref, "CS")
        if cs_net is None:
            findings.append(
                Finding(message=f"{ic.ref} 的 CS 脚没有连接到任何网络", evidence=())
            )
            continue

        if board.is_ground(cs_net):
            findings.append(
                Finding(
                    message=(
                        f"{ic.ref} 的 CSI 直接接在 {cs_net} 上，与 GND 之间没有 1kΩ~2kΩ 电阻；"
                        "手册要求 CS 经该电阻接地"
                    ),
                    evidence=(f"{ic.ref}-CSI 在 {cs_net}",),
                )
            )
            continue

        resistors = [
            ref
            for ref in board.components_on(cs_net)
            if board.components[ref].is_resistor
            and board.is_ground(board.other_end(cs_net, ref))
        ]
        if not resistors:
            findings.append(
                Finding(
                    message=f"{ic.ref} 的 CS 上没有对地电阻，充电器反接时缺少闩锁保护",
                    evidence=_members(board, cs_net),
                )
            )
            continue

        for ref in sorted(resistors):
            ohm = parse_resistance(board.components[ref].value)
            if ohm is not None and not 1000.0 <= ohm <= 2000.0:
                findings.append(
                    Finding(
                        message=(
                            f"{ref}={board.components[ref].value} 接在 {ic.ref} 的 CS 上，"
                            "手册推荐 1kΩ~2kΩ，阻值超出范围"
                        ),
                        evidence=_members(board, cs_net),
                    )
                )
    return findings
