"""窄版改版测试：只改电源段，产出改版工程 + 网表差异 + 变更报告。

构建测试需要官方 easyeda-eprj3-skill，找不到就跳过，跟装配层的处理一致。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.assemble import OfficialToolMissing, find_tool  # noqa: E402
from boardrev.diff import diff  # noqa: E402
from boardrev.ir import (  # noqa: E402
    Battery,
    BusType,
    DesignIR,
    Peripheral,
    PowerSource,
    PowerSpec,
)
from boardrev.revise import (  # noqa: E402
    UnsupportedChange,
    compare_nets,
    design_nets,
    revise,
)


def usb_ir() -> DesignIR:
    return DesignIR(
        intent="USB-C 供电练习板",
        power=PowerSpec(source=PowerSource.USB_C),
        peripherals=[],
    )


def both_ir() -> DesignIR:
    return DesignIR(
        intent="USB-C 充电 + 锂电供电",
        power=PowerSpec(source=PowerSource.BOTH, battery=Battery(capacity_mah=1000)),
        peripherals=[],
    )


def liion_ir() -> DesignIR:
    return DesignIR(
        intent="锂电供电练习板",
        power=PowerSpec(source=PowerSource.LIION, battery=Battery(capacity_mah=1000)),
        peripherals=[],
    )


class NetDiffTest(unittest.TestCase):
    def test_design_nets_counts_pins_not_wires(self) -> None:
        design = {
            "parts": [
                {"id": "J1", "pins": {"A5": "CC1", "A1": "GND"}},
                {"id": "R1", "pins": {"1": "CC1", "2": "GND"}},
            ]
        }
        nets = design_nets(design)
        self.assertEqual(nets["CC1"], frozenset({("J1", "A5"), ("R1", "1")}))
        self.assertEqual(nets["GND"], frozenset({("J1", "A1"), ("R1", "2")}))

    def test_compare_reports_added_changed_unchanged(self) -> None:
        before = {"parts": [{"id": "A", "pins": {"1": "X", "2": "GND"}}]}
        after = {
            "parts": [
                {"id": "A", "pins": {"1": "X", "2": "GND"}},
                {"id": "B", "pins": {"1": "Y", "2": "GND"}},
            ]
        }
        nets = compare_nets(before, after)
        self.assertEqual(nets.added, ("Y",))
        self.assertEqual(nets.removed, ())
        self.assertEqual(nets.unchanged, ("X",))
        self.assertEqual(len(nets.changed), 1)
        self.assertEqual(nets.changed[0].net, "GND")
        self.assertEqual(nets.changed[0].gained, (("B", "2"),))


class ReviseTest(unittest.TestCase):
    def test_design_only_run_writes_three_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = revise(usb_ir(), both_ir(), tmp, do_build=False)
            self.assertEqual(result.plan.added_blocks, ("power.liion",))
            self.assertEqual(result.plan.kept_part_ratio, 1.0)
            self.assertTrue(result.design_path.is_file())
            self.assertTrue(result.plan_path.is_file())
            self.assertTrue(result.report_path.is_file())
            self.assertIsNone(result.project)
            self.assertEqual(len(result.nets.added), 13)
            self.assertEqual(result.nets.removed, ())
            self.assertEqual([item.net for item in result.nets.changed], ["GND", "VBUS"])
            self.assertEqual(result.nets.unchanged, ("CC1", "CC2"))

    def test_change_plan_matches_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = revise(usb_ir(), both_ir(), tmp, do_build=False)
            saved = json.loads(result.plan_path.read_text(encoding="utf-8"))
            self.assertEqual(saved, diff(usb_ir(), both_ir()).to_dict())

    def test_report_states_what_was_not_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = revise(usb_ir(), both_ir(), tmp, do_build=False)
            text = result.report_path.read_text(encoding="utf-8")
            self.assertIn("位号保留率 100%", text)
            self.assertIn("没有验证的项", text)
            self.assertIn("本次没有核对账本", text)
            self.assertIn("C2-2", text)          # GND 上新增的引脚写进了网表差异
            self.assertIn("未构建", text)          # design-only 要如实说

    def test_same_input_gives_identical_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            a = revise(usb_ir(), both_ir(), first, do_build=False)
            b = revise(usb_ir(), both_ir(), second, do_build=False)
            self.assertEqual(
                a.plan_path.read_bytes(), b.plan_path.read_bytes(), "变更计划不稳定"
            )
            self.assertEqual(
                a.report_path.read_bytes(), b.report_path.read_bytes(), "变更报告不稳定"
            )
            self.assertEqual(
                Path(a.design_path).read_bytes(), Path(b.design_path).read_bytes()
            )

    def test_liion_replacement_drops_cc_nets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = revise(usb_ir(), liion_ir(), tmp, do_build=False)
            self.assertEqual(result.nets.removed, ("CC1", "CC2"))
            changed = {item.net for item in result.nets.changed}
            self.assertIn("VBUS", changed)
            self.assertIn("power.usb_c", result.plan.removed_blocks)

    def test_peripheral_change_is_refused(self) -> None:
        after = DesignIR(
            intent="加一块屏幕",
            power=PowerSpec(source=PowerSource.BOTH, battery=Battery(capacity_mah=1000)),
            peripherals=[Peripheral(type="display", bus=BusType.SPI, attrs={"size_inch": 1.3})],
        )
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(UnsupportedChange):
                revise(usb_ir(), after, tmp, do_build=False)
            self.assertFalse((Path(tmp) / "design.json").exists(), "拒绝时不应留下半成品")


class ReviseBuildTest(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.tool = find_tool()
        except OfficialToolMissing:
            self.skipTest("未找到官方 easyeda-eprj3-skill，跳过改版构建测试")

    RAILS = {"VBUS": (4.5, 5.5), "GND": (0.0, 0.0)}
    LOCK = ("CC1", "CC2")
    IFACES = {"usb": ("CC1", "CC2")}

    def test_revise_build_passes_all_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = revise(usb_ir(), both_ir(), tmp, tool=self.tool)
            self.assertIsNotNone(result.project)
            self.assertIn("0 错", result.build_summary)
            self.assertIn("score 100", result.build_summary)
            project = Path(result.project or "")
            self.assertTrue((project / "boardrev.eprj3").is_file())
            text = result.report_path.read_text(encoding="utf-8")
            self.assertIn("官方构建：", text)
            self.assertIn("score 100", text)

    def test_ledger_check_passes_on_revise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = revise(
                usb_ir(),
                both_ir(),
                tmp,
                tool=self.tool,
                rails=self.RAILS,
                lock=self.LOCK,
                interfaces=self.IFACES,
            )
            self.assertIsNotNone(result.check)
            check = result.check
            assert check is not None  # 给类型检查看
            self.assertEqual(check.violations, ())
            self.assertEqual(check.lost_refs, ())
            self.assertAlmostEqual(check.ratio, 1.0)
            self.assertTrue((Path(result.ledger_path or "")).is_file())
            text = result.report_path.read_text(encoding="utf-8")
            self.assertIn("核对结果：**0 条违反**", text)
            self.assertIn("工程级位号保留率：4 / 4 = 100%", text)
            self.assertIn("没锁不等于没改", text)

    def test_ledger_check_catches_dropped_cc_nets(self) -> None:
        """反例：把 USB-C 整个删掉，CC1/CC2 的锁定与接口核对必须报出来。"""
        with tempfile.TemporaryDirectory() as tmp:
            result = revise(
                usb_ir(),
                liion_ir(),
                tmp,
                tool=self.tool,
                rails=self.RAILS,
                lock=self.LOCK,
                interfaces=self.IFACES,
            )
            check = result.check
            assert check is not None
            self.assertGreater(len(check.violations), 0)
            kinds = {item.kind for item in check.violations}
            self.assertIn("locked", kinds)
            self.assertIn("interface", kinds)
            self.assertIn("CC1", {item.target for item in check.violations})
            text = result.report_path.read_text(encoding="utf-8")
            self.assertIn(f"核对结果：**{len(check.violations)} 条违反**", text)

    def test_unknown_locked_net_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(UnsupportedChange):
                revise(
                    usb_ir(),
                    both_ir(),
                    tmp,
                    tool=self.tool,
                    lock=("NOPE",),
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
