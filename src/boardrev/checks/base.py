"""规则框架：一条规则 = 编号 + 出处 + 判定函数。

规则只读板级网表，不读原理图文件，也不调用模型。这样同一条规则可以在
任意来源的网表上复现，测试用例也才写得出来。

每条规则必须写清 source（数据手册或参考设计中的出处）。规则没有出处，
就等于给用户一句"我觉得这样不对"，这在硬件里没有说服力。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from ..model import Board


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class Finding:
    """判定函数返回的原始结论。severity 留空时沿用规则自身的级别。"""

    message: str
    evidence: tuple[str, ...] = ()
    severity: Severity | None = None


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: Severity
    source: str
    check: Callable[[Board], list[Finding]]


@dataclass(frozen=True)
class Result:
    rule_id: str
    title: str
    severity: Severity
    message: str
    evidence: tuple[str, ...]
    source: str


_RULES: list[Rule] = []


def rule(
    *, id: str, title: str, severity: Severity, source: str
) -> Callable[[Callable[[Board], list[Finding]]], Rule]:
    """注册一条规则。装饰器返回 Rule，便于测试里单独调用。"""

    def decorate(fn: Callable[[Board], list[Finding]]) -> Rule:
        registered = Rule(id=id, title=title, severity=severity, source=source, check=fn)
        _RULES.append(registered)
        return registered

    return decorate


def registered() -> tuple[Rule, ...]:
    return tuple(_RULES)


def run_rule(rule_: Rule, board: Board) -> list[Result]:
    results: list[Result] = []
    for finding in rule_.check(board):
        results.append(
            Result(
                rule_id=rule_.id,
                title=rule_.title,
                severity=finding.severity or rule_.severity,
                message=finding.message,
                evidence=finding.evidence,
                source=rule_.source,
            )
        )
    return results


def run_all(board: Board) -> list[Result]:
    """跑全部规则。顺序按注册顺序：电源、无源、充电。"""
    results: list[Result] = []
    for item in _RULES:
        results.extend(run_rule(item, board))
    return results


_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


def format_report(results: list[Result]) -> str:
    """把结果排成人能读的报告：先错误，再警告，最后说明。"""
    if not results:
        return "自检未发现问题。"

    lines: list[str] = []
    ordered = sorted(results, key=lambda r: _ORDER[r.severity])
    for item in ordered:
        lines.append(f"[{item.severity.value}] {item.rule_id} {item.title}")
        lines.append(f"  {item.message}")
        for evidence in item.evidence:
            lines.append(f"  证据：{evidence}")
        lines.append(f"  出处：{item.source}")
        lines.append("")
    return "\n".join(lines).rstrip()
