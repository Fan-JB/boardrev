"""Agent 外壳的离线测试。

用假模型（ScriptedClient）跑完整个重试逻辑，不联网、不需要 key。
真实模型调用只在 docs/model-runs/ 里留档，不进测试——测试必须谁都能跑。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from boardrev.agent import (  # noqa: E402
    AgentError,
    PlanResult,
    parse_ir,
    plan,
)
from boardrev.cli import main  # noqa: E402
from boardrev.emit import emit  # noqa: E402
from boardrev.ir import BusType, PowerSource  # noqa: E402

VALID_IR = json.dumps(
    {
        "intent": "USB-C 供电温湿度小屏",
        "power": {"source": "usb_c", "battery": None},
        "peripherals": [
            {"type": "temp_humidity", "bus": "i2c", "required": True, "attrs": {"address": 68}},
            {"type": "display", "bus": "spi", "required": True, "attrs": {"size_inch": 1.3}},
        ],
        "constraints": {"cost_cny_max": 30, "board_size_mm": [50, 40]},
    },
    ensure_ascii=False,
)

LIION_WITHOUT_BATTERY = json.dumps(
    {"intent": "锂电供电", "power": {"source": "liion", "battery": None}, "peripherals": []},
    ensure_ascii=False,
)

LIION_WITH_BATTERY = json.dumps(
    {
        "intent": "锂电供电",
        "power": {"source": "liion", "battery": {"capacity_mah": 1000, "runtime_days": None}},
        "peripherals": [],
    },
    ensure_ascii=False,
)


class ScriptedClient:
    """按剧本回话的假模型。剧本用光还来调用，就直接报错——防止测试偷偷多问。"""

    model = "fake-model"
    base_url = "fake://local"

    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls.append([dict(message) for message in messages])
        if not self.responses:
            raise AssertionError("假模型被调用的次数超过了剧本设定的次数")
        return self.responses.pop(0)


class PlanTest(unittest.TestCase):
    def test_valid_response_becomes_ir(self) -> None:
        client = ScriptedClient(VALID_IR)
        result = plan("做一块 USB-C 供电的温湿度小屏", client)

        self.assertIsInstance(result, PlanResult)
        self.assertFalse(result.retried)
        self.assertEqual(result.ir.power.source, PowerSource.USB_C)
        self.assertEqual(len(result.ir.peripherals), 2)
        self.assertEqual(result.ir.peripherals[0].bus, BusType.I2C)
        self.assertEqual(result.ir.peripherals[0].attrs["address"], 68)
        self.assertEqual(result.ir.constraints.board_size_mm, [50, 40])
        self.assertEqual(len(client.calls), 1)

    def test_fenced_json_with_chatter_is_accepted(self) -> None:
        response = "好的，结果如下：\n```json\n" + VALID_IR + "\n```\n需要我再解释吗？"
        result = plan("随便做一块板", ScriptedClient(response))
        self.assertEqual(result.ir.intent, "USB-C 供电温湿度小屏")

    def test_malformed_json_is_retried_with_feedback(self) -> None:
        broken = '{"intent": "温湿度小屏", "power": {"source": "usb_c", "battery": null}, "peripherals": [}'
        client = ScriptedClient(broken, VALID_IR)
        result = plan("做一块 USB-C 温湿度小屏", client)

        self.assertTrue(result.retried)
        self.assertEqual(len(client.calls), 2)
        self.assertIn("不是合法 JSON", result.attempts[0].errors[0])
        # 第二次提问必须带上第一次的原文和错误说明，否则重试没有意义
        second = client.calls[1]
        self.assertEqual(second[-2]["role"], "assistant")
        self.assertEqual(second[-2]["content"], broken)
        self.assertEqual(second[-1]["role"], "user")
        self.assertIn("不是合法 JSON", second[-1]["content"])

    def test_validation_failure_is_retried(self) -> None:
        client = ScriptedClient(LIION_WITHOUT_BATTERY, LIION_WITH_BATTERY)
        result = plan("做一块锂电供电的板", client)

        self.assertTrue(result.retried)
        self.assertEqual(result.ir.power.source, PowerSource.LIION)
        self.assertEqual(result.ir.power.battery.capacity_mah, 1000)
        self.assertIn("缺少电池参数", result.attempts[0].errors[0])
        self.assertIn("缺少电池参数", client.calls[1][-1]["content"])

    def test_gives_up_after_max_attempts(self) -> None:
        client = ScriptedClient("{}", "还是不行")
        with self.assertRaisesRegex(AgentError, "连续 2 次"):
            plan("做一块板", client)
        self.assertEqual(len(client.calls), 2)

    def test_empty_request_is_rejected(self) -> None:
        with self.assertRaisesRegex(AgentError, "需求不能为空"):
            plan("   ", ScriptedClient(VALID_IR))

    def test_parse_ir_reports_missing_field(self) -> None:
        with self.assertRaisesRegex(AgentError, "缺少字段 power"):
            parse_ir('{"intent": "只有意图"}')

    def test_parse_ir_rejects_chatter_and_empty_text(self) -> None:
        with self.assertRaisesRegex(AgentError, "找不到 JSON 对象"):
            parse_ir("抱歉，我无法完成这个请求。")
        with self.assertRaisesRegex(AgentError, "空内容"):
            parse_ir("   ")


class CliPlanTest(unittest.TestCase):
    def test_plan_writes_ir_and_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ir.json"
            trace = Path(tmp) / "run.json"
            code = main(
                ["plan", "--request", "做一块 USB-C 温湿度小屏", "--out", str(out), "--trace", str(trace)],
                client=ScriptedClient(VALID_IR),
            )

            self.assertEqual(code, 0)
            saved = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(saved["power"]["source"], "usb_c")

            record = json.loads(trace.read_text(encoding="utf-8"))
            self.assertEqual(record["model"], "fake-model")
            self.assertEqual(record["attempts"], 1)
            self.assertEqual(record["request"], "做一块 USB-C 温湿度小屏")
            self.assertIn("raw", record["responses"][0])

    def test_missing_key_fails_without_writing(self) -> None:
        env = {"BOARDREV_API_KEY": "", "DEEPSEEK_API_KEY": "", "OPENAI_API_KEY": ""}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ir.json"
            stderr = io.StringIO()
            with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(stderr):
                code = main(["plan", "--request", "做一块板", "--out", str(out)])

            self.assertEqual(code, 1)
            self.assertIn("API key", stderr.getvalue())
            self.assertFalse(out.exists())


class PlanToBuildTest(unittest.TestCase):
    def test_model_ir_is_accepted_by_emitter(self) -> None:
        """M0 的核心断言：模型产出的 IR 必须能被装配层直接接住。"""
        ir = plan("做一块 USB-C 供电的板", ScriptedClient(VALID_IR)).ir
        design = emit(ir)
        self.assertEqual({part["id"] for part in design["parts"]}, {"J1", "C1", "R1", "R2"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
