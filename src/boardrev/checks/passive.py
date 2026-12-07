"""无源器件类规则。

这一类的难点在于：网表只看得到封装和容量，看不到介质和直流偏压曲线，
所以规则只能给出"需要复核"的警告，并且明确说明依据是封装代号，不是器件参数。
"""

from __future__ import annotations

from ..model import Board
from .base import Finding, Severity, rule
from .util import is_ceramic_package, parse_capacitance

# 定时电容低于这个容量时，偏压降容对频率的影响通常可以忽略，
# 不报警可以避免把常规去耦电容也拖进来。
TIMING_CAP_MIN_UF = 1.0


def _members(board: Board, net: str, limit: int = 6) -> tuple[str, ...]:
    pins = [f"{ref}-{pin}" for ref, pin in sorted(board.pins_of(net))]
    if len(pins) <= limit:
        return tuple(pins)
    return tuple(pins[:limit]) + (f"……共 {len(pins)} 个引脚",)


@rule(
    id="passive.ceramic_dc_bias",
    title="定时电容的直流偏压降容",
    severity=Severity.WARNING,
    source="MLCC 数据手册的直流偏压曲线：X5R/X7R 在接近额定电压时容值显著下降；具体幅度以所选厂商的曲线为准，本规则只按封装判定介质类型",
)
def check_ceramic_dc_bias(board: Board) -> list[Finding]:
    timers = []
    for part in ("TLC555", "LMC555", "ICM7555", "NE555"):
        timers.extend(board.by_part(part))
    if not timers:
        return []

    timing_nets: set[str] = set()
    for ic in timers:
        for pin in ("THRES", "TRIG"):
            net = board.net_of(ic.ref, pin)
            if net:
                timing_nets.add(net)

    findings: list[Finding] = []
    for net in sorted(timing_nets):
        for ref in sorted(board.components_on(net)):
            capacitor = board.components[ref]
            if not capacitor.is_capacitor:
                continue
            microfarads = parse_capacitance(capacitor.value)
            if microfarads is None:
                findings.append(
                    Finding(
                        message=(
                            f"{ref} 接在定时节点 {net} 上，但读不到容值"
                            f"（{capacitor.value or '空'}），判断不了偏压降容的影响；"
                            "BOM 里补上容值才能判"
                        ),
                        evidence=(f"{ref}",),
                        unverifiable=True,
                    )
                )
                continue
            if microfarads < TIMING_CAP_MIN_UF:
                continue
            if not capacitor.package.strip():
                findings.append(
                    Finding(
                        message=(
                            f"{ref}（{capacitor.value}）接在定时节点 {net} 上，"
                            "但没有封装信息，判断不了是不是片式陶瓷；补封装才能判"
                        ),
                        evidence=(f"{ref}",),
                        unverifiable=True,
                    )
                )
                continue
            if not is_ceramic_package(capacitor.package):
                continue
            findings.append(
                Finding(
                    message=(
                        f"{ref}（{capacitor.value}，{capacitor.package}）接在定时节点 {net} 上，"
                        "封装代号显示为片式陶瓷；直流偏压下实际容值会低于标称值，"
                        "实际振荡频率会高于按标称值算出的结果"
                    ),
                    evidence=_members(board, net),
                )
            )
    return findings
