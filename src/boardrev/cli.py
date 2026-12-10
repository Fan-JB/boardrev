"""命令行入口。

    boardrev plan   --request "做一块 USB-C 供电的温湿度小屏" --out ir.json
    boardrev build  --ir examples/usb_c_ir.json --out build
    boardrev read   --project D:\\EDA project\\555_breathing_led --rails examples/555_rails.json --out board.json
    boardrev check  --board board.json --rails rails.json --out report.md
    boardrev diff   --before a.json --after b.json --out change-plan.json
    boardrev revise --before a.json --after b.json --out build
    boardrev revise-project --project 已有工程 --after b.json --out build

plan / build 是"从需求到工程"；read 是反方向——把已有工程读成网表；check 对
任意网表跑全部规则；diff / revise 是改版：先算影响面，再生成改版后的新工程。
revise-project 是改版的工程入口：输入是盘上已有的 `.eprj3`，账本从它读出，
改版后再从输入、输出两个工程各自重读网表来核对锁定网络。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import AgentError, ModelClient, client_from_env, plan, trace_payload
from .assemble import BuildFailed, OfficialToolMissing, assemble
from .checks import format_report, run_all
from .checks.base import Outcome, Severity
from .constraints import Ledger
from .constraints import build as build_ledger
from .constraints import check as check_ledger
from .constraints import summarize as summarize_ledger
from .diff import DiffError
from .diff import diff as diff_ir
from .diff import load as load_ir
from .emit import UnsupportedBlock
from .ir import DesignIR
from .model import Board
from .reader import ReadError, read_project
from .revise import InputRejected, ProjectReviseResult, ReviseResult, UnsupportedChange
from .revise import revise_files, revise_from_project


def _load_ir(path: str) -> DesignIR:
    return DesignIR.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _write_text(path: str, text: str) -> Path:
    target = Path(path)
    if target.parent != Path(""):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    return target


def _split_networks(text: str | None) -> tuple[str, ...]:
    """把 "VBAT,GND" 拆成元组；空值拆成空元组。"""
    if not text:
        return ()
    return tuple(item.strip() for item in text.split(",") if item.strip())


def _parse_interfaces(items: list[str]) -> dict[str, tuple[str, ...]]:
    """把 ["usb=CC1,CC2"] 拆成 {"usb": ("CC1", "CC2")}。"""
    group: dict[str, tuple[str, ...]] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"接口要写成 名字=网络,网络，收到 {item!r}")
        name, nets = item.split("=", 1)
        group[name.strip()] = _split_networks(nets)
    return group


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
    build.add_argument("--force", action="store_true", help="同名工程已存在时覆盖")

    sub.add_parser("mcp", help="以 MCP stdio 服务运行，供 Claude Code / Cursor 等宿主调用")

    read_cmd = sub.add_parser("read", help="已有工程 → 板级网表（board.json）")
    read_cmd.add_argument("--project", required=True, help=".eprj3 工程目录")
    read_cmd.add_argument("--bom", help="BOM 的 csv 路径，默认自动找 exports/*BOM*.csv")
    read_cmd.add_argument("--rails", help="电压标注 JSON：{网络: [最低, 最高]}")
    read_cmd.add_argument("--out", default="board.json", help="网表输出路径（默认 board.json）")
    read_cmd.add_argument("--tool", help="官方 easyeda-eprj3-skill 的路径")
    read_cmd.add_argument("--check", action="store_true", help="读出来后顺手跑全部规则")

    check_cmd = sub.add_parser("check", help="网表 JSON → 全部规则（三态报告）")
    check_cmd.add_argument("--board", required=True, help="网表 JSON（read 的产物，或手写）")
    check_cmd.add_argument("--rails", help="电压标注 JSON，补充或覆盖 board 里的 voltages")
    check_cmd.add_argument("--out", help="把报告写到文件")

    ledger_build = sub.add_parser("ledger-build", help="从工程抽约束账本（改版前）")
    ledger_build.add_argument("--project", required=True, help=".eprj3 工程目录")
    ledger_build.add_argument("--bom")
    ledger_build.add_argument("--rails")
    ledger_build.add_argument("--lock", help="锁定网络，逗号分隔，如 VBAT,GND")
    ledger_build.add_argument(
        "--interface",
        action="append",
        default=[],
        metavar="名字=网络,网络",
        help="关键接口，如 usb=CC1,CC2；可重复",
    )
    ledger_build.add_argument("--out", default="ledger.json", help="账本输出路径")
    ledger_build.add_argument("--tool")

    ledger_check = sub.add_parser("ledger-check", help="改版后逐条核对账本")
    ledger_check.add_argument("--project", required=True, help="改版后的工程目录")
    ledger_check.add_argument("--bom")
    ledger_check.add_argument("--rails")
    ledger_check.add_argument("--ledger", required=True, help="改版前生成的账本")
    ledger_check.add_argument("--tool")

    diff_cmd = sub.add_parser("diff", help="两份 IR → 变更计划（改了哪些块、影响哪些网络）")
    diff_cmd.add_argument("--before", required=True, help="改版前的 IR")
    diff_cmd.add_argument("--after", required=True, help="改版后的 IR")
    diff_cmd.add_argument("--out", help="变更计划 JSON 的输出路径（不写则只打印）")

    revise_cmd = sub.add_parser("revise", help="窄版改版：只改电源段，生成改版后的新工程")
    revise_cmd.add_argument("--before", required=True, help="改版前的 IR")
    revise_cmd.add_argument("--after", required=True, help="改版后的 IR")
    revise_cmd.add_argument("--out", default="build", help="输出目录（默认 build）")
    revise_cmd.add_argument("--name", default="boardrev", help="工程名")
    revise_cmd.add_argument("--tool", help="官方 easyeda-eprj3-skill 的路径")
    revise_cmd.add_argument("--design-only", action="store_true", help="只写 design.json，不构建")
    revise_cmd.add_argument("--rails", help="电压标注 JSON，两块板共用；给了才做账本核对")
    revise_cmd.add_argument("--lock", help="锁定网络，逗号分隔，如 CC1,CC2")
    revise_cmd.add_argument(
        "--interface",
        action="append",
        default=[],
        metavar="名字=网络,网络",
        help="关键接口，如 usb=CC1,CC2；可重复",
    )

    proj_revise = sub.add_parser(
        "revise-project",
        help="工程入口改版：输入是已有 .eprj3 工程，改版后从两个工程重读锁定网络",
    )
    proj_revise.add_argument("--project", required=True, help="已存在的 .eprj3 工程目录（全程只读）")
    proj_revise.add_argument("--after", required=True, help="改版后的需求 IR")
    proj_revise.add_argument(
        "--out",
        default="build",
        help="输出目录（默认 build；out/name 拼出的工程目录不能与输入工程相同或互相包含）",
    )
    proj_revise.add_argument("--name", default="boardrev", help="改版工程名（单个目录名）")
    proj_revise.add_argument("--bom", help="输入工程的 BOM csv，默认自动找 exports/*BOM*.csv")
    proj_revise.add_argument("--rails", help="电压标注 JSON：{网络: [最低, 最高]}")
    proj_revise.add_argument("--lock", help="锁定网络，逗号分隔，如 CC1,CC2")
    proj_revise.add_argument(
        "--interface",
        action="append",
        default=[],
        metavar="名字=网络,网络",
        help="关键接口，如 usb=CC1,CC2；可重复",
    )
    proj_revise.add_argument("--tool", help="官方 easyeda-eprj3-skill 的路径")

    args = parser.parse_args(argv)

    if args.command == "mcp":
        from .mcp_server import main as mcp_main

        return mcp_main()

    if args.command == "diff":
        try:
            plan_result = diff_ir(load_ir(args.before), load_ir(args.after))
        except (DiffError, ValueError) as error:
            print(f"失败：{error}", file=sys.stderr)
            return 1
        print(plan_result.summary())
        if args.out:
            written = _write_text(args.out, plan_result.to_json() + "\n")
            print(f"plan: {written}")
        return 0

    if args.command == "revise-project":
        reproduce = (
            f"python -m boardrev.cli revise-project --project {args.project} "
            f"--after {args.after} --out {args.out} --name {args.name}"
            + (f" --bom {args.bom}" if args.bom else "")
            + (f" --rails {args.rails}" if args.rails else "")
            + (f' --lock "{args.lock}"' if args.lock else "")
            + "".join(f' --interface "{item}"' for item in args.interface)
        )
        try:
            project_result: ProjectReviseResult = revise_from_project(
                args.project,
                args.after,
                args.out,
                name=args.name,
                tool=args.tool,
                bom=args.bom,
                rails=args.rails,
                lock=_split_networks(args.lock),
                interfaces=_parse_interfaces(args.interface),
                reproduce=reproduce,
            )
        except (
            ReadError,
            InputRejected,
            UnsupportedChange,
            OfficialToolMissing,
            BuildFailed,
            ValueError,
        ) as error:
            print(f"失败：{error}", file=sys.stderr)
            return 1
        print(project_result.summary())
        for item in project_result.check.violations:
            print(f"[{item.kind}] {item.target}：{item.message}")
        print(f"design: {project_result.design_path}")
        print(f"project: {project_result.after_project}")
        print(project_result.build_summary)
        print(f"ledger: {project_result.ledger_path}")
        print(f"report: {project_result.report_path}")
        return 0 if project_result.ok else 1

    if args.command == "revise":
        reproduce = (
            f"python -m boardrev.cli revise --before {args.before} --after {args.after} "
            f"--out {args.out} --name {args.name}"
            + (f" --rails {args.rails}" if args.rails else "")
            + (f' --lock "{args.lock}"' if args.lock else "")
            + "".join(f' --interface "{item}"' for item in args.interface)
            + (" --design-only" if args.design_only else "")
        )
        try:
            result: ReviseResult = revise_files(
                args.before,
                args.after,
                args.out,
                name=args.name,
                tool=args.tool,
                do_build=not args.design_only,
                rails=args.rails,
                lock=_split_networks(args.lock),
                interfaces=_parse_interfaces(args.interface),
                reproduce=reproduce,
            )
        except (
            DiffError,
            UnsupportedChange,
            OfficialToolMissing,
            BuildFailed,
            ReadError,
            ValueError,
        ) as error:
            print(f"失败：{error}", file=sys.stderr)
            return 1
        print(result.plan.summary())
        print(result.nets.summary())
        if result.check:
            print(result.check.summary())
            for item in result.check.violations:
                print(f"[{item.kind}] {item.target}：{item.message}")
        print(f"design: {result.design_path}")
        if result.project:
            print(f"project: {result.project}")
            print(result.build_summary)
        print(f"plan: {result.plan_path}")
        if result.ledger_path:
            print(f"ledger: {result.ledger_path}")
        print(f"report: {result.report_path}")
        if result.check and result.check.violations:
            return 1
        return 0

    if args.command in ("ledger-build", "ledger-check"):
        try:
            report = read_project(
                args.project, bom=args.bom, rails=args.rails, tool=args.tool
            )
        except (ReadError, OfficialToolMissing) as error:
            print(f"失败：{error}", file=sys.stderr)
            return 1

        if args.command == "ledger-build":
            try:
                ledger = build_ledger(
                    report.board,
                    locked=_split_networks(args.lock),
                    interfaces=_parse_interfaces(args.interface),
                )
            except KeyError as error:
                print(f"失败：{error.args[0]}", file=sys.stderr)
                return 1
            except ValueError as error:
                print(f"失败：{error}", file=sys.stderr)
                return 1
            written = ledger.save(args.out)
            print(
                f"电源域 {len(ledger.rails)} 个，锁定网络 {len(ledger.locked)} 个，"
                f"接口 {len(ledger.interfaces)} 个"
            )
            print(f"ledger: {written}")
            return 0

        problems = check_ledger(Ledger.load(args.ledger), report.board)
        print(summarize_ledger(problems))
        return 0 if not problems else 1

    if args.command == "check":
        try:
            board = Board.from_dict(
                json.loads(Path(args.board).read_text(encoding="utf-8"))
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"失败：网表读不了：{error}", file=sys.stderr)
            return 1

        if args.rails:
            try:
                spans = json.loads(Path(args.rails).read_text(encoding="utf-8"))
                for net, span in spans.items():
                    if str(net).startswith("_"):  # _note 之类的说明字段
                        continue
                    board.set_rail(str(net), float(span[0]), float(span[1]))
            except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
                print(f"失败：电压标注读不了：{error}", file=sys.stderr)
                return 1

        results = run_all(board)
        text = format_report(results)
        print(text)
        if args.out:
            written = _write_text(args.out, text + "\n")
            print(f"report: {written}")
        # 只有 error / warning 级的不通过算失败；info 只是提示（MCP 的 check_board 同口径）
        blocking = [
            item
            for item in results
            if item.outcome is Outcome.FAIL and item.severity is not Severity.INFO
        ]
        return 1 if blocking else 0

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
                force=args.force,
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
