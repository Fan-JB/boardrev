"""MCP stdio 服务：把 BoardRev 的能力暴露给任意 Agent 宿主。

协议只实现 MCP 必需的三条：initialize、tools/list、tools/call。传输用
stdio，一行一个 JSON-RPC 消息；stdout 只写协议消息，日志一律走 stderr。
零第三方依赖，和项目其余部分保持一致。

工具：
- list_rules     列出全部电气规则与出处（只读）
- check_board    对一张网表 JSON 跑全部规则，逐规则给出 pass / info / fail
- build_ir       需求 IR → design.json → 官方工程（不调模型）
- plan_request   一句中文 → 需求 IR（需要 BOARDREV_API_KEY）

启动：

    python -m boardrev.mcp_server
    boardrev mcp
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, TextIO

from . import __version__
from .agent import AgentError, client_from_env, plan, trace_payload
from .assemble import BuildFailed, OfficialToolMissing, assemble
from .checks import Outcome, Severity, registered, run_all
from .emit import UnsupportedBlock
from .ir import DesignIR
from .model import Board

DEFAULT_PROTOCOL = "2024-11-05"
SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")

SERVER_INFO = {"name": "boardrev", "version": __version__}
INSTRUCTIONS = (
    "改板 BoardRev 是板级改版智能体。先用 plan_request 把中文需求变成 IR，"
    "再用 build_ir 装配工程；check_board 对已有网表做带出处的电气自检。"
)


def _text(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    if isinstance(payload, str):
        text = payload
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _tool_error(message: str) -> dict[str, Any]:
    return _text(message, is_error=True)


def _json_arg(arguments: dict[str, Any], name: str) -> Any:
    if name not in arguments:
        raise ValueError(f"缺少参数 {name}")
    return arguments[name]


def _write_json(path: str, payload: Any) -> Path:
    target = Path(path)
    if target.parent != Path(""):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return target


def _tool_list_rules(arguments: dict[str, Any]) -> dict[str, Any]:
    rules = [
        {
            "id": rule.id,
            "title": rule.title,
            "severity": rule.severity.value,
            "source": rule.source,
        }
        for rule in registered()
    ]
    return _text({"count": len(rules), "rules": rules})


def _rule_status(findings: list) -> str:
    """三态：有实质性 fail 算 fail；只有说明算 info；判不了算 unverifiable；否则 pass。"""
    fails = [item for item in findings if item.outcome is Outcome.FAIL]
    if any(item.severity in (Severity.ERROR, Severity.WARNING) for item in fails):
        return "fail"
    if fails:
        return "info"
    if any(item.outcome is Outcome.UNVERIFIABLE for item in findings):
        return "unverifiable"
    return "pass"


def _tool_check_board(arguments: dict[str, Any]) -> dict[str, Any]:
    board = Board.from_dict(_json_arg(arguments, "board"))
    results = run_all(board)

    by_rule: dict[str, list] = {}
    for item in results:
        by_rule.setdefault(item.rule_id, []).append(item)

    rules_out = []
    counts = {"pass": 0, "info": 0, "fail": 0, "unverifiable": 0}
    for rule in registered():
        findings = by_rule.get(rule.id, [])
        status = _rule_status(findings)
        counts[status] += 1
        rules_out.append(
            {
                "id": rule.id,
                "title": rule.title,
                "status": status,
                "source": rule.source,
                "findings": [
                    {
                        "severity": item.severity.value,
                        "message": item.message,
                        "evidence": list(item.evidence),
                    }
                    for item in findings
                ],
            }
        )

    payload = {
        "summary": {
            "components": len(board.components),
            "nets": len(board.nets),
            "annotated_rails": len(board.voltages),
            "rules": len(rules_out),
            **counts,
        },
        "rules": rules_out,
    }
    return _text(payload)


def _load_ir(arguments: dict[str, Any]) -> DesignIR:
    if "ir" in arguments:
        return DesignIR.from_dict(arguments["ir"])
    if "ir_path" in arguments:
        raw = Path(arguments["ir_path"]).read_text(encoding="utf-8")
        return DesignIR.from_dict(json.loads(raw))
    raise ValueError("必须提供 ir（对象）或 ir_path（文件路径）")


def _gates(report: dict[str, Any] | None) -> dict[str, Any]:
    if not report:
        return {}
    gates: dict[str, Any] = {}
    for name in ("validate", "erc", "intent", "lint"):
        section = report.get(name)
        if not isinstance(section, dict):
            continue
        entry = {
            "errors": len(section.get("errors") or []),
            "warnings": len(section.get("warnings") or []),
        }
        if "score" in section:
            entry["score"] = section["score"]
        gates[name] = entry
    return gates


def _tool_build_ir(arguments: dict[str, Any]) -> dict[str, Any]:
    ir = _load_ir(arguments)
    out = str(arguments.get("out") or "build")
    name = str(arguments.get("name") or "boardrev")
    result = assemble(
        ir,
        out,
        name=name,
        tool=arguments.get("tool"),
        do_build=not bool(arguments.get("design_only")),
    )
    payload = {
        "design": str(result["design"]),
        "project": str(result["project"]) if result["project"] else None,
        "summary": result["summary"],
        "gates": _gates(result["report"]),
    }
    return _text(payload)


def _tool_plan_request(arguments: dict[str, Any]) -> dict[str, Any]:
    request = str(_json_arg(arguments, "request")).strip()
    if not request:
        raise ValueError("request 不能为空")

    client = client_from_env(
        model=arguments.get("model"), base_url=arguments.get("base_url")
    )
    result = plan(request, client)

    payload: dict[str, Any] = {
        "ir": result.ir.to_dict(),
        "intent": result.ir.intent,
        "power": result.ir.power.source.value,
        "peripherals": len(result.ir.peripherals),
        "attempts": len(result.attempts),
        "retried": result.retried,
    }
    if arguments.get("out"):
        payload["ir_path"] = str(_write_json(str(arguments["out"]), result.ir.to_dict()))
    if arguments.get("trace"):
        trace = trace_payload(
            result, client, base_url=str(arguments.get("base_url") or "")
        )
        payload["trace_path"] = str(_write_json(str(arguments["trace"]), trace))
    return _text(payload)


_TOOLS: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], dict[str, Any]]]] = {
    "list_rules": (
        {
            "name": "list_rules",
            "description": "列出 BoardRev 的全部电气规则，含编号、级别与数据手册出处。",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        _tool_list_rules,
    ),
    "check_board": (
        {
            "name": "check_board",
            "description": (
                "对一张板级网表跑全部电气规则。返回逐规则状态："
                "fail（有错误或警告）、info（只有说明）、pass（无发现）。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "board": {
                        "type": "object",
                        "description": (
                            "网表：components 为 {位号: {value/part/package/kind}}，"
                            "nets 为 {网络名: [[位号, 引脚], ...]}，"
                            "voltages 为 {网络名: [最低, 最高]}（可选）。"
                        ),
                    }
                },
                "required": ["board"],
                "additionalProperties": False,
            },
        },
        _tool_check_board,
    ),
    "build_ir": (
        {
            "name": "build_ir",
            "description": (
                "需求 IR → design.json → 官方 easyeda-eprj3 工程。"
                "design_only=true 时只写 design.json，不调用 Node 构建。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "ir": {"type": "object", "description": "需求 IR 对象"},
                    "ir_path": {"type": "string", "description": "需求 IR 的 JSON 文件"},
                    "out": {"type": "string", "description": "输出目录，默认 build"},
                    "name": {"type": "string", "description": "工程名，默认 boardrev"},
                    "design_only": {"type": "boolean", "description": "只写 design.json"},
                    "tool": {"type": "string", "description": "官方仓库路径（可选）"},
                },
                "additionalProperties": False,
            },
        },
        _tool_build_ir,
    ),
    "plan_request": (
        {
            "name": "plan_request",
            "description": "把一句中文需求变成可校验的需求 IR。需要 BOARDREV_API_KEY。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "request": {"type": "string", "description": "中文需求"},
                    "out": {"type": "string", "description": "IR 输出路径（可选）"},
                    "model": {"type": "string", "description": "模型名（可选）"},
                    "base_url": {"type": "string", "description": "OpenAI 兼容接口（可选）"},
                    "trace": {"type": "string", "description": "调用留档路径（可选）"},
                },
                "required": ["request"],
                "additionalProperties": False,
            },
        },
        _tool_plan_request,
    ),
}


def _tools_list() -> list[dict[str, Any]]:
    return [spec for spec, _ in _TOOLS.values()]


def _call_tool(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or name not in _TOOLS:
        return _tool_error(f"未知工具：{name!r}")
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        return _tool_error("arguments 必须是对象")
    _, handler = _TOOLS[name]
    try:
        return handler(arguments)
    except (
        AgentError,
        BuildFailed,
        OfficialToolMissing,
        UnsupportedBlock,
        ValueError,
        OSError,
        KeyError,
        json.JSONDecodeError,
    ) as error:
        return _tool_error(f"{type(error).__name__}: {error}")


def handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    """处理一条 JSON-RPC 消息。通知（没有 id）返回 None。"""
    if not isinstance(message, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }

    message_id = message.get("id")
    method = message.get("method")
    is_notification = "id" not in message

    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        if is_notification:
            return None
        return {
            "jsonrpc": "2.0",
            "id": message_id,
            "error": {"code": -32600, "message": "Invalid Request"},
        }

    if is_notification:
        return None

    if method == "initialize":
        params = message.get("params") or {}
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        return {
            "jsonrpc": "2.0",
            "id": message_id,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": message_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": message_id,
            "result": {"tools": _tools_list()},
        }

    if method == "tools/call":
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return {
                "jsonrpc": "2.0",
                "id": message_id,
                "error": {"code": -32602, "message": "Invalid params"},
            }
        return {
            "jsonrpc": "2.0",
            "id": message_id,
            "result": _call_tool(params),
        }

    return {
        "jsonrpc": "2.0",
        "id": message_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    """逐行读 JSON-RPC 请求，逐行写响应。坏行不会让服务退出。"""
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            response: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {error.msg}"},
            }
        else:
            response = handle_message(message)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()


def main() -> int:
    try:
        serve()
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
