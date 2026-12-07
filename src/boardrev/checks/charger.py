"""充电芯片类规则。

TP4056 有两个引脚特别容易被误判：TEMP 接地是"没有 NTC 时的标准做法"，
PROG 电阻决定充电电流但手册给了公式。前者的规则作用是压掉误报，后者
是把"手册里算得出来"的东西算给用户看。
"""

from __future__ import annotations

from ..model import Board
from .base import Finding, Severity, rule
from .util import parse_resistance


def _members(board: Board, net: str) -> tuple[str, ...]:
    return tuple(f"{ref}-{pin}" for ref, pin in sorted(board.pins_of(net)))


@rule(
    id="charger.temp_grounded",
    title="TP4056 温度检测状态",
    severity=Severity.INFO,
    source="TP4056 数据手册：TEMP 接 GND 时关闭温度检测；没有 NTC 的设计都这么做，属有意选择，不应计为缺陷",
)
def check_temp_grounded(board: Board) -> list[Finding]:
    findings: list[Finding] = []
    for ic in board.by_part("TP4056"):
        net = board.net_of(ic.ref, "TEMP")
        if net is None or not board.is_ground(net):
            continue
        findings.append(
            Finding(
                message=(
                    f"{ic.ref} 的 TEMP 接在 {net} 上，温度检测已关闭。"
                    "这是没有 NTC 时的常规做法，不是缺陷；若需要过温保护，应在 TEMP 与 GND 之间接 NTC"
                ),
                evidence=(f"{ic.ref}-TEMP → {net}",),
            )
        )
    return findings


@rule(
    id="charger.prog_current",
    title="TP4056 充电电流",
    severity=Severity.INFO,
    source="TP4056 数据手册：恒流充电电流 Ibat ≈ 1.2 / Rprog(kΩ)；该值只反映设定值，实际电流受输入电压、电池电压与散热影响",
)
def check_prog_current(board: Board) -> list[Finding]:
    findings: list[Finding] = []
    for ic in board.by_part("TP4056"):
        prog_net = board.net_of(ic.ref, "PROG")
        if prog_net is None:
            findings.append(
                Finding(
                    message=f"{ic.ref} 的 PROG 没有连接到任何网络，充电电流无法设定",
                    severity=Severity.WARNING,
                    evidence=(),
                )
            )
            continue

        resistors = [
            ref
            for ref in board.components_on(prog_net)
            if board.components[ref].is_resistor
            and board.is_ground(board.other_end(prog_net, ref))
        ]
        if not resistors:
            findings.append(
                Finding(
                    message=f"{ic.ref} 的 PROG 上没有对地的设定电阻，充电电流未定义",
                    severity=Severity.WARNING,
                    evidence=_members(board, prog_net),
                )
            )
            continue

        for ref in sorted(resistors):
            ohm = parse_resistance(board.components[ref].value)
            if ohm is None or ohm <= 0:
                findings.append(
                    Finding(
                        message=(
                            f"{ref} 的阻值写作 {board.components[ref].value!r}，解析不了，"
                            "算不出充电电流；改成 2.4kΩ 这样的写法才能判"
                        ),
                        evidence=_members(board, prog_net),
                        unverifiable=True,
                    )
                )
                continue
            current_ma = 1.2 / (ohm / 1000.0) * 1000.0
            findings.append(
                Finding(
                    message=(
                        f"{ref}={board.components[ref].value}，按手册公式得恒流充电电流约 "
                        f"{current_ma:.0f} mA（设定值，非实测）"
                    ),
                    evidence=_members(board, prog_net),
                )
            )
    return findings
