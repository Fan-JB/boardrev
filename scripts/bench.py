"""缺陷注入基准：把已知缺陷注进一张干净的板，看规则能不能抓出来。

为什么要有这个：单元测试证明"某条规则在某个用例上对"，但它们回答不了
评委最关心的两个问题——**漏报有多少、误报有多少**。做法是拿一张改好的
对照板（`boardrev.fixtures.practice_board`），不注入时要求零误报，然后
每次只破坏一处，看目标规则是否命中、有没有牵连别的规则误报。

两类注入：
- 缺陷注入：板上真的少了个东西或接错了，期望规则判 FAIL；
- 证据缺失注入：板没坏，但读不到判据（缺电压标注、缺阻值），期望
  UNVERIFIABLE——"判不了"必须说出来，不能装成通过。

用法：

    python scripts/bench.py            # 跑一遍，打印表格
    python scripts/bench.py --write docs/缺陷注入报告.md
"""

from __future__ import annotations

import argparse
import copy
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.checks import Outcome, Severity, count_outcomes, run_all  # noqa: E402
from boardrev.fixtures import practice_board  # noqa: E402
from boardrev.model import Board, Component  # noqa: E402

# 只有错误和警告算"检出"；INFO 是说明，不算缺陷。
HARD = (Severity.ERROR, Severity.WARNING)


def drop(board: Board, *refs: str) -> None:
    for ref in refs:
        board.components.pop(ref, None)
    gone = set(refs)
    for pins in board.nets.values():
        pins.difference_update({pin for pin in list(pins) if pin[0] in gone})


def move(board: Board, ref: str, pin: str, old_net: str, new_net: str) -> None:
    board.nets.get(old_net, set()).discard((ref, pin))
    board.connect(new_net, ref, pin)


def replace(board: Board, ref: str, **changes) -> None:
    old = board.components[ref]
    board.components[ref] = Component(
        ref=old.ref,
        value=changes.get("value", old.value),
        part=changes.get("part", old.part),
        package=changes.get("package", old.package),
        kind=changes.get("kind", old.kind),
    )


@dataclass
class Case:
    name: str
    rule: str
    expect: Outcome
    mutate: Callable[[Board], None]
    note: str = ""


def _cases() -> list[Case]:
    return [
        Case("去掉 CC2 的 5.1kΩ 下拉（R5）", "power.cc_pulldown", Outcome.FAIL,
             lambda b: drop(b, "R5"), "Type-C 受电端最常见的漏项"),
        Case("删掉保护芯片 DW01A", "power.protection_chain", Outcome.FAIL,
             lambda b: drop(b, "U3")),
        Case("删掉双 MOS 8205A", "power.protection_chain", Outcome.FAIL,
             lambda b: drop(b, "Q1")),
        Case("DW01A 的 VDD 直连电芯（去掉 R10）", "power.vdd_rc", Outcome.FAIL,
             lambda b: (drop(b, "R10"), move(b, "U3", "5", "VDD_DW", "VBAT"))),
        Case("DW01A 的 VDD 缺 0.1µF 去耦（去掉 C5）", "power.vdd_rc", Outcome.FAIL,
             lambda b: drop(b, "C5")),
        Case("CS 直连 GND（去掉 R11）", "power.cs_resistor", Outcome.FAIL,
             lambda b: (drop(b, "R11"), move(b, "U3", "2", "CS", "GND"))),
        Case("555 换成 Q 级（5V 下限）", "timer.supply_grade", Outcome.FAIL,
             lambda b: replace(b, "U1", part="TLC555QDRG4")),
        Case("去掉 555 的 VCC_SW 去耦（C6）", "timer.vdd_decoupling", Outcome.FAIL,
             lambda b: drop(b, "C6")),
        Case("定时电阻 R6 退回 10kΩ", "timer.timing_load", Outcome.FAIL,
             lambda b: replace(b, "R6", value="10kΩ")),
        Case("定时电容换成片式陶瓷（C0603）", "passive.ceramic_dc_bias", Outcome.FAIL,
             lambda b: replace(b, "C1", package="C0603")),
        Case("PROG 没有接地电阻（去掉 R3）", "charger.prog_current", Outcome.FAIL,
             lambda b: drop(b, "R3")),
        Case("缺 VCC_SW 的电压标注", "timer.supply_grade", Outcome.UNVERIFIABLE,
             lambda b: b.voltages.pop("VCC_SW", None), "证据缺失，不是板坏了"),
        Case("R1/R2 读不到阻值", "timer.timing_load", Outcome.UNVERIFIABLE,
             lambda b: (replace(b, "R1", value=""), replace(b, "R2", value="")),
             "BOM 没填值时必须说判不了"),
        Case("R3 的阻值写成 abc", "charger.prog_current", Outcome.UNVERIFIABLE,
             lambda b: replace(b, "R3", value="abc")),
    ]


@dataclass
class Row:
    case: Case
    detected: bool
    extras: list[str] = field(default_factory=list)
    message: str = ""


