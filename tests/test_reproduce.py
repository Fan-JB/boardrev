"""`scripts/reproduce.py` 的机器可读输出契约。

闸门（`scripts/team.py check`）靠 `--json` 判定案例是否通过，所以这里的断言
就是闸门的地基：字段齐、计数自洽、`ok` 只表示「全跑过且全通过」、退出码另有
`exit_ok`、文本模式的旧行为不被破坏。

红队（T-001 E-1）指出过一个真实的坑：非严格模式下跳过案例会退 0，如果 `ok`
跟着退出码走，只看 `ok` 的消费方会把 1/3 当全绿。下面 `build_payload` 的两条
用例就是钉这个的。
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import reproduce  # noqa: E402

REQUIRED = {
    "ok",
    "verdict",
    "exit_ok",
    "strict",
    "official_tool",
    "total",
    "passed",
    "failed",
    "skipped",
    "cases",
    "elapsed_s",
}


def run_reproduce(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/reproduce.py", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )


class ReproduceJsonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.proc = run_reproduce("--strict", "--json")
        cls.payload = json.loads(cls.proc.stdout.strip())

    def test_stdout_is_single_json_object(self) -> None:
        """必须只有一行 JSON：闸门按行取，多行会被前一行截断。"""
        lines = [line for line in self.proc.stdout.strip().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, f"stdout 应只有一行，实际 {len(lines)} 行")
        self.assertTrue(lines[0].startswith("{") and lines[0].endswith("}"))

    def test_payload_has_required_fields(self) -> None:
        self.assertEqual(REQUIRED - set(self.payload), set())

    def test_counts_are_consistent(self) -> None:
        cases = self.payload["cases"]
        self.assertEqual(self.payload["total"], len(cases))
        self.assertEqual(
            self.payload["passed"] + self.payload["failed"] + self.payload["skipped"],
            self.payload["total"],
        )
        self.assertEqual(
            [case["name"] for case in cases],
            ["一 · 读懂", "二 · 改版", "三 · 检出"],
        )

    def test_verdict_matches_counts(self) -> None:
        if self.payload["failed"]:
            self.assertEqual(self.payload["verdict"], "failed")
            self.assertFalse(self.payload["ok"])
        elif self.payload["skipped"]:
            # 严格模式下跳过也算失败，verdict 仍是 skipped
            self.assertEqual(self.payload["verdict"], "skipped")
            self.assertFalse(self.payload["ok"])
        else:
            self.assertEqual(self.payload["verdict"], "passed")
            self.assertTrue(self.payload["ok"])

    def test_exit_code_matches_exit_ok(self) -> None:
        self.assertEqual(self.proc.returncode == 0, self.payload["exit_ok"])

    def test_text_mode_still_human_readable(self) -> None:
        """不带 --json 时保持原样：中文结果行，开头不是 JSON。"""
        proc = run_reproduce("--strict")
        self.assertIn("结果：", proc.stdout)
        self.assertFalse(proc.stdout.lstrip().startswith("{"))
        self.assertIn("BoardRev 一键复跑", proc.stdout)


class PayloadContractTest(unittest.TestCase):
    """不跑子进程，直接钉判定语义——快，且不受环境里有没有官方工具影响。"""

    def test_skipped_is_not_ok_even_when_exit_is_zero(self) -> None:
        rows = [
            ("一 · 读懂", "跳过", "缺官方工具"),
            ("二 · 改版", "跳过", "缺官方工具"),
            ("三 · 检出", "通过", ""),
        ]
        verdict, code = reproduce.verdict_of(rows, strict=False)
        payload = reproduce.build_payload(rows, verdict, code, False, False, 0.1)
        self.assertEqual((verdict, code), ("skipped", 0))
        self.assertFalse(payload["ok"], "只跑通 1/3 不能算 ok")
        self.assertTrue(payload["exit_ok"], "退出码确实是 0，这才是 exit_ok 的用途")
        self.assertEqual(payload["skipped"], 2)
        self.assertEqual(payload["passed"], 1)

    def test_failed_beats_skipped(self) -> None:
        rows = [
            ("一 · 读懂", "失败", "与 expected 不一致"),
            ("二 · 改版", "跳过", "缺工具"),
            ("三 · 检出", "通过", ""),
        ]
        self.assertEqual(reproduce.verdict_of(rows, strict=False), ("failed", 1))
        self.assertEqual(reproduce.verdict_of(rows, strict=True), ("failed", 1))

    def test_all_pass_is_ok(self) -> None:
        rows = [("一", "通过", ""), ("二", "通过", ""), ("三", "通过", "")]
        verdict, code = reproduce.verdict_of(rows, strict=True)
        payload = reproduce.build_payload(rows, verdict, code, True, True, 1.2)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["exit_ok"])
        self.assertEqual(payload["passed"], payload["total"])


if __name__ == "__main__":
    unittest.main()
