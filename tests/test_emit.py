"""装配层测试：IR → design.json → 官方构建。

构建测试需要官方 easyeda-eprj3-skill。找不到就跳过，不让本地开发因为缺
一个外部仓库而失败。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.assemble import (  # noqa: E402
    OfficialToolMissing,
    assemble,
    find_tool,
    summarize,
)
from boardrev.emit import PENDING_BLOCKS, emit  # noqa: E402
from boardrev.ir import (  # noqa: E402
    Battery,
    DesignIR,
    PowerSource,
    PowerSpec,
)


def usb_ir() -> DesignIR:
    return DesignIR(intent="USB-C 供电练习板", power=PowerSpec(source=PowerSource.USB_C), peripherals=[])


class EmitTest(unittest.TestCase):
    def test_usb_design_has_expected_parts_and_nets(self) -> None:
        design = emit(usb_ir())
        self.assertEqual({part["id"] for part in design["parts"]}, {"J1", "C1", "R1", "R2"})
        self.assertEqual(design["powers"], {"VBUS": "up", "GND": "down"})
        self.assertFalse(design["pcb"])
        nets = {net for part in design["parts"] for net in part["pins"].values()}
        self.assertEqual(nets, {"VBUS", "GND", "CC1", "CC2"})

    def test_every_part_has_a_placement(self) -> None:
        design = emit(usb_ir())
        placed = set(design["sch"]["place"])
        self.assertEqual(placed, {part["id"] for part in design["parts"]})

    def test_liion_block_is_not_encoded_yet(self) -> None:
        ir = DesignIR(
            intent="锂电",
            power=PowerSpec(source=PowerSource.LIION, battery=Battery(capacity_mah=1000)),
            peripherals=[],
        )
        with self.assertRaisesRegex(Exception, "8205A"):
            emit(ir)
        self.assertIn("power.liion", PENDING_BLOCKS)

    def test_invalid_ir_is_rejected(self) -> None:
        ir = DesignIR(
            intent="锂电但没给电池",
            power=PowerSpec(source=PowerSource.LIION),
            peripherals=[],
        )
        with self.assertRaises(ValueError):
            emit(ir)


class AssembleTest(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.tool = find_tool()
        except OfficialToolMissing:
            self.skipTest("未找到官方 easyeda-eprj3-skill，跳过构建测试")

    def test_build_passes_all_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = assemble(usb_ir(), tmp, tool=self.tool)
            report = result["report"]
            for gate in ("validate", "erc", "intent"):
                self.assertEqual(report[gate]["errors"], [], gate)
            self.assertEqual(report["lint"]["errors"], 0)
            self.assertEqual(report["lint"]["score"], 100)
            self.assertTrue((Path(tmp) / "boardrev" / "boardrev.eprj3").exists())
            self.assertIn("0 错", summarize(report))
            # design.json 必须能读回来，说明写盘格式稳定
            saved = json.loads((Path(tmp) / "design.json").read_text(encoding="utf-8"))
            self.assertEqual(len(saved["parts"]), 4)


class FindToolTest(unittest.TestCase):
    def test_relative_path_is_resolved_to_absolute(self) -> None:
        """回归：相对路径当 cwd 用，会让脚本路径拼成 vendor/x/vendor/x。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skill"
            (root / "scripts").mkdir(parents=True)
            (root / "scripts" / "build.js").write_text("", encoding="utf-8")

            previous = Path.cwd()
            os.chdir(tmp)
            try:
                found = find_tool("skill")
            finally:
                os.chdir(previous)

            self.assertTrue(found.is_absolute(), found)
            self.assertTrue((found / "scripts" / "build.js").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
