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


class Outcome(str, Enum):
    """一条规则的判定结果，三态。

    PASS 表示"判过了，没发现问题"；FAIL 表示"检出问题"；UNVERIFIABLE 表示
    "对象在，但缺证据，判不了"。第三态是关键：缺电压标注、缺阻值的时候
    沉默不语，用户会以为"查过了没问题"。我们要把判不了这件事说出来。
    """

    PASS = "pass"
    FAIL = "fail"
    UNVERIFIABLE = "unverifiable"


@dataclass
class Finding:
    """判定函数返回的原始结论。severity 留空时沿用规则自身的级别。"""

    message: str
    evidence: tuple[str, ...] = ()
    severity: Severity | None = None
    # True 表示判不了。message 里必须写清缺什么证据、补哪里能判。
    unverifiable: bool = False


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
    outcome: Outcome = Outcome.FAIL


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
    findings = rule_.check(board)
    if not findings:
        # 一条结论都没有 = 这条规则判过了、没发现问题。不能什么都不返回，
        # 否则报告里看不出这条规则到底跑没跑。
        return [
            Result(
                rule_id=rule_.id,
                title=rule_.title,
                severity=rule_.severity,
                message="未发现问题",
                evidence=(),
                source=rule_.source,
                outcome=Outcome.PASS,
            )
        ]
    return [
        Result(
            rule_id=rule_.id,
            title=rule_.title,
            severity=finding.severity or rule_.severity,
            message=finding.message,
            evidence=finding.evidence,
            source=rule_.source,
            outcome=Outcome.UNVERIFIABLE if finding.unverifiable else Outcome.FAIL,
        )
        for finding in findings
    ]


def run_all(board: Board) -> list[Result]:
    """跑全部规则。每条规则至少产出一条结论（PASS / FAIL / UNVERIFIABLE）。"""
    results: list[Result] = []
    for item in _RULES:
        results.extend(run_rule(item, board))
    return results


def count_outcomes(results: list[Result]) -> dict[str, int]:
    """按三态计数，报告与缺陷注入基准都用它。"""
    counts = {outcome.value: 0 for outcome in Outcome}
    for item in results:
        counts[item.outcome.value] += 1
    return counts


_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


def format_report(results: list[Result]) -> str:
    """三态报告：先不通过，再无法判定，最后通过（只列规则名）。"""
    if not results:
        return "自检未运行。"

    fails = sorted(
        (item for item in results if item.outcome is Outcome.FAIL),
        key=lambda r: _ORDER[r.severity],
    )
    unknown = [item for item in results if item.outcome is Outcome.UNVERIFIABLE]
    passes = [item for item in results if item.outcome is Outcome.PASS]

    lines: list[str] = [
        f"不通过 {len(fails)} 条，无法判定 {len(unknown)} 条，通过 {len(passes)} 条规则。",
        "",
    ]

    if fails:
        lines.append("== 不通过 ==")
        for item in fails:
            lines.append(f"[{item.severity.value}] {item.rule_id} {item.title}")
            lines.append(f"  {item.message}")
            for evidence in item.evidence:
                lines.append(f"  证据：{evidence}")
            lines.append(f"  出处：{item.source}")
            lines.append("")

    if unknown:
        lines.append("== 无法判定 ==")
        for item in unknown:
            lines.append(f"[{item.rule_id}] {item.title}")
            lines.append(f"  {item.message}")
            lines.append(f"  出处：{item.source}")
            lines.append("")

    if passes:
        lines.append("== 通过 ==")
        for item in passes:
            lines.append(f"- {item.rule_id} {item.title}")
        lines.append("")

    return "\n".join(lines).rstrip()
