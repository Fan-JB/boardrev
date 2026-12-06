"""电气规则自检。

规则只读板级网表（`boardrev.model.Board`），不读模型、不读原理图文件。
导入本包即完成规则注册，顺序为：充电 → 无源 → 电源 → 定时。

用法：

    from boardrev.checks import run_all, format_report
    print(format_report(run_all(board)))
"""

from .base import (
    Finding,
    Result,
    Rule,
    Severity,
    format_report,
    registered,
    run_all,
    run_rule,
)
from . import charger, passive, power, timer  # noqa: F401  导入即注册

__all__ = [
    "Finding",
    "Result",
    "Rule",
    "Severity",
    "format_report",
    "registered",
    "run_all",
    "run_rule",
]
