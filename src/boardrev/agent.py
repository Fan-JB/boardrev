"""Agent 外壳：一句人话 → 需求 IR。

这一层只做一件事：把自然语言翻译成 DesignIR 的 JSON。
它不算电流、不选阻值、不画原理图——那是块库和规则层的活。

拆成三块，是为了每一步都能单独验证：

- ``SYSTEM_PROMPT``  告诉模型「只输出 JSON」，以及每个字段允许填什么
- ``ModelClient``    只管把消息发出去、把文本拿回来（传输层，可换成假模型）
- ``plan()``         解析 → 校验 → 失败就带着错误信息再问一次

模型吐出的每一版原文都留在 ``PlanResult.attempts`` 里。写进
``docs/model-runs/`` 就是「真实调用过」的证据，也是出事时复盘的唯一线索。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from .ir import DesignIR

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"


SYSTEM_PROMPT = """你是一个把中文需求翻译成电路需求 IR 的翻译器。

只输出一个 JSON 对象。不要解释，不要用 markdown 代码块包裹，不要写器件位号、
阻值或引脚号——这是一块板的需求，不是原理图。

字段定义：

- intent: 字符串，一句话说明这块板要做什么，不超过 30 字，必填。
- power: 对象，必填。
  - source: 只能是 "usb_c"、"liion"、"both" 三者之一。
  - battery: source 为 "liion" 或 "both" 时必填，格式 {"capacity_mah": 整数, "runtime_days": 数字或 null}；
    source 为 "usb_c" 时必须写 null。
- peripherals: 数组，可以是空数组。每项：
  {"type": 字符串, "bus": "i2c"|"spi"|"uart"|"gpio"|"analog", "required": true, "attrs": {}}
  常用 type 与 bus 的对应：
  - 温度湿度传感器 → type "temp_humidity"，bus "i2c"，attrs 里写 address（十进制整数，0x44 写成 68）
  - 显示屏 → type "display"，bus "spi"，尺寸写 attrs 里的 size_inch
  - 按键 / 开关 → type "button"，bus "gpio"
  - 其他外设按它的实际接口选 bus，type 用英文小写下划线命名
- constraints: 对象，可以是 {}。可选字段：
  - cost_cny_max: 数字或 null
  - board_size_mm: [宽, 高] 两个整数，或 null

规则：

1. 只翻译需求里明确说出的信息。没说的就用 null、空数组或不写这个字段，不要猜。
2. 需求说「电池」「锂电池」「内置电池」时 source 用 "liion"；只有电池容量没写，就用 1000 并在
   runtime_days 写 null。没提电池不要自己加。
3. 需求没提外设时 peripherals 是空数组。
4. 输出必须是能被 json.loads 直接解析的 JSON。

示例输入：做一块 USB-C 供电、带温湿度传感器和 1.3 寸屏的小板，成本不超过 30 元。

示例输出：
{"intent": "USB-C 供电温湿度小屏", "power": {"source": "usb_c", "battery": null},
 "peripherals": [{"type": "temp_humidity", "bus": "i2c", "required": true, "attrs": {"address": 68}},
                 {"type": "display", "bus": "spi", "required": true, "attrs": {"size_inch": 1.3}}],
 "constraints": {"cost_cny_max": 30, "board_size_mm": null}}
