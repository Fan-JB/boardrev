"""案例三回归：坏板上的五类缺陷必须全部被对应规则命中。

案例三的意义是"检查真的在检查"。所以这里锁三件事：五条规则必须报错、
报出来的每条都要有定位证据与出处、信息级提示不能被当成缺陷。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.checks import run_all  # noqa: E402
from boardrev.checks.base import Outcome, Severity  # noqa: E402
from boardrev.model import Board  # noqa: E402

CASE = (
    Path(__file__).resolve().parents[1]
    / "tests"
    / "cases"
    / "case-03-defect-detection"
    / "input"
    / "broken_board.json"
)

EXPECTED_RULES = {
    "power.cc_pulldown",       # 缺 CC 下拉
    "power.protection_chain",  # 缺锂电保护（MOS）
    "power.vdd_rc",            # VDD 直接接电芯
    "timer.supply_grade",      # 555 型号等级不符
    "timer.timing_load",       # 定时节点带非线性负载
}


class Case03Test(unittest.TestCase):
    def setUp(self) -> None:
        self.board = Board.from_dict(json.loads(CASE.read_text(encoding="utf-8")))
        self.results = run_all(self.board)
        self.fails = [item for item in self.results if item.outcome is Outcome.FAIL]

    def test_exactly_five_error_rules_fire(self) -> None:
        errors = {item.rule_id for item in self.fails if item.severity is Severity.ERROR}
        self.assertEqual(errors, EXPECTED_RULES)

    def test_every_finding_has_evidence_and_source(self) -> None:
        for item in self.fails:
            self.assertTrue(item.evidence, f"{item.rule_id} 没有证据")
            self.assertTrue(item.source.strip(), f"{item.rule_id} 没有出处")

    def test_cc_pulldown_points_at_both_cc_nets(self) -> None:
        messages = [item.message for item in self.fails if item.rule_id == "power.cc_pulldown"]
        self.assertEqual(len(messages), 2, messages)
        self.assertTrue(any("CC1" in text for text in messages), messages)
        self.assertTrue(any("CC2" in text for text in messages), messages)

    def test_info_level_results_are_not_errors(self) -> None:
        info = [item for item in self.fails if item.severity is Severity.INFO]
        self.assertTrue(info, "信息级提示应当存在（TEMP 接地、PROG 电流）")
        self.assertTrue(
            all(item.rule_id.startswith("charger.") for item in info),
            [item.rule_id for item in info],
        )

    def test_untouched_checks_still_pass(self) -> None:
        passes = {item.rule_id for item in self.results if item.outcome is Outcome.PASS}
        self.assertEqual(
            passes,
            {"passive.ceramic_dc_bias", "power.cs_resistor", "timer.vdd_decoupling"},
        )

    def test_input_is_reproducible_from_script(self) -> None:
        """输入由 scripts/make_case03.py 生成；同一脚本再跑一遍应得到同一张表。"""
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import make_case03  # noqa: E402

        rebuilt = make_case03.broken_board().to_dict()
        self.assertEqual(rebuilt, json.loads(CASE.read_text(encoding="utf-8")))

    def test_cli_check_writes_report_and_exits_nonzero(self) -> None:
        import contextlib
        import io
        import tempfile

        from boardrev.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "report.md"
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["check", "--board", str(CASE), "--out", str(target)])
            self.assertEqual(code, 1)
            self.assertTrue(target.is_file())
            self.assertIn("不通过 8 条", buffer.getvalue())
            self.assertEqual(
                target.read_text(encoding="utf-8").splitlines()[0],
                "不通过 8 条，无法判定 0 条，通过 3 条规则。",
            )

    def test_cli_check_exits_zero_on_clean_board(self) -> None:
        import contextlib
        import io
        import json as json_module
        import tempfile

        from boardrev.cli import main
        from boardrev.fixtures import practice_board

        with tempfile.TemporaryDirectory() as tmp:
            clean = Path(tmp) / "clean.json"
            clean.write_text(
                json_module.dumps(practice_board().to_dict(), ensure_ascii=False),
                encoding="utf-8",
            )
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["check", "--board", str(clean)])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
