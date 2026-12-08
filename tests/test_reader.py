"""读工程（reader.py）的测试。

两段：一段不依赖外部文件，测 BOM 解析、引脚标签、序列化往返；另一段要
官方工具和练习板工程都在场，测真实工程的计数与规则结果，缺一样就跳过。
练习板默认用仓库自带的副本（案例一的 input），可用环境变量
BOARDREV_PRACTICE_PROJECT 指向自己机器上的原工程。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.assemble import OfficialToolMissing, find_tool  # noqa: E402
from boardrev.checks import Outcome, run_all  # noqa: E402
from boardrev.model import Board, Component  # noqa: E402
from boardrev.reader import (  # noqa: E402
    ReadError,
    _load_rails,
    _pin_label,
    load_bom,
    read_project,
)

PRACTICE = Path(
    os.environ.get(
        "BOARDREV_PRACTICE_PROJECT",
        str(
            Path(__file__).resolve().parents[1]
            / "tests"
            / "cases"
            / "case-01-doc-gen"
            / "input"
            / "555_breathing_led"
        ),
    )
)
RAILS = Path(__file__).resolve().parents[1] / "examples" / "555_rails.json"

BOM_HEADER = (
    "No.\tQuantity\tComment\tDesignator\tFootprint\tValue\t"
    "Manufacturer Part\tManufacturer\tSupplier Part\tSupplier\n"
)


class BomTest(unittest.TestCase):
    def _write_bom(self, rows: str) -> Path:
        handle = tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False)
        handle.write((BOM_HEADER + rows).encode("utf-16"))
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return Path(handle.name)

    def test_utf16_bom_with_grouped_designators(self) -> None:
        bom = self._write_bom(
            "1\t3\t10uF\tC1, C2, C3\tC0603\t10uF\tCL10A106\tSAMSUNG\tC19702\tLCSC\n"
            "2\t1\t8205A\tQ1\tTSSOP-8\t\t8205A\tHKT\tC181100\tLCSC\n"
        )
        components = load_bom(bom)

        self.assertEqual(sorted(components), ["C1", "C2", "C3", "Q1"])
        self.assertEqual(components["C2"].value, "10uF")
        self.assertEqual(components["C2"].kind, "capacitor")
        self.assertEqual(components["Q1"].part, "8205A")
        self.assertEqual(components["Q1"].kind, "ic")

    def test_value_falls_back_to_comment(self) -> None:
        bom = self._write_bom(
            "1\t1\tTLC555QDRG4\tU1\tSOIC-8\t\tTLC555QDRG4\tTI\tC123\tLCSC\n"
        )
        components = load_bom(bom)
        self.assertEqual(components["U1"].value, "TLC555QDRG4")
        self.assertEqual(components["U1"].part, "TLC555QDRG4")

    def test_missing_designator_column_is_rejected(self) -> None:
        handle = tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False)
        handle.write("名称\t数量\n".encode("utf-16"))
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        with self.assertRaisesRegex(ReadError, "Designator"):
            load_bom(Path(handle.name))


class PinLabelTest(unittest.TestCase):
    def test_hash_suffix_is_stripped(self) -> None:
        counts = {("U2", "STDBY#"): 1}
        pin = {"ref": "U2", "num": "6", "name": "STDBY#"}
        self.assertEqual(_pin_label("TP4056-42-ESOP8", pin, counts), "STDBY")

    def test_duplicate_pin_names_get_numbers(self) -> None:
        counts = {("Q1", "S1"): 2}
        first = {"ref": "Q1", "num": "2", "name": "S1"}
        second = {"ref": "Q1", "num": "3", "name": "S1"}
        self.assertEqual(_pin_label("8205A", first, counts), "S1#2")
        self.assertEqual(_pin_label("8205A", second, counts), "S1#3")

    def test_unknown_part_keeps_name(self) -> None:
        counts = {("Q2", "B"): 1}
        pin = {"ref": "Q2", "num": "1", "name": "B"}
        self.assertEqual(_pin_label("S8050", pin, counts), "B")


class RailsTest(unittest.TestCase):
    def test_rails_file_skips_note_key(self) -> None:
        rails = _load_rails(RAILS)
        self.assertEqual(rails["VBAT"], (2.4, 4.2))
        self.assertNotIn("_note", rails)

    def test_bad_span_is_rejected(self) -> None:
        with self.assertRaisesRegex(ReadError, "最低值大于最高值"):
            _load_rails({"VBAT": [4.2, 2.4]})
        with self.assertRaisesRegex(ReadError, r"\[最低, 最高\]"):
            _load_rails({"VBAT": [4.2]})


class RoundTripTest(unittest.TestCase):
    def test_board_survives_to_dict_and_back(self) -> None:
        board = Board()
        board.add(Component("U1", value="TLC555QDRG4", part="TLC555QDRG4", kind="ic"))
        board.add(Component("R1", value="10kΩ", package="R0603", kind="resistor"))
        board.connect("VDD", "U1", "VDD")
        board.connect("VDD", "R1", "1")
        board.set_rail("VDD", 2.4, 4.2)

        again = Board.from_dict(board.to_dict())
        self.assertEqual(again.to_dict(), board.to_dict())
        # 电压标注必须跟着一起走，否则读出的板子过一遍 JSON 就丢了判据
        self.assertEqual(again.rail_range("VDD"), (2.4, 4.2))

    def test_serialization_is_stable(self) -> None:
        board = Board()
        board.add(Component("R2", kind="resistor"))
        board.add(Component("R1", kind="resistor"))
        board.connect("GND", "R2", "2")
        board.connect("GND", "R1", "2")
        first = json.dumps(board.to_dict(), ensure_ascii=False)
        second = json.dumps(Board.from_dict(board.to_dict()).to_dict(), ensure_ascii=False)
        self.assertEqual(first, second)


class PracticeBoardTest(unittest.TestCase):
    """真实工程：计数与规则结论都要和手搭网表一致。"""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            find_tool()
        except OfficialToolMissing:
            raise unittest.SkipTest("未找到官方 easyeda-eprj3-skill")
        if not PRACTICE.is_dir():
            raise unittest.SkipTest(f"练习板工程不存在：{PRACTICE}")
        cls.report = read_project(PRACTICE, rails=RAILS)

    def test_counts_match_official_netlist(self) -> None:
        self.assertEqual(self.report.components, 24)
        self.assertEqual(self.report.nets, 21)
        self.assertEqual(self.report.connected_pins, 78)
        self.assertEqual(len(self.report.unconnected), 9)
        self.assertIn("U1.3", self.report.unconnected)

    def test_no_warnings_on_known_project(self) -> None:
        self.assertEqual(self.report.warnings, [])

    def test_rules_agree_with_hand_built_board(self) -> None:
        found = {
            (item.severity.value, item.rule_id)
            for item in run_all(self.report.board)
            if item.outcome is not Outcome.PASS
        }
        self.assertEqual(
            found,
            {
                ("error", "power.vdd_rc"),
                ("error", "timer.supply_grade"),
                ("error", "timer.timing_load"),
                ("warning", "passive.ceramic_dc_bias"),
                ("warning", "power.cs_resistor"),
                ("warning", "timer.vdd_decoupling"),
                ("info", "charger.temp_grounded"),
                ("info", "charger.prog_current"),
            },
        )

    def test_values_come_from_bom(self) -> None:
        board = self.report.board
        self.assertEqual(board.components["R6"].value, "10kΩ")
        self.assertEqual(board.components["C1"].value, "10uF")
        self.assertEqual(board.components["U1"].part, "TLC555QDRG4")


if __name__ == "__main__":
    unittest.main(verbosity=2)
