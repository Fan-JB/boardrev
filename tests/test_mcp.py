"""MCP 服务的协议与工具测试。

不启动真实客户端，直接喂 JSON-RPC 消息；另有两条子进程测试，确认
`python -m boardrev.mcp_server` 的 stdio 入口真的能握手。
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from boardrev.mcp_server import handle_message, serve  # noqa: E402

VALID_BOARD = {
    "components": {
        "J1": {"part": "TYPE-C-31-M-12", "kind": "connector"},
        "R1": {"value": "5.1kΩ", "kind": "resistor"},
        "R2": {"value": "5.1kΩ", "kind": "resistor"},
    },
    "nets": {
        "CC1": [["J1", "A5"], ["R1", "1"]],
        "CC2": [["J1", "B5"], ["R2", "1"]],
        "GND": [["R1", "2"], ["R2", "2"]],
    },
}


def call(name: str, arguments: dict | None = None, message_id: int = 1) -> dict:
    response = handle_message(
        {
            "jsonrpc": "2.0",
            "id": message_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
    )
    assert response is not None
    return response


def payload_of(response: dict) -> dict:
    text = response["result"]["content"][0]["text"]
    return json.loads(text)


class ProtocolTest(unittest.TestCase):
    def test_initialize_echoes_supported_version(self) -> None:
        response = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            }
        )
        assert response is not None
        self.assertEqual(response["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(response["result"]["serverInfo"]["name"], "boardrev")
        self.assertIn("tools", response["result"]["capabilities"])

    def test_initialize_falls_back_for_unknown_version(self) -> None:
        response = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "1999-01-01"},
            }
        )
        assert response is not None
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")

    def test_notification_gets_no_response(self) -> None:
        self.assertIsNone(
            handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )

    def test_unknown_method_returns_jsonrpc_error(self) -> None:
        response = handle_message({"jsonrpc": "2.0", "id": 7, "method": "resources/list"})
        assert response is not None
        self.assertEqual(response["error"]["code"], -32601)

    def test_bad_line_returns_parse_error_and_keeps_serving(self) -> None:
        stdin = io.StringIO('not json\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
        stdout = io.StringIO()
        serve(stdin, stdout)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assertEqual(lines[1]["result"], {})


class ToolsTest(unittest.TestCase):
    def test_tools_list_has_four_tools(self) -> None:
        response = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert response is not None
        tools = response["result"]["tools"]
        self.assertEqual(
            {tool["name"] for tool in tools},
            {"list_rules", "check_board", "build_ir", "plan_request"},
        )
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_list_rules_reports_sources(self) -> None:
        response = call("list_rules")
        self.assertFalse(response["result"]["isError"])
        data = payload_of(response)
        self.assertEqual(data["count"], 10)
        self.assertTrue(all(rule["source"] for rule in data["rules"]))

    def test_check_board_passes_on_valid_sink(self) -> None:
        response = call("check_board", {"board": VALID_BOARD})
        self.assertFalse(response["result"]["isError"])
        data = payload_of(response)
        self.assertEqual(data["summary"]["fail"], 0)
        self.assertEqual(data["summary"]["pass"], 10)
        self.assertTrue(
            all(rule["status"] == "pass" for rule in data["rules"]),
            data["rules"],
        )

    def test_check_board_flags_missing_cc2_pulldown(self) -> None:
        board = json.loads(json.dumps(VALID_BOARD))
        board["components"].pop("R2")
        board["nets"]["CC2"] = [["J1", "B5"]]
        board["nets"]["GND"] = [["R1", "2"]]
        response = call("check_board", {"board": board})
        self.assertFalse(response["result"]["isError"])
        data = payload_of(response)
        self.assertEqual(data["summary"]["fail"], 1)
        flagged = {rule["id"]: rule for rule in data["rules"] if rule["status"] == "fail"}
        self.assertEqual(set(flagged), {"power.cc_pulldown"})
        self.assertIn("CC2", flagged["power.cc_pulldown"]["findings"][0]["message"])

    def test_check_board_rejects_bad_pin_shape(self) -> None:
        board = json.loads(json.dumps(VALID_BOARD))
        board["nets"]["CC1"] = ["J1-A5"]
        response = call("check_board", {"board": board})
        self.assertTrue(response["result"]["isError"])
        self.assertIn("[位号, 引脚]", response["result"]["content"][0]["text"])

    def test_unknown_tool_is_tool_error_not_crash(self) -> None:
        response = call("nope")
        self.assertTrue(response["result"]["isError"])
        self.assertIn("未知工具", response["result"]["content"][0]["text"])

    def test_build_ir_design_only_writes_design_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            response = call(
                "build_ir",
                {
                    "ir_path": str(ROOT / "examples" / "usb_c_ir.json"),
                    "out": tmp,
                    "design_only": True,
                },
            )
            self.assertFalse(response["result"]["isError"])
            data = payload_of(response)
            self.assertTrue(Path(data["design"]).is_file())
            self.assertIsNone(data["project"])

    def test_plan_request_without_key_is_clear_error(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            response = call("plan_request", {"request": "做一块 USB-C 供电的小板"})
        self.assertTrue(response["result"]["isError"])
        self.assertIn("API key", response["result"]["content"][0]["text"])


class EntrypointTest(unittest.TestCase):
    def test_module_handshake_over_stdio(self) -> None:
        messages = "\n".join(
            [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05"},
                    }
                ),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            ]
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        proc = subprocess.run(
            [sys.executable, "-m", "boardrev.mcp_server"],
            input=messages + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "boardrev")
        self.assertEqual(len(lines[1]["result"]["tools"]), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