"""


class AgentError(RuntimeError):
    """模型没给出能用的 IR，或者接口本身出了问题。"""


class ModelClient(Protocol):
    """只要能收发消息就行，测试里换成假模型。"""

    model: str

    def complete(self, messages: list[dict[str, str]]) -> str:
        ...


@dataclass
class PlanAttempt:
    """一次尝试的完整记录：模型原文 + 这一版被判出的问题。"""

    response: str
    errors: list[str] = field(default_factory=list)


@dataclass
class PlanResult:
    ir: DesignIR
    attempts: list[PlanAttempt]
    request: str = ""

    @property
    def retried(self) -> bool:
        return len(self.attempts) > 1


class OpenAIChatClient:
    """OpenAI 兼容的 /chat/completions 客户端。

    DeepSeek 实测可用；换别的厂商只要改 base_url 和 model。
    不用 openai 包，是为了让仓库保持零第三方依赖——评委装完就能跑。
    """

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 60.0,
        temperature: float = 0.0,
    ) -> None:
        if not api_key.strip():
            raise AgentError("没有找到 API key：请设置环境变量 BOARDREV_API_KEY（或 DEEPSEEK_API_KEY）")
        self.api_key = api_key.strip()
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.temperature = temperature

    def complete(self, messages: list[dict[str, str]]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": False,
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            hint = "（key 无效或没余额）" if error.code == 401 else ""
            raise AgentError(f"模型接口返回 {error.code}{hint}：{detail}") from error
        except urllib.error.URLError as error:
            raise AgentError(f"连不上模型接口 {self.base_url}：{error.reason}") from error
        except TimeoutError as error:
            raise AgentError(f"模型接口超时（{self.timeout:.0f} 秒）：{self.base_url}") from error
        except json.JSONDecodeError as error:
            raise AgentError(f"模型接口返回的不是 JSON：{error.msg}") from error

        try:
            return body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise AgentError(f"模型返回的格式不认识：{str(body)[:300]}") from error


def client_from_env(
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> OpenAIChatClient:
    """参数优先，其次环境变量，最后用 DeepSeek 的默认值。"""
    resolved_key = (
        api_key
        or os.environ.get("BOARDREV_API_KEY")
        or os.environ.get("DEEPSEEK_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    )
    return OpenAIChatClient(
        api_key=resolved_key,
        model=model or os.environ.get("BOARDREV_MODEL") or DEFAULT_MODEL,
        base_url=base_url or os.environ.get("BOARDREV_BASE_URL") or DEFAULT_BASE_URL,
    )


def plan(request: str, client: ModelClient, max_attempts: int = 2) -> PlanResult:
    """把一句需求变成 IR。

    第一次失败不算失败——模型经常只是把 JSON 包在 ``` 里，或者漏了电池参数。
    带着具体错误再问一次，成功率很高；两次还不行就报错退出，不无限重试。
    """
    if not request.strip():
        raise AgentError("需求不能为空")

    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": request.strip()},
    ]
    attempts: list[PlanAttempt] = []
    last_errors: list[str] = []

    for _ in range(max_attempts):
        text = client.complete(messages)
        try:
            ir = parse_ir(text)
        except AgentError as error:
            last_errors = [str(error)]
        else:
            last_errors = ir.validate()
            if not last_errors:
                attempts.append(PlanAttempt(text, []))
                return PlanResult(ir=ir, attempts=attempts, request=request.strip())

        attempts.append(PlanAttempt(text, last_errors))
        messages.append({"role": "assistant", "content": text})
        messages.append({"role": "user", "content": _feedback(last_errors)})

    detail = "；".join(last_errors) if last_errors else "模型没有返回内容"
    raise AgentError(f"连续 {max_attempts} 次都没得到可用的 IR：{detail}")


def parse_ir(text: str) -> DesignIR:
    """从模型输出里抠出 JSON 并构造 DesignIR。失败抛 AgentError。"""
    try:
        data = json.loads(_extract_json(text))
    except json.JSONDecodeError as error:
        raise AgentError(f"不是合法 JSON：{error.msg}（第 {error.lineno} 行第 {error.colno} 列）") from error

    if not isinstance(data, dict):
        raise AgentError("JSON 顶层必须是对象")

    try:
        return DesignIR.from_dict(data)
    except (KeyError, TypeError, ValueError) as error:
        raise AgentError(f"字段对不上：{_describe(error)}") from error


def _extract_json(text: str) -> str:
    """允许模型把 JSON 包在 ``` 里，或在前后多写一句话。"""
    body = (text or "").strip()
    if not body:
        raise AgentError("模型返回了空内容")

    if body.startswith("```"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]

    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end < start:
        raise AgentError("模型输出里找不到 JSON 对象")
    return body[start : end + 1]


def _describe(error: Exception) -> str:
    if isinstance(error, KeyError):
        return f"缺少字段 {error.args[0]}"
    if isinstance(error, ValueError):
        return str(error)
    return f"{type(error).__name__}: {error}"


def _feedback(errors: list[str]) -> str:
    lines = "\n".join(f"- {item}" for item in errors)
    return f"上一版输出不能用，问题如下：\n{lines}\n请只输出修正后的 JSON，不要解释，不要代码块。"


def trace_payload(result: PlanResult, client: ModelClient, base_url: str = "") -> dict[str, Any]:
    """一份可以直接存档的调用记录。"""
    return {
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": getattr(client, "model", "unknown"),
        "base_url": base_url or getattr(client, "base_url", ""),
        "request": result.request,
        "attempts": len(result.attempts),
        "responses": [
            {"errors": attempt.errors, "raw": attempt.response} for attempt in result.attempts
        ],
        "ir": result.ir.to_dict(),
    }