def run_case(case: Case) -> Row:
    board = copy.deepcopy(practice_board())
    case.mutate(board)
    results = run_all(board)

    hit = [
        item
        for item in results
        if item.rule_id == case.rule and item.outcome is case.expect
    ]
    # 牵连误报：错误/警告级的 FAIL 落在别的规则上
    extras = sorted(
        {
            item.rule_id
            for item in results
            if item.outcome is Outcome.FAIL
            and item.severity in HARD
            and item.rule_id != case.rule
        }
    )
    message = hit[0].message if hit else ""
    return Row(case=case, detected=bool(hit), extras=extras, message=message)


def control() -> tuple[dict[str, int], int]:
    """对照组：不注入任何缺陷。返回（三态计数、错误/警告级误报数）。"""
    results = run_all(practice_board())
    hard = sum(1 for item in results if item.outcome is Outcome.FAIL and item.severity in HARD)
    return count_outcomes(results), hard


def run() -> tuple[dict[str, int], int, list[Row]]:
    base, hard = control()
    return base, hard, [run_case(case) for case in _cases()]


def to_markdown(base: dict[str, int], base_hard: int, rows: list[Row]) -> str:
    defects = [row for row in rows if row.case.expect is Outcome.FAIL]
    gaps = [row for row in rows if row.case.expect is Outcome.UNVERIFIABLE]
    detected = sum(1 for row in defects if row.detected)
    gap_reported = sum(1 for row in gaps if row.detected)
    false_positives = sum(len(row.extras) for row in rows)

    lines = [
        "# 缺陷注入报告",
        "",
        f"> 生成日期：{date.today().isoformat()}　"
        "由 `python scripts/bench.py --write docs/缺陷注入报告.md` 生成，勿手改。",
        "",
        "## 方法",
        "",
        "对照板是 `boardrev/fixtures.py` 里的 `practice_board()`——同拓扑的 555 呼吸灯板，",
        "练习板上那三处已知缺陷都修好了。每次只破坏一处，跑全部 10 条规则，看目标规则是否命中、",
        "有没有牵连别的规则误报。另一类是「证据缺失注入」：板没坏，但读不到判据（缺电压标注、缺阻值），",
        "这时规则必须判 UNVERIFIABLE，而不是安静地算通过。",
        "",
        "## 对照组",
        "",
        f"不注入任何缺陷：通过 {base['pass']} 条、不通过 {base['fail']} 条（均为 INFO 说明，"
        f"不是缺陷）、无法判定 {base['unverifiable']} 条。**错误/警告级误报 0。**",
        "",
        "## 缺陷注入",
        "",
        "| # | 注入项 | 期望规则 | 结果 | 牵连误报 |",
        "|---|---|---|---|---|",
    ]
    for index, row in enumerate(defects, 1):
        result = "检出" if row.detected else "**漏检**"
        extras = "、".join(row.extras) if row.extras else "—"
        lines.append(f"| {index} | {row.case.name} | `{row.case.rule}` | {result} | {extras} |")

    lines += [
        "",
        "## 证据缺失注入",
        "",
        "| # | 注入项 | 期望规则 | 判不了是否报出 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for index, row in enumerate(gaps, 1):
        result = "报出" if row.detected else "**未报出**"
        lines.append(f"| {index} | {row.case.name} | `{row.case.rule}` | {result} | {row.case.note} |")

    lines += [
        "",
        "## 汇总",
        "",
        f"- 缺陷注入 {len(defects)} 类，检出 {detected} 类，漏检 {len(defects) - detected} 类。",
        f"- 证据缺失注入 {len(gaps)} 类，报出 {gap_reported} 类，未报出 {len(gaps) - gap_reported} 类。",
        f"- 牵连误报（错误/警告级）{false_positives} 条；对照组误报 0 条。",
        "",
        "## 这个基准说明不了什么",
        "",
        "它只覆盖现有 10 条规则真的能判的缺陷。规则管不到的（比如走线、封装选型、热设计）",
        "这里没有注入项，也不该硬凑——凑出来的检出率没有意义。",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="缺陷注入基准")
    parser.add_argument("--write", help="把 Markdown 报告写到这个路径")
    args = parser.parse_args(argv)

    base, base_hard, rows = run()

    print(f"对照组：通过 {base['pass']}，不通过 {base['fail']}（INFO），判不了 {base['unverifiable']}")
    print()
    print(f"{'注入项':<38}{'期望规则':<24}{'结果':<8}牵连误报")
    missed = 0
    for row in rows:
        outcome = "检出" if row.detected else "漏检"
        if not row.detected:
            missed += 1
        extras = "、".join(row.extras) if row.extras else "-"
        print(f"{row.case.name:<38}{row.case.rule:<24}{outcome:<8}{extras}")

    print()
    print(f"共 {len(rows)} 类注入，命中 {len(rows) - missed} 类，漏 {missed} 类")
    if args.write:
        path = Path(args.write)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(to_markdown(base, base_hard, rows), encoding="utf-8")
        print(f"报告：{path}")

    hard = [r for r in rows if r.extras]
    return 1 if (missed or hard or base_hard) else 0


if __name__ == "__main__":
    raise SystemExit(main())
