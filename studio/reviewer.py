"""Aggregate gate evidence into a reviewable delivery verdict."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import platform
from pathlib import Path

from . import __version__
from .models import EvidencePack, GateResult, GateStatus, nonempty

REQUIRED_GATES = ("erc_drc", "bom_cost", "power_budget", "dfm")
TOOL_VERSION = f"hw-studio {__version__} (Python {platform.python_version()})"


def contract_snapshot(path):
    """Return the contract SHA-256 and its summary, excluding the BOM proposal."""
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("contract JSON must be an object")
    summary = {key: value for key, value in data.items() if key != "bom_proposal"}
    return sha256(raw).hexdigest(), summary


def combine_statuses(statuses):
    if GateStatus.FAIL in statuses:
        return GateStatus.FAIL
    if GateStatus.UNVERIFIABLE in statuses:
        return GateStatus.UNVERIFIABLE
    return GateStatus.PASS


@dataclass(frozen=True)
class ReviewReport:
    product: str
    verdict: GateStatus
    generated_at: str
    tool_version: str
    contract_sha256: str
    contract_summary: dict
    gates: tuple[GateResult, ...]
    issues: tuple[str, ...]

    def __post_init__(self):
        nonempty("product", self.product)
        if not isinstance(self.verdict, GateStatus):
            raise ValueError("invalid review verdict")
        nonempty("generated_at", self.generated_at)
        nonempty("tool_version", self.tool_version)
        if len(self.contract_sha256) != 64 or any(
            character not in "0123456789abcdef" for character in self.contract_sha256
        ):
            raise ValueError("contract_sha256 must be a lowercase hex digest")
        if not isinstance(self.contract_summary, dict):
            raise ValueError("contract_summary must be a dictionary")
        if not isinstance(self.gates, tuple) or not self.gates or not all(
            isinstance(gate, GateResult) for gate in self.gates
        ):
            raise ValueError("gates must contain at least one GateResult")
        if not isinstance(self.issues, tuple) or not all(
            isinstance(issue, str) for issue in self.issues
        ):
            raise ValueError("issues must contain strings")


def review(pack, *, contract_sha256, contract_summary, generated_at=None,
           tool_version=TOOL_VERSION):
    """Combine every gate result without inventing evidence for missing gates."""
    present = {result.gate for result in pack.results}
    statuses = {result.status for result in pack.results}
    issues = []
    for name in REQUIRED_GATES:
        if name not in present:
            statuses.add(GateStatus.UNVERIFIABLE)
            issues.append(f"{name}: UNVERIFIABLE - required gate result is missing")
    for result in pack.results:
        if result.status is not GateStatus.PASS:
            issues.append(f"{result.gate}: {result.status} - {result.message}")
    stamp = generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    return ReviewReport(
        product=pack.product,
        verdict=combine_statuses(statuses),
        generated_at=stamp,
        tool_version=tool_version,
        contract_sha256=contract_sha256,
        contract_summary=contract_summary,
        gates=pack.results,
        issues=tuple(issues),
    )


def render_review(report):
    return {
        "product": report.product,
        "verdict": str(report.verdict),
        "generated_at": report.generated_at,
        "tool_version": report.tool_version,
        "contract": {
            "sha256": report.contract_sha256,
            "summary": report.contract_summary,
        },
        "gates": [asdict(gate) | {"status": str(gate.status)} for gate in report.gates],
        "issues": list(report.issues),
    }


def _cell(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text.replace("|", "\\|")


def render_markdown(report, evidence_name=""):
    lines = [
        f"# {report.product} 交付证据清单",
        "",
        f"- 生成时间（UTC）：{report.generated_at}",
        f"- 工具版本：{report.tool_version}",
        f"- 证据来源：{evidence_name}",
        f"- 合同 SHA-256：`{report.contract_sha256}`",
        f"- 总判定：**{report.verdict}**",
        "",
        "## 合同摘要",
        "",
        "| 参数 | 值 |",
        "|---|---|",
    ]
    for key, value in report.contract_summary.items():
        lines.append(f"| {_cell(key)} | {_cell(value)} |")
    lines += [
        "",
        "## Gate 快照",
        "",
        "| Gate | 状态 | 原因 |",
        "|---|---|---|",
    ]
    for gate in report.gates:
        lines.append(f"| {_cell(gate.gate)} | {gate.status} | {_cell(gate.message)} |")
    lines += ["", "## 问题列表", ""]
    if report.issues:
        lines += [f"- {issue}" for issue in report.issues]
    else:
        lines.append("- 无。")
    return "\n".join(lines) + "\n"
