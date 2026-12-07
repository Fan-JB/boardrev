"""命令行入口。

    boardrev build --ir examples/usb_c_ir.json --out build

现阶段只有装配一条命令：把需求 IR 变成 design.json，再交给官方工具落盘。
读取已有工程（`reader.py`）与改版（`revise.py`）还没有实现。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .assemble import OfficialToolMissing, BuildFailed, assemble
from .emit import UnsupportedBlock
from .ir import DesignIR


def _load_ir(path: str) -> DesignIR:
    return DesignIR.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="boardrev", description="板级改版智能体")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="需求 IR → design.json → 官方工程")
    build.add_argument("--ir", required=True, help="需求 IR 的 JSON 文件")
    build.add_argument("--out", default="build", help="输出目录（默认 build）")
    build.add_argument("--name", default="boardrev", help="工程名")
    build.add_argument("--tool", help="官方 easyeda-eprj3-skill 的路径")
    build.add_argument("--design-only", action="store_true", help="只写 design.json，不构建")

    args = parser.parse_args(argv)

    if args.command == "build":
        ir = _load_ir(args.ir)
        try:
            result = assemble(
                ir,
                args.out,
                name=args.name,
                tool=args.tool,
                do_build=not args.design_only,
            )
        except (OfficialToolMissing, BuildFailed, UnsupportedBlock, ValueError) as error:
            print(f"失败：{error}", file=sys.stderr)
            return 1

        print(f"design: {result['design']}")
        if result["project"]:
            print(f"project: {result['project']}")
            print(result["summary"])
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
