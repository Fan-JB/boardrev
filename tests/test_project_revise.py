"""工程入口的测试：改版前那一侧必须是盘上那个真工程，不是重建出来的前版。

这组测试盯的就是这件事：账本里的 CC1/CC2 端点，应当来自 `--project` 目录里
那份 `.esch2` 读出来的网表。所以反例不是手写一个 board.json，而是把工程里
的网络标签改掉，再让命令去读——绕开 reader 的反例证明不了 reader 被用上了。

另外两组守门测试：

- 写入位置（`out / name`）必须和输入工程互不包含，否则构建会先覆盖输入；
- 输入必须是本轮支持的那条基线，别的板子在做任何改动之前就要被挡下来。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.assemble import OfficialToolMissing, assemble, find_tool  # noqa: E402
from boardrev.ir import (  # noqa: E402
    Battery,
    BusType,
    DesignIR,
    Peripheral,
    PowerSource,
    PowerSpec,
)
from boardrev.model import Board, Component  # noqa: E402
from boardrev.reader import ReadError, project_digest  # noqa: E402
from boardrev.revise import (  # noqa: E402
    InputRejected,
    UnsupportedChange,
    compare_endpoints,
    revise_from_project,
)

RAILS = {"VBUS": (4.5, 5.5), "GND": (0.0, 0.0)}
LOCK = ("CC1", "CC2")
IFACES = {"usb": ("CC1", "CC2")}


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


def rename_net(project: Path, old: str, new: str) -> int:
    """把工程里 `key=NET` 的网络名标签改掉，模拟"输入工程里没这条网络"。"""
    changed = 0
    for path in sorted(project.rglob("*.esch2")):
        lines = path.read_bytes().decode("utf-8").split("\n")
        touched = False
        for index, line in enumerate(lines):
            if '"key":"NET"' in line and f'"value":"{old}"' in line:
                lines[index] = line.replace(f'"value":"{old}"', f'"value":"{new}"')
                touched = True
                changed += 1
        if touched:
            path.write_bytes("\n".join(lines).encode("utf-8"))
    return changed


def swap_pin_numbers(project: Path, left: str, right: str) -> int:
    """对调符号上两个 `key":"Pin Number"` 的编号，模拟"网络一样、端点换了"。"""
    changed = 0
    for path in sorted(project.rglob("*.esch2")):
        lines = path.read_bytes().decode("utf-8").split("\n")
        touched = False
        for index, line in enumerate(lines):
            if '"key":"Pin Number"' not in line:
                continue
            if f'"value":"{left}"' in line:
                lines[index] = line.replace(f'"value":"{left}"', f'"value":"{right}"')
                touched = True
                changed += 1
            elif f'"value":"{right}"' in line:
                lines[index] = line.replace(f'"value":"{right}"', f'"value":"{left}"')
                touched = True
                changed += 1
        if touched:
            path.write_bytes("\n".join(lines).encode("utf-8"))
    return changed


class EndpointTest(unittest.TestCase):
    def _board(self, nets: dict[str, list[tuple[str, str]]]) -> Board:
        board = Board()
        for ref in sorted({ref for pins in nets.values() for ref, _ in pins}):
            board.add(Component(ref=ref))
        for net, pins in nets.items():
            for ref, pin in pins:
                board.connect(net, ref, pin)
        return board

    def test_identical_endpoints_pass(self) -> None:
        pins = [("J1", "CC1"), ("R1", "1")]
        before = self._board({"CC1": pins})
        after = self._board({"CC1": pins})
        result = compare_endpoints(before, after, ("CC1",))
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].ok)
        self.assertEqual(result[0].verdict(), "一致")

    def test_extra_pin_fails(self) -> None:
        before = self._board({"CC1": [("J1", "CC1"), ("R1", "1")]})
        after = self._board({"CC1": [("J1", "CC1"), ("R1", "1"), ("U2", "CC")]})
        result = compare_endpoints(before, after, ("CC1",))[0]
        self.assertFalse(result.ok)
        self.assertEqual(result.gained, (("U2", "CC"),))
        self.assertIn("多 U2-CC", result.verdict())

    def test_lost_pin_fails(self) -> None:
        before = self._board({"CC1": [("J1", "CC1"), ("R1", "1")]})
        after = self._board({"CC1": [("J1", "CC1")]})
        result = compare_endpoints(before, after, ("CC1",))[0]
        self.assertFalse(result.ok)
        self.assertEqual(result.lost, (("R1", "1"),))
        self.assertIn("少 R1-1", result.verdict())

    def test_net_missing_on_either_side_fails(self) -> None:
        board = self._board({"VBUS": [("J1", "VBUS")]})
        empty = self._board({})
        gone_after = compare_endpoints(board, empty, ("VBUS",))[0]
        self.assertFalse(gone_after.ok)
        self.assertFalse(gone_after.after_present)
        self.assertIn("改版工程里没有", gone_after.verdict())
        gone_before = compare_endpoints(empty, board, ("VBUS",))[0]
        self.assertFalse(gone_before.ok)
        self.assertIn("输入工程里没有", gone_before.verdict())


class GuardTest(unittest.TestCase):
    def test_missing_project_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ReadError):
                revise_from_project(
                    Path(tmp) / "nope", Path(tmp) / "a.json", Path(tmp) / "out"
                )

    def test_output_inside_input_project_is_refused(self) -> None:
        """改版必须写新目录：把 --out 指到输入工程里面要直接拒绝。"""
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "board"
            project.mkdir()
            with self.assertRaises(InputRejected):
                revise_from_project(
                    project, Path(tmp) / "a.json", project / "build"
                )
            with self.assertRaises(InputRejected):
                revise_from_project(project, Path(tmp) / "a.json", project)
            self.assertEqual(list(project.iterdir()), [], "拒绝时不应写进输入工程")

    def test_output_parent_with_same_name_is_refused(self) -> None:
        """`--out` 是输入的父目录、`--name` 又等于输入目录名：构建会覆盖输入。

        真正被写入的是 `out / name`，只查 `--out` 会漏掉这个组合。
        """
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / "probe"
            project = parent / "boardrev"
            project.mkdir(parents=True)
            payload = project / "boardrev.eprj3"
            payload.write_bytes(b"placeholder")
            before = payload.read_bytes()

            with self.assertRaises(InputRejected) as caught:
                revise_from_project(
                    project, Path(tmp) / "after.json", parent, name="boardrev"
                )
            self.assertIn("与输入工程相同", str(caught.exception))
            self.assertEqual(payload.read_bytes(), before, "输入工程被改动了")
            self.assertEqual(
                sorted(path.name for path in parent.iterdir()),
                ["boardrev"],
                "拒绝时不应在父目录写任何东西",
            )

    def test_output_that_contains_the_input_is_refused(self) -> None:
        """`out / name` 把输入工程包在里面，同样会改写输入。"""
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "seed" / "boardrev"
            project.mkdir(parents=True)
            with self.assertRaises(InputRejected) as caught:
                revise_from_project(
                    project, Path(tmp) / "a.json", Path(tmp), name="seed"
                )
            self.assertIn("包在里面", str(caught.exception))

    def test_project_name_must_be_a_single_directory_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "board"
            project.mkdir()
            for name in ("", "..", "a/b", "a\\b", "build.", " C:"):
                with self.subTest(name=name):
                    with self.assertRaises(InputRejected):
                        revise_from_project(
                            project, Path(tmp) / "a.json", Path(tmp) / "out", name=name
                        )


class ProjectReviseTest(unittest.TestCase):
    """需要官方工具：先把 USB-C 基线工程真的构建出来，再拿它当输入。"""

    def setUp(self) -> None:
        try:
            self.tool = find_tool()
        except OfficialToolMissing:
            self.skipTest("未找到官方 easyeda-eprj3-skill，跳过工程入口测试")
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        # 一份真的、可复现的基线工程：CC1/CC2 与账本里的端点一致
        built = assemble(usb_ir(), self.tmp / "seed", name="boardrev", tool=self.tool)
        self.project = Path(built["project"])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_ir(self, ir: DesignIR, name: str = "after.json") -> Path:
        path = self.tmp / name
        path.write_text(ir.to_json() + "\n", encoding="utf-8")
        return path

    def _run(self, project: Path, after: Path, out: str, **kwargs):
        return revise_from_project(
            project,
            after,
            self.tmp / out,
            name="boardrev",
            tool=self.tool,
            rails=RAILS,
            lock=kwargs.pop("lock", LOCK),
            interfaces=kwargs.pop("interfaces", IFACES),
            **kwargs,
        )

    def test_ledger_comes_from_the_project_on_disk(self) -> None:
        result = self._run(self.project, self._write_ir(both_ir()), "out")
        self.assertTrue(result.ok, result.check.summary())
        # 账本里的端点必须就是工程读出来的那两个
        self.assertEqual(
            set(result.ledger.locked["CC1"]), {("J1", "CC1"), ("R1", "1")}
        )
        self.assertEqual(
            set(result.ledger.locked["CC2"]), {("J1", "CC2"), ("R2", "1")}
        )
        self.assertEqual(result.violations, ())
        self.assertEqual([item.net for item in result.endpoints], ["CC1", "CC2"])
        self.assertTrue(all(item.ok for item in result.endpoints))

    def test_input_project_is_not_modified(self) -> None:
        before = project_digest(self.project)
        result = self._run(self.project, self._write_ir(both_ir()), "out")
        self.assertEqual(project_digest(self.project).digest, before.digest)
        self.assertEqual(result.digest_before.digest, result.digest_after.digest)
        text = result.report_path.read_text(encoding="utf-8")
        self.assertIn("两个指纹相同", text)

    def test_missing_locked_net_in_input_is_rejected(self) -> None:
        """反例：把工程里的 CC2 改名，输入校验必须点名 CC2 并停下。"""
        broken = self.tmp / "seed" / "broken"
        shutil.copytree(self.project, broken)
        self.assertEqual(rename_net(broken, "CC2", "CCX"), 1)
        with self.assertRaises(InputRejected) as caught:
            self._run(broken, self._write_ir(both_ir()), "out-broken")
        message = str(caught.exception)
        self.assertIn("CC2", message)
        self.assertIn("不在输入工程里", message)
        self.assertFalse((self.tmp / "out-broken").exists(), "拒绝时不应产出工程")

    def test_no_named_constraints_is_rejected(self) -> None:
        """不点名要保留什么，就无法确定边界，必须停下而不是"看着通过"。"""
        with self.assertRaises(InputRejected) as caught:
            self._run(self.project, self._write_ir(both_ir()), "out-nameless", lock=(), interfaces={})
        self.assertIn("没有点名", str(caught.exception))

    def test_output_collision_with_real_project_keeps_input_intact(self) -> None:
        """真工程版覆盖回归：`--out` 用父目录、`--name` 用输入目录名。

        构建会写到 `<父目录>/<输入目录名>`，也就是输入工程本身。要求：拒绝、
        输入逐个文件哈希不变、而且**没有调用构建**。
        """
        parent = self.project.parent
        before = project_digest(self.project)
        design_before = (parent / "design.json").read_bytes()

        with self.assertRaises(InputRejected):
            revise_from_project(
                self.project,
                self._write_ir(both_ir()),
                parent,
                name="boardrev",
                tool=self.tool,
                rails=RAILS,
                lock=LOCK,
                interfaces=IFACES,
            )

        self.assertEqual(project_digest(self.project).digest, before.digest, "输入工程被改动了")
        self.assertEqual(
            (parent / "design.json").read_bytes(), design_before, "构建被调用了"
        )

    def test_non_baseline_input_is_refused_before_building(self) -> None:
        """反例：把 18 个器件的改版工程当输入、只锁 CC1/CC2。

        只查"点名网络在不在"会让这条命令以 0 退出，而实际把板子缩到 4 个器件。
        本轮支持范围只有原始 USB-C 基线，这里必须在构建前拒绝。
        """
        full = self.tmp / "full"
        assemble(both_ir(), full, name="boardrev", tool=self.tool)
        fat = full / "boardrev"
        out = self.tmp / "out-reject"
        before = project_digest(fat)

        with self.assertRaises(InputRejected) as caught:
            revise_from_project(
                fat,
                self._write_ir(usb_ir(), "target.json"),
                out,
                name="boardrev",
                tool=self.tool,
                rails=RAILS,
                lock=LOCK,
                interfaces=IFACES,
            )

        message = str(caught.exception)
        self.assertIn("不是本轮支持的那条基线", message)
        self.assertIn("多出器件", message)
        self.assertIn("在构建之前停下", message)
        self.assertFalse(out.exists(), "拒绝时不应生成改版工程")
        self.assertEqual(project_digest(fat).digest, before.digest, "拒绝时不应动输入工程")

    def test_peripheral_target_is_refused(self) -> None:
        """目标带外设：块库只有电源块，拒绝在构建之前。"""
        after = DesignIR(
            intent="加一块屏",
            power=PowerSpec(source=PowerSource.BOTH, battery=Battery(capacity_mah=1000)),
            peripherals=[Peripheral(type="display", bus=BusType.SPI)],
        )
        out = self.tmp / "out-periph"
        with self.assertRaises(UnsupportedChange) as caught:
            self._run(self.project, self._write_ir(after, "periph.json"), "out-periph")
        self.assertIn("外设", str(caught.exception))
        self.assertFalse(out.exists(), "拒绝时不应生成改版工程")

    def test_negative_script_refuses_existing_target(self) -> None:
        """反例生成脚本不许替调用方删目录：目标已存在就拒绝。"""
        script = (
            Path(__file__).resolve().parents[1] / "scripts" / "make_case02_negative.py"
        )
        target = self.tmp / "existing-target"
        target.mkdir()
        marker = target / "keep-me.txt"
        marker.write_text("别删我", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, str(script), "--source", str(self.project), "--out", str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        self.assertEqual(proc.returncode, 1, proc.stderr or proc.stdout)
        self.assertIn("已存在", proc.stderr)
        self.assertTrue(marker.is_file(), "目标目录被删了")


    def test_non_both_target_is_rejected(self) -> None:
        """目标只支持「保留 USB-C、增加锂电」（source=both）。

        `usb_c→usb_c` 没有改版内容，跑出来的"改版工程"会和输入一模一样却报成功；
        `liion` 会把 Type-C 口连同 CC1/CC2 一起删掉——那是换电源方案，不是改版。
        """
        cases = {"same.json": usb_ir(), "liion.json": liion_ir()}
        for name, ir in cases.items():
            with self.subTest(target=name):
                out = self.tmp / f"out-{Path(name).stem}"
                with self.assertRaises(UnsupportedChange) as caught:
                    self._run(self.project, self._write_ir(ir, name), out.name)
                message = str(caught.exception)
                self.assertIn("power.source=both", message)
                self.assertIn(ir.power.source.value, message)
                self.assertFalse(out.exists(), "拒绝时不应生成改版工程")

    def test_swapped_power_pins_are_rejected(self) -> None:
        """反例：器件和网络都不变，只把 J1 的 GND/VBUS 引脚编号对调。

        CC1/CC2 一动没动，所以"点名网络都在"照样成立；变的是 GND/VBUS 的端点。
        基线比对必须比到引脚，否则这种输入会被报成成功。
        """
        broken = self.tmp / "seed" / "swapped"
        shutil.copytree(self.project, broken)
        self.assertEqual(swap_pin_numbers(broken, "A4B9", "A1B12"), 2)

        out = self.tmp / "out-swapped"
        with self.assertRaises(InputRejected) as caught:
            self._run(broken, self._write_ir(both_ir()), "out-swapped")

        message = str(caught.exception)
        self.assertIn("不是本轮支持的那条基线", message)
        self.assertIn("GND", message)
        self.assertIn("GND#A4B9", message)
        self.assertIn("VBUS#A1B12", message)
        self.assertFalse(out.exists(), "拒绝时不应生成改版工程")

    def test_report_is_byte_identical_on_rerun(self) -> None:
        after = self._write_ir(both_ir())
        first = self._run(self.project, after, "out")
        first_bytes = first.report_path.read_bytes()
        second = self._run(self.project, after, "out")
        self.assertEqual(first_bytes, second.report_path.read_bytes())
        self.assertEqual(first.ledger_path.read_bytes(), second.ledger_path.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
