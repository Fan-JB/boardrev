"""`scripts/team.py` 闸门自身的测试。

闸门是这套协作里唯一有判定权的东西，它自己出错不会有人兜底——所以这里的
断言针对的是「闸门会不会静默放行」，而不是「功能好不好用」。

两个已发生过的真实事故，各有一条对应用例：
- T-001 验收：`base` 留成 `HEAD`，Builder 一提交，`git diff HEAD..HEAD` 就是空集，
  scope/frozen 双双报 PASS 却什么都没查。
- T-001 红队：`check_cases` 只查 failed/skipped 为 0，案例被静默少跑一个仍然 PASS。
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import team  # noqa: E402


def head_sha() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


class GlobMatchTest(unittest.TestCase):
    def test_single_star_does_not_cross_directories(self) -> None:
        self.assertTrue(team.matches("src/boardrev/cli.py", ["src/boardrev/*.py"]))
        self.assertFalse(team.matches("src/boardrev/blocks/base.py", ["src/boardrev/*.py"]))

    def test_double_star_crosses_directories(self) -> None:
        self.assertTrue(team.matches("tests/cases/case-02-power-revise/expected/board.json", team.DEFAULT_FROZEN))
        self.assertTrue(team.matches("tests/cases/case-01-doc-gen/input/x/y.eprj3", ["tests/cases/*/input/**"]))
        self.assertFalse(team.matches("tests/test_revise.py", team.DEFAULT_FROZEN))

    def test_frozen_dir_glob_covers_itself(self) -> None:
        """目录本身出现在改动列表里时也要算冻结（删除/重命名整个目录）。"""
        self.assertTrue(team.matches("vendor", team.DEFAULT_FROZEN))


class ScopeFailClosedTest(unittest.TestCase):
    def test_moving_ref_is_rejected(self) -> None:
        files, error = team.scope_files({"id": "X", "base": "HEAD"}, ROOT)
        self.assertIsNone(files, "base 不是固定 SHA 时必须 fail-closed，不许返回空列表当干净")
        self.assertIn("fail-closed", error)

    def test_short_sha_is_rejected(self) -> None:
        files, error = team.scope_files({"id": "X", "base": "fb8ba35"}, ROOT)
        self.assertIsNone(files)
        self.assertIn("固定 SHA", error)

    def test_pinned_sha_is_accepted_and_sees_changes(self) -> None:
        files, error = team.scope_files({"id": "X", "base": head_sha()}, ROOT)
        self.assertEqual(error, "")
        self.assertIsNotNone(files)
        # 本测试文件此刻是未跟踪状态，必须出现在改动里，否则 scope 就是瞎的
        self.assertIn("tests/test_team.py", files or [])


class CasePayloadTest(unittest.TestCase):
    def test_picks_json_line_out_of_noise(self) -> None:
        stdout = '标题行\n{"total": 3, "cases": []}\n耗时 1.0s\n'
        self.assertEqual(team.parse_case_payload(stdout)["total"], 3)

    def test_returns_none_on_garbage(self) -> None:
        self.assertIsNone(team.parse_case_payload("完全不是 JSON\n"))
        self.assertIsNone(team.parse_case_payload(""))


if __name__ == "__main__":
    unittest.main()
