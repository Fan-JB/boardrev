"""命令行入口。

    boardrev plan  --request "做一块 USB-C 供电的温湿度小屏" --out ir.json
    boardrev build --ir examples/usb_c_ir.json --out build
    boardrev read  --project D:\\EDA project\\555_breathing_led --rails examples/555_rails.json --out board.json

plan 与 build 合起来是"从需求到工程"；read 是反方向——把已有工程读成网表，
再用同一套规则自检。改版（`revise.py`）还没有实现。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import AgentError, ModelClient, client_from_env, plan, trace_payload
from .assemble import BuildFailed, OfficialToolMissing, assemble
from .checks import format_report, run_all
from .emit import UnsupportedBlock
from .ir import DesignIR
from .reader import ReadError, read_project


def _load_ir(path: str) -> DesignIR:
    return DesignIR.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _write_text(path: str, text: str) -> Path:
    target = Path(path)
    if target.parent != Path(""):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def main(argv: list[str] | None = None, client: ModelClient | None = None) -> int:
    parser = argparse.ArgumentParser(prog="boardrev", description="板级改版智能体")
    sub = parser.add_subparsers(dest="command", required=True)

    plan_cmd = sub.add_parser("plan", help="一句需求 → 需求 IR（需要模型 API key）")
    plan_cmd.add_argument("--request", required=True, help="用中文描述你想要一块什么板")
    plan_cmd.add_argument("--out", default="ir.json", help="IR 输出路径（默认 ir.json）")
    plan_cmd.add_argument("--model", help="模型名，默认取 BOARDREV_MODEL 或 deepseek-chat")
    plan_cmd.add_argument("--base-url", help="OpenAI 兼容接口地址，默认 DeepSeek")
    plan_cmd.add_argument("--api-key", help="不推荐写在命令行，优先用环境变量 BOARDREV_API_KEY")
    plan_cmd.add_argument("--trace", help="把模型名、请求原文、每版输出写成 JSON 留档")

    build = sub.add_parser("build", help="需求 IR → design.json → 官方工程")
    build.add_argument("--ir", required=True, help="需求 IR 的 JSON 文件")
    build.add_argument("--out", default="build", help="输出目录（默认 build）")
    build.add_argument("--name", default="boardrev", help="工程名")
    build.add_argument("--tool", help="官方 easyeda-eprj3-skill 的路径")
    build.add_argument("--design-only", action="store_true", help="只写 design.json，不构建")

    sub.add_parser("mcp", help="以 MCP stdio 服务运行，供 Claude Code / Cursor 等宿主调用")

    read_cmd = sub.add_parser("read", help="已有工程 → 板级网表（board.json）")
    read_cmd.add_argument("--project", required=True, help=".eprj3 工程目录")
    read_cmd.add_argument("--bom", help="BOM 的 csv 路径，默认自动找 exports/*BOM*.csv")
    read_cmd.add_argument("--rails", help="电压标注 JSON：{网络: [最低, 最高]}")
    read_cmd.add_argument("--out", default="board.json", help="网表输出路径（默认 board.json）")
    read_cmd.add_argument("--tool", help="官方 easyeda-eprj3-skill 的路径")
    read_cmd.add_argument("--check", action="store_true", help="读出来后顺手跑全部规则")

    args = parser.parse_args(argv)

    if args.command == "mcp":
        from .mcp_server import main as mcp_main

        return mcp_main()

    if args.command == "read":
        try:
            report = read_project(
                args.project, bom=args.bom, rails=args.rails, tool=args.tool
            )
        except (ReadError, OfficialToolMissing) as error:
            print(f"失败：{error}", file=sys.stderr)
            return 1

        board_json = json.dumps(report.board.to_dict(), ensure_ascii=False, indent=2)
        written = _write_text(args.out, board_json + "\n")
        print(report.summary())
        print(f"board: {written}")
        if args.check:
            print()
            print(format_report(run_all(report.board)))
        return 0

    if args.command == "plan":
        try:
            model_client = client or client_from_env(
                model=args.model, base_url=args.base_url, api_key=args.api_key
            )
            result = plan(args.request, model_client)
        except AgentError as error:
            print(f"失败：{error}", file=sys.stderr)
            return 1

        written = _write_text(args.out, result.ir.to_json() + "\n")
        print(f"ir: {written}")
        print(f"思考：{result.ir.intent}")
        print(f"供电：{result.ir.power.source.value}，外设 {len(result.ir.peripherals)} 个")
        if result.retried:
            print(f"提示：第 1 次输出不合格，带着错误重问了一次（共 {len(result.attempts)} 次）")

        if args.trace:
            payload = trace_payload(result, model_client, base_url=args.base_url or "")
            _write_text(args.trace, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            print(f"trace: {args.trace}")
        return 0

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
