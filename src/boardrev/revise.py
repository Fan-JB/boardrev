"""改版窄版：只改电源段。

输入两份 IR（改版前 / 改版后），输出四样东西：

1. 改版后的新工程：IR → `design.json` → 官方 `build.js`；
2. design 级网表对比：哪些网络新增、消失、引脚集合变了；
3. 约束账本核对：改版前从工程抽出账本，改版后的工程逐条核对；
4. 变更报告 Markdown：改了什么、影响哪些块、哪些项**没有**验证。

边界写在代码里，宁可不做也不假装做到：

- 外设变化直接拒绝——块库只有电源块，改外设意味着凭空造电路；
- 不做 in-place 修改：生成的是一个新工程，不承诺保留原 PCB 铜皮与坐标；
- 账本只核对调用方点名的网络，没点名的不在范围内——"没锁"不等于"没改"，
  这条会写进报告，别让读者误以为整张板都核过。

报告不写时间戳，同一对输入重跑逐字节一致——案例要"同一输入结果一致"。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .assemble import assemble
from .constraints import Ledger, Violation
from .constraints import build as build_ledger
from .constraints import check as check_ledger
from .diff import ChangePlan, diff, load
from .emit import FRAGMENTS, Part, emit
from .ir import DesignIR, PowerSource
from .model import Board
from .reader import (
    ProjectDigest,
    ReadError,
    ReadReport,
    pin_label,
    project_digest,
    read_project,
)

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


@dataclass(frozen=True)
class LedgerCheck:
    """改版前后的一次账本核对。

    `ledger` 从改版前的工程读出，`violations` 是拿改版后的工程逐条核对的结果；
    `kept_refs` / `lost_refs` 是工程级（不是设计层）的位号去留，用来算保留率。
    """

    ledger: Ledger
    violations: tuple[Violation, ...]
    kept_refs: tuple[str, ...]
    lost_refs: tuple[str, ...]

    @property
    def ratio(self) -> float:
        total = len(self.kept_refs) + len(self.lost_refs)
        if total == 0:
            return 1.0
        return len(self.kept_refs) / total

    def summary(self) -> str:
        return (
            f"约束核对：电源域 {len(self.ledger.rails)} 个、"
            f"锁定网络 {len(self.ledger.locked)} 个、接口 {len(self.ledger.interfaces)} 个；"
            f"违反 {len(self.violations)} 条；工程级位号保留率 {self.ratio:.0%}"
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
    check: LedgerCheck | None = None
    ledger_path: Path | None = None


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
    check: LedgerCheck | None = None,
    ledger_requested: bool = False,
    reproduce: str | None = None,
) -> str:
    lines: list[str] = []
    lines.append(f"# 变更报告：{plan.before_intent} → {plan.after_intent}")
    lines.append("")
    lines.append("## 一句话")
    lines.append("")
    added = "、".join(plan.added_blocks) or "无"
    removed = "、".join(plan.removed_blocks) or "无"
    verdict = (
        f"约束账本违反 {len(check.violations)} 条"
        if check is not None
        else "本次未核对约束账本"
    )
    lines.append(
        f"改版由「{before_ir.power.source.value}」变为「{after_ir.power.source.value}」；"
        f"新增块 {added}、删除块 {removed}；"
        f"位号保留率 {plan.kept_part_ratio:.0%}；{verdict}。"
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

    lines.append("## 约束账本")
    lines.append("")
    if check is None:
        if ledger_requested:
            lines.append(
                "指定了账本参数，但本次是 `--design-only`，没有构建工程，所以**没有核对**。"
            )
        else:
            lines.append(
                "本次没有核对账本（没给 `--rails` / `--lock` / `--interface`），"
                "改版前后只比了设计层网表。**这不是「核对通过」，只是没核对。**"
            )
    else:
        ledger = check.ledger
        lines.append(
            "改版前从工程抽出账本（`constraints.build`），改版后拿新工程逐条核对"
            "（`constraints.check`）；账本存成 `ledger.json`，可以复查。"
        )
        lines.append("")
        if ledger.rails:
            detail = "、".join(
                f"{net}（{low:g}~{high:g}V，{len(ledger.rail_members.get(net, ()))} 个器件）"
                for net, (low, high) in sorted(ledger.rails.items())
            )
            lines.append(f"- 电源域 {len(ledger.rails)} 个：{detail}")
        if ledger.locked:
            lines.append(
                f"- 锁定网络 {len(ledger.locked)} 个：{'、'.join(sorted(ledger.locked))}"
                "（引脚集合必须一模一样）"
            )
        if ledger.interfaces:
            detail = "；".join(
                f"{iface} = {'、'.join(sorted(nets))}"
                for iface, nets in sorted(ledger.interfaces.items())
            )
            lines.append(f"- 关键接口 {len(ledger.interfaces)} 个：{detail}")
        lines.append(f"- 核对结果：**{len(check.violations)} 条违反**")
        for item in check.violations:
            lines.append(f"  - `[{item.kind}]` {item.target}：{item.message}")
        lines.append("")
        total = len(check.kept_refs) + len(check.lost_refs)
        lines.append(
            f"工程级位号保留率：{len(check.kept_refs)} / {total} = {check.ratio:.0%}"
            + (
                f"（丢失：{'、'.join(check.lost_refs)}）"
                if check.lost_refs
                else "（丢失：无）"
            )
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
    items: list[str] = []
    if check is None:
        items.append(
            "指定了账本参数但没有核对（`--design-only`），改版前后只比了设计层网表。"
            if ledger_requested
            else "没有核对约束账本：改版前后只比了设计层网表。"
        )
    items.append("原工程的 PCB 铜皮、坐标、器件封装没有保留，这是新工程不是 in-place 修改。")
    items.append("电池容量与续航只做记录，没有参与选型计算。")
    if check is not None:
        scope: list[str] = []
        if check.ledger.rails:
            scope.append("电源域 " + "、".join(sorted(check.ledger.rails)))
        if check.ledger.locked:
            scope.append("锁定网络 " + "、".join(sorted(check.ledger.locked)))
        if check.ledger.interfaces:
            scope.append("接口 " + "、".join(sorted(check.ledger.interfaces)))
        items.append(
            "账本只核对了点名的 " + "、".join(scope)
            + "；未点名的网络不在范围内——没锁不等于没改。"
        )
    if plan.fields and any(change.field.startswith("peripherals.") for change in plan.fields):
        items.append("外设变化被拒绝执行，报告里的块级影响面不包含外设。")
    for index, text in enumerate(items, 1):
        lines.append(f"{index}. {text}")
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
    rails: str | Path | dict[str, tuple[float, float]] | None = None,
    lock: tuple[str, ...] = (),
    interfaces: dict[str, tuple[str, ...]] | None = None,
    reproduce: str | None = None,
) -> ReviseResult:
    """窄版改版：只改电源段，生成改版后的新工程与变更报告。

    给了 `rails` / `lock` / `interfaces` 中的任意一项时，会把改版前、改版后
    两个工程都读成 `Board`，抽账本、逐条核对，并把结果写进报告与 `ledger.json`。
    读工程走官方 `netlist.js`，不是拿 `design.json` 自己算——账本要证明的是
    "落盘后的工程没改坏"。
    """
    plan = diff(before, after)

    if any(change.field.startswith("peripherals.") for change in plan.fields):
        raise UnsupportedChange(
            "窄版改版只处理电源段：这次改版动了外设，而块库只有电源块。"
            "请先补对应块，或把外设变化拆成另一次改版。"
        )

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    before_design = emit(before, name=name)
    # force：改版要能重跑，重跑就得覆盖已有的同名工程（输出目录归本次运行所有）
    result = assemble(after, out, name=name, tool=tool, do_build=do_build, force=True)
    after_design = json.loads(result["design"].read_text(encoding="utf-8"))

    nets = compare_nets(before_design, after_design)

    check: LedgerCheck | None = None
    ledger_path: Path | None = None
    ledger_requested = rails is not None or bool(lock) or bool(interfaces)
    if do_build and ledger_requested:
        before_result = assemble(before, out / "before", name=name, tool=tool, force=True)
        board_before = read_project(before_result["project"], rails=rails, tool=tool).board
        board_after = read_project(result["project"], rails=rails, tool=tool).board
        try:
            ledger = build_ledger(board_before, locked=lock, interfaces=interfaces)
        except KeyError as error:
            raise UnsupportedChange(f"账本点名了板上没有的网络：{error.args[0]}") from error

        violations = tuple(check_ledger(ledger, board_after))
        ledger_path = out / "ledger.json"
        ledger.save(ledger_path)
        kept = set(board_before.components) & set(board_after.components)
        lost = set(board_before.components) - set(board_after.components)
        check = LedgerCheck(
            ledger=ledger,
            violations=violations,
            kept_refs=tuple(sorted(kept)),
            lost_refs=tuple(sorted(lost)),
        )

    plan_path = out / "change-plan.json"
    plan_path.write_text(plan.to_json() + "\n", encoding="utf-8", newline="\n")

    report_path = out / "变更报告.md"
    report_path.write_text(
        _report(
            plan,
            nets,
            name=name,
            before_ir=before,
            after_ir=after,
            build_summary=result["summary"],
            check=check,
            ledger_requested=ledger_requested,
            reproduce=reproduce,
        ),
        encoding="utf-8", newline="\n",
    )

    return ReviseResult(
        plan=plan,
        nets=nets,
        design_path=result["design"],
        plan_path=plan_path,
        report_path=report_path,
        project=result["project"],
        build_summary=result["summary"],
        check=check,
        ledger_path=ledger_path,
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


# ---------------------------------------------------------------------------
# 工程入口：输入是已经存在的 `.eprj3` 工程，不是两份 IR
#
# 与上面 `revise` 的差别只有一处，但这一处就是全部意义：约束账本从**盘上那个
# 真工程**读出来，不从 `before.json` 重新构建一个前版工程再拿它当用户输入。
# 重建出来的东西和用户给的东西长得再像，也不是同一份证据——那等于自己出题
# 自己判卷。
#
# 所以这条路径里没有 `--before`：改版前那一侧只有一个来源，就是 `--project`。
# 改版后那一侧由 `--after` IR 构建，构建完再读回盘上的网表；两个工程各读一次，
# 端点集合直接从两本网表里取，不经过 design.json 推算。
# ---------------------------------------------------------------------------


class InputRejected(RuntimeError):
    """输入工程不在受支持范围内，或者根据它确定不了要保留什么。"""


@dataclass(frozen=True)
class NetEndpoints:
    """一条网络在输入工程、改版工程里各自实际连了哪些端点（位号 + 引脚）。

    `present` 单独记，不用集合空不空来判断网络在不在——"网络在但一个引脚都
    没有"和"网络被删了"是两种错，混成一句话就分不清了。
    """

    net: str
    before_present: bool
    after_present: bool
    before: frozenset[Pin] = frozenset()
    after: frozenset[Pin] = frozenset()

    @property
    def ok(self) -> bool:
        """两条网络都在、端点集合一模一样，才算保留住了。"""
        return self.before_present and self.after_present and self.before == self.after

    @property
    def lost(self) -> tuple[Pin, ...]:
        return tuple(sorted(self.before - self.after))

    @property
    def gained(self) -> tuple[Pin, ...]:
        return tuple(sorted(self.after - self.before))

    def verdict(self) -> str:
        if not self.before_present:
            return "输入工程里没有这条网络"
        if not self.after_present:
            return "改版工程里没有这条网络"
        if self.before == self.after:
            return "一致"
        parts: list[str] = []
        if self.lost:
            parts.append("少 " + _pins(self.lost))
        if self.gained:
            parts.append("多 " + _pins(self.gained))
        return "；".join(parts)


def compare_endpoints(
    before: Board,
    after: Board,
    nets: tuple[str, ...],
) -> tuple[NetEndpoints, ...]:
    """逐条对比两本网表里点名网络的端点集合。端点就是 (位号, 引脚)。"""
    return tuple(
        NetEndpoints(
            net=net,
            before_present=net in before.nets,
            after_present=net in after.nets,
            before=before.pins_of(net),
            after=after.pins_of(net),
        )
        for net in nets
    )


def _named_nets(
    lock: tuple[str, ...], interfaces: dict[str, tuple[str, ...]]
) -> tuple[str, ...]:
    return tuple(
        sorted({*lock, *(net for nets in interfaces.values() for net in nets)})
    )


def _net_list(board: Board) -> str:
    return "、".join(sorted(board.nets)) or "（无）"


def _name_problem(name: str) -> str | None:
    """工程名必须是单个目录名。

    `assemble` 会把工程写到 `--out / --name`，所以 `--name` 只要能带路径，
    实际写入位置就由调用方随口决定——那正是覆盖输入的入口。
    """
    if not name or not name.strip():
        return "工程名不能为空"
    if name in {".", ".."}:
        return f"工程名不能是 {name!r}"
    if any(sep in name for sep in ("/", "\\")):
        return f"工程名不能含路径分隔符：{name!r}"
    if Path(name).is_absolute() or (len(name) > 1 and name[1] == ":"):
        return f"工程名必须是相对目录名，不能是绝对路径：{name!r}"
    if name != name.strip():
        return f"工程名首尾不能有空白：{name!r}"
    bad = sorted({char for char in name if char in '<>:"|?*'})
    if bad:
        return f"工程名含不可用字符 {' '.join(bad)}：{name!r}"
    if name.endswith("."):
        return f"工程名不能以点结尾：{name!r}"
    return None


def _guard_output(out: Path, name: str, input_abs: Path) -> Path:
    """算出真正会被写入的工程目录，并在写任何东西之前把危险情形挡住。

    校验对象是 `out / name`（构建真正落盘的地方），不是 `out` 本身：
    `--out` 是输入的父目录、`--name` 又恰好等于输入目录名时，两者相等，
    构建会先覆盖输入再被哈希检查发现——那时已经改完了。
    """
    problem = _name_problem(name)
    if problem is not None:
        raise InputRejected(f"{problem}。改版只写新目录，工程名必须是单个有效目录名。")

    project_out = (out / name).resolve()
    if project_out == input_abs:
        raise InputRejected(
            f"输出工程路径 {project_out} 与输入工程相同：`--out` 是输入工程的父目录，"
            f"`--name`（{name}）又等于输入目录名。这样构建会直接覆盖输入工程。"
            "请换一个输出目录或换一个工程名。"
        )
    if input_abs in project_out.parents:
        raise InputRejected(
            f"输出工程路径 {project_out} 落在输入工程 {input_abs} 里面。"
            "改版只写新目录，输入工程全程只读——请换一个输出目录。"
        )
    if project_out in input_abs.parents:
        raise InputRejected(
            f"输出工程路径 {project_out} 把输入工程 {input_abs} 包在里面。"
            "在这种目录上构建会连输入工程一起改写——请换一个输出目录。"
        )
    return project_out


def _listing(items: tuple[str, ...] | list[str] | frozenset[str], limit: int = 10) -> str:
    """把一长串名字压成一行；太长就截断并给总数，免得报告被灌满。"""
    ordered = sorted(items)
    if len(ordered) <= limit:
        return "、".join(ordered)
    return "、".join(ordered[:limit]) + f" 等 {len(ordered)} 个"


def _input_problems(
    board: Board,
    *,
    locked: tuple[str, ...],
    interfaces: dict[str, tuple[str, ...]],
    named: tuple[str, ...],
) -> list[str]:
    """输入校验：点名要保留的东西必须真的在盘上那个工程里。

    只查"存在"这一层，不猜意图——`reader` 给不出"这块板原本想做什么"，
    所以一条网络在不在、器件有没有，是这份输入能回答的全部。
    """
    problems: list[str] = []
    if not board.components:
        problems.append("读不到任何器件")
    if not board.nets:
        problems.append("读不到任何网络")
    if not named:
        problems.append("没有点名要保留的网络（--lock 或 --interface 至少给一个）")
    for net in locked:
        if net not in board.nets:
            problems.append(f"锁定网络 {net} 不在输入工程里")
    for name, nets in sorted(interfaces.items()):
        for net in nets:
            if net not in board.nets:
                problems.append(f"接口 {name} 的网络 {net} 不在输入工程里")
    for net in sorted(board.voltages):
        if net not in board.nets:
            problems.append(f"电压标注里的网络 {net} 不在输入工程里")
    return problems


def _input_message(project: str | Path, board: Board, problems: list[str]) -> str:
    lines = [f"输入工程 {project} 不在受支持范围内，停在这里："]
    lines.extend(f"- {item}" for item in problems)
    lines.append(f"读到的网络：{_net_list(board)}")
    lines.append(f"读到的器件：{'、'.join(sorted(board.components)) or '（无）'}")
    lines.append(
        "改版前那一侧只有这一份输入，缺什么就在这里点名，不往下走。"
    )
    return "\n".join(lines)


# 本轮唯一支持的输入基线。范围刻意做窄：块库只有电源块，读不出来的东西一律不猜。
# 参考结构从块库派生，块改了这个参考跟着改，不在别处另抄一份。
SUPPORTED_BASELINE = "power.usb_c"


def _baseline_reference() -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    """基线工程的器件集合，以及每条网络挂哪些器件。"""
    fragment = FRAGMENTS[SUPPORTED_BASELINE]
    parts = frozenset(part.id for part in fragment.parts)
    nets: dict[str, set[str]] = {net: set() for net in fragment.powers}
    for part in fragment.parts:
        for net in part.pins.values():
            nets.setdefault(net, set()).add(part.id)
    return parts, {net: frozenset(refs) for net, refs in nets.items()}


def _symbol_pin_names(part: Part) -> dict[str, str]:
    """符号里 `"编号:名字"` 的列表 → {编号: 名字}。

    `Part.pins` 只有编号到网络的映射，名字在 `symbol` 里。字符串符号
    （`"CAP"`、`"RES"`）没有名字表，返回空字典——那些器件的引脚名就是编号。
    """
    symbol = part.symbol
    if not isinstance(symbol, dict):
        return {}
    names: dict[str, str] = {}
    for item in symbol.get("pins") or ():
        number, _, name = str(item).partition(":")
        names[number.strip()] = name.strip()
    return names


def _baseline_endpoints() -> dict[str, frozenset[Pin]]:
    """基线工程每条网络应有的**端点集合**（位号 + 引脚），引脚表示与工程读取一致。

    引脚标签走 `reader.pin_label`——和 `read_project` 调的是同一个函数，
    同名引脚加不加 `#编号`、名字里的 `#` 去不去，两边只有一份实现。

    只比"哪几个器件挂在这条网络上"是不够的：把 J1 的一对 GND/VBUS 引脚编号
    对调，器件集合和网络集合丝毫不变，端点却已经换了一对。
    """
    fragment = FRAGMENTS[SUPPORTED_BASELINE]
    names_by_part = {part.id: _symbol_pin_names(part) for part in fragment.parts}

    # 先数同名引脚，判据与 reader._pin_counts 一致：名字为空时按编号算。
    counts: dict[tuple[str, str], int] = {}
    for part in fragment.parts:
        names = names_by_part[part.id]
        for number in part.pins:
            key = (part.id, names.get(number) or number)
            counts[key] = counts.get(key, 0) + 1

    endpoints: dict[str, set[Pin]] = {}
    for part in fragment.parts:
        names = names_by_part[part.id]
        for number, net in part.pins.items():
            name = names.get(number)
            key = (part.id, name or number)
            label = pin_label(number, name, duplicate=counts[key] > 1)
            endpoints.setdefault(net, set()).add((part.id, label))
    return {net: frozenset(pins) for net, pins in endpoints.items()}


def _baseline_problems(board: Board) -> list[str]:
    """输入工程是不是本轮支持的那条 USB-C 基线：器件、网络、每条网络的端点。

    比的是结构，不是数值：BOM 可以没有、坐标本就不存在，但"有哪些器件、
    连成哪几条网络、每条网络上具体是哪个引脚"必须和基线一致。对不上就说明
    这份输入不是这条基线——拿它做受约束改版，只会把一块 18 个器件的板子缩成
    4 个，或者把电源引脚的编号换了一对，然后因为点名的两条网络还在就报成功。
    """
    parts, nets = _baseline_reference()
    expected_endpoints = _baseline_endpoints()
    problems: list[str] = []

    actual_parts = frozenset(board.components)
    if actual_parts != parts:
        missing = parts - actual_parts
        extra = actual_parts - parts
        if missing:
            problems.append(f"缺器件：{_listing(missing)}")
        if extra:
            problems.append(f"多出器件 {len(extra)} 个：{_listing(extra)}")

    actual_nets = frozenset(board.nets)
    expected_nets = frozenset(nets)
    if actual_nets != expected_nets:
        missing_nets = expected_nets - actual_nets
        extra_nets = actual_nets - expected_nets
        if missing_nets:
            problems.append(f"缺网络：{_listing(missing_nets)}")
        if extra_nets:
            problems.append(f"多出网络 {len(extra_nets)} 条：{_listing(extra_nets)}")

    for net in sorted(expected_nets & actual_nets):
        got = board.pins_of(net)
        want = expected_endpoints.get(net, frozenset())
        if got == want:
            continue
        detail: list[str] = []
        if want - got:
            detail.append("少了 " + _pins(tuple(sorted(want - got))))
        if got - want:
            detail.append("多了 " + _pins(tuple(sorted(got - want))))
        problems.append(f"网络 {net} 的端点不对：" + "；".join(detail))

    return problems


def _baseline_message(project: str | Path, board: Board, problems: list[str]) -> str:
    parts, nets = _baseline_reference()
    lines = [
        f"输入工程 {project} 不是本轮支持的那条基线，在构建之前停下。",
        f"支持范围只有 {SUPPORTED_BASELINE}（USB-C 受电）："
        f"器件 {'、'.join(sorted(parts))}；网络 {'、'.join(sorted(nets))}；"
        "每条网络上的引脚端点也要一致。",
        "实际读到的与基线的差异：",
    ]
    lines.extend(f"- {item}" for item in problems)
    lines.append(
        f"读到的器件 {len(board.components)} 个：{_listing(frozenset(board.components))}"
    )
    lines.append(f"读到的网络 {len(board.nets)} 条：{_listing(frozenset(board.nets))}")
    lines.append(
        "本轮只支持案例二的原始 USB-C 基线和约定的电源改版；"
        "别的板子不在支持范围内——不猜、也不缩规模硬改。"
    )
    return "\n".join(lines)


def _target_problem(after_ir: DesignIR) -> str | None:
    """目标也得落在这一条改版路径上。

    本轮约定的改版只有一条：保留 USB-C、增加锂电，也就是 `power.source=both`。
    另外两种都不是这条路径：`usb_c→usb_c` 没有任何改版内容（跑出来的"改版工程"
    和输入一模一样，却会被报成一次成功改版），`liion` 会把 Type-C 口连同
    CC1/CC2 一起删掉，那是换电源方案，不是电源改版。
    """
    if after_ir.peripherals:
        return (
            "窄版改版只处理电源段：`--after` 带了外设，而块库只有电源块。"
            "请先补对应块，或把外设变化拆成另一次改版。"
        )
    source = after_ir.power.source
    if source is not PowerSource.BOTH:
        return (
            "目标必须是「保留 USB-C、增加锂电」这条改版路径（power.source=both），"
            f"收到 {source.value}。"
            "本轮只支持这一条改版：usb_c→usb_c 没有改版内容，"
            "liion 会把 Type-C 口和 CC1/CC2 一起删掉。"
        )
    return None


@dataclass
class ProjectReviseResult:
    """工程入口的结果。`ok` 是"可以认为保留住了"的唯一判据。"""

    input_project: Path
    after_intent: str
    design_path: Path
    after_project: Path
    report_path: Path
    ledger_path: Path
    ledger: Ledger
    check: LedgerCheck
    endpoints: tuple[NetEndpoints, ...]
    input_components: int
    input_nets: int
    input_connected: int
    input_warnings: tuple[str, ...] = ()
    build_summary: str = ""
    digest_before: ProjectDigest | None = None
    digest_after: ProjectDigest | None = None

    @property
    def violations(self) -> tuple[Violation, ...]:
        return self.check.violations

    @property
    def endpoint_problems(self) -> tuple[NetEndpoints, ...]:
        return tuple(item for item in self.endpoints if not item.ok)

    @property
    def ok(self) -> bool:
        return not self.violations and not self.endpoint_problems

    def summary(self) -> str:
        lines = [
            f"输入工程：{self.input_project}",
            f"  器件 {self.input_components}、网络 {self.input_nets}、"
            f"已连接引脚 {self.input_connected}",
            "端点核对（输入工程 vs 改版工程）：",
        ]
        for item in self.endpoints:
            lines.append(
                f"  {item.net}：输入 {_pins(tuple(sorted(item.before))) or '（无）'}；"
                f"改版 {_pins(tuple(sorted(item.after))) or '（无）'}；{item.verdict()}"
            )
        lines.append(
            f"端点结论：{len(self.endpoints) - len(self.endpoint_problems)} / "
            f"{len(self.endpoints)} 条一致"
        )
        lines.append(self.check.summary())
        if self.digest_before and self.digest_after:
            same = self.digest_before.digest == self.digest_after.digest
            lines.append(
                f"输入工程完整性：{self.digest_before.summary()}，运行前后"
                + ("一致" if same else "不一致")
            )
        return "\n".join(lines)


def _project_report(
    *,
    input_project: str | Path,
    before_report: ReadReport,
    ledger: Ledger,
    check: LedgerCheck,
    endpoints: tuple[NetEndpoints, ...],
    after_ir: DesignIR,
    design_path: Path,
    after_project: Path,
    build_summary: str,
    digest_before: ProjectDigest,
    digest_after: ProjectDigest,
    reproduce: str | None,
) -> str:
    board = before_report.board
    bad = [item for item in endpoints if not item.ok]
    lines: list[str] = []

    lines.append(f"# 工程改版报告：{input_project} → {after_ir.intent}")
    lines.append("")
    lines.append("## 一句话")
    lines.append("")
    lines.append(
        "输入是盘上已有的工程，不是从 IR 重建出来的前版；约束账本从该工程读出，"
        "改版完成后再从**两个工程各自重读**的网表核对。"
        f"点名网络 {len(endpoints)} 条，端点不一致 {len(bad)} 条；"
        f"账本违反 {len(check.violations)} 条。"
    )
    lines.append("")

    lines.append("## 输入工程（全程只读）")
    lines.append("")
    lines.append(f"- 路径：`{input_project}`")
    lines.append(
        f"- 读到 {before_report.components} 个器件、{before_report.nets} 个网络、"
        f"{before_report.connected_pins} 个已连接引脚"
    )
    lines.append(
        f"- 网络：{_net_list(board)}"
    )
    if before_report.unconnected:
        lines.append(
            f"- 未连接引脚 {len(before_report.unconnected)} 个："
            f"{'、'.join(before_report.unconnected)}"
        )
    lines.append(f"- 内容指纹（运行前）：{digest_before.summary()}")
    for warning in before_report.warnings:
        lines.append(f"- 注意：{warning}")
    lines.append("")

    lines.append("## 输入校验")
    lines.append("")
    lines.append(
        "点名的网络都在输入工程里真的存在，才继续往下走；缺哪条就在这里停下并点名。"
        "本次通过。"
    )
    lines.append("")

    lines.append("## 约束账本（从输入工程抽出）")
    lines.append("")
    if ledger.rails:
        detail = "、".join(
            f"{net}（{low:g}~{high:g}V，{len(ledger.rail_members.get(net, ()))} 个器件）"
            for net, (low, high) in sorted(ledger.rails.items())
        )
        lines.append(f"- 电源域 {len(ledger.rails)} 个：{detail}")
    if ledger.locked:
        lines.append(
            f"- 锁定网络 {len(ledger.locked)} 个：{'、'.join(sorted(ledger.locked))}"
            "（引脚集合必须一模一样）"
        )
    if ledger.interfaces:
        detail = "；".join(
            f"{name} = {'、'.join(sorted(nets))}"
            for name, nets in sorted(ledger.interfaces.items())
        )
        lines.append(f"- 关键接口 {len(ledger.interfaces)} 个：{detail}")
    if not (ledger.rails or ledger.locked or ledger.interfaces):
        lines.append("- 账本是空的。")
    lines.append("")

    lines.append("## 端点核对：输入工程 → 改版工程")
    lines.append("")
    lines.append("两条网络都从盘上的工程里重新读出来，端点按「位号 + 引脚」逐个比对。")
    lines.append("")
    lines.append("| 网络 | 输入工程端点 | 改版工程端点 | 结论 |")
    lines.append("|---|---|---|---|")
    for item in endpoints:
        before_text = _pins(tuple(sorted(item.before))) or "—"
        after_text = _pins(tuple(sorted(item.after))) or "—"
        lines.append(f"| `{item.net}` | {before_text} | {after_text} | {item.verdict()} |")
    lines.append("")
    if bad:
        lines.append(f"**{len(bad)} 条点名网络没有保留住**：")
        lines.append("")
        for item in bad:
            lines.append(f"- `{item.net}`：{item.verdict()}")
        lines.append("")
    else:
        lines.append(f"**{len(endpoints)} 条点名网络全部保留，端点集合一致。**")
        lines.append("")

    lines.append("## 约束账本核对")
    lines.append("")
    lines.append(
        "账本从输入工程抽出（`constraints.build`），改版工程逐条核对"
        "（`constraints.check`）；账本存成 `ledger.json`，可以复查。"
    )
    lines.append("")
    lines.append(f"- 核对结果：**{len(check.violations)} 条违反**")
    for item in check.violations:
        lines.append(f"  - `[{item.kind}]` {item.target}：{item.message}")
    total = len(check.kept_refs) + len(check.lost_refs)
    lines.append(
        f"- 工程级位号保留率：{len(check.kept_refs)} / {total} = {check.ratio:.0%}"
        + (
            f"（丢失：{'、'.join(check.lost_refs)}）"
            if check.lost_refs
            else "（丢失：无）"
        )
    )
    lines.append("")

    lines.append("## 改版产物")
    lines.append("")
    lines.append(f"- 电路定义：`{design_path}`")
    lines.append(f"- 改版工程：`{after_project}`")
    lines.append(f"- 官方构建：{build_summary or '未构建'}")
    lines.append("")

    lines.append("## 输入工程完整性")
    lines.append("")
    same = digest_before.digest == digest_after.digest
    lines.append(f"- 运行前：{digest_before.summary()}")
    lines.append(f"- 运行后：{digest_after.summary()}")
    lines.append(
        "- 结论："
        + ("**两个指纹相同**，输入工程在本次运行中没有被改动。"
           if same else "**指纹不同**，输入工程被改动过，这条要当缺陷查。")
    )
    lines.append("")

    lines.append("## 没有验证的项")
    lines.append("")
    items: list[str] = [
        "原工程的 PCB 铜皮、坐标、器件封装没有保留：产出的是新工程，不是 in-place 修改。",
    ]
    if endpoints:
        items.append(
            f"只核对了点名的 {len(endpoints)} 条网络（"
            + "、".join(item.net for item in endpoints)
            + "）；未点名的网络不在范围内——没锁不等于没改。"
        )
    items.append("电池容量与续航只做记录，没有参与选型计算。")
    if before_report.warnings:
        items.append(
            "输入工程缺少 BOM 数值，依赖阻值容值的规则在这个工程上判不了"
            "（见上面「注意」）。"
        )
    items.append(
        "生成的 `.eprj3` 能不能被嘉立创 EDA 客户端打开，本条命令验不了："
        "生成工程与客户端打开是两项独立证据。"
    )
    for index, text in enumerate(items, 1):
        lines.append(f"{index}. {text}")
    lines.append("")

    lines.append("## 复现")
    lines.append("")
    lines.append("```bat")
    lines.append(
        reproduce
        or (
            "python -m boardrev.cli revise-project --project <已有工程> "
            "--after <改版后 IR>.json --out <新目录> --lock CC1,CC2 "
            '--interface "usb=CC1,CC2" --rails <电压标注>.json'
        )
    )
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def revise_from_project(
    project: str | Path,
    after_path: str | Path,
    out_dir: str | Path,
    *,
    name: str = "boardrev",
    tool: str | Path | None = None,
    bom: str | Path | None = None,
    rails: str | Path | dict[str, tuple[float, float]] | None = None,
    lock: tuple[str, ...] = (),
    interfaces: dict[str, tuple[str, ...]] | None = None,
    reproduce: str | None = None,
) -> ProjectReviseResult:
    """改版：输入是已有 `.eprj3` 工程，账本从它抽出，改版后从两个工程重读端点。

    与 `revise` 的区别只有一处但很关键：改版前那一侧不经过任何重建，所有
    "改版前"的事实都来自 `--project` 盘上那份网表。
    """
    project_path = Path(project)
    if not project_path.is_dir():
        raise ReadError(f"工程目录不存在：{project_path}")

    out = Path(out_dir)
    in_abs = project_path.resolve()
    # 0) 写任何东西之前，先算清真正会被写入的工程目录（out/name）并挡住覆盖输入。
    _guard_output(out, name, in_abs)

    digest_before = project_digest(project_path)

    # 1) 读输入工程。这是"改版前"的唯一事实来源。
    before_report = read_project(project_path, bom=bom, rails=rails, tool=tool)
    board_before = before_report.board

    interface_groups = interfaces or {}
    named = _named_nets(lock, interface_groups)

    # 2) 输入校验：点名要保留的东西必须真的在盘上那个工程里。
    problems = _input_problems(
        board_before, locked=lock, interfaces=interface_groups, named=named
    )
    if problems:
        raise InputRejected(_input_message(project, board_before, problems))

    # 3) 窄范围校验：这份输入得是本轮支持的那条基线，否则不往下走。
    baseline = _baseline_problems(board_before)
    if baseline:
        raise InputRejected(_baseline_message(project, board_before, baseline))

    # 4) 目标也得落在这一条改版路径上：保留 USB-C、增加锂电。
    after_ir = load(after_path)
    target_problem = _target_problem(after_ir)
    if target_problem is not None:
        raise UnsupportedChange(target_problem)

    # 5) 账本从输入工程抽，不从 before.json 重建。
    try:
        ledger = build_ledger(board_before, locked=lock, interfaces=interface_groups)
    except KeyError as error:
        raise InputRejected(f"账本点名了输入工程里没有的网络：{error.args[0]}") from error

    # 6) 构建改版工程，再把盘上的网表读回来——写进去什么不等于读出来什么。
    out.mkdir(parents=True, exist_ok=True)
    built = assemble(after_ir, out, name=name, tool=tool, do_build=True, force=True)
    after_project = Path(built["project"])
    after_report = read_project(after_project, bom=bom, rails=rails, tool=tool)
    board_after = after_report.board

    # 7) 端点核对与账本核对各走一路，互不背书。
    endpoints = compare_endpoints(board_before, board_after, named)
    violations = tuple(check_ledger(ledger, board_after))
    kept = set(board_before.components) & set(board_after.components)
    lost = set(board_before.components) - set(board_after.components)
    check = LedgerCheck(
        ledger=ledger,
        violations=violations,
        kept_refs=tuple(sorted(kept)),
        lost_refs=tuple(sorted(lost)),
    )

    # 8) 收尾再算一次指纹：输入工程必须一个字节都没变。
    digest_after = project_digest(project_path)
    if digest_after.digest != digest_before.digest:
        raise InputRejected(
            f"输入工程 {project} 在本次运行中被改动了："
            f"{digest_before.summary()} → {digest_after.summary()}。"
            "改版只应写输出目录，这条要当成缺陷查。"
        )

    ledger_path = ledger.save(out / "ledger.json")

    report_path = out / "工程改版报告.md"
    report_path.write_text(
        _project_report(
            input_project=project,
            before_report=before_report,
            ledger=ledger,
            check=check,
            endpoints=endpoints,
            after_ir=after_ir,
            design_path=Path(built["design"]),
            after_project=after_project,
            build_summary=built["summary"],
            digest_before=digest_before,
            digest_after=digest_after,
            reproduce=reproduce,
        ),
        encoding="utf-8",
        newline="\n",
    )

    return ProjectReviseResult(
        input_project=project_path,
        after_intent=after_ir.intent,
        design_path=Path(built["design"]),
        after_project=after_project,
        report_path=report_path,
        ledger_path=ledger_path,
        ledger=ledger,
        check=check,
        endpoints=endpoints,
        input_components=before_report.components,
        input_nets=before_report.nets,
        input_connected=before_report.connected_pins,
        input_warnings=tuple(before_report.warnings),
        build_summary=built["summary"],
        digest_before=digest_before,
        digest_after=digest_after,
    )
