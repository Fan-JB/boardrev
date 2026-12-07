"""缺陷注入基准的测试。

基准本身就是一条断言：对照板零误报、每类注入都被目标规则抓到、不牵连
别的规则。它跑得很快（纯内存，不碰官方工具），所以放进常规测试里守着。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import bench  # noqa: E402

from boardrev.checks import count_outcomes, run_all  # noqa: E402
from boardrev.fixtures import practice_board  # noqa: E402


class FixtureTest(unittest.TestCase):
    def test_control_board_is_clean(self) -> None:
        """对照板修好了：零错误零警告，只剩两条 INFO 说明。"""
        counts = count_outcomes(run_all(practice_board()))
        self.assertEqual(counts, {"pass": 8, "fail": 2, "unverifiable": 0})

    def test_fixture_is_independent_of_test_copy(self) -> None:
        """夹具必须是新对象，别让注入把别的测试的板子改坏。"""
        first = practice_board()
        second = practice_board()
        bench.drop(first, "R5")
        self.assertNotIn("R5", first.components)
        self.assertIn("R5", second.components)


class BenchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base, self.base_hard, self.rows = bench.run()

    def test_control_has_no_hard_findings(self) -> None:
        self.assertEqual(self.base_hard, 0)

    def test_every_injection_is_detected(self) -> None:
        missed = [row.case.name for row in self.rows if not row.detected]
        self.assertEqual(missed, [])

    def test_no_collateral_findings(self) -> None:
        noisy = {row.case.name: row.extras for row in self.rows if row.extras}
        self.assertEqual(noisy, {})

    def test_bench_covers_both_kinds_of_injection(self) -> None:
        defects = [row for row in self.rows if row.case.expect.value == "fail"]
        gaps = [row for row in self.rows if row.case.expect.value == "unverifiable"]
        self.assertGreaterEqual(len(defects), 10)
        self.assertGreaterEqual(len(gaps), 2)

    def test_markdown_report_has_tables(self) -> None:
        text = bench.to_markdown(self.base, self.base_hard, self.rows)
        self.assertIn("# 缺陷注入报告", text)
        self.assertIn("对照组", text)
        self.assertIn("漏检 0 类", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
