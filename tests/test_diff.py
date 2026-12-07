"""变更计划测试：两份 IR 的差异 → 块级增删 + 影响面。

判断标准只有三条：该加的块加上、该删的块删掉、保留块只复核共享网络。
另外锁住"同一对输入逐字节一致"，这是案例能复现的前提。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.diff import diff  # noqa: E402
from boardrev.ir import (  # noqa: E402
    Battery,
    BusType,
    DesignIR,
    Peripheral,
    PowerSource,
    PowerSpec,
)


def usb_ir() -> DesignIR:
    return DesignIR(
        intent="USB-C 供电练习板",
        power=PowerSpec(source=PowerSource.USB_C),
        peripherals=[],
    )


def liion_ir() -> DesignIR:
    return DesignIR(
        intent="锂电供电练习板",
        power=PowerSpec(source=PowerSource.LIION, battery=Battery(capacity_mah=1000)),
        peripherals=[],
    )


def both_ir() -> DesignIR:
    return DesignIR(
        intent="USB-C 充电 + 锂电供电",
        power=PowerSpec(source=PowerSource.BOTH, battery=Battery(capacity_mah=1000)),
        peripherals=[],
    )


class DiffTest(unittest.TestCase):
    def test_usb_to_both_adds_liion_and_keeps_usb(self) -> None:
        plan = diff(usb_ir(), both_ir())
        self.assertEqual(plan.added_blocks, ("power.liion",))
        self.assertEqual(plan.removed_blocks, ())
        self.assertEqual(plan.kept_blocks, ("power.usb_c",))
        # USB-C 的 VBUS/GND 要接上充电器，等于被改过，必须复核
        self.assertEqual(plan.recheck_blocks, ("power.usb_c",))
        self.assertEqual(plan.recheck_nets, ("GND", "VBUS"))
        self.assertEqual(plan.kept_part_ratio, 1.0)
        self.assertEqual(len(plan.added_parts), 14)

    def test_both_to_usb_removes_liion_and_drops_its_parts(self) -> None:
        plan = diff(both_ir(), usb_ir())
        self.assertEqual(plan.removed_blocks, ("power.liion",))
        self.assertEqual(len(plan.removed_parts), 14)
        self.assertAlmostEqual(plan.kept_part_ratio, 4 / 18, places=4)
        self.assertTrue(plan.changed)

    def test_usb_to_liion_replaces_the_power_block(self) -> None:
        plan = diff(usb_ir(), liion_ir())
        self.assertEqual(plan.added_blocks, ("power.liion",))
        self.assertEqual(plan.removed_blocks, ("power.usb_c",))
        self.assertEqual(plan.kept_blocks, ())
        self.assertEqual(plan.recheck_nets, ())
        self.assertEqual(plan.kept_part_ratio, 0.0)

    def test_identical_ir_is_not_a_change(self) -> None:
        plan = diff(usb_ir(), usb_ir())
        self.assertFalse(plan.changed)
        self.assertEqual(plan.fields, ())
        self.assertEqual(plan.added_blocks, ())
        self.assertEqual(plan.removed_blocks, ())
        self.assertEqual(plan.kept_part_ratio, 1.0)
        self.assertTrue(any("不需要改版" in line for line in plan.summary().splitlines()))

    def test_battery_parameter_change_is_reported(self) -> None:
        first = both_ir()
        second = DesignIR(
            intent="USB-C 充电 + 锂电供电",
            power=PowerSpec(source=PowerSource.BOTH, battery=Battery(capacity_mah=2000)),
            peripherals=[],
        )
        plan = diff(first, second)
        fields = {change.field for change in plan.fields}
        self.assertEqual(fields, {"power.battery"})
        self.assertFalse(plan.added_blocks)
        self.assertFalse(plan.removed_blocks)

    def test_constraint_change_is_reported(self) -> None:
        first = usb_ir()
        second = DesignIR(
            intent="USB-C 供电练习板",
            power=PowerSpec(source=PowerSource.USB_C),
            peripherals=[],
            constraints=type(first.constraints)(cost_cny_max=30.0),
        )
        plan = diff(first, second)
        self.assertEqual([change.field for change in plan.fields], ["constraints.cost_cny_max"])

    def test_peripheral_change_is_flagged_as_out_of_scope(self) -> None:
        with_display = DesignIR(
            intent="带屏幕",
            power=PowerSpec(source=PowerSource.USB_C),
            peripherals=[Peripheral(type="display", bus=BusType.SPI, attrs={"size_inch": 1.3})],
        )
        plan = diff(usb_ir(), with_display)
        self.assertEqual(
            [change.field for change in plan.fields], ["peripherals.display@spi"]
        )
        self.assertTrue(any("外设" in note for note in plan.notes))

    def test_plan_json_is_stable(self) -> None:
        first = diff(usb_ir(), both_ir()).to_json()
        second = diff(usb_ir(), both_ir()).to_json()
        self.assertEqual(first, second)

    def test_summary_names_blocks_and_ratio(self) -> None:
        text = diff(usb_ir(), both_ir()).summary()
        self.assertIn("power.liion", text)
        self.assertIn("100%", text)
        self.assertIn("GND", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
