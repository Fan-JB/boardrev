"""装配编排。

两条出口：
- 没有几何时：`build.js --geometry`，只解析引脚与焊盘，不写工程。
- 有几何时：`build.js --report`，落盘并跑官方五道门，把报告收回来。

我们不自己写 `.eprj3`，也不自己实现 ERC/DRC——这两件事交给官方工具，
见 `docs/官方工具分工表.md`。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from .emit import write
from .ir import DesignIR, PowerSource, PowerSpec


class OfficialToolMissing(RuntimeError):
    """找不到官方 easyeda-eprj3-skill。"""


class BuildFailed(RuntimeError):
    """官方构建返回非零。"""


def find_tool(explicit: str | Path | None = None) -> Path:
    """按优先级找官方仓库：参数 → 环境变量 → 当前目录 vendor → 仓库根 vendor。"""
    repo_root = Path(__file__).resolve().parents[2]
    candidates = [
        explicit,
        os.environ.get("BOARDREV_EPRJ3_SKILL"),
        Path("vendor/easyeda-eprj3-skill"),
        repo_root / "vendor/easyeda-eprj3-skill",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if (path / "scripts" / "build.js").is_file():
            # 必须返回绝对路径：_run 会把这个目录当 cwd，脚本路径若仍是相对路径
            # 就会相对新 cwd 再拼一次，变成 vendor/x/vendor/x/scripts/build.js
            return path.resolve()
    raise OfficialToolMissing(
        "找不到官方 easyeda-eprj3-skill。克隆到 vendor/easyeda-eprj3-skill，"
        "或设置环境变量 BOARDREV_EPRJ3_SKILL 指向仓库根目录。"
    )


def _run(
    tool: Path, args: list[str], timeout: int = 180
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", str(tool / "scripts" / "build.js"), *args],
        cwd=tool,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def geometry(design_path: str | Path, *, tool: str | Path | None = None) -> dict[str, Any]:
    """只解析几何，不写工程。返回 build.js 的 JSON。"""
    tool_path = find_tool(tool)
    proc = _run(tool_path, ["--design", str(Path(design_path).resolve()), "--geometry"])
    if proc.returncode != 0:
        raise BuildFailed(proc.stderr.strip() or proc.stdout.strip())
    return json.loads(proc.stdout)


def build(
    design_path: str | Path,
    project_dir: str | Path,
    *,
    tool: str | Path | None = None,
    report_path: str | Path | None = None,
    timeout: int = 180,
    force: bool = False,
) -> dict[str, Any]:
    """完整构建：写工程 + 五道门 + 报告。返回解析后的 build.json。"""
    tool_path = find_tool(tool)
    # build.js 的 cwd 是工具目录，所有路径必须先转绝对，否则会被解析到工具目录下面
    design = Path(design_path).resolve()
    project = Path(project_dir).resolve()
    report = Path(report_path).resolve() if report_path else project / "build.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    args = [
        "--design",
        str(design),
        "--dir",
        str(project),
        "--report",
        str(report),
    ]
    if force:
        # build.js 默认拒绝写非空目录；改版要能重跑，重跑就得覆盖
        args.append("--force")
    proc = _run(tool_path, args, timeout=timeout)
    if proc.returncode != 0:
        raise BuildFailed((proc.stderr or proc.stdout).strip())
    data = json.loads(report.read_text(encoding="utf-8"))
    data["_stdout"] = proc.stdout
    return data


def summarize(report: dict[str, Any]) -> str:
    """把官方报告压成几行，够人看就行。"""

    def count(value: Any) -> int:
        if isinstance(value, int):
            return value
        return len(value or [])

    def line(name: str, section: dict[str, Any]) -> str:
        extra = f", score {section['score']}" if "score" in section else ""
        return f"{name}: {count(section.get('errors'))} 错 {count(section.get('warnings'))} 警{extra}"

    parts = [line(key, report[key]) for key in ("validate", "erc", "intent", "lint") if key in report]
    issues = report.get("issues") or []
    if issues:
        parts.append(f"issues: {len(issues)}")
    return "；".join(parts) if parts else "报告为空"


def assemble(
    ir: DesignIR,
    out_dir: str | Path,
    *,
    name: str = "boardrev",
    tool: str | Path | None = None,
    do_build: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """IR → design.json → 官方构建。返回 {design, project, report, summary}。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    design_path = write(ir, out / "design.json", name=name)

    result: dict[str, Any] = {"design": design_path, "project": None, "report": None, "summary": ""}
    if not do_build:
        return result

    project = out / name
    report = build(
        design_path, project, tool=tool, report_path=out / "build.json", force=force
    )
    result["project"] = project
    result["report"] = report
    result["summary"] = summarize(report)
    return result


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="boardrev 装配：IR → design.json → 官方构建")
    parser.add_argument("--ir", help="需求 IR 的 JSON 文件")
    parser.add_argument("--out", default="build", help="输出目录（默认 build）")
    parser.add_argument("--name", default="boardrev", help="工程名")
    parser.add_argument("--tool", help="官方 easyeda-eprj3-skill 的路径")
    parser.add_argument("--design-only", action="store_true", help="只写 design.json，不构建")
    args = parser.parse_args(argv)

    if args.ir:
        ir = DesignIR.from_dict(json.loads(Path(args.ir).read_text(encoding="utf-8")))
    else:
        ir = DesignIR(
            intent="USB-C 供电练习板",
            power=PowerSpec(source=PowerSource.USB_C),
            peripherals=[],
        )

    result = assemble(ir, args.out, name=args.name, tool=args.tool, do_build=not args.design_only)
    print(f"design: {result['design']}")
    if result["project"]:
        print(f"project: {result['project']}")
        print(result["summary"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
