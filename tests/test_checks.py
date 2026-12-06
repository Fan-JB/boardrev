"""规则回归测试。

用 555 练习板的真实数据搭一张网表，验证两件事：该报的报了，不该报的没报。
练习板已知有两处缺陷——DW01A 的 VDD 缺 330Ω 串联电阻、C1 是 0603 陶瓷电容——
测试就围绕这两处展开，同时守住"TEMP 接地不算缺陷"这类误报边界。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.checks import Severity, run_all  # noqa: E402
from boardrev.checks.charger import check_prog_current, check_temp_grounded  # noqa: E402
from boardrev.checks.passive import check_ceramic_dc_bias  # noqa: E402
from boardrev.checks.power import (  # noqa: E402
    check_cc_pulldown,
    check_protection_chain,
    check_vdd_rc,
)
from boardrev.model import Board, Component  # noqa: E402


def build_practice_board() -> Board:
    """按 555 呼吸灯练习板的实际连接搭一张网表（只保留规则用到的部分）。"""
    board = Board()

    board.add(Component("J1", part="TYPE-C-31-M-12", kind="connector"))
    board.add(Component("J2", part="XH2.54-2P", kind="connector"))
    board.add(Component("SW1", part="SS-12D00-G3", kind="other"))

    board.add(Component("U2", part="TP4056-42-ESOP8", kind="ic"))
    board.add(Component("U3", part="DW01A", kind="ic"))
    board.add(Component("Q1", part="8205A", kind="ic"))
    board.add(Component("U1", part="TLC555QDRG4", kind="ic"))
    board.add(Component("Q2", part="S8050", kind="ic"))

    board.add(Component("R1", value="10kΩ", package="R0603", kind="resistor"))
    board.add(Component("R2", value="100kΩ", package="R0603", kind="resistor"))
    board.add(Component("R3", value="2.4kΩ", package="R0603", kind="resistor"))
    board.add(Component("R4", value="5.1kΩ", package="R0603", kind="resistor"))
    board.add(Component("R5", value="5.1kΩ", package="R0603", kind="resistor"))
    board.add(Component("R6", value="10kΩ", package="R0603", kind="resistor"))
    board.add(Component("R7", value="100Ω", package="R0603", kind="resistor"))

    board.add(Component("C1", value="10uF", package="C0603", kind="capacitor"))
    board.add(Component("C2", value="10uF", package="C0603", kind="capacitor"))
    board.add(Component("C3", value="10uF", package="C0603", kind="capacitor"))
    board.add(Component("C4", value="10nF", package="C0603", kind="capacitor"))

    board.add(Component("LED1", part="KT-0603R", kind="led"))

    # 输入与充电
    for pin in ("VBUS", "GND", "CC1", "CC2"):
        board.connect({"VBUS": "VBUS", "GND": "GND", "CC1": "CC1", "CC2": "CC2"}[pin], "J1", pin)
    board.connect("CC1", "R4", "1")
    board.connect("GND", "R4", "2")
    board.connect("CC2", "R5", "1")
    board.connect("GND", "R5", "2")
    board.connect("VBUS", "U2", "VCC")
    board.connect("VBUS", "U2", "CE")
    board.connect("VBUS", "C2", "1")
    board.connect("GND", "C2", "2")
    board.connect("PROG", "U2", "PROG")
    board.connect("PROG", "R3", "1")
    board.connect("GND", "R3", "2")
    board.connect("GND", "U2", "TEMP")
    board.connect("GND", "U2", "GND")

    # 电池与保护
    board.connect("VBAT", "U2", "BAT")
    board.connect("VBAT", "J2", "BAT+")
    board.connect("VBAT", "U3", "VDD")
    board.connect("VBAT", "C3", "1")
    board.connect("GND", "C3", "2")
    board.connect("BM", "J2", "BM")
    board.connect("BM", "U3", "VSS")
    board.connect("BM", "Q1", "S1")
    board.connect("GND", "Q1", "S2")
    board.connect("GND", "U3", "CSI")

    # 555 定时与驱动
    board.connect("VBAT", "SW1", "1")
    board.connect("VCC_SW", "SW1", "2")
    board.connect("VCC_SW", "U1", "VDD")
    board.connect("VCC_SW", "U1", "RESET")
    board.connect("VCC_SW", "R1", "1")
    board.connect("DISCH", "R1", "2")
    board.connect("DISCH", "U1", "DISCH")
    board.connect("DISCH", "R2", "1")
    board.connect("TRI", "R2", "2")
    board.connect("TRI", "U1", "TRIG")
    board.connect("TRI", "U1", "THRES")
    board.connect("TRI", "C1", "1")
    board.connect("GND", "C1", "2")
    board.connect("TRI", "R6", "1")
    board.connect("BASE", "R6", "2")
    board.connect("BASE", "Q2", "B")
    board.connect("GND", "Q2", "E")
    board.connect("GND", "U1", "GND")
    board.connect("LEDA", "R7", "2")
    board.connect("VBAT", "R7", "1")
    board.connect("LEDA", "LED1", "A")
    board.connect("LEDC", "LED1", "K")
    board.connect("LEDC", "Q2", "C")

    return board


def rule_results(board: Board, rule_) -> list:
    return [item for item in run_all(board) if item.rule_id == rule_.id]


class BaselineTest(unittest.TestCase):
    """练习板本身的两处已知缺陷必须被报出来。"""

    def setUp(self) -> None:
        self.board = build_practice_board()

    def test_vdd_rc_flags_missing_series_resistor(self) -> None:
        results = rule_results(self.board, check_vdd_rc)
        self.assertEqual(len(results), 1)
        self.assertIn("330Ω", results[0].message)
        self.assertEqual(results[0].severity, Severity.ERROR)

    def test_ceramic_timing_cap_is_warned(self) -> None:
        results = rule_results(self.board, check_ceramic_dc_bias)
        self.assertEqual(len(results), 1)
        self.assertIn("C1", results[0].message)
        self.assertEqual(results[0].severity, Severity.WARNING)

    def test_temp_grounded_is_information_not_defect(self) -> None:
        results = rule_results(self.board, check_temp_grounded)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].severity, Severity.INFO)
        self.assertIn("不是缺陷", results[0].message)

    def test_prog_current_computed_from_resistor(self) -> None:
        results = rule_results(self.board, check_prog_current)
        self.assertEqual(len(results), 1)
        self.assertIn("500 mA", results[0].message)

    def test_cc_pulldowns_pass_on_correct_board(self) -> None:
        self.assertEqual(rule_results(self.board, check_cc_pulldown), [])

    def test_protection_chain_passes_when_parts_present(self) -> None:
        self.assertEqual(rule_results(self.board, check_protection_chain), [])

    def test_full_run_has_no_unexpected_errors(self) -> None:
        errors = [r for r in run_all(self.board) if r.severity is Severity.ERROR]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].rule_id, "power.vdd_rc")


class RegressionTest(unittest.TestCase):
    """故意破坏一处，确认对应规则能报出来。"""

    def test_missing_cc2_pulldown_is_reported(self) -> None:
        board = build_practice_board()
        board.nets["CC2"].discard(("R5", "1"))
        board.components.pop("R5")
        results = rule_results(board, check_cc_pulldown)
        self.assertEqual(len(results), 1)
        self.assertIn("CC2", results[0].message)

    def test_missing_protection_parts_are_reported(self) -> None:
        board = build_practice_board()
        for ref in ("U3", "Q1"):
            board.components.pop(ref)
        for pins in board.nets.values():
            pins.difference_update({(ref, pin) for ref, pin in list(pins) if ref in ("U3", "Q1")})
        results = rule_results(board, check_protection_chain)
        self.assertEqual(len(results), 1)
        self.assertIn("DW01A", results[0].message)

    def test_rc_fixes_the_vdd_warning(self) -> None:
        board = build_practice_board()
        board.add(Component("R9", value="330Ω", package="R0603", kind="resistor"))
        board.add(Component("C5", value="0.1uF", package="C0603", kind="capacitor"))
        board.connect("VDD_FILT", "R9", "1")
        board.connect("VBAT", "R9", "2")
        board.connect("VDD_FILT", "C5", "1")
        board.connect("GND", "C5", "2")
        # 把 U3 的 VDD 改接到过滤后的节点
        for pins in board.nets.values():
            pins.discard(("U3", "5"))
        board.connect("VDD_FILT", "U3", "VDD")
        self.assertEqual(rule_results(board, check_vdd_rc), [])


class UtilTest(unittest.TestCase):
    def test_resistance_units(self) -> None:
        from boardrev.checks.util import parse_resistance

        self.assertEqual(parse_resistance("100Ω"), 100)
        self.assertEqual(parse_resistance("5.1kΩ"), 5100)
        self.assertEqual(parse_resistance("2.4k"), 2400)
        self.assertEqual(parse_resistance("1M"), 1_000_000)
        self.assertIsNone(parse_resistance("abc"))

    def test_capacitance_units(self) -> None:
        from boardrev.checks.util import parse_capacitance

        self.assertEqual(parse_capacitance("10uF"), 10)
        self.assertAlmostEqual(parse_capacitance("0.1µF"), 0.1)
        self.assertAlmostEqual(parse_capacitance("10nF"), 0.01)
        self.assertIsNone(parse_capacitance("abc"))

    def test_ceramic_package_detection(self) -> None:
        from boardrev.checks.util import is_ceramic_package

        self.assertTrue(is_ceramic_package("C0603"))
        self.assertTrue(is_ceramic_package("0402"))
        self.assertFalse(is_ceramic_package("CAP-ELEC-6.3x5.4"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
