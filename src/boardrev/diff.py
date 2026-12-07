"""两份需求 IR 的差异 → 变更计划。

改版的第一步不是画图，是回答两个问题：动哪里、哪里不能动。这一层只做
前者——把 IR 的差异翻译成块级的增删，再按"块间共享网络"算出影响面：

- **新增块**：必须重做；
- **删除块**：整块移除，位号作废；
- **保留块**：块本身不用重画；但若与变更块共享网络，这些网络的引脚集合
  会变，必须复核。比如从 USB-C 供电升级成"USB-C 充电 + 锂电供电"，
  USB-C 块的 VBUS / GND 要接上充电器，等于被改过。

影响面之外的部分默认不动，这条写进计划的 notes，评审时可以逐条核对。
块库目前只有电源块，所以"下游外设块"一栏是空的——这一点也如实写出来，
不假装算过。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .emit import FRAGMENTS, select_blocks
from .ir import DesignIR

STATUS_ADDED = "added"
STATUS_REMOVED = "removed"
STATUS_KEPT = "kept"


class DiffError(ValueError):
    """两份 IR 无法比较，例如引用了还没录入的块。"""


@dataclass(frozen=True)
class FieldChange:
    """IR 里某个字段的前后差异。before / after 都是可直接进 JSON 的值。"""

    field: str
    title: str
    before: Any
    after: Any
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "field": self.field,
            "title": self.title,
            "before": self.before,
            "after": self.after,
        }
        if self.note:
            data["note"] = self.note
        return data


@dataclass(frozen=True)
class BlockChange:
    """一个块在改版里的去留。"""

    key: str
    title: str
    status: str
    parts: tuple[str, ...]
    nets: tuple[str, ...]
    shared_nets: tuple[str, ...] = ()
    # 保留块是否因为共享网络而必须复核
    recheck: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "status": self.status,
            "parts": list(self.parts),
            "nets": list(self.nets),
            "sharedNets": list(self.shared_nets),
            "recheck": self.recheck,
        }


@dataclass
class ChangePlan:
    before_intent: str
    after_intent: str
    blocks: tuple[BlockChange, ...] = ()
    fields: tuple[FieldChange, ...] = ()
    kept_parts: tuple[str, ...] = ()
    added_parts: tuple[str, ...] = ()
    removed_parts: tuple[str, ...] = ()
    recheck_nets: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.fields or self.added_parts or self.removed_parts)

    @property
    def added_blocks(self) -> tuple[str, ...]:
        return tuple(b.key for b in self.blocks if b.status == STATUS_ADDED)

    @property
    def removed_blocks(self) -> tuple[str, ...]:
        return tuple(b.key for b in self.blocks if b.status == STATUS_REMOVED)

    @property
    def kept_blocks(self) -> tuple[str, ...]:
        return tuple(b.key for b in self.blocks if b.status == STATUS_KEPT)

    @property
    def recheck_blocks(self) -> tuple[str, ...]:
        return tuple(b.key for b in self.blocks if b.status == STATUS_KEPT and b.recheck)

    @property
    def kept_part_ratio(self) -> float:
        """原工程位号的保留率。没有原器件时按 1.0 算（无可保留之物）。"""
        total = len(self.kept_parts) + len(self.removed_parts)
        if total == 0:
            return 1.0
        return len(self.kept_parts) / total

    def to_dict(self) -> dict[str, Any]:
        return {
            "before": {"intent": self.before_intent},
            "after": {"intent": self.after_intent},
            "changed": self.changed,
            "blocks": [b.to_dict() for b in self.blocks],
            "fields": [f.to_dict() for f in self.fields],
            "impact": {
                "addBlocks": list(self.added_blocks),
                "removeBlocks": list(self.removed_blocks),
                "keepBlocks": list(self.kept_blocks),
                "recheckBlocks": list(self.recheck_blocks),
                "recheckNets": list(self.recheck_nets),
                "keptParts": list(self.kept_parts),
                "addedParts": list(self.added_parts),
                "removedParts": list(self.removed_parts),
                "keptPartRatio": round(self.kept_part_ratio, 4),
            },
            "notes": list(self.notes),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    def summary(self) -> str:
        """给人看的几行摘要，CLI 直接打印。"""
        lines = ["改版计划（ECO 预览）"]
        lines.append(f"  需求：{self.before_intent} → {self.after_intent}")
        for change in self.fields:
            lines.append(f"  字段：{change.title}（{change.field}）{_text(change.before)} → {_text(change.after)}")

        def names(keys: tuple[str, ...]) -> str:
            return "、".join(keys) if keys else "无"

        lines.append(f"  新增块：{names(self.added_blocks)}")
        lines.append(f"  删除块：{names(self.removed_blocks)}")
        kept = [
            f"{b.key}（共享网络 {'、'.join(b.shared_nets)}）" if b.recheck else b.key
            for b in self.blocks
            if b.status == STATUS_KEPT
        ]
        lines.append(f"  保留块：{'、'.join(kept) if kept else '无'}")
        lines.append(
            f"  位号：保留 {len(self.kept_parts)} 个、删除 {len(self.removed_parts)} 个、"
            f"新增 {len(self.added_parts)} 个；保留率 {self.kept_part_ratio:.0%}"
        )
        lines.append(f"  网络复核：{names(self.recheck_nets)}")
        if not self.changed:
            lines.append("结论：两份 IR 没有实质差异，不需要改版。")
        return "\n".join(lines)


def _text(value: Any) -> str:
    """把字段值压成一行，None 显示成「无」。"""
    if value is None:
        return "无"
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _block_parts(key: str) -> tuple[str, ...]:
    fragment = FRAGMENTS.get(key)
    if fragment is None:
        raise DiffError(f"块 {key} 还没有录入电路片段，无法计算影响面")
    return tuple(part.id for part in fragment.parts)


def _block_nets(key: str) -> tuple[str, ...]:
    fragment = FRAGMENTS.get(key)
    if fragment is None:
        raise DiffError(f"块 {key} 还没有录入电路片段，无法计算影响面")
    nets: set[str] = set(fragment.powers)
    for part in fragment.parts:
        nets.update(part.pins.values())
    return tuple(sorted(nets))


def _battery_dict(battery: Any) -> dict[str, Any] | None:
    if battery is None:
        return None
    return {
        "capacity_mah": battery.capacity_mah,
        "runtime_days": battery.runtime_days,
    }


def _peripheral_dict(peripheral: Any) -> dict[str, Any]:
    return {
        "type": peripheral.type,
        "bus": peripheral.bus.value if hasattr(peripheral.bus, "value") else str(peripheral.bus),
        "required": peripheral.required,
        "attrs": dict(sorted(peripheral.attrs.items())),
    }


def _peripheral_fields(before: DesignIR, after: DesignIR) -> list[FieldChange]:
    """按「型号 + 总线」配对比较外设。"""
    def group(ir: DesignIR) -> dict[str, list[dict[str, Any]]]:
        items: dict[str, list[dict[str, Any]]] = {}
        for peripheral in ir.peripherals:
            key = f"{peripheral.type}@{_peripheral_dict(peripheral)['bus']}"
            items.setdefault(key, []).append(_peripheral_dict(peripheral))
        for values in items.values():
            values.sort(key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
        return items

    old = group(before)
    new = group(after)
    changes: list[FieldChange] = []
    for key in sorted(set(old) | set(new)):
        if old.get(key) == new.get(key):
            continue
        changes.append(
            FieldChange(
                field=f"peripherals.{key}",
                title=f"外设 {key}",
                before=old.get(key),
                after=new.get(key),
                note="外设意味着块库之外的新电路；窄版改版只处理电源段",
            )
        )
    return changes


def _fields(before: DesignIR, after: DesignIR) -> list[FieldChange]:
    changes: list[FieldChange] = []

    if before.power.source is not after.power.source:
        changes.append(
            FieldChange(
                field="power.source",
                title="供电方式",
                before=before.power.source.value,
                after=after.power.source.value,
                note="决定换哪套电源块；这是整份改版的起因",
            )
        )

    old_battery = _battery_dict(before.power.battery)
    new_battery = _battery_dict(after.power.battery)
    if old_battery != new_battery:
        changes.append(
            FieldChange(
                field="power.battery",
                title="电池参数",
                before=old_battery,
                after=new_battery,
                note="容量与续航不参与电路生成，只影响选型提示",
            )
        )

    changes.extend(_peripheral_fields(before, after))

    old_cost = before.constraints.cost_cny_max
    new_cost = after.constraints.cost_cny_max
    if old_cost != new_cost:
        changes.append(
            FieldChange(
                "constraints.cost_cny_max",
                "成本上限",
                old_cost,
                new_cost,
                note="预算变化不参与电路生成，只用于选型提示",
            )
        )

    old_size = before.constraints.board_size_mm
    new_size = after.constraints.board_size_mm
    if old_size != new_size:
        changes.append(
            FieldChange(
                "constraints.board_size_mm",
                "板子尺寸",
                list(old_size) if old_size else None,
                list(new_size) if new_size else None,
                note="尺寸约束不参与原理图生成，PCB 阶段才需要",
            )
        )

    return changes


def diff(before: DesignIR, after: DesignIR) -> ChangePlan:
    """两份 IR → 变更计划。同一对输入每次输出逐字节一致（全部排序）。"""
    before_keys = select_blocks(before)
    after_keys = select_blocks(after)

    for key in [*before_keys, *after_keys]:
        if key not in FRAGMENTS:
            raise DiffError(f"块 {key} 还没有录入电路片段，无法计算影响面")

    before_set = set(before_keys)
    after_set = set(after_keys)

    added = [key for key in after_keys if key not in before_set]
    removed = [key for key in before_keys if key not in after_set]
    changed_nets: set[str] = set()
    for key in added + removed:
        changed_nets.update(_block_nets(key))

    blocks: list[BlockChange] = []
    for key in before_keys:
        if key in after_set:
            nets = _block_nets(key)
            shared = tuple(sorted(set(nets) & changed_nets))
            blocks.append(
                BlockChange(
                    key=key,
                    title=FRAGMENTS[key].title,
                    status=STATUS_KEPT,
                    parts=_block_parts(key),
                    nets=nets,
                    shared_nets=shared,
                    recheck=bool(shared),
                )
            )
        else:
            blocks.append(
                BlockChange(
                    key=key,
                    title=FRAGMENTS[key].title,
                    status=STATUS_REMOVED,
                    parts=_block_parts(key),
                    nets=_block_nets(key),
                )
            )
    for key in added:
        blocks.append(
            BlockChange(
                key=key,
                title=FRAGMENTS[key].title,
                status=STATUS_ADDED,
                parts=_block_parts(key),
                nets=_block_nets(key),
            )
        )

    kept_parts: list[str] = []
    removed_parts: list[str] = []
    added_parts: list[str] = []
    recheck_nets: set[str] = set()
    for block in blocks:
        if block.status == STATUS_ADDED:
            added_parts.extend(block.parts)
        elif block.status == STATUS_REMOVED:
            removed_parts.extend(block.parts)
        else:
            kept_parts.extend(block.parts)
            recheck_nets.update(block.shared_nets)

    notes: list[str] = []
    if added or removed:
        notes.append(
            "电源入口块发生了变化：与它共享网络的下游块要复核；"
            "块库之外的电路（外设块）尚未实现，影响面只算到块一级。"
        )
    if recheck_nets:
        notes.append(
            f"保留块的 {'、'.join(sorted(recheck_nets))} 与变更块相连，"
            "引脚集合会变，必须复核后才能算「没改坏」。"
        )
    if any(change.field.startswith("peripherals.") for change in _fields(before, after)):
        notes.append("外设变化不是窄版改版能处理的，需要先补对应块。")
    if not (added or removed):
        notes.append("两种供电方式的块集合相同，本次只比较字段与参数。")
    notes.append("影响面之外的部分默认不动：不改坐标、不动铜皮、不重排位号。")

    return ChangePlan(
        before_intent=before.intent,
        after_intent=after.intent,
        blocks=tuple(blocks),
        fields=tuple(_fields(before, after)),
        kept_parts=tuple(sorted(kept_parts)),
        added_parts=tuple(sorted(added_parts)),
        removed_parts=tuple(sorted(removed_parts)),
        recheck_nets=tuple(sorted(recheck_nets)),
        notes=tuple(notes),
    )


def load(path: str | Path) -> DesignIR:
    """读一份 IR 文件。"""
    return DesignIR.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
