"""一条命令跑完三个案例，不需要模型 key，不需要 EDA 客户端。

    python scripts/reproduce.py

| 案例 | 跑什么 | 与什么比对 |
|---|---|---|
| 一 · 读懂 | `read` 练习板工程 → board.json，再 `check` 跑规则 | `case-01-doc-gen/expected/board.json`、`report.md` |
| 二 · 改版 | `revise` USB-C → USB-C + 锂电，含账本核对 | `case-02-power-revise/expected/` 三个文本 |
| 三 · 检出 | `check` 缺陷板网表 | `case-03-defect-detection/expected/report.md` |

案例一、二要用官方 `netlist.js` / `build.js`；没拉官方工具时这两条会标记为
「跳过」，案例三照常跑。先跑 `scripts\\fetch-official.cmd` 再复跑一遍即可全绿。

退出码：0 = 全部一致（默认允许跳过）；1 = 不一致、命令失败或严格模式跳过。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASE1 = ROOT / "tests" / "cases" / "case-01-doc-gen"
CASE2 = ROOT / "tests" / "cases" / "case-02-power-revise"
CASE3 = ROOT / "tests" / "cases" / "case-03-defect-detection"

ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def cli(*args: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "boardrev.cli", *args],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def has_official_tool() -> bool:
    candidates = [os.environ.get("BOARDREV_EPRJ3_SKILL"), ROOT / "vendor/easyeda-eprj3-skill"]
    for item in candidates:
        if item and (Path(item) / "scripts" / "build.js").is_file():
            return True
    return False


def same(actual: Path, expected: Path) -> tuple[bool, str]:
    if not actual.is_file():
        return False, "产物缺失"
    if actual.read_bytes() == expected.read_bytes():
        return True, ""
    return False, f"与 {expected.relative_to(ROOT)} 不一致"


def case1() -> tuple[str, str]:
    expected_board = CASE1 / "expected" / "board.json"
    expected_report = CASE1 / "expected" / "report.md"
    with tempfile.TemporaryDirectory() as tmp:
        board = Path(tmp) / "board.json"
        read = cli(
            "read",
            "--project",
            str(CASE1 / "input" / "555_breathing_led"),
            "--rails",
            str(ROOT / "examples" / "555_rails.json"),
            "--out",
            str(board),
        )
        if read.returncode != 0:
            return "失败", (read.stderr or read.stdout).strip().splitlines()[-1]
        if not (board.is_file() and board.read_bytes() == expected_board.read_bytes()):
            return "失败", "board.json 与基线不一致"

        report = Path(tmp) / "report.md"
        check = cli("check", "--board", str(board), "--out", str(report))
        # 案例一的板本身有真实缺陷，check 退出码应为 1；看的是报告内容
        if check.returncode not in (0, 1):
            return "失败", (check.stderr or check.stdout).strip().splitlines()[-1]
        if not (report.is_file() and report.read_bytes() == expected_report.read_bytes()):
            return "失败", "规则报告与基线不一致"
    return "通过", "24 器件 / 21 网络 / 78 引脚，规则报告一致"


def case2() -> tuple[str, str]:
    actual = CASE2 / "actual"
    # 用相对路径调用：报告里会把复现命令原样写进去，绝对路径会让每次输出都不一样
    rel = lambda path: str(Path(path).relative_to(ROOT)).replace("\\", "/")  # noqa: E731
    result = cli(
        "revise",
        "--before",
        rel(CASE2 / "inputs" / "before.json"),
        "--after",
        rel(CASE2 / "inputs" / "after.json"),
        "--out",
        rel(actual),
        "--name",
        "boardrev",
        "--rails",
        rel(CASE2 / "inputs" / "rails.json"),
        "--lock",
        "CC1,CC2",
        "--interface",
        "usb=CC1,CC2",
    )
    if result.returncode != 0:
        return "失败", (result.stderr or result.stdout).strip().splitlines()[-1]

    expected = CASE2 / "expected"
    for name in ("change-plan.json", "变更报告.md", "ledger.json"):
        ok, reason = same(actual / name, expected / name)
        if not ok:
            return "失败", f"{name}：{reason}"
    return "通过", "四道门 0 错，账本 0 违反，三份文本一致"


def case3() -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.md"
        check = cli(
            "check",
            "--board",
            str(CASE3 / "input" / "broken_board.json"),
            "--out",
            str(report),
        )
        if check.returncode != 1:
            return "失败", f"缺陷板应当以 1 退出，实际 {check.returncode}"
        ok, reason = same(report, CASE3 / "expected" / "report.md")
        if not ok:
            return "失败", reason
    return "通过", "五类缺陷全部检出，报告一致"


def collect_rows(tool: bool) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    if tool:
        rows.append(("一 · 读懂", *case1()))
        rows.append(("二 · 改版", *case2()))
    else:
        skip = "跳过：没找到官方工具，先跑 scripts\\fetch-official.cmd"
        rows.append(("一 · 读懂", "跳过", skip))
        rows.append(("二 · 改版", "跳过", skip))
    rows.append(("三 · 检出", *case3()))
    return rows


def verdict_of(rows: list[tuple[str, str, str]], strict: bool) -> tuple[str, int]:
    """返回 (判定, 退出码)。判定只有三种：passed / failed / skipped。"""
    failed = [row for row in rows if row[1] == "失败"]
    skipped = [row for row in rows if row[1] == "跳过"]
    if failed:
        return "failed", 1
    if skipped:
        return "skipped", 1 if strict else 0
    return "passed", 0


def build_payload(
    rows: list[tuple[str, str, str]],
    verdict: str,
    code: int,
    strict: bool,
    tool: bool,
    elapsed: float,
) -> dict:
    """机器可读结果。

    `ok` 只表达一件事：**三个案例是不是都真跑过且都通过**，与退出码分开。
    非严格模式下「跳过两个」也会退 0，如果 `ok` 跟着退出码走，任何只看 `ok`
    的消费方都会把 1/3 当全绿。要退出码请读 `exit_ok`。
    """
    return {
        "ok": verdict == "passed",
        "verdict": verdict,
        "exit_ok": code == 0,
        "strict": bool(strict),
        "official_tool": tool,
        "total": len(rows),
        "passed": sum(1 for row in rows if row[1] == "通过"),
        "failed": sum(1 for row in rows if row[1] == "失败"),
        "skipped": sum(1 for row in rows if row[1] == "跳过"),
        "cases": [{"name": name, "status": status, "detail": detail} for name, status, detail in rows],
        "elapsed_s": round(elapsed, 1),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="复现三个 BoardRev 案例")
    parser.add_argument("--strict", action="store_true", help="任何跳过也视为验收失败")
    parser.add_argument("--json", action="store_true", help="输出机器可读结果（单行 JSON，闸门用）")
    args = parser.parse_args(argv)

    started = time.time()
    tool = has_official_tool()
    rows = collect_rows(tool)
    verdict, code = verdict_of(rows, args.strict)

    if args.json:
        payload = build_payload(rows, verdict, code, args.strict, tool, time.time() - started)
        # 单行输出：闸门按行解析，多行 JSON 会被截断
        print(json.dumps(payload, ensure_ascii=False))
        return code

    print("BoardRev 一键复跑（不需要 key，不需要客户端）")
    print()
    width = max(len(name) for name, _, _ in rows)
    for name, status, detail in rows:
        print(f"{name:<{width}}  {status:<4}  {detail}")
    print()

    if verdict == "failed":
        print(f"结果：{sum(1 for row in rows if row[1] == '失败')} 个案例不一致，见上面。")
    elif verdict == "skipped":
        skipped = sum(1 for row in rows if row[1] == "跳过")
        print(f"结果：{len(rows) - skipped} 个案例通过，{skipped} 个跳过。")
    else:
        print(f"结果：{len(rows)} 个案例全部通过。")
    print(f"耗时 {time.time() - started:.1f}s")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
