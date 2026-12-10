"""`scripts/team.py` 闸门自身的测试。

闸门是这套协作里唯一有判定权的东西，它自己出错不会有人兜底——所以这里的
断言针对「闸门会不会静默放行」，而不是「功能好不好用」。

三个真实事故，各对应一组用例（都发生在 T-001/T-002 的验收里）：
- `base` 留成 `HEAD`，Builder 一提交 `git diff HEAD..HEAD` 就是空集，scope/frozen
  双双 PASS 却什么都没查；
- 40 位十六进制但**不存在**的 base 让 `git diff` 退 128，旧代码把失败当空集；
- `git status --porcelain -z` 的重命名是两个 NUL 字段，第二个字段被误切三字符，
  切出 `ipts/team.py` 这种幻影路径。

所有用例都在临时仓库里跑，不依赖本工作树的脏/净状态。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import team  # noqa: E402


def git_run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class TempRepo:
    """一个只有 base 提交的一次性仓库。"""

    def __init__(self) -> None:
        self.path = Path(tempfile.mkdtemp(prefix="team-gate-test-"))
        git_run(self.path, "init", "-q")
        git_run(self.path, "config", "user.name", "gate-test")
        git_run(self.path, "config", "user.email", "gate-test@local")
        (self.path / "a.txt").write_text("a\n", encoding="utf-8")
        (self.path / "sub").mkdir()
        (self.path / "sub" / "b.txt").write_text("b\n", encoding="utf-8")
        git_run(self.path, "add", "-A")
        git_run(self.path, "commit", "-q", "-m", "base")
        self.base = git_run(self.path, "rev-parse", "HEAD").stdout.strip()

    def close(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


class GlobMatchTest(unittest.TestCase):
    def test_single_star_does_not_cross_directories(self) -> None:
        self.assertTrue(team.matches("src/boardrev/cli.py", ["src/boardrev/*.py"]))
        self.assertFalse(team.matches("src/boardrev/blocks/base.py", ["src/boardrev/*.py"]))

    def test_double_star_crosses_directories(self) -> None:
        self.assertTrue(team.matches("tests/cases/case-01-doc-gen/input/x/y.eprj3", ["tests/cases/*/input/**"]))
        self.assertTrue(team.matches("tests/cases/case-02/expected/board.json", team.DEFAULT_FROZEN))
        self.assertFalse(team.matches("tests/test_revise.py", team.DEFAULT_FROZEN))

    def test_frozen_dir_glob_covers_itself(self) -> None:
        """目录本身出现在改动列表里时也要算冻结（整目录被删/被移）。"""
        self.assertTrue(team.matches("vendor", team.DEFAULT_FROZEN))


class ScopeFailClosedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = TempRepo()

    def tearDown(self) -> None:
        self.repo.close()

    def test_moving_ref_is_rejected(self) -> None:
        files, error = team.scope_files({"id": "X", "base": "HEAD"}, self.repo.path)
        self.assertIsNone(files, "base 不是固定 SHA 时必须 fail-closed，不许返回空列表当干净")
        self.assertIn("fail-closed", error)

    def test_short_sha_is_rejected(self) -> None:
        files, error = team.scope_files({"id": "X", "base": self.repo.base[:7]}, self.repo.path)
        self.assertIsNone(files)
        self.assertIn("固定 SHA", error)

    def test_nonexistent_full_sha_is_rejected(self) -> None:
        """格式合法但提交不存在：git diff 会退 128，绝不能当成「无改动」。"""
        files, error = team.scope_files({"id": "X", "base": "deadbeef" * 5}, self.repo.path)
        self.assertIsNone(files)
        self.assertIn("不存在", error)

    def test_pinned_ancestor_sha_is_accepted(self) -> None:
        files, error = team.scope_files({"id": "X", "base": self.repo.base}, self.repo.path)
        self.assertEqual(error, "")
        self.assertEqual(files, [])


class ChangedFilesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = TempRepo()

    def tearDown(self) -> None:
        self.repo.close()

    def test_rename_records_both_sides_without_phantom_paths(self) -> None:
        git_run(self.repo.path, "mv", "a.txt", "c.txt")
        files, error = team.changed_files(self.repo.path, self.repo.base)
        self.assertEqual(error, "")
        self.assertIn("c.txt", files)
        self.assertIn("a.txt", files, "重命名要保留旧路径，否则冻结文件被改名移出就看不见")
        for name in files:
            self.assertFalse(name.startswith("ipts"), f"幻影路径：{name}")

    def test_deleted_file_is_visible(self) -> None:
        git_run(self.repo.path, "rm", "-q", "sub/b.txt")
        files, error = team.changed_files(self.repo.path, self.repo.base)
        self.assertEqual(error, "")
        self.assertIn("sub/b.txt", files)

    def test_untracked_nested_file_is_visible(self) -> None:
        nested = self.repo.path / "newdir" / "x.py"
        nested.parent.mkdir()
        nested.write_text("x = 1\n", encoding="utf-8")
        files, error = team.changed_files(self.repo.path, self.repo.base)
        self.assertEqual(error, "")
        self.assertIn("newdir/x.py", files)

    def test_committed_change_is_visible(self) -> None:
        """提交之后仍要按 base..HEAD 算差异——T-001 就是在这里盲的。"""
        target = self.repo.path / "a.txt"
        target.write_text("changed\n", encoding="utf-8")
        git_run(self.repo.path, "add", "-A")
        git_run(self.repo.path, "commit", "-q", "-m", "change")
        files, error = team.changed_files(self.repo.path, self.repo.base)
        self.assertEqual(error, "")
        self.assertIn("a.txt", files)


class CasePayloadTest(unittest.TestCase):
    def test_picks_json_line_out_of_noise(self) -> None:
        stdout = '标题行\n{"total": 3, "cases": []}\n耗时 1.0s\n'
        self.assertEqual(team.parse_case_payload(stdout)["total"], 3)

    def test_returns_none_on_garbage(self) -> None:
        self.assertIsNone(team.parse_case_payload("完全不是 JSON\n"))
        self.assertIsNone(team.parse_case_payload(""))


if __name__ == "__main__":
    unittest.main()
