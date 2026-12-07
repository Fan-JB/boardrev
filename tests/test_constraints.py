"""约束账本的测试：账本要能锁住东西，也要在没被改动时说"通过"。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.constraints import (  # noqa: E402
    Ledger,
    build,
    check,
    summarize,
)
from boardrev.fixtures import practice_board  # noqa: E402
from boardrev.model import Board  # noqa: E402


def ledger():
    return build(
        practice_board(),
        locked=("VBAT", "VCC_SW"),
        interfaces={"usb": ("CC1", "CC2")},
    )


class BuildTest(unittest.TestCase):
    def test_build_captures_rails_locks_and_interfaces(self) -> None:
        item = ledger()
        self.assertEqual(set(item.rails), {"VBAT", "VCC_SW"})
        self.assertEqual(item.rails["VBAT"], (2.4, 4.2))
        self.assertEqual(set(item.locked), {"VBAT", "VCC_SW"})
        self.assertEqual(set(item.interfaces["usb"]), {"CC1", "CC2"})

    def test_unknown_network_is_rejected(self) -> None:
        """点错网名要立刻报错，不能悄悄锁一个不存在的网络。"""
        with self.assertRaisesRegex(KeyError, "VBATT"):
            build(practice_board(), locked=("VBATT",))
        with self.assertRaisesRegex(KeyError, "CC9"):
            build(practice_board(), interfaces={"usb": ("CC9",)})

    def test_export_is_stable(self) -> None:
        first = json.dumps(ledger().to_dict(), ensure_ascii=False, sort_keys=False)
        second = json.dumps(ledger().to_dict(), ensure_ascii=False, sort_keys=False)
        self.assertEqual(first, second)

    def test_json_round_trip(self) -> None:
        original = ledger()
        again = Ledger.from_dict(original.to_dict())
        self.assertEqual(again.to_dict(), original.to_dict())
        self.assertEqual(check(again, practice_board()), [])


class CheckTest(unittest.TestCase):
    def test_unchanged_board_passes(self) -> None:
        self.assertEqual(check(ledger(), practice_board()), [])
        self.assertEqual(summarize([]), "约束核对通过：0 条违反。")

    def test_changed_rail_span_is_reported(self) -> None:
        board = practice_board()
        board.set_rail("VBAT", 3.0, 4.2)
        problems = check(ledger(), board)
        self.assertEqual([p.kind for p in problems], ["rail"])
        self.assertIn("电压范围变了", problems[0].message)

    def test_missing_rail_is_reported(self) -> None:
        board = practice_board()
        board.voltages.pop("VBAT")
        problems = check(ledger(), board)
        self.assertIn("不见了", problems[0].message)

    def test_component_leaving_rail_is_reported(self) -> None:
        board = practice_board()
        board.components.pop("R7")
        for pins in board.nets.values():
            pins.difference_update({p for p in list(pins) if p[0] == "R7"})
        problems = check(ledger(), board)
        self.assertTrue(any("少了器件" in p.message and "R7" in p.message for p in problems))

    def test_removed_locked_net_is_reported(self) -> None:
        board = practice_board()
        board.nets.pop("VCC_SW")
        problems = check(ledger(), board)
        self.assertTrue(any(p.kind == "locked" and "被删掉" in p.message for p in problems))

    def test_locked_net_changed_is_reported_with_pins(self) -> None:
        board = practice_board()
        board.nets["VBAT"].discard(("R7", "1"))
        problems = check(ledger(), board)
        locked = [p for p in problems if p.kind == "locked"]
        self.assertEqual(len(locked), 1)
        self.assertIn("R7-1", locked[0].message)

    def test_extra_pin_on_locked_net_is_also_reported(self) -> None:
        board = practice_board()
        board.nets["VBAT"].add(("C2", "1"))
        problems = check(ledger(), board)
        locked = [p for p in problems if p.kind == "locked"]
        self.assertIn("多了", locked[0].message)

    def test_missing_interface_net_is_reported(self) -> None:
        board = practice_board()
        board.nets.pop("CC2")
        problems = check(ledger(), board)
        self.assertTrue(any(p.kind == "interface" and "CC2" in p.message for p in problems))

    def test_interface_losing_a_pin_is_reported(self) -> None:
        board = practice_board()
        board.nets["CC1"].discard(("R4", "1"))
        problems = check(ledger(), board)
        self.assertTrue(any("CC1 少了引脚" in p.message for p in problems))

    def test_summary_lists_each_violation(self) -> None:
        problems = check(ledger(), _broken_board())
        text = summarize(problems)
        self.assertIn("约束核对失败", text)
        self.assertIn("[interface]", text)


def _broken_board() -> Board:
    board = practice_board()
    board.nets.pop("CC2")
    return board


if __name__ == "__main__":
    unittest.main(verbosity=2)
