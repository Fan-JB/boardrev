"""改版窄版：只改电源段。

输入两份 IR（改版前 / 改版后），输出三样东西：

1. 改版后的新工程：IR → `design.json` → 官方 `build.js`；
2. design 级网表对比：哪些网络新增、消失、引脚集合变了；
3. 变更报告 Markdown：改了什么、影响哪些块、哪些项**没有**验证。

边界写在代码里，宁可不做也不假装做到：

- 外设变化直接拒绝——块库只有电源块，改外设意味着凭空造电路；
- 不做 in-place 修改：生成的是一个新工程，不承诺保留原 PCB 铜皮与坐标；
- 约束账本的逐条核对排在案例二收尾（第 5 周），这里只在报告里点名。

报告不写时间戳，同一对输入重跑逐字节一致——案例要"同一输入结果一致"。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .assemble import assemble
from .diff import ChangePlan, diff, load
from .emit import emit
from .ir import DesignIR

Pin = tuple[str, str]


class UnsupportedChange(RuntimeError):
    """窄版改版处理不了的变更。"""


@dataclass(frozen=True)
class NetChange:
    net: str
    lost: tuple[Pin, ...]
    gained: tuple[Pin, ...]


@dataclass(frozen=True)
class NetDiff:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[NetChange, ...] = ()
    unchanged: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "added": list(self.added),
            "removed": list(self.removed),
            "changed": [
                {
                    "net": item.net,
                    "lost": [list(pin) for pin in item.lost],
                    "gained": [list(pin) for pin in item.gained],
                }
                for item in self.changed
            ],
            "unchanged": list(self.unchanged),
        }

    def summary(self) -> str:
        return (
            f"网络：新增 {len(self.added)} 个、消失 {len(self.removed)} 个、"
            f"引脚变化 {len(self.changed)} 个、不变 {len(self.unchanged)} 个"
        )


@dataclass
class ReviseResult:
    plan: ChangePlan
    nets: NetDiff
    design_path: Path
    plan_path: Path
    report_path: Path | None
    project: str | None = None
    build_summary: str = ""


def design_nets(design: dict[str, Any]) -> dict[str, frozenset[Pin]]:
    """从 design.json 算网表：网络 → {(位号, 引脚)}。

    只用到 `parts[].pins`，也就是电路定义那一层；坐标与导线不参与比较。
    """
    nets: dict[str, set[Pin]] = {}
    for part in design.get("parts", []):
        ref = str(part["id"])
        for pin, net in (part.get("pins") or {}).items():
            nets.setdefault(str(net), set()).add((ref, str(pin)))
    return {net: frozenset(pins) for net, pins in nets.items()}


def compare_nets(before: dict[str, Any], after: dict[str, Any]) -> NetDiff:
    old = design_nets(before)
    new = design_nets(after)

    added = tuple(sorted(set(new) - set(old)))
    removed = tuple(sorted(set(old) - set(new)))
    changed: list[NetChange] = []
    unchanged: list[str] = []
    for net in sorted(set(old) & set(new)):
        if old[net] == new[net]:
            unchanged.append(net)
            continue
        changed.append(
            NetChange(
                net=net,
                lost=tuple(sorted(old[net] - new[net])),
                gained=tuple(sorted(new[net] - old[net])),
            )
        )
    return NetDiff(
        added=added,
        removed=removed,
        changed=tuple(changed),
        unchanged=tuple(unchanged),
    )


def _pins(items: tuple[Pin, ...]) -> str:
    return "、".join(f"{ref}-{pin}" for ref, pin in items)


def _report(
    plan: ChangePlan,
    nets: NetDiff,
    *,
    name: str,
    before_ir: DesignIR,
    after_ir: DesignIR,
    build_summary: str,
    reproduce: str | None = None,
) -> str:
    lines: list[str] = []
    lines.append(f"# 变更报告：{plan.before_intent} → {plan.after_intent}")
    lines.append("")
    lines.append("## 一句话")
    lines.append("")
    added = "、".join(plan.added_blocks) or "无"
    removed = "、".join(plan.removed_blocks) or "无"
    lines.append(
        f"改版由「{before_ir.power.source.value}」变为「{after_ir.power.source.value}」；"
        f"新增块 {added}、删除块 {removed}；"
        f"位号保留率 {plan.kept_part_ratio:.0%}。"
    )
    lines.append("")
    lines.append("## 变更明细")
    lines.append("")
    if plan.fields:
        lines.append("| 字段 | 改前 | 改后 | 说明 |")
        lines.append("|---|---|---|---|")
        for change in plan.fields:
            lines.append(
                f"| {change.title}（`{change.field}`） | {_cell(change.before)} | "
                f"{_cell(change.after)} | {change.note or ''} |"
            )
    else:
        lines.append("两份 IR 没有字段级差异。")
    lines.append("")

    lines.append("## 块级影响面")
    lines.append("")
    lines.append("| 块 | 名称 | 状态 | 位号 | 共享网络 | 处理 |")
    lines.append("|---|---|---|---|---|---|")
    for block in plan.blocks:
        if block.status == "added":
            action = "必须重做（新增）"
        elif block.status == "removed":
            action = "整块删除"
        elif block.recheck:
            action = "保留，复核共享网络"
        else:
            action = "原样复用"
        lines.append(
            f"| `{block.key}` | {block.title} | {block.status} | "
            f"{'、'.join(block.parts)} | {'、'.join(block.shared_nets) or '—'} | {action} |"
        )
    lines.append("")
    if plan.recheck_nets:
        lines.append(f"需要复核的网络：{'、'.join(plan.recheck_nets)}。")
        lines.append("")

    lines.append("## 网表差异")
    lines.append("")
    lines.append(nets.summary() + "。")
    lines.append("")
    if nets.added:
        lines.append(f"- 新增网络：{'、'.join(nets.added)}")
    if nets.removed:
        lines.append(f"- 消失网络：{'、'.join(nets.removed)}")
    for item in nets.changed:
        parts = []
        if item.lost:
            parts.append("少 " + _pins(item.lost))
        if item.gained:
            parts.append("多 " + _pins(item.gained))
        lines.append(f"- `{item.net}`：{'；'.join(parts)}")
    if not (nets.added or nets.removed or nets.changed):
        lines.append("- 网表没有变化。")
    lines.append("")

    lines.append("## 位号")
    lines.append("")
    lines.append(
        f"保留 {len(plan.kept_parts)} 个"
        + (f"（{'、'.join(plan.kept_parts)}）" if plan.kept_parts else "")
        + f"；新增 {len(plan.added_parts)} 个；删除 {len(plan.removed_parts)} 个"
        + (f"（{'、'.join(plan.removed_parts)}）" if plan.removed_parts else "")
        + "。"
    )
    lines.append("")

    lines.append("## 验证结果")
    lines.append("")
    if build_summary:
        lines.append(f"官方构建：{build_summary}。")
    else:
        lines.append("未构建（`--design-only`）：只生成了 `design.json`，没有工程与官方报告。")
    lines.append("")
    lines.append("**没有验证的项**（如实列出，不藏）：")
    lines.append("")
    lines.append("1. 没有对新板抽约束账本逐条核对——账本要读工程，接入排在案例二收尾（第 5 周）。")
    lines.append("2. 原工程的 PCB 铜皮、坐标、器件封装没有保留，这是新工程不是 in-place 修改。")
    lines.append("3. 电池容量与续航只做记录，没有参与选型计算。")
    if plan.fields and any(change.field.startswith("peripherals.") for change in plan.fields):
        lines.append("4. 外设变化被拒绝执行，报告里的块级影响面不包含外设。")
    lines.append("")
    lines.append("## 复现")
    lines.append("")
    lines.append("```bat")
    lines.append(
        reproduce
        or (
            f"python -m boardrev.cli revise --before <改版前 IR>.json "
            f"--after <改版后 IR>.json --out build\\{name} --name {name}"
        )
    )
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True).replace("|", "\\|")
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False).replace("|", "\\|")
    return str(value)


def revise(
    before: DesignIR,
    after: DesignIR,
    out_dir: str | Path,
    *,
    name: str = "boardrev",
    tool: str | Path | None = None,
    do_build: bool = True,
    reproduce: str | None = None,
) -> ReviseResult:
    """窄版改版：只改电源段，生成改版后的新工程与变更报告。"""
    plan = diff(before, after)

    if any(change.field.startswith("peripherals.") for change in plan.fields):
        raise UnsupportedChange(
            "窄版改版只处理电源段：这次改版动了外设，而块库只有电源块。"
            "请先补对应块，或把外设变化拆成另一次改版。"
        )

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    before_design = emit(before, name=name)
    result = assemble(after, out, name=name, tool=tool, do_build=do_build)
    after_design = json.loads(result["design"].read_text(encoding="utf-8"))

    nets = compare_nets(before_design, after_design)

    plan_path = out / "change-plan.json"
    plan_path.write_text(plan.to_json() + "\n", encoding="utf-8")

    report_path = out / "变更报告.md"
    report_path.write_text(
        _report(
            plan,
            nets,
            name=name,
            before_ir=before,
            after_ir=after,
            build_summary=result["summary"],
            reproduce=reproduce,
        ),
        encoding="utf-8",
    )

    return ReviseResult(
        plan=plan,
        nets=nets,
        design_path=result["design"],
        plan_path=plan_path,
        report_path=report_path,
        project=result["project"],
        build_summary=result["summary"],
    )


def revise_files(
    before_path: str | Path,
    after_path: str | Path,
    out_dir: str | Path,
    **kwargs: Any,
) -> ReviseResult:
    """从两份 IR 文件改版，CLI 用这个。复现命令按真实路径写进报告。"""
    if "reproduce" not in kwargs:
        name = kwargs.get("name", "boardrev")
        kwargs["reproduce"] = (
            f"python -m boardrev.cli revise --before {before_path} --after {after_path} "
            f"--out {out_dir} --name {name}"
        )
    return revise(load(before_path), load(after_path), out_dir, **kwargs)
